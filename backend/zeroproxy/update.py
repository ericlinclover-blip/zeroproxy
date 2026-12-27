"""面板自更新: 远端版本检查 + 触发 `upgrade.sh` + 回读升级进度。. # noqa: CPY001, EXE002.

设计要点:
  * 升级动作本身由仓库里的 `upgrade.sh` 完成 —— 面板只是「按一下按钮」,
    所以面板内升级与 README 里那条 curl 命令走的是**同一条代码路径**;
  * 升级脚本会重启面板进程, 因此不能在请求线程里同步执行: 用 systemd 的
    瞬时单元 (`systemd-run --no-block`) 把它放到独立 cgroup 里跑, 面板重启不会杀掉它。
    `--no-block` 是必须的 —— 不加的话 systemd-run 会把这个 oneshot 单元**等完**
    (升级要 30-40 秒), 请求线程撞上 30 秒超时, 回执变成"无法启动升级任务",
    而升级其实已经跑起来了 (`--no-block` 让 systemd-run 入队即返回);
  * 脚本永远**从临时副本**启动而不是就地执行 —— 见 `stage_script()`;
  * 进度落在 `$ZP_HOME/data/update.json` + `data/update.log`, 面板重启后照常
    能读到「上次升级做了什么、结果是成功还是失败」。.
.
"""
from __future__ import annotations

import contextlib
import http.client  # HTTPException: 截断响应的 IncompleteRead 等不是 OSError 子类, 必须显式捕
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid

try:  # POSIX 下用 flock 串行化 update.json 的写入 (CLI `z update` 与面板可并发)
    import fcntl
except ImportError:  # pragma: no cover - 非 POSIX 平台退化为纯原子写
    fcntl = None  # type: ignore[assignment]

from . import __version__, services
from .config import paths

#: 远端代码来源 (可用 ZP_REPO / ZP_REF 覆盖; 与 install.sh 保持一致)
DEFAULT_REPO = os.environ.get("ZP_REPO", "ericlinclover-blip/zeroproxy")
DEFAULT_REF = os.environ.get("ZP_UPDATE_REF", "main")

#: 版本号检查的多个镜像 (国内直连 GitHub 经常不通, 按顺序回退)。
#: 顺序很重要: jsDelivr 是 CDN, 命中缓存时会把旧版本号当"最新"返回 (实测发布后
#: fastly.jsdelivr 仍返回上一版的号), 而 raw / gh-proxy 拿到的是仓库当前内容 ——
#: 所以权威源在前, CDN 只作最后兜底。
#: **自建反代排第一** (8.72): 运营方自己的反代最稳, 而且更新是用户唯一的自救通道 ——
#: 面板停在旧版本时, 这一条是它能把新版本号读回来的唯一机会。
_MIRRORS = (
    "https://github.i3.pub/https://raw.githubusercontent.com/{repo}/{ref}/backend/zeroproxy/__init__.py",
    "https://raw.githubusercontent.com/{repo}/{ref}/backend/zeroproxy/__init__.py",
    "https://gh-proxy.com/https://raw.githubusercontent.com/{repo}/{ref}/backend/zeroproxy/__init__.py",
    "https://cdn.jsdelivr.net/gh/{repo}@{ref}/backend/zeroproxy/__init__.py",
    "https://fastly.jsdelivr.net/gh/{repo}@{ref}/backend/zeroproxy/__init__.py",
)

_VERSION_RE = re.compile(r"""__version__\s*=\s*["'](\d+\.\d+\.\d+(?:[._-][0-9A-Za-z._-]{1,24})?)["']""")

#: 版本检查结果缓存 (避免每次打开面板都出网)
CHECK_TTL = 600
_CACHE: dict = {"at": 0.0, "body": None}

#: 允许面板内升级的最长运行时间 (超过视为上次任务已死, 允许重开)
UPDATE_STALE_SECONDS = 3600


def current_version() -> str:
    """current_version。."""
    return __version__


def parse_version(text: str) -> tuple[int, ...]:
    """把 "2.3.0" / "v2.3.1-beta" 解析成可比较的元组。."""
    parts: list[int] = []
    for chunk in re.split(r"[._\-+]", str(text).strip().lstrip("vV")):
        match = re.match(r"^(\d+)", chunk)
        if not match:
            break
        parts.append(int(match.group(1)))
    return tuple(parts) or (0,)


def is_newer(candidate: str, base: str) -> bool:
    """is_newer。."""
    return parse_version(candidate) > parse_version(base)


#: 发布清单影子验签日志 (Wave A): 通过/失败都只记录, 影子期不拦截升级流程。
SIGNING_SHADOW_LOG = "release-signing.log"
#: 同一 manifest 地址的影子验签结果缓存 (跨进程生命期只取一次, 值 None=清单不存在/取不到)。
_SHADOW_MANIFEST_SEEN: dict[str, bool | None] = {}


def _shadow_log(message: str) -> None:
    """记一条发布清单影子验签日志: 落 data/release-signing.log + stderr; 任何异常吞掉。."""
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} [release-signing] {message}"
    try:
        data_dir = paths()["data_dir"]
        os.makedirs(data_dir, exist_ok=True)  # noqa: PTH103
        with open(os.path.join(data_dir, SIGNING_SHADOW_LOG), "a", encoding="utf-8") as fh:  # noqa: PTH118, PTH123
            fh.write(line + "\n")
    except OSError:
        pass
    with contextlib.suppress(Exception):  # 打日志不能反过来把请求打挂
        print(line, file=sys.stderr)  # noqa: T201


def shadow_verify_manifest(manifest: dict | None, *, source: str = "") -> bool | None:
    """影子期验签 (Wave A): 验签通过/失败都只记日志, 永不抛错、绝不拦截任何升级流程。.

    返回 True/False; manifest 缺失或不是 dict 时返回 None 且不写日志 (无清单 = 行为不变)。
    """
    if not isinstance(manifest, dict):
        return None
    from . import release_signing  # noqa: PLC0415
    try:
        ok = release_signing.verify_manifest(manifest)
    except Exception:  # noqa: BLE001 - 影子钩子不许抛错
        ok = False
    detail = (
        f"key_id={manifest.get('key_id')!r} version={manifest.get('version')!r} "
        f"tag={manifest.get('tag')!r}"
    )
    where = f" 来源={source}" if source else ""
    if ok:
        _shadow_log(f"manifest 验签通过 ({detail}{where}) [影子模式, 只记录]")
    else:
        _shadow_log(f"manifest 验签失败 ({detail}{where}) —— 影子模式不拦截, 升级流程照常继续")
    return ok


def manifest_url_for(asset_url: str) -> str:
    """由 Release 资产地址推出同目录的 manifest.json 地址 (无目录段返回空串)。."""
    base = asset_url.split("?", 1)[0].rsplit("/", 1)[0]
    return f"{base}/manifest.json" if "/" in base else ""


def shadow_check_release_manifest(asset_url: str, timeout: int = 8) -> bool | None:
    """Release 资产下载后的影子验签钩子: 取同目录 manifest.json 验签记日志 (只记录不拦截)。.

    下载/解析失败或清单不存在一律返回 None (行为不变); 同一清单地址只取一次。
    绝不抛出、绝不阻断调用方 —— 影子期升级/下载流程照旧继续。
    """
    url = manifest_url_for(asset_url)
    if not url:
        return None
    if url in _SHADOW_MANIFEST_SEEN:
        return _SHADOW_MANIFEST_SEEN[url]
    manifest: object = None
    try:
        request = urllib.request.Request(  # noqa: S310
            url, headers={"User-Agent": f"ZeroProxy/{__version__}"},
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            raw = response.read(256 * 1024)
        manifest = json.loads(raw.decode("utf-8", "replace"))
    except Exception:  # noqa: BLE001 - 影子钩子永不抛错 (含假响应 StopIteration)
        manifest = None
    result = shadow_verify_manifest(manifest if isinstance(manifest, dict) else None, source=url)
    _SHADOW_MANIFEST_SEEN[url] = result
    return result


def remote_version(timeout: int = 8) -> tuple[bool, str, str]:
    """读取远端最新版本号。返回 (成功, 版本号, 来源或错误说明)。.

    为什么是"**问遍所有镜像, 取版本号最高的那个**", 而不是"第一个成功就返回":
    raw.githubusercontent 的 CDN 缓存约 5 分钟 —— 刚发完版它会继续吐上一版号,
    面板于是显示"已是最新", 用户以为没发布 (v2.6.23 发布当时实测: raw 说 2.6.22,
    gh-proxy 已经是 2.6.23)。四个镜像并发问一遍, 谁给的最新就信谁; 全部失败才算失败。
    并发(而不是依次)是为了让总耗时 ≈ 最慢的那个镜像, 而不是四个之和。.
    .
    """
    from concurrent.futures import ThreadPoolExecutor  # noqa: PLC0415

    def _one(template: str) -> tuple[str, str]:
        url = template.format(repo=DEFAULT_REPO, ref=DEFAULT_REF)
        host = url.split("/")[2]
        try:
            request = urllib.request.Request(  # noqa: S310
                url, headers={"User-Agent": f"ZeroProxy/{__version__}"},
            )
            with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
                text = response.read(8192).decode("utf-8", "replace")
        except (http.client.HTTPException, urllib.error.URLError, OSError, ValueError) as exc:
            return "", f"{host}: {exc}"
        match = _VERSION_RE.search(text)
        return (match.group(1).strip(), host) if match else ("", f"{host}: 未找到 __version__")

    seen: list[tuple[str, str]] = []
    errors: list[str] = []
    with ThreadPoolExecutor(max_workers=len(_MIRRORS)) as pool:
        for version, note in pool.map(_one, _MIRRORS):
            if version:
                seen.append((version, note))
            else:
                errors.append(note)
    if not seen:
        return False, "", "; ".join(errors)[:200]
    return True, *max(seen, key=lambda item: parse_version(item[0]))


def _read_status() -> dict:
    try:
        with open(paths()["update_status"], "r", encoding="utf-8") as fh:  # noqa: PTH123, UP015
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _write_status(payload: dict) -> None:
    """写升级进度文件 (P3-7): 临时文件 + fsync + 锁内原子替换 + 0600。.

    为什么要有锁: 面板里的升级与命令行 `z update` 是两条独立路径, 并发时后写的
    会静默覆盖前一份进度, 面板上就出现"升级在跑但进度文件是上一次的结果"。
    flock 只覆盖 replace 那一下, 不阻塞任何读路径 (读到的要么是旧文件、要么是新文件)。.
    .
    """
    path = paths()["update_status"]
    os.makedirs(os.path.dirname(path), exist_ok=True)  # noqa: PTH103, PTH120
    # 每个写入者一个独立临时文件 (mkstemp 从创建瞬间就是 0600): 并发写时不能共用
    # 一个固定名字, 否则先完成的那个 replace 走之后, 另一条路径的 replace 会 ENOENT。
    fd, tmp = tempfile.mkstemp(prefix=".update.", suffix=".tmp", dir=os.path.dirname(path))  # noqa: PTH120
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o600)  # noqa: PTH101
        lock_path = path + ".lock"
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            if fcntl is not None:
                fcntl.flock(fd, fcntl.LOCK_EX)
            os.replace(tmp, path)  # noqa: PTH105
            with contextlib.suppress(OSError):
                os.chmod(path, 0o600)  # noqa: PTH101
        finally:
            os.close(fd)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.remove(tmp)  # noqa: PTH107


def _log_tail(lines: int = 40) -> str:
    try:
        with open(paths()["update_log"], "r", encoding="utf-8", errors="replace") as fh:  # noqa: PTH123, UP015
            content = fh.read()
    except OSError:
        return ""
    return "\n".join(content.splitlines()[-max(1, int(lines)):])[-4000:]


def upgrade_script() -> str:
    """upgrade_script。."""
    path = paths()["upgrade_script"]
    if os.path.isfile(path):  # noqa: PTH113
        return path
    return ""


def staged_root() -> str:
    """升级脚本的暂存根目录 —— **必须在 $ZP_HOME 里, 不能是 /tmp**。.

    面板的 systemd 单元带 `PrivateTmp=yes` (v2.12.15 起): 面板进程看到的是自己的私有
    /tmp。而升级是靠 `systemd-run` 起一个**独立单元**, 那是另一个 mount namespace ——
    它看不到面板私有 /tmp 里那份暂存脚本, `bash /tmp/zeroproxy-update-xxx/upgrade.sh`
    直接 "No such file or directory" (退出码 127)。

    这个失败还特别隐蔽: 脚本一行都没跑, 所以它自己写不了失败状态, 面板上的进度就永远
    停在"升级任务已排队"; 而 `is_running()` 又按 1 小时算它"还在跑", 于是按钮也点不动
    (真机 v2.12.17 → v2.12.19 复现)。$ZP_HOME 同时满足三个条件: 面板可写
    (ReadWritePaths 里有)、独立单元可见、不会被 PrivateTmp 隔离。.
    .
    """
    return os.path.join(paths()["data_dir"], "update-run")  # noqa: PTH118


def stage_script(script: str) -> str:
    """把 upgrade.sh 复制到一个私有暂存目录, 返回副本路径 (面板执行的是副本)。.

    bash 是**按文件偏移增量读取**脚本的, 而 upgrade.sh 会在「安装新代码」那步把自己
    就地覆盖成新版本 (同一个 inode) —— 覆盖之后 bash 从"新文件"的同一偏移继续读, 读到的
    是另一段代码, 于是 `syntax error near unexpected token` 把整次升级打断
    (真机 v2.3.10 → v2.3.11 就是这么炸的, 靠自动回滚兜住)。

    从副本启动就完全没有这个问题 (副本是另一个 inode, 谁来覆盖 ZP_HOME 里那份都无所谓),
    于是**连还没打补丁的旧 upgrade.sh 也能被面板安全升级** —— 用户不必先去命令行换脚本。
    注: `bash -s < 原文件` 不算数, 那个 fd 指向的还是同一个 inode。新版本脚本自己也做了
    一份「先整份读进内存」的兜底 (命令行就地执行时靠它), 见仓库里的 upgrade.sh。.
    .
    """
    root = staged_root()
    os.makedirs(root, exist_ok=True)  # noqa: PTH103
    with contextlib.suppress(OSError):
        os.chmod(root, 0o700)  # noqa: PTH101
    staged_dir = tempfile.mkdtemp(prefix="run-", dir=root)
    staged = os.path.join(staged_dir, "upgrade.sh")  # noqa: PTH118
    shutil.copyfile(script, staged)
    os.chmod(staged, 0o755)  # noqa: PTH101, S103
    return staged


def prune_staged(max_age: float = 86400.0) -> None:
    """清掉过期的暂存目录 (老脚本不会自己删, 正常路径由新脚本的 ZP_SELF_DIR 收尾)。.

    两个位置都看: `$ZP_HOME/data/update-run/run-*` (现在) 与 `/tmp/zeroproxy-update-*`
    (v2.12.19 及更早留在面板私有 tmp 里的遗留 —— 那一份其实谁也跑不到)。.
    .
    """
    now = time.time()
    for root, prefixes in (
        (staged_root(), ("run-",)),
        (tempfile.gettempdir(), ("zeroproxy-update-",)),
    ):
        try:
            entries = os.listdir(root)  # noqa: PTH208
        except OSError:
            continue
        for name in entries:
            if not name.startswith(prefixes):
                continue
            path = os.path.join(root, name)  # noqa: PTH118
            try:
                if now - os.path.getmtime(path) > max_age:  # noqa: PTH204
                    shutil.rmtree(path, ignore_errors=True)
            except OSError:
                continue


#: "已排队"最多算它活这么久。排队表示"刚交给 systemd-run", 正常情况下几秒内脚本就会
#: 把状态改成 running; 一直停在 queued 只有一个解释: 那个单元根本没跑起来 (脚本连一行
#: 都没执行, 所以它自己写不了失败状态)。以前这里跟 running 一样按 1 小时算, 于是界面
#: 会锁死一小时、按钮点不动。
QUEUED_GRACE = 120


def is_running() -> bool:
    """is_running。."""
    status = _read_status()
    state = status.get("state")
    if state not in ("queued", "running"):
        return False
    started = int(status.get("started_at") or 0)
    age = time.time() - started
    if state == "queued":
        return age < QUEUED_GRACE
    return age < UPDATE_STALE_SECONDS


def stale_queued() -> bool:
    """排队太久 = 那个单元没起来。给面板一句人话, 并允许重新发起。."""
    status = _read_status()
    if status.get("state") != "queued":
        return False
    return (time.time() - int(status.get("started_at") or 0)) >= QUEUED_GRACE


def status(force: bool = False, timeout: int = 8) -> dict:  # noqa: FBT001, FBT002
    """给面板用的只读快照: 版本 + 上次升级结果 + 日志尾部。.

    `force=True` 时绕过缓存立即刷新 (用户手动点击"检查更新"时使用)。
    返回的 `cached` 字段标注是否命中缓存, 方便面板显示"上次检查: X 分钟前"
    和"已过期, 正在刷新"等不同状态。.
    .
    """
    now = time.time()
    cached = _CACHE.get("body")
    hit_cache = bool(cached) and now - float(_CACHE.get("at") or 0) <= CHECK_TTL
    if force or not hit_cache:
        ok, latest, source = remote_version(timeout=timeout)
        cached = {
            "ok": ok,
            "latest": latest,
            "source": source if ok else "",
            "error": "" if ok else source,
            "checked_at": int(now),
        }
        _CACHE["body"] = cached
        _CACHE["at"] = now

    cached = cached or {}
    current = current_version()
    latest = str(cached.get("latest") or "")
    script = upgrade_script()
    return {
        "current": current,
        "latest": latest,
        "update_available": bool(latest) and is_newer(latest, current),
        "check_ok": bool(cached.get("ok")),
        "check_error": str(cached.get("error") or ""),
        "checked_at": int(cached.get("checked_at") or 0),
        "source": str(cached.get("source") or ""),
        "repo": DEFAULT_REPO,
        "ref": DEFAULT_REF,
        "upgrade_script": script,
        "can_update": bool(script) and services.is_prod(),
        "prod": services.is_prod(),
        "cache_hit": hit_cache,  # 命中缓存 = 刚检查过, 前端可显示"上次检查时间"
        "running": is_running(),
        "stale_queued": stale_queued(),
        "last": _read_status(),
        "log_tail": _log_tail(),
    }


def claim_job(status_doc: dict) -> tuple[bool, str]:
    """P1-04: 通过独立 flock 原子完成「检查 is_running() + 写入 queued 状态」, 消除升级启动 TOCTOU。."""
    data_dir = paths()["data_dir"]
    os.makedirs(data_dir, exist_ok=True)  # noqa: PTH103
    lock_path = os.path.join(data_dir, "update.lock")  # noqa: PTH118
    if fcntl is None:
        if is_running():
            return False, "已有升级任务在进行中"
        _write_status(status_doc)
        return True, ""
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        if is_running():
            return False, "已有升级任务在进行中"
        _write_status(status_doc)
        return True, ""
    finally:
        with contextlib.suppress(OSError):
            fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def start(trigger: str = "panel", timeout: int = 30, core: bool = False) -> tuple[bool, str]:  # noqa: FBT001, FBT002, PLR0911
    """在后台启动 upgrade.sh。返回 (是否已开始, 说明)。.

    `core=True` 时同时把 Xray / Hysteria 2 二进制升到最新 (upgrade.sh 的
    `ZP_UPDATE_CORE=1`)。**默认关闭, 且只由用户显式勾选触发**: 内核升级会改变
    配置语义 —— 本项目已经为此踩过好几次 (Xray 25 去掉 allowInsecure、证书字段
    改名、REALITY 密钥从 Ed25519 换 X25519、geo 数据加载策略收紧)。这种风险不该
    由"程序更新"按钮顺手替用户承担, 但也不该完全不给出路: 勾选框把选择权交回用户。.
    .
    """
    if not services.is_prod():
        return False, "本地开发环境不支持面板内升级, 请在服务器上运行 upgrade.sh"
    # 回执与 update.json 都要写清这次动没动内核 —— 面板的成功提示只说"升级完成",
    # 事后回看"那次到底升没升内核"必须能从记录里读出来
    core_note = " (含 Xray / Hysteria 2 内核)" if core else ""
    script = upgrade_script()
    if not script:
        return False, (
            f"未找到升级脚本 {paths()['upgrade_script']}; 请先执行一次 README 里的"
            "「一键升级」命令 (它会随代码把 upgrade.sh 装到面板目录)"
        )

    os.makedirs(os.path.dirname(paths()["update_log"]), exist_ok=True)  # noqa: PTH103, PTH120
    job_doc = {
        "state": "queued",
        "from": current_version(),
        "to": "",
        "trigger": trigger,
        "started_at": int(time.time()),
        "finished_at": 0,
        "rolled_back": False,
        "core": bool(core),
        "message": f"升级任务已排队{core_note}",
        "steps": [],
    }
    claimed, claim_err = claim_job(job_doc)
    if not claimed:
        return False, claim_err

    prune_staged()
    staged = stage_script(script)

    unit = f"zeroproxy-update-{time.time_ns()}-{uuid.uuid4().hex[:6]}"
    homedir = os.path.dirname(script)  # noqa: PTH120
    # 把面板自己的仓库 / 分支设置透传给升级脚本, fork 或指定 tag 部署的机器升级时不会跑偏
    runner_env = {
        **os.environ,
        "ZP_HOME": homedir,
        "ZP_TRIGGER": trigger,
        "ZP_REPO": DEFAULT_REPO,
        "ZP_REF": DEFAULT_REF,
        "ZP_SELF_DIR": os.path.dirname(staged),  # noqa: PTH120
        "ZP_UPDATE_CORE": "1" if core else "0",
    }
    runner = shutil.which("systemd-run")
    if runner:
        cmd = [
            runner,
            f"--unit={unit}",
            # 必须 --no-block: 默认 systemd-run 会等这个 oneshot 单元**跑完**才返回,
            # 而升级要 30-40 秒 —— 于是 subprocess 的 30 秒超时先到, 面板回执变成
            # "无法启动升级任务" (409), 界面上却看到升级真的在跑 (v2.6.3 真机复现)。
            "--no-block",
            "--collect",
            "--property=Type=oneshot",
            "--property=StandardOutput=null",
            "--property=StandardError=null",
            f"--setenv=ZP_HOME={homedir}",
            f"--setenv=ZP_TRIGGER={trigger}",
            f"--setenv=ZP_REPO={DEFAULT_REPO}",
            f"--setenv=ZP_REF={DEFAULT_REF}",
            f"--setenv=ZP_SELF_DIR={os.path.dirname(staged)}",  # noqa: PTH120
            f"--setenv=ZP_UPDATE_CORE={'1' if core else '0'}",
            "/bin/bash",
            staged,
        ]
    else:  # pragma: no cover - 极老系统兜底 (面板重启可能打断升级)
        cmd = ["/bin/bash", staged]

    if not runner:
        # 没有 systemd-run 时不能同步等 (要等 30-40 秒, 而且 30 秒超时会**杀掉**
        # 跑到一半的升级) —— 只能脱离进程组先跑起来, 剩下的交给脚本自己。
        try:
            subprocess.Popen(   # noqa: S603 - 参数固定, 走私有临时副本
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=runner_env,
                start_new_session=True,
            )
        except OSError as exc:
            _write_status(
                {
                    "state": "failed",
                    "from": current_version(),
                    "trigger": trigger,
                    "started_at": int(time.time()),
                    "finished_at": int(time.time()),
                    "message": f"无法启动升级任务: {exc}",
                    "steps": [],
                },
            )
            return False, f"无法启动升级任务: {exc}"
        return True, "升级已开始, 面板会自动重启, 完成后本页会自动刷新"

    try:
        proc = subprocess.run(  # noqa: S603
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=runner_env,
            start_new_session=False,
        check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        _write_status(
            {
                "state": "failed",
                "from": current_version(),
                "trigger": trigger,
                "started_at": int(time.time()),
                "finished_at": int(time.time()),
                "message": f"无法启动升级任务: {exc}",
                "steps": [],
            },
        )
        return False, f"无法启动升级任务: {exc}"

    if proc.returncode != 0:
        detail = " ".join(((proc.stderr or "") + (proc.stdout or "")).split())[:200]
        _write_status(
            {
                "state": "failed",
                "from": current_version(),
                "trigger": trigger,
                "started_at": int(time.time()),
                "finished_at": int(time.time()),
                "message": f"systemd-run 启动失败: {detail}",
                "steps": [],
            },
        )
        return False, f"升级任务启动失败: {detail}"
    return True, "升级已开始, 面板会自动重启, 完成后本页会自动刷新"
