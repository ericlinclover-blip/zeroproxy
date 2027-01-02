#!/usr/bin/env python3  # noqa: EXE001, RUF100
"""发布收口: 推 main → 打 tag → 上传 zpcore 制品 → 等 CI 绿 → 确认线上可见.

为什么要有它: 版本号抬了、清单重建了、提交也做了, 但"没推上去 / 推上去 CI 红了 /
线上还看不到新版本"—— 这三件事以前全靠人记得看。本脚本把"什么叫发布完成"写成
一条命令的五步, 任意一步不成即非零退出, 不打"已发布"的旗。

用法:
    python3 scripts/release.py              # 完整五步 (当前版本 = __version__)
    python3 scripts/release.py --dry-run    # 只做本地体检与打印计划
    python3 scripts/release.py --no-wait    # 推 + 打 tag + 传制品, 不等 CI / 线上可见
    python3 scripts/release.py --timeout 1200
.
"""
from __future__ import annotations

import argparse
import difflib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

ROOT = Path(__file__).resolve().parent.parent
INIT = ROOT / "backend" / "zeroproxy" / "__init__.py"
CHANGELOG = ROOT / "docs" / "CHANGELOG.md"
MANIFEST = ROOT / "SHA256SUMS"
REPO = "ericlinclover-blip/zeroproxy"
AGENT_DIST = ROOT / "backend" / "zeroproxy" / "client" / "agent" / "dist"
ROUTER_CLIENT = ROOT / "backend" / "zeroproxy" / "router_client.py"
VERSION_JSON = ROOT / "version.json"
MAC_DIST = ROOT / "macos" / "dist"
WINDOWS_DIST = ROOT / "windows" / "dist"
ANDROID_DIST = ROOT / "android" / "dist"
WINDOWS_APP_NAME = "ZeroProxy-windows-x64.exe"
ANDROID_APP_NAME = "ZeroProxy-android-arm64.apk"
#: 维护者 Ed25519 私钥 (本机 0600, 永不进仓库) 与 key_id (与 release_signing.TRUSTED_KEYS 对齐)。
SIGNING_KEY = Path.home() / ".zeroproxy-signing" / "zp-release-2026-01.pem"
SIGNING_KEY_ID = "zp-release-2026-01"


def run(args: list[str], *, cwd: Path = ROOT, timeout: int = 120) -> subprocess.CompletedProcess[str]:
    """跑一条命令 (文本模式, 不抛异常 —— 调用方看 returncode)."""
    return subprocess.run(  # noqa: S603
        args, cwd=str(cwd), capture_output=True, text=True, timeout=timeout, check=False,
    )


def probe_python() -> str:
    """跑面板 import 探针用的解释器: 优先项目 venv (系统 python3 没有依赖).

    update.remote_version() 要 import zeroproxy (带 cryptography / fastapi),
    用系统 python3 会 ModuleNotFoundError —— 探针永远空输出, 第 4 步空转到超时。
    """
    venv = ROOT / ".venv" / "bin" / "python"
    return str(venv) if venv.is_file() else sys.executable


def read_version() -> str:
    """从 backend/zeroproxy/__init__.py 读 __version__ (版本号的唯一来源)."""
    text = INIT.read_text(encoding="utf-8")
    m = re.search(r'^__version__ = "(\d+\.\d+\.\d+)"$', text, re.MULTILINE)
    if not m:
        msg = f"{INIT} 里找不到 __version__"
        raise SystemExit(msg)
    return m.group(1)


def check_local(version: str) -> list[str]:
    """发布前的本地体检 —— 返回问题列表 (空 = 可以发)."""
    problems: list[str] = []
    status = run(["git", "status", "--porcelain"]).stdout.strip()
    if status:
        problems.append(f"工作树不干净, 先提交或清理:\n{status}")
    branch = run(["git", "rev-parse", "--abbrev-ref", "HEAD"]).stdout.strip()
    if branch != "main":
        problems.append(f"当前分支是 {branch!r}, 发布必须从 main 出发")
    # CHANGELOG 最后一条 ### 标题的版本必须等于 __version__ (面板的版本门禁同一条规则)
    headings = re.findall(r"^### \d+\.\d+ v(\d+\.\d+\.\d+)", CHANGELOG.read_text(encoding="utf-8"), re.MULTILINE)
    if not headings or headings[-1] != version:
        last = headings[-1] if headings else "(无)"
        problems.append(f"CHANGELOG 最后一条版本标题是 {last}, __version__ 是 {version} —— 补一条对应条目")
    # SHA256SUMS 必须与当前树一致 (装/升级靠它校验, 不同步 = 用户升级必失败)
    with tempfile.NamedTemporaryFile(prefix="zp-sums-", suffix=".txt", delete=False) as tmp:
        fresh = Path(tmp.name)
    gen = run(["bash", str(ROOT / "scripts" / "gen_sha256sums.sh"), str(ROOT), str(fresh)])
    if gen.returncode != 0:
        problems.append(f"gen_sha256sums.sh 失败: {gen.stderr.strip()[:200]}")
    else:
        old = MANIFEST.read_text(encoding="utf-8").splitlines()
        new = fresh.read_text(encoding="utf-8").splitlines()
        if old != new:
            diff = "\n".join(list(difflib.unified_diff(old, new, lineterm=""))[:12])
            problems.append(f"SHA256SUMS 与工作树不一致, 先跑 scripts/bump_version.py 或 gen_sha256sums.sh:\n{diff}")
    fresh.unlink(missing_ok=True)
    return problems


def step_push() -> bool:
    """① 推 main."""
    print("[1/5] git push origin main")  # noqa: T201
    res = run(["git", "push", "origin", "main"], timeout=180)
    if res.returncode != 0:
        print(f"  失败: {res.stderr.strip()[:300]}", file=sys.stderr)  # noqa: T201
        return False
    print("  已推送")  # noqa: T201
    return True


def step_tag(version: str) -> bool:
    """② 打并推 annotated tag vX.Y.Z (已存在则补推)."""
    tag = f"v{version}"
    print(f"[2/5] tag {tag}")  # noqa: T201
    exists = run(["git", "rev-parse", "-q", "--verify", f"refs/tags/{tag}"]).returncode == 0
    if not exists:
        created = run(["git", "tag", "-a", tag, "-m", f"{tag}: release"])
        if created.returncode != 0:
            print(f"  建 tag 失败: {created.stderr.strip()[:200]}", file=sys.stderr)  # noqa: T201
            return False
    pushed = run(["git", "push", "origin", tag], timeout=120)
    if pushed.returncode != 0:
        print(f"  推 tag 失败: {pushed.stderr.strip()[:200]}", file=sys.stderr)  # noqa: T201
        return False
    print(f"  已推送 {tag}")  # noqa: T201
    return True


def read_agent_version() -> str:
    """从 router_client.py 读 AGENT_VERSION 默认值 (zpcore 版本的单一来源)."""
    text = ROUTER_CLIENT.read_text(encoding="utf-8")
    m = re.search(r'ZP_AGENT_VERSION", "(\d+\.\d+\.\d+)"', text)
    if not m:
        msg = f"{ROUTER_CLIENT} 里找不到 AGENT_VERSION 默认值"
        raise SystemExit(msg)
    return m.group(1)


def find_agent_assets(agent_version: str, dist: Path | None = None) -> list[Path]:
    """dist/ 下的 zpcore-<arch>-<agent_version>.gz (排序; 其它版本的制品不上传)."""
    base = dist if dist is not None else AGENT_DIST
    return sorted(base.glob(f"zpcore-*-{agent_version}.gz"))


def find_mac_assets(dist: Path | None = None) -> list[Path]:
    """macos/dist 下的 Mac 客户端安装包 (dmg/zip; 目录不存在返回空列表)。."""
    base = dist if dist is not None else MAC_DIST
    if not base.is_dir():
        return []
    return sorted(
        p for p in base.iterdir()
        if p.is_file() and p.name.startswith("ZeroProxy-macOS-") and p.suffix in {".dmg", ".zip"}
    )


def find_windows_assets(dist: Path | None = None) -> list[Path]:
    """windows/dist 下的 Windows NSIS 安装包 (缺省返回空列表; 不从旧 Release 硬凑)。."""
    base = dist if dist is not None else WINDOWS_DIST
    exe = base / WINDOWS_APP_NAME
    return [exe] if exe.is_file() else []


def find_android_assets(dist: Path | None = None) -> list[Path]:
    """android/dist 下的 arm64 APK；未构建时返回空列表，不阻断其他 Release asset."""
    base = dist if dist is not None else ANDROID_DIST
    apk = base / ANDROID_APP_NAME
    return [apk] if apk.is_file() else []


def collect_release_assets(  # noqa: PLR0913
    agent_version: str,
    *,
    agent_dist: Path | None = None,
    mac_dist: Path | None = None,
    windows_dist: Path | None = None,
    android_dist: Path | None = None,
    sha256sums: Path | None = None,
) -> tuple[list[Path], list[str]]:
    """收集一次 Release 要上传的全部资产 + 缺失告警 (缺哪类都只告警不抛错)。.

    资产 = zpcore 当前 agent 版本各档 .gz + macos/dist 的 dmg/zip +
    windows/dist 的 exe + android/dist 的 arm64 APK + 仓库根 SHA256SUMS (有真实制品时才带清单)。
    """
    warnings: list[str] = []
    agent = find_agent_assets(agent_version, agent_dist)
    if not agent:
        warnings.append(
            f"dist/ 下没有 zpcore-*-{agent_version}.gz —— "
            "先跑 scripts/build-agent.sh 再重跑本步; 不阻塞发布。",
        )
    mac = find_mac_assets(mac_dist)
    if not mac:
        warnings.append("macos/dist 下没有 ZeroProxy-macOS-*.dmg/.zip —— 跳过 Mac 安装包; 不阻塞发布。")
    win = find_windows_assets(windows_dist)
    if not win:
        warnings.append(
            f"windows/dist 下没有 {WINDOWS_APP_NAME} —— "
            "跳过 Windows 安装包 (不从旧 Release 硬凑); 不阻塞发布。",
        )
    android = find_android_assets(android_dist)
    if not android:
        warnings.append(f"android/dist 下没有 {ANDROID_APP_NAME} —— 跳过 Android APK; 不阻塞发布。")
    assets = [*agent, *mac, *win, *android]
    if not assets:
        return [], warnings
    sums = sha256sums if sha256sums is not None else MANIFEST
    if sums.is_file():
        assets.append(sums)
    else:
        warnings.append(f"仓库根缺少 {sums.name} —— 跳过清单上传; 不阻塞发布。")
    return assets, warnings


def sign_release_manifest(
    assets: list[Path], version: str, *,
    key_path: Path | None = None, key_id: str | None = None,
    runner: Callable[..., subprocess.CompletedProcess[str]] = run,
) -> tuple[Path | None, Path | None, str]:
    """用维护者私钥对本次上传资产签名生成 manifest.json (影子期随 Release 发布)。.

    返回 (manifest 路径, 临时暂存目录, 说明)。私钥不存在时返回 (None, None, 告警):
    跳过签名但不阻断发版。资产以符号链接入暂存目录, 不复制大安装包。
    """
    key = key_path if key_path is not None else SIGNING_KEY
    resolved_key_id = key_id if key_id is not None else SIGNING_KEY_ID
    if not key.is_file():
        return None, None, (
            f"找不到签名私钥 {key} —— 跳过 manifest.json 签名 "
            "(不阻断发版; 生成钥匙见 docs/release-signing.md)"
        )
    stage = Path(tempfile.mkdtemp(prefix="zp-release-sign-"))
    for asset in assets:
        link = stage / asset.name
        if not link.exists():
            link.symlink_to(asset.resolve())
    out = stage / "manifest.json"
    res = runner([
        probe_python(), str(ROOT / "scripts" / "sign_release.py"), "sign",
        "--key", str(key), "--key-id", resolved_key_id,
        "--version", version, "--tag", f"v{version}",
        "--assets-dir", str(stage), "--out", str(out),
    ], timeout=120)
    if res.returncode != 0 or not out.is_file():
        shutil.rmtree(stage, ignore_errors=True)
        detail = " ".join(((res.stderr or "") + (res.stdout or "")).split())[:200]
        return None, None, f"manifest.json 签名失败: {detail}"
    return out, stage, ""


def step_assets(
    version: str, runner: Callable[..., subprocess.CompletedProcess[str]] = run,
) -> bool:
    """③ 上传发布资产到 Release v<ver> + 签名并上传 manifest.json。.

    资产来源: zpcore 六档 .gz (面板惰性拉取的唯一上游) + macos/dist 的 dmg/zip +
    windows/dist 的 exe + 仓库根 SHA256SUMS; 缺哪类只告警不阻塞 (Windows exe
    不从旧 Release 硬凑)。上传完成后用维护者私钥签出 manifest.json 一并上传 ——
    私钥不存在时跳过签名并明确告警, 不阻断发版 (影子期)。
    幂等: 缺 release 则建 (不加 --draft —— draft 资产对匿名下载 URL 是 404) +
    upload --clobber。
    """
    agent_version = read_agent_version()
    assets, warnings = collect_release_assets(agent_version)
    tag = f"v{version}"
    print(f"[3/5] 上传发布资产 (agent {agent_version}) → {tag}")  # noqa: T201
    for warning in warnings:
        print(f"  ⚠ {warning}")  # noqa: T201
    if not assets:
        print("  没有任何可上传的资产 —— 跳过上传; 不阻塞发布。")  # noqa: T201
        return True
    view = runner(["gh", "release", "view", tag])
    if view.returncode != 0:
        created = runner([
            "gh", "release", "create", tag,
            "--notes", f"{tag}: ZeroProxy 发布 (制品与 Ed25519 签名清单由 release.py 自动上传)",
        ])
        if created.returncode != 0:
            print(f"  建 release 失败: {created.stderr.strip()[:200]}", file=sys.stderr)  # noqa: T201
            return False
        print(f"  已创建并发布 {tag}")  # noqa: T201
    up = runner(["gh", "release", "upload", tag, *[str(a) for a in assets], "--clobber"], timeout=300)
    if up.returncode != 0:
        print(f"  上传失败: {up.stderr.strip()[:300]}", file=sys.stderr)  # noqa: T201
        return False
    print(f"  已上传 {len(assets)} 份资产")  # noqa: T201
    manifest, stage, note = sign_release_manifest(assets, version, runner=runner)
    try:
        if manifest is None:
            print(f"  ⚠ {note}")  # noqa: T201
            return True
        signed_up = runner(["gh", "release", "upload", tag, str(manifest), "--clobber"], timeout=300)
        if signed_up.returncode != 0:
            print(  # noqa: T201
                f"  ⚠ manifest.json 上传失败 (不阻断发版): {signed_up.stderr.strip()[:200]}",
                file=sys.stderr,
            )
            return True
        print("  已上传 manifest.json (Ed25519 已签名, 影子期只验不拦)")  # noqa: T201
        return True
    finally:
        if stage is not None:
            shutil.rmtree(stage, ignore_errors=True)


def step_ci(head_sha: str, timeout: int) -> bool:
    """④ 等 main 上对应 HEAD 的那次 push CI run 跑完并必须 success (且非全跳过空跑)."""
    print(f"[4/5] 等 CI (head={head_sha[:8]}, event=push) ...")  # noqa: T201
    deadline = time.time() + timeout
    seen: str | None = None
    while time.time() < deadline:
        res = run([
            "gh", "run", "list", "--branch", "main", "--event", "push", "--limit", "10",
            "--json", "databaseId,headSha,status,conclusion,displayTitle",
        ], timeout=60)
        try:
            runs = json.loads(res.stdout or "[]")
        except json.JSONDecodeError:
            runs = []
        match = next((r for r in runs if r.get("headSha") == head_sha), None)
        if match is None:
            time.sleep(10)
            continue
        seen = str(match.get("databaseId"))
        if match.get("status") == "completed":
            if match.get("conclusion") != "success":
                print(f"  run {seen}: {match.get('conclusion')}")  # noqa: T201
                return False
            # P1-20: 核验该 run 非全跳过空跑 (至少有 1 个非 changes job 实际 success)
            view = run(["gh", "run", "view", seen, "--json", "jobs"], timeout=60)
            try:
                jobs = json.loads(view.stdout or "{}").get("jobs") or []
            except json.JSONDecodeError:
                jobs = []
            ran_non_changes = [
                j for j in jobs
                if j.get("name") != "changes" and j.get("conclusion") == "success"
            ]
            if jobs and not ran_non_changes:
                print(f"  run {seen}: 除 changes 外全部 skipped (疑似空跑), 拒绝放行", file=sys.stderr)  # noqa: T201
                return False
            print(f"  run {seen}: success (实际通过 {len(ran_non_changes)} 个业务 job)")  # noqa: T201
            return True
        time.sleep(15)
    print(f"  超时 ({timeout}s): CI run={seen} 仍未完成", file=sys.stderr)  # noqa: T201
    return False


def step_visible(version: str, timeout: int) -> bool:
    """⑤ 面板自己的版本检查必须看到新版本 (update.remote_version)."""
    print(f"[5/5] 等线上可见 v{version} ...")  # noqa: T201
    deadline = time.time() + timeout
    while time.time() < deadline:
        probe = (
            "import sys; sys.path.insert(0, 'backend');"
            "from zeroproxy import update; ok, ver, src = update.remote_version();"
            "print(ver if ok else '')"
        )
        res = run([probe_python(), "-c", probe], timeout=90)
        ver = res.stdout.strip()
        if ver == version:
            print(f"  线上版本 = {ver}")  # noqa: T201
            return True
        time.sleep(15)
    print(f"  超时: 线上版本仍不是 {version} (镜像/raw 缓存? 稍后再跑 --no-wait 模式或重试; 探针解释器 {probe_python()})", file=sys.stderr)  # noqa: T201
    return False


def main() -> int:  # noqa: PLR0911
    """Run the release close-out (CLI entry)."""
    parser = argparse.ArgumentParser(description="ZeroProxy 发布收口: 推 main → tag → CI 绿 → 线上可见")
    parser.add_argument("--dry-run", action="store_true", help="只做本地体检, 不推送")
    parser.add_argument("--no-wait", action="store_true", help="推 main + tag 后即返回, 不等 CI / 线上版本")
    parser.add_argument("--timeout", type=int, default=900, help="等待 CI 与线上可见的秒数 (默认 900)")
    args = parser.parse_args()

    version = read_version()
    print(f"目标版本: v{version} ({REPO})")  # noqa: T201
    problems = check_local(version)
    if problems:
        for p in problems:
            print(f"✗ {p}", file=sys.stderr)  # noqa: T201
        return 1
    print("本地体检通过 (工作树干净 / main 分支 / CHANGELOG 对齐 / SHA256SUMS 一致)")  # noqa: T201
    if args.dry_run:
        print("dry-run: 不推送。")  # noqa: T201
        return 0

    if not step_push():
        return 1
    if not step_tag(version):
        return 1
    if not step_assets(version):
        return 1
    if args.no_wait:
        print("已推 main 与 tag 并上传制品; 未等待 CI 与线上可见 (--no-wait)。")  # noqa: T201
        return 0
    head_sha = run(["git", "rev-parse", "HEAD"]).stdout.strip()
    if not step_ci(head_sha, args.timeout):
        print("✗ CI 未绿 —— 这次发布不算完成。", file=sys.stderr)  # noqa: T201
        return 1
    if not step_visible(version, args.timeout):
        print("✗ 线上尚未可见 —— 发布不算完成。", file=sys.stderr)  # noqa: T201
        return 1
    print(f"✓ v{version} 发布完成 (main 已推 / tag 已打 / CI 绿 / 线上可见)")  # noqa: T201
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
