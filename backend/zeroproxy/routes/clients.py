"""设备与路由器客户端路由: /api/devices/* 与 /c/*。."""  # noqa: CPY001.
import base64
import contextlib
import http.client  # HTTPException: 截断响应的 IncompleteRead 等不是 OSError 子类, 必须显式捕
import plistlib
import shlex
import time
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode
from urllib.request import Request as URLRequest
from urllib.request import urlopen

if TYPE_CHECKING:
    from collections.abc import Callable

from .. import __android_app_version__, __mac_app_version__, __version__, __windows_app_version__, update  # noqa: TID252
from .common import *  # noqa: F403
from .panel import _dashboard_body, _landing_body, _qr_response

# ---------------------------------------------------------------- 客户端设备
#
# 两条入口刻意分开:
#   /api/devices*  面板用 (登录会话) —— 生成配对码 / 看设备 / 总开关 / 移除
#   /c/*           设备用 (设备 secret) —— 取安装脚本 / 下内核 / 拉配置 / 报状态
#
# 设备侧不能依赖面板会话: 路由器上没有浏览器也没有 Cookie。它们的身份是配对时
# 换来的 device_id + secret (见 devices.py 顶部)。


class DevicePairIn(BaseModel):  # noqa: D101
    label: str = ""

class DevicePatchIn(BaseModel):  # noqa: D101
    name: str | None = None
    template: str | None = None
    desired: bool | None = None
    exit_mode: str | None = None

class DeviceProxyIn(BaseModel):  # noqa: D101
    on: bool = True

class DeviceRegisterIn(BaseModel):
    """设备侧配对请求 (安装脚本构造)。."""

    code: str = ""
    request_id: str = ""
    kind: str = "router"
    hostname: str = ""
    model: str = ""
    arch: str = ""
    os: str = ""
    version: str = ""

class DeviceReportIn(BaseModel):
    """设备心跳 + 状态上报。`set_desired` 让路由器本机的 CLI 也能改总开关。."""

    device: str = ""
    k: str = ""
    actual: bool | None = None
    rev: str = ""
    #: 设备显式上报"这份配置我已应用(校验 + 重载)成功"的版本 (P2-9)
    applied_rev: str = ""
    staged_rev: str = ""
    #: 设备明确回报数据面健康时, 它当前生效的 `rev` 才视为已应用
    healthy: bool | None = None
    version: str = ""
    arch: str = ""
    os: str = ""
    model: str = ""
    # 路由器端管理界面的地址 (带界面令牌) —— 面板拿它给用户一个"点一下就能进"的入口
    ui: str = ""
    report: dict | None = None
    diagnostic: dict | None = None
    installation: dict | None = None
    set_desired: bool | None = None
    #: 路由器本机切换出口: 空串 = 跟随面板默认; entry / smart / landing
    set_exit_mode: str | None = None
    #: Phase A 端侧节点级聚合遥测 (仅每节点 delay_ms/fail_rate/ok/fail, 绝不含域名或源连接明细)
    node_metrics: list[dict[str, Any]] | None = None
    #: Phase A 端侧网络类型 (wifi / ethernet / cellular / unknown)
    net_type: str = ""



#: 第一跳取脚本的重试次数。与脚本内部的 http_get 一致 (5 次) —— "一次丢包不该变成
#: 一个很贵的结论" 这条规矩对第一跳同样成立, 而它以前是唯一没被这条规矩覆盖的一跳。

#: 第一跳命令的模板。
#:
#: **它必须是一行, 而且必须短** —— 这块面板是给人看、给人复制的: 上一版把它写成
#: 570 字符的"重试 + 证书兜底 + 正文校验"全家桶, 结果用户在界面上看到一堵 shell 墙
#: (那张截图就是反馈)。所以这里只留两件真正常用的事, 其余交给别处:
#:
#:   * **重试 __ZP_RETRIES__ 次**: 这条链路实测约四成 SYN 会被丢 (README 8.63), 只试一次
#:     等于四分之一的安装会失败; `&& exec sh` 只在**取到了**才执行, 所以不会把空正文 /
#:     面板的 4xx 正文喂给 shell (那正是旧写法 `| sh` 的毛病)。
#:   * **不打 `-q`**: 少了它, 下载工具自己会把失败原话说出来 ("Connection error /
#:     SSL error / Download failed") —— 旧写法把**所有**失败都吞成一片空白, 那才是
#:     真机反馈里"执行后没有任何反馈"的根子。
#:   * **取不到就以非 0 结束**: `wget … | sh` 的退出码是 sh 的, 空输入时是 0 ——
#:     连自动化都看不出这次没成。
#:   * **证书校验按面板的实际状态来** (__ZP_TLS__): 面板还在自签阶段 (用 IP 打开 /
#:     Let's Encrypt 没签下来) 时, 校验证书的请求必然失败, 那就直接带
#:     `--no-check-certificate`; 有真证书时不带。这段判断在服务端做 (面板知道自己的
#:     证书状态), 命令里就不必再写一遍 —— 界面上的长度就是这么省下来的。




def _client_script(body: str) -> Response:
    """把一份正文当成"给 shell 看的脚本"下发 (安装脚本与说明都是这个形态)。.

    带 `X-ZP-Install-Sha256`: 路由器端 (1.4.45+) 落盘前比对, 不符就拒绝执行 ——
    第一跳是整条安装链上唯一没有摘要锚点的一环 (缺失时旧客户端只警告并继续)。.
    .
    """
    data = body.encode("utf-8")
    helper = getattr(router_client, "sha256_hex", None)
    digest = helper(data) if callable(helper) else hashlib.sha256(data).hexdigest()
    return Response(
        body,
        media_type="text/x-shellscript; charset=utf-8",
        headers={"cache-control": "no-store", "x-zp-install-sha256": digest},
    )

def _client_error_script(reason: str, hint: str) -> str:
    """取不到安装脚本时下发的**可执行**说明 (而不是一段纯文本)。.

    为什么不是 404 + 一句话: 第一跳的下载工具不保证会把 4xx 的正文写出来 (uclient-fetch
    就常常只回一句"失败"), 于是用户看到的**又是**"什么都没有发生" —— 这正是真机反馈的
    那个形状。所以这里当"面板给的仍然是脚本": 它把原因打在终端上, 再以非 0 退出。
    老的 `wget -qO- <url> | sh` 也照样看得见这句话。

    文案会被单引号包住塞进 printf, 所以里面不许出现单引号 / 反引号 / 美元符。.
    .
    """
    for text in (reason, hint):
        if any(ch in text for ch in "'`$\n\\"):
            msg = "说明文案里不能出现引号 / 反引号 / 美元 / 换行"
            raise ValueError(msg)
    return (
        "#!/bin/sh\n"
        "# ZeroProxy: 面板没有给出安装脚本, 这里是一份能读懂的说明 (由面板下发)\n"
        f"printf '%s\\n' 'ZeroProxy: {reason}' >&2\n"
        f"printf '%s\\n' '  {hint}' >&2\n"
        "exit 2\n"
    )

def _mac_connect_bundle(state: dict, base: str, code: str, expires_at: int) -> dict[str, Any]:
    """为 ZeroProxy for Mac 生成零参数一键配对载荷 (Deep Link + ZPM1 码 + .zpconnect 配置)."""
    insecure = _panel_tls_skip_verify(state, base)
    domain = str(state.get("domain") or "").strip()
    query = urlencode({"panel": base, "code": code, "insecure": "1" if insecure else "0"})
    payload = {"v": 1, "p": base, "c": code, "i": 1 if insecure else 0, "d": domain}
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    encoded = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    checksum = hashlib.sha256(raw).hexdigest()[:6]
    curl_tls = "-k " if insecure else ""
    install_cmd = f"curl -fsSL {curl_tls}{base}/c/mac/{code} | bash"
    return {
        "insecure": insecure,
        "deep_link": f"zeroproxy://pair?{query}",
        "connect_code": f"ZPM1~{encoded}~{checksum}",
        "profile_url": f"/api/devices/pair/{code}/profile",
        "mac_install_command": install_cmd,
        "profile_payload": {
            "format": "zeroproxy-mac-connect",
            "version": 1,
            "panel": base,
            "domain": domain,
            "code": code,
            "insecure": insecure,
            "expires_at": expires_at,
        },
    }


@router.post("/api/devices/pair")
def device_pair(payload: DevicePairIn, request: Request) -> Any:  # noqa: ANN401
    """生成一次性配对码 + 可直接粘贴的安装命令 / Mac 一键唤起链接。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        if not state["configured"]:
            return _err("面板尚未初始化", 409)
        entry = devices.create_pair_code(state, payload.label)
        base = share_links.panel_base_url(request, state)
        mac = _mac_connect_bundle(state, base, entry["code"], int(entry["expires_at"]))
        config.audit(state, "device_pair", f"配对码 {entry['code'][:8]}… (30 分钟内有效)",
                     detail_code="device_pair", detail_params={"code": entry["code"][:8]})
        save_state(state)
        return {
            "code": entry["code"],
            "expires_at": entry["expires_at"],
            "url": f"{base}/c/{entry['code']}",
            "command": _install_command(
                base, entry["code"], mac["insecure"],
            ),
            "deep_link": mac["deep_link"],
            "connect_code": mac["connect_code"],
            "profile_url": mac["profile_url"],
            "mac_install_command": mac["mac_install_command"],
            "insecure": mac["insecure"],
            "ttl": devices.PAIR_TTL,
        }


@router.get("/api/devices/pair/{code}/qr")
def device_pair_qr(code: str, request: Request, size: int = 8, img: str = "png") -> Any:  # noqa: ANN401
    """Android 原生卡片的配对二维码；内容是零参数 deep link，不泄漏设备 secret。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        if not state["configured"]:
            return _err("面板尚未初始化", 409)
        entry = devices.pair_code_live(state, code)
        if entry is None:
            return _err("配对码无效或已过期，请重新生成", 404)  # noqa: RUF001
        base = share_links.panel_base_url(request, state)
        bundle = _mac_connect_bundle(state, base, entry["code"], int(entry["expires_at"]))
    return _qr_response(bundle["deep_link"], size=size, img=img)


@router.get("/api/devices/pair/{code}/profile")
def device_pair_profile(code: str, request: Request) -> Any:  # noqa: ANN401
    """下载 .zpconnect 轻配对文件：Mac 双击即唤起 ZeroProxy App 零参数绑定。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        if not state["configured"]:
            return _err("面板尚未初始化", 409)
        entry = devices.pair_code_live(state, code)
        if entry is None:
            return _err("配对码无效或已过期，请重新生成", 404)  # noqa: RUF001
        base = share_links.panel_base_url(request, state)
        mac = _mac_connect_bundle(state, base, entry["code"], int(entry["expires_at"]))
    safe_domain = re.sub(r"[^A-Za-z0-9.-]+", "-", str(state.get("domain") or "panel")).strip("-") or "panel"
    body = json.dumps(mac["profile_payload"], indent=2, ensure_ascii=False) + "\n"
    return Response(
        body,
        media_type="application/x-zeroproxy-connect+json; charset=utf-8",
        headers={
            "cache-control": "no-store",
            "content-disposition": f'attachment; filename="ZeroProxy-{safe_domain}.zpconnect"',
        },
    )


_MAC_APP_ARCHS = {"arm64", "amd64"}
_MAC_APP_FORMATS = {"dmg", "zip"}
_MAC_APP_LOCK = threading.Lock()
_MIN_ARCHIVE_BYTES = 1024
_UDIF_TRAILER_SIZE = 512
_ARCHIVE_SHA_CACHE: dict[tuple[str, int, int], str] = {}
_PREWARM_TRIGGER_LOCK = threading.Lock()
_LAST_PREWARM_TRIGGER_TS = 0.0
_PREWARM_RETRY_COOLDOWN_SEC = 60.0


def _mac_app_candidate_urls(filename: str) -> list[str]:
    """Mac 桌面端安装包候选下载地址: 严格绑定 v{__version__} Tag, 严禁回退 /releases/latest/。."""
    explicit = os.environ.get("ZP_MAC_APP_URL", "").strip()
    if explicit:
        return [explicit]
    repo = os.environ.get("ZP_REPO", update.DEFAULT_REPO).strip() or "ericlinclover-blip/zeroproxy"
    base_release = f"https://github.com/{repo}/releases"
    return [
        f"{base_release}/download/v{__version__}/{filename}",
        f"https://github.i3.pub/{base_release}/download/v{__version__}/{filename}",
    ]


def _valid_archive(path: Path, fmt: str) -> bool:
    """魔数校验下载产物: dmg = UDIF koly 尾, zip = PK, exe = PE MZ 头。."""
    if not path.is_file() or path.stat().st_size <= _MIN_ARCHIVE_BYTES:
        return False
    with path.open("rb") as fh:
        if fmt == "zip":
            return fh.read(4) == b"PK\x03\x04"
        if fmt == "exe":
            return fh.read(2) == b"MZ"
        if fmt == "apk":
            return fh.read(4) == b"PK\x03\x04"
        fh.seek(-_UDIF_TRAILER_SIZE, os.SEEK_END)
        return fh.read(4) == b"koly"


def _mac_zip_bundle_version(path: Path) -> str:
    """读取 Mac ZIP 内 ZeroProxy.app/Contents/Info.plist 的 CFBundleShortVersionString。."""
    try:
        with zipfile.ZipFile(path, "r") as zf:
            plist_member = ""
            for name in zf.namelist():
                if name == "ZeroProxy.app/Contents/Info.plist" or name.endswith(".app/Contents/Info.plist"):
                    plist_member = name
                    break
            if not plist_member:
                return ""
            with zf.open(plist_member, "r") as fh:
                plist = plistlib.loads(fh.read(256 * 1024))
            if isinstance(plist, dict):
                return str(plist.get("CFBundleShortVersionString") or "").strip()
    except (OSError, zipfile.BadZipFile, plistlib.InvalidFileException, ValueError, KeyError):
        return ""
    return ""


def _mac_zip_version_matches(path: Path, expected_version: str = __mac_app_version__) -> bool:
    """校验 Mac 更新 ZIP 内 Info.plist 版本与期望版本一致 (防止旧版缓存投毒)。."""
    want = str(expected_version).strip().lstrip("vV")
    got = _mac_zip_bundle_version(path).strip().lstrip("vV")
    return bool(want) and got == want


def _valid_mac_archive(path: Path, fmt: str, *, auto_clean: bool = False) -> bool:
    """校验 Mac 安装包魔数; 对 ZIP 额外校验内部 App 版本一致, 缓存污染时自动清理自愈。."""
    if not _valid_archive(path, fmt):
        return False
    if fmt == "zip" and not _mac_zip_version_matches(path, __mac_app_version__):
        got = _mac_zip_bundle_version(path) or "未知"
        if auto_clean:
            update._shadow_log(  # noqa: SLF001
                f"清理版本不匹配的 Mac ZIP 缓存 {path.name}: 包内版本 v{got} != 期望 v{__mac_app_version__}",
            )
            path.unlink(missing_ok=True)
        return False
    return True


#: 单候选 URL 超时 (秒): 串行 4*90 秒会撞穿 nginx proxy_read_timeout (~60 秒)。
_ARCHIVE_DOWNLOAD_TIMEOUT = 30
#: 竞速总等待上限 (秒): 必须 < nginx 约 60 秒, 留出 FileResponse 余量。
_ARCHIVE_RACE_TOTAL_TIMEOUT = 50


def _download_archive_to(url: str, dest: Path, fmt: str, timeout: int = _ARCHIVE_DOWNLOAD_TIMEOUT,
                         tmp_suffix: str = "") -> bool:
    # 每线程独立 tmp: 竞速时各 URL 写各自文件, 胜出者最后才 replace(dest)。
    tmp = dest.parent / f".{dest.name}.{os.getpid()}.{tmp_suffix or uuid.uuid4().hex}.tmp"
    try:
        req = URLRequest(url, headers={"User-Agent": f"ZeroProxy/{__version__}"})  # noqa: S310
        with urlopen(req, timeout=timeout) as resp, tmp.open("wb") as fh:  # noqa: S310
            while chunk := resp.read(262144):
                fh.write(chunk)
        if _valid_archive(tmp, fmt):
            tmp.replace(dest)
            return True
    except (OSError, http.client.HTTPException):
        return False
    finally:
        tmp.unlink(missing_ok=True)
    return False


def _download_archive_race(urls: list[str], dest: Path, fmt: str,
                           timeout: int = _ARCHIVE_DOWNLOAD_TIMEOUT,
                           total_timeout: float = _ARCHIVE_RACE_TOTAL_TIMEOUT) -> str | None:
    """并行竞速下载: 先成功且魔数校验通过者胜出, 其余放弃; 全败返回 None。."""
    if not urls:
        return None
    if len(urls) == 1:
        try:
            ok = _download_archive_to(urls[0], dest, fmt, timeout=timeout)
        except TypeError:  # 旧签名替身
            ok = _download_archive_to(urls[0], dest, fmt)
        return urls[0] if ok else None
    deadline = time.monotonic() + total_timeout

    def _call_one(url: str, index: int) -> bool:
        try:
            return _download_archive_to(url, dest, fmt, timeout=timeout, tmp_suffix=str(index))
        except TypeError:  # 旧签名替身 (测试 monkeypatch 的 3 参 lambda)
            return _download_archive_to(url, dest, fmt)

    pool = ThreadPoolExecutor(max_workers=len(urls), thread_name_prefix="zp-archive-race")
    try:
        futures = {
            pool.submit(_call_one, url, i): url for i, url in enumerate(urls)
        }
        try:
            for future in as_completed(futures, timeout=max(deadline - time.monotonic(), 0)):
                if future.result():
                    pool.shutdown(wait=False, cancel_futures=True)
                    return futures[future]
        except TimeoutError:
            return None
        return None
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def _save_cached_manifest(cache_dir: Path, manifest: dict | None) -> None:
    if not isinstance(manifest, dict):
        return
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        path = cache_dir / f"manifest-v{__version__}.json"
        tmp = cache_dir / f".manifest.{os.getpid()}.tmp"
        tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass


def _load_cached_manifest(subdir: str) -> dict | None:
    """读取本版本已验签缓存的 Release manifest.json (不触发出网); 版本或签名不符自动清理。."""
    from zeroproxy import release_signing  # noqa: PLC0415

    for folder in (subdir, "mac-app", "windows-app"):
        path = Path(config.home()) / "data" / folder / f"manifest-v{__version__}.json"
        if path.is_file():
            try:
                parsed = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(parsed, dict):
                    path.unlink(missing_ok=True)
                    continue
                ok, code, reason = release_signing.verify_manifest_detailed(
                    parsed, expected_version=__version__,
                )
                if ok:
                    return parsed
                update._shadow_log(  # noqa: SLF001
                    f"清理无效或版本不匹配的缓存清单 {path.name} ({code}: {reason})",
                )
                path.unlink(missing_ok=True)
            except (OSError, ValueError):
                continue
    return None


def _fetch_release_manifest_for_client(subdir: str, candidate_urls: list[str]) -> dict | None:
    """返回已缓存或实时拉取并通过 Ed25519 验签+版本核对的 manifest.json 供桌面端二次校验。."""
    cached = _load_cached_manifest(subdir)
    if cached is not None:
        return cached
    from zeroproxy import release_signing  # noqa: PLC0415

    seen: set[str] = set()
    for asset_url in candidate_urls:
        murl = update.manifest_url_for(asset_url)
        if not murl or murl in seen:
            continue
        seen.add(murl)
        manifest = update._fetch_manifest_json(murl, timeout=8)  # noqa: SLF001
        if isinstance(manifest, dict) and release_signing.verify_manifest(
            manifest, expected_version=__version__,
        ):
            _save_cached_manifest(Path(config.home()) / "data" / subdir, manifest)
            return manifest
    return None


def _archive_matches_manifest(manifest: dict | None, asset_name: str, archive: Path) -> bool:
    """检查本地归档文件的大小与 SHA-256 是否与已验签 manifest 中对应资产一致。."""
    if not isinstance(manifest, dict) or not archive.is_file():
        return False
    info = (manifest.get("assets") or {}).get(asset_name)
    if not isinstance(info, dict):
        return False
    try:
        actual_size = archive.stat().st_size
    except OSError:
        return False
    return info.get("size") == actual_size and info.get("sha256") == _cached_archive_sha256(archive)


def _cached_archive_usable(subdir: str, asset_name: str, cached: Path) -> bool:
    """若已有当前版本的有效签名清单, 验证本地缓存与清单一致; 不一致则自动清理污染缓存。."""
    manifest = _load_cached_manifest(subdir)
    if manifest is not None and not _archive_matches_manifest(manifest, asset_name, cached):
        update._shadow_log(  # noqa: SLF001
            f"清理与 v{__version__} 签名清单摘要不匹配的污染缓存 {cached.name}",
        )
        cached.unlink(missing_ok=True)
        return False
    return True


def _resolve_mac_app_archive(arch: str, fmt: str = "dmg") -> Path | None:  # noqa: PLR0911
    """Locate or lazily fetch+cache ZeroProxy-macOS-<arch>.<dmg|zip> on the panel server."""
    safe_arch = arch if arch in _MAC_APP_ARCHS else "arm64"
    safe_fmt = fmt if fmt in _MAC_APP_FORMATS else "dmg"
    filename = f"ZeroProxy-macOS-{safe_arch}.{safe_fmt}"

    repo_dist = Path(__file__).resolve().parents[3] / "macos" / "dist" / filename
    if _valid_mac_archive(repo_dist, safe_fmt, auto_clean=False):
        return repo_dist

    cache_dir = Path(config.home()) / "data" / "mac-app"
    cached = cache_dir / f"ZeroProxy-macOS-{safe_arch}-v{__version__}.{safe_fmt}"
    if _valid_mac_archive(cached, safe_fmt, auto_clean=True) and _cached_archive_usable("mac-app", filename, cached):
        return cached

    with _MAC_APP_LOCK:
        if _valid_mac_archive(cached, safe_fmt, auto_clean=True) and _cached_archive_usable("mac-app", filename, cached):
            return cached
        cache_dir.mkdir(parents=True, exist_ok=True)
        winner = _download_archive_race(_mac_app_candidate_urls(filename), cached, safe_fmt)
        if winner is not None:
            if safe_fmt == "zip" and not _mac_zip_version_matches(cached, __mac_app_version__):
                got = _mac_zip_bundle_version(cached) or "未知"
                update._shadow_log(  # noqa: SLF001
                    f"拒收版本不匹配的 Mac ZIP ({filename}): 包内 v{got} != 期望 v{__mac_app_version__} 来源={winner}",
                )
                cached.unlink(missing_ok=True)
                return None
            # Wave B: 默认强制 Ed25519 验签 + 版本匹配 + 资产摘要核对; 失败拒收删文件
            ok, _reason, manifest = update.verify_release_asset(
                winner, filename, cached, expected_version=__version__,
            )
            if not ok:
                cached.unlink(missing_ok=True)
                return None
            _save_cached_manifest(cache_dir, manifest)
            return cached
    return None


@router.get("/api/mac-app/download")
def mac_app_download(request: Request, arch: str = "arm64", format: str = "dmg", prepare: int = 0) -> Any:  # noqa: A002, ANN401
    """一键下载 ZeroProxy for Mac 原生客户端 DMG 安装包 (服务端本地缓存 + Release 自动拉取)。."""
    state = load_state()
    if not _require_auth(state, request):
        return _err("未登录", 401)
    safe_arch = arch.strip().lower() if arch.strip().lower() in _MAC_APP_ARCHS else "arm64"
    safe_fmt = format.strip().lower() if format.strip().lower() in _MAC_APP_FORMATS else "dmg"
    archive = _resolve_mac_app_archive(safe_arch, safe_fmt)
    if archive is None:
        return _err("Mac 客户端安装包暂未发布到服务器，请先在本机执行 scripts/build-macos-app.sh 或发布对应 Release。", 404)  # noqa: RUF001
    if prepare:
        return {
            "ready": True,
            "filename": f"ZeroProxy-macOS-{safe_arch}.{safe_fmt}",
            "size": archive.stat().st_size,
        }
    media_type = "application/x-apple-diskimage" if safe_fmt == "dmg" else "application/zip"
    return FileResponse(
        str(archive),
        media_type=media_type,
        filename=f"ZeroProxy-macOS-{safe_arch}.{safe_fmt}",
        headers={"cache-control": "private, max-age=300"},
    )


def _mac_install_script(base: str, code: str, deep_link: str, insecure: bool) -> str:  # noqa: FBT001
    """生成 macOS 免 Gatekeeper 隔离弹窗的一键安装并自动零参数配对脚本。."""
    pkg_url_q = shlex.quote(f"{base}/c/mac/{code}/pkg")
    deep_link_q = shlex.quote(deep_link)
    tls_flag = "-k" if insecure else ""
    return (
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        "\n"
        "echo ''\n"
        "echo '  ZeroProxy for Mac · 一键免弹窗安装与零参数自动配对'\n"
        "echo '  ─────────────────────────────────────────────────'\n"
        "\n"
        'if [[ "$(uname -s)" != "Darwin" ]]; then\n'
        "  echo '错误: 此安装脚本仅支持 macOS。' >&2\n"
        "  exit 1\n"
        "fi\n"
        "\n"
        'RAW_ARCH="$(uname -m)"\n'
        'ARCH="arm64"\n'
        'if [[ "$RAW_ARCH" != "arm64" ]]; then\n'
        '  ARCH="amd64"\n'
        "fi\n"
        "\n"
        'TMPDIR_ZP="$(mktemp -d)"\n'
        'trap \'rm -rf "$TMPDIR_ZP"\' EXIT\n'
        'ZIP_FILE="$TMPDIR_ZP/ZeroProxy-macOS.zip"\n'
        f"PKG_BASE={pkg_url_q}\n"
        f"DEEP_LINK={deep_link_q}\n"
        f'CURL_TLS="{tls_flag}"\n'
        "\n"
        'echo "==> [1/3] 正在从面板高速下载 ZeroProxy for Mac (${ARCH})…"\n'
        'curl -fL --progress-bar --retry 3 --connect-timeout 15 $CURL_TLS "${PKG_BASE}?arch=${ARCH}" -o "$ZIP_FILE"\n'
        "\n"
        'echo "==> [2/3] 正在静默安装至应用程序目录 (免隔离弹窗)…"\n'
        'mkdir -p "$TMPDIR_ZP/unpack"\n'
        'ditto -xk "$ZIP_FILE" "$TMPDIR_ZP/unpack"\n'
        'APP_SRC="$TMPDIR_ZP/unpack/ZeroProxy.app"\n'
        'if [[ ! -d "$APP_SRC" ]]; then\n'
        "  echo '错误: 安装包内未找到 ZeroProxy.app。' >&2\n"
        "  exit 1\n"
        "fi\n"
        "\n"
        'osascript -e \'tell application "ZeroProxy" to quit\' >/dev/null 2>&1 || true\n'
        "sleep 0.5\n"
        "pkill -x ZeroProxy >/dev/null 2>&1 || true\n"
        "\n"
        'INSTALL_ROOT="/Applications"\n'
        'if [[ ! -w "$INSTALL_ROOT" ]]; then\n'
        '  INSTALL_ROOT="$HOME/Applications"\n'
        '  mkdir -p "$INSTALL_ROOT"\n'
        "fi\n"
        'APP_DST="${INSTALL_ROOT}/ZeroProxy.app"\n'
        'rm -rf "$APP_DST"\n'
        'ditto "$APP_SRC" "$APP_DST"\n'
        'xattr -dr com.apple.quarantine "$APP_DST" >/dev/null 2>&1 || true\n'
        "\n"
        'LSREG="/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"\n'
        'if [[ -x "$LSREG" ]]; then\n'
        '  "$LSREG" -f "$APP_DST" >/dev/null 2>&1 || true\n'
        "fi\n"
        "\n"
        'echo "==> [3/3] 正在启动 ZeroProxy 并自动完成零参数绑定…"\n'
        'open -a "$APP_DST"\n'
        "sleep 1.2\n"
        'open "$DEEP_LINK" || true\n'
        "\n"
        "echo ''\n"
        'echo "✓ 安装完成: ${APP_DST}"\n'
        "echo '  如主窗口尚未自动完成绑定, 请等待 2 秒或在菜单栏点击 Z 图标查看。'\n"
    )


def _cached_archive_sha256(path: Path | None) -> str:
    """计算本地已缓存客户端安装包的 SHA-256 (按路径+mtime+size 缓存, 不触发网络下载)。."""
    if path is None or not path.is_file():
        return ""
    try:
        st = path.stat()
    except OSError:
        return ""
    key = (str(path), st.st_mtime_ns, st.st_size)
    cached = _ARCHIVE_SHA_CACHE.get(key)
    if cached:
        return cached
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(262144):
            h.update(chunk)
    digest = h.hexdigest()
    if len(_ARCHIVE_SHA_CACHE) >= 32:  # noqa: PLR2004
        _ARCHIVE_SHA_CACHE.clear()
    _ARCHIVE_SHA_CACHE[key] = digest
    return digest


def _existing_mac_app_archive(arch: str, fmt: str = "zip") -> Path | None:
    safe_arch = arch if arch in _MAC_APP_ARCHS else "arm64"
    safe_fmt = fmt if fmt in _MAC_APP_FORMATS else "dmg"
    filename = f"ZeroProxy-macOS-{safe_arch}.{safe_fmt}"
    cached = Path(config.home()) / "data" / "mac-app" / f"ZeroProxy-macOS-{safe_arch}-v{__version__}.{safe_fmt}"
    if _valid_mac_archive(cached, safe_fmt, auto_clean=True):
        return cached
    repo_dist = Path(__file__).resolve().parents[3] / "macos" / "dist" / filename
    if _valid_mac_archive(repo_dist, safe_fmt, auto_clean=False):
        return repo_dist
    return None


def _maybe_trigger_desktop_prewarm() -> None:
    """若更新资产暂未就绪, 节流触发一次后台预热 (默认 60s 冷却, ZP_DESKTOP_PREWARM=0 跳过)。."""
    global _LAST_PREWARM_TRIGGER_TS  # noqa: PLW0603
    if not _desktop_prewarm_enabled():
        return
    now = time.monotonic()
    with _PREWARM_TRIGGER_LOCK:
        if now - _LAST_PREWARM_TRIGGER_TS < _PREWARM_RETRY_COOLDOWN_SEC:
            return
        _LAST_PREWARM_TRIGGER_TS = now
    start_desktop_prewarm()


def _desktop_update_ready(
    kind: str,
    *,
    arch: str = "arm64",
    state: dict | None = None,
) -> tuple[bool, Path | None, dict | None, str]:
    """判定桌面端新版本安装包与签名清单是否已完整就绪 (未就绪绝不向客户端弹窗提示更新)。."""
    from zeroproxy import release_signing  # noqa: PLC0415

    if kind == "android":
        subdir = "android-app"
        asset_name = _ANDROID_APP_NAME
        archive = _existing_android_app_archive()
    elif kind == "mac":
        safe_arch = arch if arch in _MAC_APP_ARCHS else "arm64"
        subdir = "mac-app"
        asset_name = f"ZeroProxy-macOS-{safe_arch}.zip"
        archive = _existing_mac_app_archive(safe_arch, "zip")
    else:
        subdir = "windows-app"
        asset_name = _WINDOWS_APP_NAME
        archive = _existing_windows_app_archive()

    if archive is None:
        _maybe_trigger_desktop_prewarm()
        return False, None, None, f"新版安装包 ({asset_name}) 尚未同步至面板"

    mode = update.signing_mode(state)
    manifest = _load_cached_manifest(subdir)
    if mode == release_signing.MODE_ENFORCE:
        if manifest is None:
            _maybe_trigger_desktop_prewarm()
            return False, archive, None, "新版发布签名清单 (manifest.json) 尚未就绪"
        if not _archive_matches_manifest(manifest, asset_name, archive):
            _maybe_trigger_desktop_prewarm()
            return False, archive, None, "本地缓存安装包与当前版本签名清单不一致, 正在重新同步"
    return True, archive, manifest, ""


@router.get("/c/mac/app/latest")
def mac_app_latest(device: str, request: Request, k: str = "", arch: str = "arm64") -> Any:  # noqa: ANN401
    """已配对 Mac 设备查询最新客户端版本元数据 (资产与清单未就绪时不广播新版本号)。."""
    secret = _device_secret(request, k)
    state = load_state()
    if not state.get("configured"):
        return _err("面板尚未初始化", 409)
    dev = devices.find(state, device) or {}
    if not devices.check_secret(dev, secret):
        return _err("设备凭据无效", 403)
    safe_arch = arch.strip().lower() if arch.strip().lower() in _MAC_APP_ARCHS else "arm64"
    asset_name = f"ZeroProxy-macOS-{safe_arch}.zip"
    ready, archive, manifest, reason = _desktop_update_ready("mac", arch=safe_arch, state=state)
    return {
        "ready": ready,
        "version": __mac_app_version__ if ready else "",
        "target_version": __mac_app_version__,
        "panel_version": __version__,
        "download_path": "/c/mac/app/download",
        "manifest_path": "/c/mac/app/manifest",
        "asset_name": asset_name,
        "sha256": _cached_archive_sha256(archive),
        "manifest": manifest if ready else None,
        "signing_mode": update.signing_mode(state),
        "reason": reason,
    }


@router.get("/c/mac/app/manifest")
def mac_app_manifest(device: str, request: Request, k: str = "", arch: str = "arm64") -> Any:  # noqa: ANN401
    """已配对 Mac 设备拉取经维护者 Ed25519 签名的发布清单（Bearer secret 鉴权）。."""
    secret = _device_secret(request, k)
    state = load_state()
    if not state.get("configured"):
        return _err("面板尚未初始化", 409)
    dev = devices.find(state, device) or {}
    if not devices.check_secret(dev, secret):
        return _err("设备凭据无效", 403)
    safe_arch = arch.strip().lower() if arch.strip().lower() in _MAC_APP_ARCHS else "arm64"
    manifest = _fetch_release_manifest_for_client(
        "mac-app", _mac_app_candidate_urls(f"ZeroProxy-macOS-{safe_arch}.zip"),
    )
    if manifest is None:
        return _err("发布签名清单 (manifest.json) 暂不可用或验签未通过。", 404)
    return manifest


@router.get("/c/mac/app/download")
def mac_app_device_download(device: str, request: Request, k: str = "", arch: str = "arm64") -> Any:  # noqa: ANN401
    """已配对 Mac 设备在线自更新安装包下载（Bearer secret 鉴权，直接走面板缓存分发）。."""
    secret = _device_secret(request, k)
    state = load_state()
    if not state.get("configured"):
        return _err("面板尚未初始化", 409)
    dev = devices.find(state, device) or {}
    if not devices.check_secret(dev, secret):
        return _err("设备凭据无效", 403)
    safe_arch = arch.strip().lower() if arch.strip().lower() in _MAC_APP_ARCHS else "arm64"
    archive = _resolve_mac_app_archive(safe_arch, "zip")
    if archive is None:
        return _err("Mac 客户端更新包暂未就绪。", 404)
    return FileResponse(
        str(archive),
        media_type="application/zip",
        filename=f"ZeroProxy-macOS-{safe_arch}.zip",
        headers={"cache-control": "private, max-age=300"},
    )


_WINDOWS_APP_NAME = "ZeroProxy-windows-x64.exe"
_WINDOWS_APP_LOCK = threading.Lock()


def _windows_app_candidate_urls() -> list[str]:
    """Windows 安装包候选下载地址: 严格绑定 v{__version__} Tag, 严禁回退 /releases/latest/。."""
    explicit = os.environ.get("ZP_WINDOWS_APP_URL", "").strip()
    if explicit:
        return [explicit]
    repo = os.environ.get("ZP_REPO", update.DEFAULT_REPO).strip() or "ericlinclover-blip/zeroproxy"
    base_release = f"https://github.com/{repo}/releases"
    return [
        f"{base_release}/download/v{__version__}/{_WINDOWS_APP_NAME}",
        f"https://github.i3.pub/{base_release}/download/v{__version__}/{_WINDOWS_APP_NAME}",
    ]


def _resolve_windows_app_archive() -> Path | None:
    """Locate or lazily fetch+cache ZeroProxy-windows-x64.exe (NSIS per-user installer) on the panel server."""
    repo_dist = Path(__file__).resolve().parents[3] / "windows" / "dist" / _WINDOWS_APP_NAME
    if _valid_archive(repo_dist, "exe"):
        return repo_dist

    cache_dir = Path(config.home()) / "data" / "windows-app"
    cached = cache_dir / f"ZeroProxy-windows-x64-v{__version__}.exe"
    if _valid_archive(cached, "exe") and _cached_archive_usable("windows-app", _WINDOWS_APP_NAME, cached):
        return cached

    with _WINDOWS_APP_LOCK:
        if _valid_archive(cached, "exe") and _cached_archive_usable("windows-app", _WINDOWS_APP_NAME, cached):
            return cached
        cache_dir.mkdir(parents=True, exist_ok=True)
        winner = _download_archive_race(_windows_app_candidate_urls(), cached, "exe")
        if winner is not None:
            # Wave B: 默认强制 Ed25519 验签 + 版本匹配 + 资产摘要核对; 失败拒收删文件
            ok, _reason, manifest = update.verify_release_asset(
                winner, _WINDOWS_APP_NAME, cached, expected_version=__version__,
            )
            if not ok:
                cached.unlink(missing_ok=True)
                return None
            _save_cached_manifest(cache_dir, manifest)
            return cached
    return None


def _desktop_prewarm_enabled() -> bool:
    return os.environ.get("ZP_DESKTOP_PREWARM", "1").strip().lower() not in {"0", "false", "no", ""}


def _warm_desktop_archives() -> None:
    """后台预热 Windows exe、Mac dmg 与 Mac 自更新 zip 缓存; 已有缓存跳过, 失败静默重试一次。."""
    if not _desktop_prewarm_enabled():
        return
    specs: list[tuple[Callable[..., Any], tuple[Any, ...]]] = [
        (_resolve_windows_app_archive, ()),
        (_resolve_mac_app_archive, ("arm64", "zip")),
        (_resolve_mac_app_archive, ("arm64", "dmg")),
        (_resolve_mac_app_archive, ("amd64", "zip")),
        (_resolve_mac_app_archive, ("amd64", "dmg")),
    ]
    for attempt in range(2):
        pending = []
        for resolve, args in specs:
            try:
                pending.append(resolve(*args) is None)
            except Exception:  # noqa: BLE001, PERF203  # 预热绝不阻断启动
                pending.append(True)
        if not any(pending) or attempt == 1:
            return


def start_desktop_prewarm() -> threading.Thread | None:
    """起守护线程预拉桌面安装包; ZP_DESKTOP_PREWARM=0 时返回 None (测试离线)。."""
    if not _desktop_prewarm_enabled():
        return None
    thread = threading.Thread(target=_warm_desktop_archives, daemon=True, name="zp-desktop-prewarm")
    thread.start()
    return thread


@router.get("/api/windows-app/download")
def windows_app_download(request: Request, prepare: int = 0) -> Any:  # noqa: ANN401
    """一键下载 ZeroProxy for Windows NSIS 安装包 (服务端本地缓存 + Release 自动拉取)。."""
    state = load_state()
    if not _require_auth(state, request):
        return _err("未登录", 401)
    archive = _resolve_windows_app_archive()
    if archive is None:
        return _err(
            "Windows 客户端安装包暂未发布到服务器：请先运行 windows CI job 生成 "  # noqa: RUF001
            "windows/dist/ZeroProxy-windows-x64.exe，或发布对应 GitHub Release (服务端会自动拉取)。",  # noqa: RUF001
            404,
        )
    if prepare:
        return {
            "ready": True,
            "filename": _WINDOWS_APP_NAME,
            "size": archive.stat().st_size,
        }
    return FileResponse(
        str(archive),
        media_type="application/vnd.microsoft.portable-executable",
        filename=_WINDOWS_APP_NAME,
        headers={"cache-control": "private, max-age=300"},
    )


def _existing_windows_app_archive() -> Path | None:
    cached = Path(config.home()) / "data" / "windows-app" / f"ZeroProxy-windows-x64-v{__version__}.exe"
    if _valid_archive(cached, "exe"):
        return cached
    repo_dist = Path(__file__).resolve().parents[3] / "windows" / "dist" / _WINDOWS_APP_NAME
    if _valid_archive(repo_dist, "exe"):
        return repo_dist
    return None


@router.get("/c/windows/app/latest")
def windows_app_latest(device: str, request: Request, k: str = "") -> Any:  # noqa: ANN401
    """已配对 Windows 设备查询最新客户端版本元数据 (资产与清单未就绪时不广播新版本号)。."""
    secret = _device_secret(request, k)
    state = load_state()
    if not state.get("configured"):
        return _err("面板尚未初始化", 409)
    dev = devices.find(state, device) or {}
    if not devices.check_secret(dev, secret):
        return _err("设备凭据无效", 403)
    ready, archive, manifest, reason = _desktop_update_ready("windows", state=state)
    return {
        "ready": ready,
        "version": __windows_app_version__ if ready else "",
        "target_version": __windows_app_version__,
        "panel_version": __version__,
        "download_path": "/c/windows/app/download",
        "manifest_path": "/c/windows/app/manifest",
        "asset_name": _WINDOWS_APP_NAME,
        "sha256": _cached_archive_sha256(archive),
        "manifest": manifest if ready else None,
        "signing_mode": update.signing_mode(state),
        "reason": reason,
    }


@router.get("/c/windows/app/manifest")
def windows_app_manifest(device: str, request: Request, k: str = "") -> Any:  # noqa: ANN401
    """已配对 Windows 设备拉取经维护者 Ed25519 签名的发布清单（Bearer secret 鉴权）。."""
    secret = _device_secret(request, k)
    state = load_state()
    if not state.get("configured"):
        return _err("面板尚未初始化", 409)
    dev = devices.find(state, device) or {}
    if not devices.check_secret(dev, secret):
        return _err("设备凭据无效", 403)
    manifest = _fetch_release_manifest_for_client("windows-app", _windows_app_candidate_urls())
    if manifest is None:
        return _err("发布签名清单 (manifest.json) 暂不可用或验签未通过。", 404)
    return manifest


@router.get("/c/windows/app/download")
def windows_app_device_download(device: str, request: Request, k: str = "") -> Any:  # noqa: ANN401
    """已配对 Windows 设备在线自更新安装包下载（Bearer secret 鉴权，直接走面板缓存分发）。."""
    secret = _device_secret(request, k)
    state = load_state()
    if not state.get("configured"):
        return _err("面板尚未初始化", 409)
    dev = devices.find(state, device) or {}
    if not devices.check_secret(dev, secret):
        return _err("设备凭据无效", 403)
    archive = _resolve_windows_app_archive()
    if archive is None:
        return _err("Windows 客户端更新包暂未就绪。", 404)
    return FileResponse(
        str(archive),
        media_type="application/vnd.microsoft.portable-executable",
        filename=_WINDOWS_APP_NAME,
        headers={"cache-control": "private, max-age=300"},
    )


_ANDROID_APP_NAME = "ZeroProxy-android-arm64.apk"
_ANDROID_APP_LOCK = threading.Lock()


def _android_app_candidate_urls() -> list[str]:
    """Android APK 候选地址: 与桌面端一样严格绑定当前面板 Release Tag."""
    explicit = os.environ.get("ZP_ANDROID_APP_URL", "").strip()
    if explicit:
        return [explicit]
    repo = os.environ.get("ZP_REPO", update.DEFAULT_REPO).strip() or "ericlinclover-blip/zeroproxy"
    base_release = f"https://github.com/{repo}/releases"
    return [
        f"{base_release}/download/v{__version__}/{_ANDROID_APP_NAME}",
        f"https://github.i3.pub/{base_release}/download/v{__version__}/{_ANDROID_APP_NAME}",
    ]


def _existing_android_app_archive() -> Path | None:
    """只读本机已有 APK，不触发网络；更新检查缺资产时不广播新版本."""
    cached = Path(config.home()) / "data" / "android-app" / f"ZeroProxy-android-arm64-v{__version__}.apk"
    if _valid_archive(cached, "apk"):
        return cached
    repo_dist = Path(__file__).resolve().parents[3] / "android" / "dist" / _ANDROID_APP_NAME
    if _valid_archive(repo_dist, "apk"):
        return repo_dist
    return None


def _resolve_android_app_archive() -> Path | None:
    """Locate or lazily fetch+cache the signed arm64 Android APK."""
    repo_dist = Path(__file__).resolve().parents[3] / "android" / "dist" / _ANDROID_APP_NAME
    if _valid_archive(repo_dist, "apk"):
        return repo_dist
    cache_dir = Path(config.home()) / "data" / "android-app"
    cached = cache_dir / f"ZeroProxy-android-arm64-v{__version__}.apk"
    if _valid_archive(cached, "apk") and _cached_archive_usable("android-app", _ANDROID_APP_NAME, cached):
        return cached
    with _ANDROID_APP_LOCK:
        if _valid_archive(cached, "apk") and _cached_archive_usable("android-app", _ANDROID_APP_NAME, cached):
            return cached
        cache_dir.mkdir(parents=True, exist_ok=True)
        winner = _download_archive_race(_android_app_candidate_urls(), cached, "apk")
        if winner is not None:
            ok, _reason, manifest = update.verify_release_asset(
                winner, _ANDROID_APP_NAME, cached, expected_version=__version__,
            )
            if not ok:
                cached.unlink(missing_ok=True)
                return None
            _save_cached_manifest(cache_dir, manifest)
            return cached
    return None


@router.get("/api/android-app/download")
def android_app_download(request: Request, prepare: int = 0) -> Any:  # noqa: ANN401
    """面板原生 Android 卡片下载入口；prepare 仅返回元数据，不下载大文件."""
    state = load_state()
    if not _require_auth(state, request):
        return _err("未登录", 401)
    archive = _resolve_android_app_archive()
    if archive is None:
        return _err("Android 客户端安装包暂未发布到服务器，请先生成并发布 APK。", 404)  # noqa: RUF001
    if prepare:
        return {
            "ready": True,
            "version": __android_app_version__,
            "filename": _ANDROID_APP_NAME,
            "size": archive.stat().st_size,
            "sha256": _cached_archive_sha256(archive),
        }
    return FileResponse(
        str(archive),
        media_type="application/vnd.android.package-archive",
        filename=_ANDROID_APP_NAME,
        headers={"cache-control": "private, max-age=300"},
    )


@router.get("/c/android/app/latest")
def android_app_latest(device: str, request: Request, k: str = "") -> Any:  # noqa: ANN401
    """已配对 Android 设备查询最新 APK 元数据 (Bearer secret 鉴权)."""
    secret = _device_secret(request, k)
    state = load_state()
    if not state.get("configured"):
        return _err("面板尚未初始化", 409)
    dev = devices.find(state, device) or {}
    if not devices.check_secret(dev, secret):
        return _err("设备凭据无效", 403)
    ready, archive, manifest, reason = _desktop_update_ready("android", state=state)
    return {
        "ready": ready,
        "version": __android_app_version__ if ready else "",
        "target_version": __android_app_version__,
        "panel_version": __version__,
        "download_path": "/c/android/app/download",
        "manifest_path": "/c/android/app/manifest",
        "asset_name": _ANDROID_APP_NAME,
        "sha256": _cached_archive_sha256(archive),
        "manifest": manifest if ready else None,
        "signing_mode": update.signing_mode(state),
        "reason": reason,
    }


@router.get("/c/android/app/manifest")
def android_app_manifest(device: str, request: Request, k: str = "") -> Any:  # noqa: ANN401
    """已配对 Android 设备拉取 Ed25519 签名的 Release 清单."""
    secret = _device_secret(request, k)
    state = load_state()
    if not state.get("configured"):
        return _err("面板尚未初始化", 409)
    dev = devices.find(state, device) or {}
    if not devices.check_secret(dev, secret):
        return _err("设备凭据无效", 403)
    manifest = _fetch_release_manifest_for_client("android-app", _android_app_candidate_urls())
    if manifest is None:
        return _err("发布签名清单 (manifest.json) 暂不可用或验签未通过。", 404)
    return manifest


@router.get("/c/android/app/download")
def android_app_device_download(device: str, request: Request, k: str = "") -> Any:  # noqa: ANN401
    """已配对 Android 设备下载 APK；身份与桌面自更新接口一致."""
    secret = _device_secret(request, k)
    state = load_state()
    if not state.get("configured"):
        return _err("面板尚未初始化", 409)
    dev = devices.find(state, device) or {}
    if not devices.check_secret(dev, secret):
        return _err("设备凭据无效", 403)
    archive = _resolve_android_app_archive()
    if archive is None:
        return _err("Android 客户端更新包暂未就绪。", 404)
    return FileResponse(
        str(archive),
        media_type="application/vnd.android.package-archive",
        filename=_ANDROID_APP_NAME,
        headers={"cache-control": "private, max-age=300"},
    )


@router.get("/c/mac/{code}/pkg")
def mac_install_pkg(code: str, arch: str = "arm64") -> Any:  # noqa: ANN401
    """凭证由 30 分钟一次性配对码授权：供 Mac 终端一键安装脚本下载 ZeroProxy.app 归档。."""
    state = load_state()
    if not state.get("configured"):
        return _err("面板尚未初始化", 409)
    if devices.pair_code_live(state, code) is None:
        return _err("配对码无效或已过期，请在面板重新生成", 404)  # noqa: RUF001
    safe_arch = arch.strip().lower() if arch.strip().lower() in _MAC_APP_ARCHS else "arm64"
    archive = _resolve_mac_app_archive(safe_arch, "zip")
    if archive is None:
        return _err("Mac 客户端安装包暂未发布到服务器。", 404)
    return FileResponse(
        str(archive),
        media_type="application/zip",
        filename=f"ZeroProxy-macOS-{safe_arch}.zip",
        headers={"cache-control": "private, max-age=300"},
    )


@router.get("/c/mac/{code}")
def mac_install_script(code: str, request: Request) -> Any:  # noqa: ANN401
    """下发 Mac 免弹窗一键安装与自动零参数配对脚本（由 30 分钟一次性配对码授权）。."""
    state = load_state()
    if not state.get("configured"):
        return _client_script(_client_error_script("面板尚未初始化", "请先在浏览器完成面板初始化后再重试。"))
    entry = devices.pair_code_live(state, code)
    if entry is None:
        return _client_script(_client_error_script("此 Mac 安装命令已过期或无效", "请回到面板「设备 → 电脑」重新点击「一键安装到 Mac (免弹窗)」。"))
    base = share_links.panel_base_url(request, state)
    mac = _mac_connect_bundle(state, base, entry["code"], int(entry["expires_at"]))
    return _client_script(_mac_install_script(base, entry["code"], mac["deep_link"], mac["insecure"]))

@router.get("/api/devices")
def device_list(request: Request) -> Any:  # noqa: ANN401
    """device_list。."""
    state = load_state()
    if not _require_auth(state, request):
        return _err("未登录", 401)
    base = share_links.panel_base_url(request, state)
    return {
        "devices": devices.view(state),
        "client": {
            **router_client.summary(),
            "update_command": _install_command(base, "", _panel_tls_skip_verify(state, base)),
        },
    }

@router.get("/api/devices/cores")
def device_core_states(request: Request) -> Any:  # noqa: ANN401
    """内核缓存状态 (面板 UI 用: 发安装命令之前先看它准备好没有)。."""
    state = load_state()
    if not _require_auth(state, request):
        return _err("未登录", 401)
    return {"cores": router_client.core_states(), "version": router_client.CORE_VERSION}

@router.post("/api/devices/cores/{arch}/prepare")
def device_core_prepare(arch: str, request: Request) -> Any:  # noqa: ANN401
    """让面板现在就去把某一档内核取回来。.

    这是给"我马上要装一台 arm64 路由器"的人准备的一步: 面板先把 20 MB 从上游取好,
    安装命令跑起来的时候就是纯局域网传输, 不会在"下载代理内核"那一行上等。.
    .
    """
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        if not state["configured"]:
            return _err("面板尚未初始化", 409)
        if arch not in router_client.ARCHES:
            return _err("不支持的架构", 404)
        before = router_client.core_state(arch)["state"]
        st = router_client.ensure_core_async(arch)
        if before != "downloading" and st.get("state") == "downloading":
            config.audit(state, "client_core", f"开始缓存内核 {arch}",
                         detail_code="client_core_download", detail_params={"arch": arch})
        save_state(state)
        return {"core": st, "cores": router_client.core_states()}

@router.post("/api/devices/{device_id}/proxy")
def device_proxy(device_id: str, payload: DeviceProxyIn, request: Request) -> Any:  # noqa: ANN401
    """全屋代理总开关。.

    只改"期望状态"并立刻落盘: 设备下一轮心跳（稳定时最长 30 秒，另加网络请求耗时）会拿到它并执行。
    面板显示的开关颜色取自设备回报的 actual, 所以这里不假装已经生效 ——
    前端会把 desired != actual 的那段时间显示成"同步中"。.
    .
    """
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        device = devices.find(state, device_id)
        if device is None:
            return _err("设备不存在 (可能已被移除)", 404)
        device["desired"] = bool(payload.on)
        config.audit(
            state, "device_toggle", f"{device['name']} → {'开启' if payload.on else '关闭'}",
            detail_code="device_toggle_on" if payload.on else "device_toggle_off",
            detail_params={"name": device["name"]},
        )
        save_state(state)
        return {"device": devices.device_view(device)}

@router.post("/api/devices/{device_id}")
def device_update(device_id: str, payload: DevicePatchIn, request: Request) -> Any:  # noqa: ANN401, C901
    """改名 / 覆盖分流模板 / 直接设定期望开关。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        device = devices.find(state, device_id)
        if device is None:
            return _err("设备不存在 (可能已被移除)", 404)
        notes: list[str] = []
        if payload.name is not None:
            name = payload.name.strip()[:40]
            if not name:
                return _err("设备名不能为空", 400)
            device["name"] = name
            notes.append(f"改名 {name}")
        if payload.template is not None:
            tpl = payload.template.strip().lower()
            if tpl and tpl not in share_links.TEMPLATES:
                return _err("未知分流模板", 400)
            device["template"] = tpl
            notes.append(f"分流 {tpl or '跟随面板'}")
        if payload.exit_mode is not None:
            mode = payload.exit_mode.strip().lower()
            if mode and mode not in share_links.EXIT_MODES:
                return _err("未知出口模式", 400)
            device["exit_mode"] = mode
            notes.append(f"出口 {mode or '跟随面板'}")
        if payload.desired is not None:
            device["desired"] = bool(payload.desired)
            notes.append("开启" if payload.desired else "关闭")
        if notes:
            action = "device_template" if payload.template is not None else "device_rename"
            config.audit(state, action, f"{device['name']}: {' / '.join(notes)}")
        save_state(state)
        return {"device": devices.device_view(device)}

@router.post("/api/devices/{device_id}/credentials")
def device_enable_credentials(device_id: str, request: Request) -> Any:  # noqa: ANN401
    """device_enable_credentials。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        device = devices.find(state, device_id)
        if device is None:
            return _err("设备不存在", 404)
        if device.get("dataplane") and (state.get("runtime") or {}).get("credentials_revision") == device_credentials.revision(state):
            return _dashboard_body(state, request)
        device_credentials.enable(device)
        config.audit(state, "device_credentials", f"{device_id}: 启用独立数据面凭据", actor=_client_ip(request),
                     detail_code="device_credentials_enable", detail_params={"id": device_id})
        return _landing_body(state, request)

@router.delete("/api/devices/{device_id}")
def device_delete(device_id: str, request: Request) -> Any:  # noqa: ANN401
    """移除设备 = 立刻吊销它手里的 secret (那台机器无法再同步配置与心跳)。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        device = devices.find(state, device_id)
        if device is None:
            return _err("设备不存在", 404)
        independent = bool(device.get("dataplane"))
        name = device.get("name", "")
        devices.remove(state, device_id)
        config.audit(state, "device_remove", f"{name} ({device_id})")
        save_state(state)
        body = _landing_body(state, request) if independent else {}
        body.update({
            "removed": device_id,
            "devices": devices.view(state),
            "notice": ("独立数据面授权已移除，请核对配置应用结果；已有连接可能在内核重载时断开。曾持有共享凭据的设备仍需轮换共享凭据。" if independent else  # noqa: RUF001
                       "设备管理凭据已吊销；缓存的共享代理配置仍可能可用，需要重置节点密码/UUID（轮换共享凭据）以撤销访问。"),  # noqa: RUF001
        })
        return body



# ---------------------------------------------------------------- 设备侧接口
# 下面四个接口走设备凭据, 不校验面板会话 —— 但要求面板已初始化。


@router.get("/c/install.sh")
def client_install_script_pinned(request: Request) -> Any:  # noqa: ANN401
    """更新用的安装脚本: **不带配对码**。.

    已经装过的机器重跑它即可升级客户端 (界面、agent、配置生成逻辑), 不会重新配对、
    不会在面板上多出一台设备 —— 配对码是一次性的, 拿它去更新等于每次都要清一遍设备,
    那是把用户拖进循环。这个地址是固定的, 可以写进笔记里长期用。.
    .
    """
    state = load_state()
    if not state["configured"]:
        return _client_script(
            _client_error_script(
                "这台面板还没有完成初始化 (还没有管理员账号)。",
                "先在服务器上跑完 install.sh, 用终端给出的链接打开面板完成初始化, 再重新生成安装命令。",
            ),
        )
    try:
        body = router_client.render_script(share_links.panel_base_url(request, state), "")
    except (OSError, ValueError) as exc:
        return _err(f"安装脚本不可用: {exc}", 500)
    return _client_script(body)

@router.get("/c/perf/config")
def client_perf_config(request: Request, id: str = "", k: str = "", lan: str = "",  # noqa: A002, PLR0913, PLR0917
                       tpl: str = "", geo: int = 1) -> Any:  # noqa: ANN401
    """设备专属的 **dae 配置** (性能模式的数据面)。.

    为什么由面板渲染: dae 的配置语言与 mihomo 的 YAML 没有对应关系 (见 dae_config), 而
    节点集合、分流模板、面板直连这些事实都在面板手里 —— 设备只负责把它落盘。

    `lan` 是设备报上来的局域网接口: dae 不会自己猜局域网口 (只有 wan 能 auto), 猜错就等于
    没接管。`geo=0` 是设备侧"我还没拿到分流数据": 那时不给任何引用 geoip/geosite 的规则
    (dae 读不到数据文件不是"跳过规则", 而是起不来)。.
    .
    """
    with config.locked():
        state = load_state()
        if not state["configured"]:
            return _err("面板尚未初始化", 409)
        device = devices.find(state, id) or {}
        if not devices.check_secret(device, _device_secret(request, k)):
            return _err("设备凭据无效", 403)
        if device.get("dataplane") and (state.get("runtime") or {}).get("credentials_revision") != device_credentials.revision(state):
            return _err("独立代理授权尚未确认应用，请等待服务器任务完成后重试", 503)  # noqa: RUF001
        # 接口名只允许 [A-Za-z0-9._-]: 它会原样进配置文件, 不接受任何别的字符。
        ifaces = ",".join(
            part for part in (chunk.strip() for chunk in (lan or "").split(","))
            if part and all(ch.isalnum() or ch in "._-" for ch in part)
        )[:120]
        # `?tpl=` 会原样进配置头部那行注释; 以前直接拼用户输入, 换行就能注入配置行
        # (P3-16)。这里走 share_links 的白名单 (template_of), 未知值回退面板默认。
        template = share_links.template_of(state, (device.get("template") or tpl or "").strip().lower())
        exit_mode = (device.get("exit_mode") or "").strip().lower()
        try:
            served = apply.subscription_state(state)
        except apply.SubscriptionUnavailableError as exc:
            return _err(str(exc), 503)
        try:
            body, skipped = dae_config.render(
                device_credentials.subscription_state(served, device),
                share_links.panel_base_url(request, state),
                lan_interface=ifaces or "br-lan",
                template=template,
                geo=bool(geo),
                exit_mode=exit_mode or None,
            )
        except ValueError as exc:
            # 没有 dae 能用的节点: 给设备一句人话并让它**留在 mihomo 上**,
            # 而不是下发一份一跑就 "no dialer in this group" 的配置。
            return _err(str(exc), 409)
        if devices.touch(
            state,
            device,
            {"ip": _client_ip(request), "downloaded_rev": devices.config_rev(state)},
            heartbeat=False,
        ):
            save_state(state)
    if skipped:
        # 如实写进配置头部 (dae 忽略注释, 但人看得见) —— 少一个节点这件事不该只活在代码里
        body = "\n".join(f"# 跳过: {name}" for name in skipped) + "\n" + body
    return Response(
        body,
        media_type="text/plain; charset=utf-8",
        headers={"cache-control": "no-store"},
    )

@router.get("/c/perf/geo/{name}")
def client_perf_geo(name: str, request: Request) -> Any:  # noqa: ANN401, ARG001
    """性能模式 (dae) 要的分流数据: v2ray 格式的 geoip.dat / geosite.dat。.

    面板本来就为 Xray 下好了这两份 (同一份格式), 这里直接复用 —— 路由器不必再去 GitHub,
    与内核 / 分流数据库同一条分发思路。名字走白名单 (只有这两个), 内容不含任何凭据。.
    .
    """
    state = load_state()
    if not state["configured"]:
        return _err("面板尚未初始化", 409)
    if name not in geodata.MIN_BYTES:
        return _err("没有这个数据文件", 404)
    if not geodata.present():
        return _err(
            f"面板还没有准备好分流数据 ({name})。面板后台会自己更新, 也可以到面板上点一次"
            "「更新分流数据」后重试 —— 在此之前这台设备会拿到一份不含 geo 规则的降级配置。",
            503,
        )
    path = geodata.file_path(name)
    return FileResponse(
        path,
        media_type="application/octet-stream",
        headers={"cache-control": "no-store", **_file_sha_header(path)},
        filename=name,
    )

@router.get("/c/perf/{arch}")
def client_perf_binary(arch: str, request: Request) -> Any:  # noqa: ANN401, ARG001
    """性能模式内核 (dae, .gz)。匿名可达 —— 与 /c/bin 同性质: 一个代理内核, 不含任何凭据。.

    与内核那条完全同一个协议: 没缓存就**立刻**回 503 + Retry-After + 一句人话, 同时后台
    开取 —— 客户端据此打印真实进度, 而不是挂在这里等 (8.41 的规矩)。

    **注册顺序**: 这条只有一个通配段, 必须排在 `/c/perf/config` 与 `/c/perf/geo/{name}`
    后面 —— 否则 "config" 会被当成架构名 (真跑一次就报"不支持的架构")。.
    .
    """
    state = load_state()
    if not state["configured"]:
        return _err("面板尚未初始化", 409)
    if arch not in router_client.PERF_ASSET:
        return _err("不支持的架构", 404)
    if router_client.perf_ready(arch):
        path = router_client.perf_cached_file(arch)
        return FileResponse(
            path,
            media_type="application/gzip",
            headers={"cache-control": "no-store", **_file_sha_header(path)},
            filename=os.path.basename(path),
        )
    router_client.ensure_perf_async(arch)
    return Response(
        router_client.perf_pending_text(arch) + "\n",
        status_code=503,
        media_type="text/plain; charset=utf-8",
        headers={"retry-after": "5", "cache-control": "no-store"},
    )

@router.get("/c/btf")
def client_btf_package(request: Request, kver: str = "", arch: str = "", fmt: str = "apk") -> Any:  # noqa: ANN401, ARG001
    """内核 BTF 包 (CO-RE 类型信息)。匿名可达 —— 与 /c/bin 同性质, 不含任何凭据。.

    为什么由面板发: 不带 CONFIG_DEBUG_INFO_BTF 编译的固件没有 /sys/kernel/btf/vmlinux,
    于是 CO-RE eBPF (dae / daed 那一类, 也是"性能档"的候选) 加载不起来; 补它的办法是
    装一个**匹配内核**的 detached BTF 包, 而那个包在 GitHub 上 —— 装机时这台路由器还
    没有任何代理可用。与内核二进制 / 分流数据库同一条思路: 面板去取、缓存好, 路由器
    只访问面板一个地址。

    参数: `kver` = uname -r (只要 major.minor 对得上), `arch` = DISTRIB_ARCH
    (`aarch64_cortex-a53` 这类目标名), `fmt` = `apk|ipk` (按本机包管理器来)。

    **注册顺序有讲究**: 它只有一个路径段, 必须排在 `/c/{code}` 前面 —— 否则会被那条
    "配对码" 路由吃掉 (表现是 404 "配对码无效或已过期", 与 /c/install.sh 同一个坑)。

    **有硬上限**: 取不到就回一句人话 —— 404 = 这一档上游本来就没有 (永久), 502 = 这次
    没取到 (可以再试)。不让路由器挂在这里等, 是 8.41 那次真机事故定下来的规矩。.
    .
    """
    state = load_state()
    if not state["configured"]:
        return _err("面板尚未初始化", 409)
    # **绝不在请求线程里同步取**: 这一跳最长 ~110 秒 (下载 90 秒 + 摘要清单查询),
    # 而这是**匿名可达**的端点 —— 40 个并发就能把 40 线程的同步端点池占满, 面板的
    # /c/report、/sub、/api/* 全部排队排死。改成与 /c/bin、/c/geo、/c/perf 同一个协议:
    # 立刻回一句人话 + 后台去取。
    permanent, detail, path = router_client.btf_prepare(kver, arch, fmt)
    if path:
        return FileResponse(
            path,
            media_type="application/octet-stream",
            headers={"cache-control": "no-store", **_file_sha_header(path)},
            filename=os.path.basename(path),
        )
    headers = {"cache-control": "no-store"}
    if not permanent:
        headers["retry-after"] = "5"
    return Response(
        detail + "\n",
        status_code=404 if permanent else 503,
        media_type="text/plain; charset=utf-8",
        headers=headers,
    )

@router.get("/c/{code}")
def client_install_script(code: str, request: Request) -> Any:  # noqa: ANN401
    """安装脚本本体 (`wget -qO- <面板>/c/<配对码> | sh` 拉的就是它)。."""
    state = load_state()
    if not state["configured"]:
        return _client_script(
            _client_error_script(
                "这台面板还没有完成初始化 (还没有管理员账号)。",
                "先按 install.sh 结尾打印的链接打开面板完成初始化, 再重新生成安装命令。",
            ),
        )
    if not (devices.pair_code_live(state, code) or devices.recoverable_pair(state, code)):
        # 注意这里回的是 **200 + 一份脚本**, 不是 404 + 一句话: 路由器那一跳的下载工具
        # 不保证会把 4xx 的正文写出来, 而"取不到脚本"的失败必须是能读懂的 (见
        # _client_error_script)。正文里的原因照样是"配对码无效或已过期"。
        return _client_script(
            _client_error_script(
                "这个配对码无效, 或者已经过期 / 用过了 (配对码 30 分钟内有效, 用过即废)。",
                "回面板「客户端」页点一次「生成安装命令」, 复制新的那一条再跑 (旧的那条不会复活)。",
            ),
        )
    try:
        body = router_client.render_script(share_links.panel_base_url(request, state), code)
    except (OSError, ValueError) as exc:
        return _err(f"安装脚本不可用: {exc}", 500)
    return _client_script(body)

@router.get("/c/bin/{arch}")
def client_core_binary(arch: str, request: Request) -> Any:  # noqa: ANN401, ARG001
    """内核二进制。面板侧缓存 —— 路由器只访问面板, 不用自己翻墙去 GitHub。.

    没缓存时**不能把请求挂在这里等** (以前就是这样: 面板同步去上游拉, 最长几分钟,
    路由器端看到的是"下载代理内核"这一行不动 —— 装机的用户分不清是慢还是死)。
    现在立刻回一句能读懂的话 + 503, 同时后台开始取; 路由器端按 Retry-After 重试,
    并可以把真实进度打出来 (见 /c/core/status)。.
    .
    """
    state = load_state()
    if not state["configured"]:
        return _err("面板尚未初始化", 409)
    if arch not in router_client.ARCHES:
        return _err("不支持的架构", 404)
    if router_client.core_ready(arch):
        path = router_client.core_file(arch)
        return FileResponse(
            path,
            media_type="application/gzip",
            headers={"cache-control": "no-store", **_file_sha_header(path)},
            filename=os.path.basename(path),
        )
    router_client.ensure_core_async(arch)
    return Response(
        router_client.core_pending_text(arch) + "\n",
        status_code=503,
        media_type="text/plain; charset=utf-8",
        headers={"retry-after": "5", "cache-control": "no-store"},
    )

@router.get("/c/agent/bin/{arch}")
def client_agent_binary(arch: str, request: Request) -> Any:  # noqa: ANN401, ARG001, PLR0911
    """本地控制面二进制 (zpcore, .gz)。匿名可达 —— 与内核同一条路 (P0-07 非阻塞异步拉取)。.

    仅在面板已完成初始化 (`configured`) 且目标属于 `RELEASE_ARCHES` 时才允许触发后台惰性拉取:
      * 已有本地 dist/ 或缓存 → 直接 200 返回 FileResponse;
      * 首次缺失 → 后台守护线程异步拉取, 立刻返回 503 + Retry-After (不阻塞请求线程池);
      * 拉取失败后进入 60-300s 负缓存退避 → 直接返回 404 人话 + Retry-After, 路由器自动降级。
    """
    state = load_state()
    if not state["configured"]:
        return _err("面板尚未初始化", 409)
    arch = (arch or "").strip().lower()
    if arch not in router_client.ARCHES:
        return _err(f"不支持的架构: {arch}", 404)
    if router_client.agent_cached_ready(arch):
        path = router_client.agent_file(arch)
        return FileResponse(
            path,
            media_type="application/gzip",
            headers={"cache-control": "no-store", **_file_sha_header(path)},
            filename=os.path.basename(path),
        )
    if arch not in router_client.RELEASE_ARCHES:
        return _err(
            f"这台面板没有准备 {arch} 这一档本地控制面 (zpcore, 可选件)。"
            "官方 Release 未提供该架构; "
            "也可以在面板上跑一次 scripts/build-agent.sh 并把 client/agent/dist/ 一起部署。"
            "没有它不影响代理 —— 路由器会用原来的界面路径。",
            404,
        )
    fetch_state = router_client.ensure_agent_async(arch)
    if fetch_state.get("state") == "ready" and router_client.agent_cached_ready(arch):
        path = router_client.agent_file(arch)
        return FileResponse(
            path,
            media_type="application/gzip",
            headers={"cache-control": "no-store", **_file_sha_header(path)},
            filename=os.path.basename(path),
        )
    if fetch_state.get("state") == "downloading":
        retry_after = str(fetch_state.get("retry_after") or 5)
        return Response(
            router_client.agent_pending_text(arch) + "\n",
            status_code=503,
            media_type="text/plain; charset=utf-8",
            headers={"retry-after": retry_after, "cache-control": "no-store"},
        )
    retry_after = str(fetch_state.get("retry_after") or router_client.AGENT_RETRY_BASE)
    return JSONResponse(
        {
            "error": (
                f"这台面板没有准备 {arch} 这一档本地控制面 (zpcore, 可选件)。"
                "面板服务器需要能出网到 GitHub 才能从 Release 资产拉取; "
                "也可以在面板上跑一次 scripts/build-agent.sh 并把 client/agent/dist/ 一起部署。"
                "没有它不影响代理 —— 路由器会用原来的界面路径。"
            ),
        },
        status_code=404,
        headers={"retry-after": retry_after, "cache-control": "no-store"},
    )



#: `zeroproxy bench` 的靶子数据。**必须是随机字节**: 面板前面可能有 nginx、链路上还有
#: 运营商, 对可压缩的内容它们都可能压一把 —— 那样量出来的不是链路速度。生成一次复用。
_BENCH_MB = os.urandom(1 << 20)

#: 单次最多给多少 MB。这是个匿名端点, 而面板自己也在那条链路上 —— 不能变成放大器。
BENCH_MAX_MB = int(os.environ.get("ZP_BENCH_MAX_MB", "8"))


@router.get("/c/bench/{mb}")
def client_bench(mb: int, request: Request, id: str = "", k: str = "") -> Any:  # noqa: A002, ANN401
    """给路由器 `zeroproxy bench` 用的定长数据 (测"直连"与"经代理"两条路的吞吐)。.

    为什么靶子是面板自己: 它是这台路由器**一定能访问到**的那个地址 (装机时唯一可达的),
    而且两条路跑的是同一段路 —— 一比就知道代理本身吃掉了多少。

    必须带调用设备的凭据。早期版本把它做成匿名端点, 但单次最多 8 MB 的下载量足以被
    公网滥用; 设备配对后本来就有独立 secret, 不需要再开一个匿名放大器。.
    .
    """
    with config.locked():
        state = load_state()
        if not state["configured"]:
            return _err("面板尚未初始化", 409)
        device = devices.find(state, id) or {}
        if not devices.check_secret(device, _device_secret(request, k)):
            return _err("设备凭据无效", 403)
    # 注意不是 `mb or 4`: 那个写法会把 0 当成"没给"(Python 里 0 是假值), 于是
    # /c/bench/0 返回 4 MB —— 一个看起来"很小"的请求反而拿到最多的数据。钳到 [1, 上限]。
    size = min(max(int(mb), 1), BENCH_MAX_MB)
    return Response(
        _BENCH_MB * size,
        media_type="application/octet-stream",
        headers={"cache-control": "no-store"},
    )

@router.get("/c/core/status")
def client_core_status(request: Request) -> Any:  # noqa: ANN401
    """内核缓存状态 (`?arch=arm64` 只看一档)。.

    路由器端在等内核时轮询它, 于是那句 "正在下载" 后面能跟上真实进度; 内容不含
    任何凭据, 所以和 /c/bin 一样匿名可达。.
    .
    """
    state = load_state()
    if not state["configured"]:
        return _err("面板尚未初始化", 409)
    want = (request.query_params.get("arch") or "").strip()
    payload = {
        "core_version": router_client.CORE_VERSION,
        "agent_version": router_client.AGENT_VERSION,
        "asset": router_client.asset_name(want) if want in router_client.ARCHES else "",
        "cores": router_client.core_states(),
        # 路由器端只在"面板直传太慢"时才会用这些 (见 router-install.sh):
        #   direct       —— 上游官方地址 (日志/排查用)
        #   mirror_urls  —— 面板同款镜像的**完整地址**, 逗号分隔 (客户端不拼模板)
        #   prefer       —— 面板建议先走哪条: panel / mirror (ZP_ROUTER_SOURCE 可改)
        "prefer": router_client.ROUTER_SOURCE,
        # 分流数据库: 与内核同一个病 (面板这条路慢 → "卡在准备分流数据库不动"), 同一副药 ——
        # 把每一份的**体积下限**与**全部可用地址**一起给过去。格式刻意做成浅层可解析的
        # (客户端没有 jq, 只有 sed):
        #   geo_sizes    "geoip.metadb=204800;geosite.dat=2097152"
        #   geo_mirrors  "geoip.metadb <url> <url>|geosite.dat <url> <url>"
        # URL 里既没有空格也没有 `|`, 所以这两个分隔符不会歧义。
        "geo_sizes": ";".join(
            f"{name}={router_client.geo_min_bytes(name)}" for name in router_client.GEO_FILES
        ),
        "geo_mirrors": "|".join(
            name + " " + " ".join(router_client.geo_mirror_urls(name))
            for name in router_client.GEO_FILES
        ),
    }
    # 指定了架构时再把这一档的字段摊平在顶层: 路由器端只做浅层解析 (没有 jq),
    # 嵌套在数组里的 bytes/state 它取不到。
    if want in router_client.ARCHES:
        st = router_client.core_state(want)
        payload.update({
            "state": st["state"],
            "bytes": st["bytes"],
            "detail": st["detail"],
            "ready": st["state"] == "ready",
            "direct": router_client.release_url(want),
            "mirror_urls": ",".join(router_client.mirror_urls(want)),
        })
        if st["state"] == "ready":
            path = router_client.core_file(want)
            payload["size"] = st["bytes"]
            payload["sha256"] = router_client.core_sha256(path)
    return payload

@router.get("/c/geo/{name}")
def client_geo_file(name: str, request: Request) -> Any:  # noqa: ANN401, ARG001
    """路由器端的分流数据库 (mihomo 的 GeoIP / GeoSite)。.

    为什么由面板发: mihomo 缺这两份文件时不是"跳过 geo 规则"而是**整份配置加载失败**,
    而它默认会当场去 GitHub 拉 —— 真机 (GL-MT3000) 上那一步是
    `can't download MMDB: context deadline exceeded`, 装机直接卡死在这里。
    所以和内核二进制同一条思路: 面板下好、缓存好, 路由器只访问面板。

    名字走白名单 (只有 geoip.metadb / geosite.dat), 内容不含任何凭据。

    **不在这里等上游**: 以前是同步去取 (最长 200 秒), 而路由器正挂着等这个响应 ——
    真机上就是"点更新, 卡在「准备分流数据库」不动"。现在手上有数据就立刻给 (哪怕已经
    过期: 分流数据不是越新越好, 陈旧的那份交给后台刷新), 一份都没有才回 503 + 一句人话
    (与 /c/bin 完全同一个协议), 路由器据此先用自己那份, 不会卡住。.
    .
    """
    state = load_state()
    if not state["configured"]:
        return _err("面板尚未初始化", 409)
    if name not in router_client.GEO_FILES:
        return _err("没有这个数据文件", 404)
    if router_client.geo_ready(name):
        if router_client.geo_stale(name):
            router_client.ensure_geo_async(name)   # 后台换新的, 这一次先把手上这份给出去
        path = router_client.geo_file(name)
        return FileResponse(
            path,
            media_type="application/octet-stream",
            headers={"cache-control": "no-store", **_file_sha_header(path)},
            filename=name,
        )
    router_client.ensure_geo_async(name)
    return Response(
        router_client.geo_pending_text(name) + "\n",
        status_code=503,
        media_type="text/plain; charset=utf-8",
        headers={"retry-after": "10", "cache-control": "no-store"},
    )

@router.get("/c/ui/{name}")
def client_ui_file(name: str, request: Request) -> Any:  # noqa: ANN401, ARG001
    """路由器管理界面的文件 (index.html / app.js / cgi / 菜单 JSON)。.

    名字走白名单, 不接受路径 —— 这个端点是匿名可达的 (安装时来取), 不能变成面板上的
    任意文件读取。内容本身不含任何密钥, 是公开的界面代码。.
    .
    """
    state = load_state()
    if not state["configured"]:
        return _err("面板尚未初始化", 409)
    got = router_client.ui_file(name)
    if got is None:
        return _err("没有这个界面文件", 404)
    body, media, _filename = got
    raw = body.encode("utf-8") if isinstance(body, str) else body
    return Response(
        body,
        media_type=media,
        headers={"cache-control": "no-store", **_sha_response_header(raw)},
    )

@router.get("/c/rt/bundle")
def client_runtime_bundle(request: Request, ui: int = 0) -> Any:  # noqa: ANN401, ARG001
    """整套运行时装机件打成一个 tar.gz。.

    **注册顺序**: 它必须在 `/c/rt/{name}` **前面** —— 否则 "bundle" 会被当成一个装机件的
    名字 (与 `/c/perf/config` 排在 `/c/perf/{arch}` 前面同一个坑)。

    为什么要有它: 十几次往返在丢包的线路上就是十几次失败机会 (真机上卡在
    `落运行时装机件` 那一行好几分钟)。一次取回把这个数压成一次。.
    .
    """
    state = load_state()
    if not state["configured"]:
        return _err("面板尚未初始化", 409)
    blob = router_client.runtime_bundle(include_ui=True) if ui else router_client.runtime_bundle()
    if blob is None:
        return _err("面板这一侧没有准备完整的装机件", 500)
    return Response(
        blob,
        media_type="application/gzip",
        headers={"cache-control": "no-store", **_sha_response_header(blob)},
    )

@router.get("/c/rt/{name}")
def client_runtime_file(name: str, request: Request) -> Any:  # noqa: ANN401, ARG001
    """运行时装机件 (live.sh / 数据面脚本 / agent / CLI / init 脚本 / nft 规则)。.

    与 /c/ui/{name}、/c/bin、/c/geo 同一性质: 匿名可达, 名字走白名单, 内容不含任何凭据 ——
    装机时路由器还没有凭据, 而这些正是它要落盘的东西。以前它们是安装脚本用 heredoc 现场
    生成的 (每个文件都改不动、也测不了); 现在它们是仓库里版本化的文件 (client/runtime/),
    安装脚本只负责取回来 + 替换本机占位符 + 落盘。.
    .
    """
    state = load_state()
    if not state["configured"]:
        return _err("面板尚未初始化", 409)
    got = router_client.runtime_file(name)
    if got is None:
        return _err("没有这个装机件", 404)
    body, _filename = got
    raw = body.encode("utf-8") if isinstance(body, str) else body
    return Response(
        body,
        media_type="text/plain; charset=utf-8",
        headers={"cache-control": "no-store", **_sha_response_header(raw)},
    )

@router.post("/c/pair")
def client_pair(payload: DeviceRegisterIn, request: Request) -> Any:  # noqa: ANN401
    """一次性配对码 → 设备凭据 (只在这次响应里出现, 服务端只存 hash)。."""
    with config.locked():
        state = load_state()
        if not state["configured"]:
            return _err("面板尚未初始化", 409)
        info = {
            "code": payload.code,
            "request_id": payload.request_id,
            "kind": payload.kind,
            "hostname": payload.hostname,
            "model": payload.model,
            "arch": payload.arch,
            "os": payload.os,
            "version": payload.version,
            "ip": _client_ip(request),
        }
        before_count = len(devices.items(state))
        device, secret, error = devices.register(state, info)
        if device is None:
            return _err(error, 403)
        base = share_links.panel_base_url(request, state)
        # 仅路由器设备需要面板侧预缓存 OpenWrt 内核与分流数据库
        if device.get("kind") == "router":
            router_client.ensure_core_async(str(payload.arch or "").strip())
            for name in router_client.GEO_FILES:
                router_client.ensure_geo_async(name)
        if len(devices.items(state)) != before_count:
            config.audit(state, "device_add", f"{device['name']} · {device['arch']} · {device['os']}")
        save_state(state)
        return {
            "id": device["id"],
            "secret": secret,
            "name": device["name"],
            "kind": device["kind"],
            "domain": str(state.get("domain") or ""),
            "desired": bool(device["desired"]),
            "rev": devices.config_rev(state),
            "structural_rev": devices.config_rev_structural(state),
            # 能力位: 客户端据此判断"这台面板给不给分流数据库"。旧面板没有 /c/geo,
            # 拿到的配置却带 geo 规则 —— 路由器只能去 GitHub 拉并超时, 所以客户端
            # 需要在装机时就发现这一点并当场说清楚 (见 router-install.sh 的 install_geo)。
            "geo": True,
            # 配对这一刻面板上这一档内核是否已经就绪 (信息位, 便于事后核对;
            # 路由器端真正依据的是 /c/bin 回 200 还是 503)。
            "core_ready": router_client.core_ready(device["arch"]) if device.get("kind") == "router" else True,
            # 设备凭据不进 URL (B10): 进 URL = 进中间代理日志 / 面板访问日志 / 浏览器
            # 历史 / shell 历史。设备端走 Authorization: Bearer (secret 就在本响应的
            # secret 字段; agent.sh 1.4.70+ 与 Mac 客户端都是这条路)。注: Bearer 头本身
            # 仍是 curl 的命令行参数, ps 里照样可见 —— B10 消掉的是 URL 类泄漏, 不是 ps。
            # ?k= 对已发出的链接、旧面板、旧客户端保留为永久兼容路径 —— /c/sub 路由
            # 两种都认, 谁也不会因此失效。
            "sub": f"{base}/c/sub/{device['id']}?format=clash&rules=smart",
            "sub_singbox": f"{base}/c/sub/{device['id']}?format=singbox",
            "report": f"{base}/c/report",
        }

@router.get("/c/sub/{device_id}")
async def client_subscription(  # noqa: PLR0913, PLR0917
    device_id: str,
    request: Request,
    k: str = "",
    format: str = "clash",  # noqa: A002
    rules: str = "",
    prefix: str = "",
    geo: int = 1,
    tproxy: int = 1,
    datapath: str = "",
    ipv6: int = 0,
    mtu: int = 1500,
    expected_rev: str = "",
    exit: str = "",  # noqa: A002
) -> Any:  # noqa: ANN401
    """设备专属订阅。设备不该拿到主订阅令牌, 所以它走自己的凭据。.

    单个设备可以用 `?rules=` 覆盖分流模板 (面板上那台设备的设置优先)。
    `?geo=0` 表示这台设备现在拿不到分流数据库 (面板暂时取不到, 或路由器上还没有):
    这时不给它任何 geo 规则 —— mihomo 缺数据库不是"跳过规则"而是整份配置加载失败。
    `?tproxy=0` 是设备侧的 nft / tproxy 能力 (路由器装机时自己探出来的): 面板据此
    不写 `auto-redirect` —— 那一项在不支持它固件上会让整个 tun 建不起来 (见
    share_links.router_tun)。默认 1, 老客户端行为不变。
    `?datapath=` 是设备探测出来的数据面 (tun / tproxy / redirect / none): 只有 tun
    才给 `tun` 段 —— 建不出 TUN 设备的机器带着它, mihomo 连启动都起不来 (README 8.45)。
    空值按 tun 处理, 老客户端行为不变。
    `?ipv6=1` 是设备侧探出来的"这一档数据面能一并接管 IPv6"。不能接管时保持 v4-only
    (默认 0, 老客户端行为不变) —— 那时设备的 v6 会直接出去, 这件事由设备如实上报,
    面板上写"IPv6 未接管", 而不是假装接管了。
    `?mtu=` 是设备按自己 WAN 的实际 MTU 算出来的 tun MTU (面板不知道外面是 PPPoE 还是
    以太网; PPPoE 1492 时 tun 仍收 1500 的包, 封装后就是超包)。越界值一律退回 1500。
    三种输出:
      format=clash     整份路由器配置 (单服务器模式, 内联节点)
      format=skeleton  骨架 (多服务器模式: providers 与组的 use 留空, 由路由器填)
      format=provider  只有节点 (给 mihomo 的 proxy-provider 用, 名字带前缀).
    .
    """
    return await to_thread.run_sync(
        partial(_client_subscription, device_id, request, k, format, rules, prefix,
                geo, tproxy, datapath, ipv6, mtu, expected_rev, exit),
        limiter=request.app.state.router_subscriptions,
    )

def _router_subscription_snapshot(state: dict, device_id: str, secret: str, expected_rev: str) -> Any:  # noqa: ANN401, PLR0911
    if not state["configured"]:
        return _err("面板尚未初始化", 409)
    device = devices.find(state, device_id) or {}
    if not devices.check_secret(device, secret):
        return _err("设备凭据无效", 403)
    if expected_rev and expected_rev != devices.config_rev(state):
        return _err("配置版本已变化，请等待下一轮同步", 409)  # noqa: RUF001
    try:
        effective = apply.subscription_state(state)
    except apply.SubscriptionUnavailableError as exc:
        return _err(str(exc), 503)
    served_revision = devices.config_rev(effective)
    if expected_rev and expected_rev != served_revision:
        return _err("服务器仍在使用上次成功配置，请等待修复完成", 503)  # noqa: RUF001
    if device.get("dataplane") and (state.get("runtime") or {}).get("credentials_revision") != device_credentials.revision(state):
        return _err("独立代理授权尚未确认应用，请等待服务器任务完成后重试", 503)  # noqa: RUF001
    return device, effective, served_revision

def _client_subscription(device_id: Any, request: Any, k: Any, format: Any, rules: Any, prefix: Any, geo: Any, tproxy: Any, datapath: Any, ipv6: Any, mtu: Any, expected_rev: Any, exit: Any = "") -> Any:  # noqa: A002, ANN401, PLR0913, PLR0917
    secret = _device_secret(request, k)
    with config.locked():
        snapshot = _router_subscription_snapshot(load_state(), device_id, secret, expected_rev)
        if isinstance(snapshot, Response):
            return snapshot
        device, effective, served_revision = snapshot

    # 设备自己的模板优先于 URL。出口: 客户端显式 ?exit= 优先 (官方 App 可随时切回入口),
    # 否则用面板给这台设备设的 exit_mode, 再否则跟随面板默认出口。
    tpl = (device or {}).get("template") or ""
    url_exit = (exit or "").strip().lower()
    device_exit = ((device or {}).get("exit_mode") or "").strip().lower()
    exit_mode = url_exit if url_exit in share_links.EXIT_MODES else device_exit
    fmt = (format or "clash").strip().lower()
    if fmt not in (
        "clash", "mihomo", "yaml", "yml",
        "provider", "nodes", "skeleton", "router-skeleton",
        "singbox", "sing-box", "singbox-json", "json",
        "singbox-next", "singbox14", "singbox-1.14", "singbox-new",
    ):
        fmt = "clash"
    is_router = (device or {}).get("kind", "router") == "router"
    is_desktop = (device or {}).get("kind", "") == "desktop"
    is_phone = (device or {}).get("kind", "") == "phone"
    sub_state = device_credentials.subscription_state(effective, device)
    if is_phone and share_links.is_singbox_format(fmt):
        # phone 是原生 Android 设备：必须走 OS-owned TUN profile，不能复用桌面 mixed inbound。  # noqa: RUF003
        body = share_links.singbox_android_profile(sub_state, tpl or rules, exit_mode or None)
        media_type = "application/json; charset=utf-8"
    elif is_desktop and fmt in ("singbox-next", "singbox14", "singbox-1.14", "singbox-new"):
        body = share_links.singbox_desktop_profile(sub_state, tpl or rules, exit_mode or None)
        media_type = "application/json; charset=utf-8"
    else:
        body, media_type = share_links.subscription_body(
            sub_state,
            fmt,
            tpl or rules,
            router=is_router,
            device=str(device.get("name") or ""),
            prefix=(prefix or "").strip()[:40],
            geo=bool(geo),
            tproxy=bool(tproxy),
            datapath=(datapath or "").strip().lower(),
            ipv6=bool(ipv6),
            mtu=int(mtu),
            exit_mode=exit_mode or None,
            # 分流数据库的下载地址指向面板自己 (路由器只需要能访问面板)  # noqa: ERA001
            base=share_links.panel_base_url(request, effective),
        )

    # 生成配置期间心跳和面板可继续写入。记录下载时使用最新状态，并重新核对授权。  # noqa: RUF003
    with config.locked():
        current = load_state()
        snapshot = _router_subscription_snapshot(current, device_id, secret, expected_rev)
        if isinstance(snapshot, Response):
            return snapshot
        current_device, _, current_revision = snapshot
        if current_device.get("dataplane") != device.get("dataplane"):
            return _err("设备授权已变化，请等待下一轮同步", 409)  # noqa: RUF001
        if current_revision != served_revision:
            return _err("配置版本已变化，请等待下一轮同步", 409)  # noqa: RUF001
        # 下载只刷新可达时间；控制通道在线必须由 /c/report 的心跳证明。  # noqa: RUF003
        # 只记 `downloaded_rev` (面板发出去的是哪一版), **不**记 applied_rev ——
        # 下载成功不等于设备已经校验/重载/数据面健康 (P2-9)。
        if devices.touch(
            current, current_device, {"ip": _client_ip(request), "downloaded_rev": served_revision}, heartbeat=False,
        ):
            save_state(current)
    return Response(
        body,
        media_type=media_type,
        headers={"cache-control": "no-store", "profile-update-interval": "12"},
    )

@router.post("/api/devices/{device_id}/diagnose")
def diagnose_device(device_id: str, request: Request) -> Any:  # noqa: ANN401
    """diagnose_device。."""
    with config.locked():
        state = load_state()
        if not _require_auth(state, request):
            return _err("未登录", 401)
        device = devices.find(state, device_id)
        if device is None:
            return _err("设备不存在", 404)
        try:
            result = device_diagnostics.start(device)
        except ValueError as exc:
            return _err(str(exc), 409)
        save_state(state)
        return result

class DeviceInstallIn(BaseModel):  # noqa: D101
    device: str = ""
    k: str = ""
    id: str = ""
    seq: int = 0
    stage: str = ""
    status: str = "running"
    error: str = ""

@router.post("/c/install/report")
def client_install_report(payload: DeviceInstallIn, request: Request) -> Any:  # noqa: ANN401
    """client_install_report。."""
    from .. import device_installation  # noqa: PLC0415, TID252
    with config.locked():
        state = load_state()
        device = devices.find(state, payload.device) or {}
        if not devices.check_secret(device, _device_secret(request, payload.k)):
            return _err("设备凭据无效", 403)
        try:
            changed = device_installation.accept(device, {key: getattr(payload, key) for key in ("id", "seq", "stage", "status", "error")})
        except ValueError as exc:
            return _err(str(exc), 400)
        if changed:
            save_state(state)
        return {"ok": True, "installation": device_installation.view(device)}

def _ingest_client_ai_and_hint(
    state: dict[str, Any],
    device: dict[str, Any],
    payload: DeviceReportIn,
) -> dict[str, Any] | None:
    """Phase A: 写入端侧聚合遥测 (静默容错) 并生成心跳 ai_hint。."""
    if payload.node_metrics:
        with contextlib.suppress(Exception):
            from .. import ai as ai_mod  # noqa: PLC0415, TID252

            ai_mod.record_client_telemetry(
                state,
                str(device.get("id") or payload.device),
                payload.node_metrics,
                net_type=payload.net_type,
            )
    with contextlib.suppress(Exception):
        from .. import ai_brain as ai_brain_mod  # noqa: PLC0415, TID252

        return ai_brain_mod.build_ai_hint(state)
    return None


def _attach_desktop_update_hint(
    reply: dict[str, Any],
    state: dict[str, Any],
    device: dict[str, Any],
) -> None:
    """按设备 os 分发桌面更新提示; 仅在安装包与签名清单均就绪时写入回复。."""
    if device.get("kind") != "desktop":
        return
    dev_os = str(device.get("os") or "").strip().lower()
    if dev_os.startswith("windows"):
        ready, archive, _manifest, _reason = _desktop_update_ready("windows", state=state)
        if ready:
            reply["windows_app"] = {
                "ready": True,
                "version": __windows_app_version__,
                "download_path": "/c/windows/app/download",
                "manifest_path": "/c/windows/app/manifest",
                "asset_name": _WINDOWS_APP_NAME,
                "sha256": _cached_archive_sha256(archive),
            }
        return
    dev_arch = str(device.get("arch") or "").strip().lower()
    safe_arch = dev_arch if dev_arch in _MAC_APP_ARCHS else "arm64"
    ready, archive, _manifest, _reason = _desktop_update_ready("mac", arch=safe_arch, state=state)
    if ready:
        reply["mac_app"] = {
            "ready": True,
            "version": __mac_app_version__,
            "download_path": "/c/mac/app/download",
            "manifest_path": "/c/mac/app/manifest",
            "asset_name": f"ZeroProxy-macOS-{safe_arch}.zip",
            "sha256": _cached_archive_sha256(archive),
        }


@router.post("/c/report")
def client_report(payload: DeviceReportIn, request: Request) -> Any:  # noqa: ANN401, C901, PLR0912, PLR0915
    """设备心跳: 上报实际状态, 取回期望开关与配置版本。."""
    with config.locked():
        state = load_state()
        if not state["configured"]:
            return _err("面板尚未初始化", 409)
        device = devices.find(state, payload.device) or {}
        if not devices.check_secret(device, _device_secret(request, payload.k)):
            return _err("设备凭据无效", 403)
        assert device is not None  # check_secret 已保证  # noqa: S101
        changed = False
        if payload.set_desired is not None and bool(device.get("desired")) != payload.set_desired:
            # 路由器本机的 `zeroproxy on|off` 走这里 —— 仍然以面板为唯一事实来源
            device["desired"] = bool(payload.set_desired)
            config.audit(
                state,
                "device_toggle",
                f"{device['name']} → {'开启' if payload.set_desired else '关闭'} (设备端操作)",
                actor="device",
                detail_code="device_toggle_on_device" if payload.set_desired else "device_toggle_off_device",
                detail_params={"name": device["name"]},
            )
            changed = True
        if payload.set_exit_mode is not None:
            mode = payload.set_exit_mode.strip().lower()
            if mode and mode not in share_links.EXIT_MODES:
                return _err("未知出口模式", 400)
            if (device.get("exit_mode") or "") != mode:
                device["exit_mode"] = mode
                config.audit(
                    state,
                    "device_template",
                    f"{device['name']}: 出口 {mode or '跟随面板'} (设备端操作)",
                    actor="device",
                )
                changed = True
        info: dict = {
            "ip": _client_ip(request),
            "version": payload.version,
            "arch": payload.arch,
            "os": payload.os,
            "model": payload.model,
            "ui": payload.ui,
        }
        if payload.actual is not None:
            info["actual"] = payload.actual
        if payload.report:
            info["report"] = payload.report
        # 设备显式上报的"已应用版本" / "数据面健康" —— 只有它们才推进 applied_rev
        # (P2-9: 面板从"下载了"推断"应用了"是错的)。旧客户端没有这两个字段时
        # applied_rev 保持原样, 不会被心跳悄悄刷新。
        if payload.rev:
            info["rev"] = payload.rev
        if payload.applied_rev:
            info["applied_rev"] = payload.applied_rev
        if payload.staged_rev:
            info["staged_rev"] = payload.staged_rev
        if payload.healthy is not None:
            info["healthy"] = payload.healthy
        changed = devices.touch(state, device, info) or changed
        changed = device_diagnostics.accept(device, payload.diagnostic) or changed
        installation_ack = ""
        if payload.installation:
            from .. import device_installation  # noqa: PLC0415, TID252
            try:
                changed = device_installation.accept(device, payload.installation) or changed
                installation_ack = str(payload.installation.get("id") or "")
            except ValueError:
                pass  # Malformed optional telemetry must never break the heartbeat.
        if changed:
            save_state(state)
        ai_hint = _ingest_client_ai_and_hint(state, device, payload)
        chain_entries = [
            e for e in ((state.get("chain") or {}).get("entries") or [])
            if isinstance(e, dict) and e.get("enabled", True) and e.get("local_port")
        ]
        default_chain = share_links.default_chain_node_name(state)
        if not default_chain and chain_entries:
            default_chain = share_links.chain_node_name(chain_entries[0])
        reply: dict[str, Any] = {
            "diagnostic_request": device_diagnostics.request_id(device),
            "installation_ack": installation_ack,
            "desired": bool(device["desired"]),
            "rev": devices.config_rev(state),
            "structural_rev": devices.config_rev_structural(state),
            "downloaded_rev": device.get("downloaded_rev", ""),
            "applied_rev": device.get("applied_rev", ""),
            "name": device["name"],
            "template": (device.get("template") or share_links.template_of(state)),
            "exit_mode": (device.get("exit_mode") or ""),
            "exit_effective": share_links.exit_mode_of(state, (device.get("exit_mode") or None)),
            "has_chain": bool(chain_entries),
            "default_chain": default_chain,
            # 面板看到的这台设备的公网地址。设备端拿它做一件事: 判断"性能模式的出口探针
            # 是不是其实从本机直连出去的" —— 那条心跳是直连 (分流规则里面板域名走 direct),
            # 所以这个值就是本机 WAN 的出口地址。相等 = 探针没走代理 (见 README 8.86)。
            "ip": _client_ip(request),
        }
        if ai_hint is not None:
            reply["ai_hint"] = ai_hint
        _attach_desktop_update_hint(reply, state, device)
        # 分流数据指纹: 路由器心跳拿它与本机副本比对, 面板换了新数据时设备自动重取
        # (geo 自愈)。缺一份 geo 时为空 —— 设备走 geo=0 降级, 没有比较的意义。
        geo_rev = router_client.geo_rev_string()
        if geo_rev:
            reply["geo_rev"] = geo_rev
        return reply



router.include_router(security_routes.router)
