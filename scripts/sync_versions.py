#!/usr/bin/env python3  # noqa: EXE001, RUF100
"""版本锚点单一来源: version.json → 各锚点文件 (--check / --write)..

为什么要有它: 版本号散落在 ≥7 处 (`__version__`、`__mac_app_version__`、
`__windows_app_version__`、Swift appVersion、Cargo/tauri.conf version、SCRIPT_VERSION、
AGENT_VERSION 默认值、README 横幅)。历史上已两次漂移
(v5.1.1、v5.3.11), README 横幅也停在了 v5.4.0 而代码已是 v5.4.3 (2026-12-24 实查);
bump_version.py 此前只管 `__init__.py` 一处。本脚本把「一个来源 → 全部锚点」变成
一条命令, `--check` 供测试与 CI 做防漂移门禁 (backend/tests/test_version_sources.py)。

用法:
    python3 scripts/sync_versions.py --check   # 只校验 (默认), 不一致非 0 退出
    python3 scripts/sync_versions.py --write   # 把 version.json 的值写进各锚点

刻意不并入的锚点 (各自已有独立守卫, 语义也不同):
    * `XRAY_PINNED` (install.sh) —— 跟踪上游 Xray 发布, env 可覆盖, 与面板版本解耦;
    * `PINNED_PERF_VERSION` / `PINNED_CORE_VERSION` / `PINNED_SHA256` (router_client.py)
      —— mihomo / dae 内核钉版与摘要表, 由 verify_asset 做一致性检查;
    * main.go 的 agentVersion —— 设计上只能是 "dev", 构建期注入 (test_devices.py 守卫)。

README 横幅只同步**版本号 token**; 横幅的描述文案由人在发版时撰写 —— `--check`
失败即提醒文案与版本号脱节。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
VERSION_JSON = ROOT / "version.json"

#: 每个锚点: (文件, 带一个捕获组的正则, version.json 键, 人类可读说明)。
#: 定位靠符号名不靠行号 —— 与 docs/FEATURE_MAP.md 的维护规则一致。
ANCHORS: list[tuple[str, str, str, str]] = [
    (
        "backend/zeroproxy/__init__.py",
        r'^__version__ = "([^"]+)"$',
        "panel",
        "面板版本 (update 比较基准)",
    ),
    (
        "backend/zeroproxy/__init__.py",
        r'^__mac_app_version__ = "([^"]+)"$',
        "mac_app",
        "Mac 客户端版本 (面板侧声明)",
    ),
    (
        "backend/zeroproxy/__init__.py",
        r'^__windows_app_version__ = "([^"]+)"$',
        "windows_app",
        "Windows 客户端版本 (面板侧声明)",
    ),
    (
        "backend/zeroproxy/__init__.py",
        r'^__android_app_version__ = "([^"]+)"$',
        "android_app",
        "Android 客户端版本 (面板侧声明)",
    ),
    (
        "android/app/build.gradle.kts",
        r'versionName = "([^"]+)"',
        "android_app",
        "Android 客户端 Gradle 自报",
    ),
    (
        "windows/src-tauri/Cargo.toml",
        r'^version = "([^"]+)"$',
        "windows_app",
        "Windows 客户端 Cargo 自报 (心跳 version 同源)",
    ),
    (
        "windows/src-tauri/tauri.conf.json",
        r'"version": "([^"]+)"',
        "windows_app",
        "Windows 客户端 Tauri 打包版本",
    ),
    (
        "macos/Sources/ZeroProxyMac/Services/ConnectionController.swift",
        r'static let appVersion = "([^"]+)"',
        "mac_app",
        "Mac 客户端 Swift 自报",
    ),
    (
        "backend/zeroproxy/router_client.py",
        r'^SCRIPT_VERSION = "([^"]+)"$',
        "client_script",
        "路由器客户端脚本版本",
    ),
    (
        "backend/zeroproxy/router_client.py",
        r'os\.environ\.get\("ZP_AGENT_VERSION", "([^"]+)"\)',
        "agent",
        "zpcore 版本 (构建注入的默认值)",
    ),
    (
        "README.md",
        r"当前面板版本：\*\*v([0-9]+\.[0-9]+\.[0-9]+)\*\*",  # noqa: RUF001
        "panel",
        "README 版本横幅 (仅版本号; 文案人写)",
    ),
]

_KEYS = ("panel", "mac_app", "windows_app", "android_app", "client_script", "agent")
_SEMVER = re.compile(r"\d+\.\d+\.\d+")


def load_versions() -> dict[str, str]:
    """读取 version.json 并校验形状: 六个键齐全且都是 x.y.z。."""
    data: dict[str, Any] = json.loads(VERSION_JSON.read_text(encoding="utf-8"))
    missing = [key for key in _KEYS if key not in data]
    if missing:
        msg = f"version.json 缺少键: {missing}"
        raise SystemExit(msg)
    for key in _KEYS:
        if not _SEMVER.fullmatch(str(data[key])):
            msg = f"version.json[{key!r}] = {data[key]!r} 不是 x.y.z 形态"
            raise SystemExit(msg)
    return {key: str(data[key]) for key in _KEYS}


def check(*, write: bool = False) -> list[str]:
    """逐锚点比对 version.json; 返回不一致清单, write=True 时顺带写回锚点文件。."""
    versions = load_versions()
    problems: list[str] = []
    cache: dict[str, str] = {}
    for rel, pattern, key, desc in ANCHORS:
        path = ROOT / rel
        text = cache.get(rel)
        if text is None:
            text = path.read_text(encoding="utf-8")
        match = re.search(pattern, text, re.MULTILINE)
        if match is None:
            problems.append(f"{rel}: 找不到锚点 ({desc}; 正则 {pattern})")
            continue
        current = match.group(1)
        want = versions[key]
        if current == want:
            continue
        problems.append(f"{rel}: {desc} = {current}, version.json = {want}")
        if write:
            new_text = text[: match.start(1)] + want + text[match.end(1) :]
            path.write_text(new_text, encoding="utf-8")
            cache[rel] = new_text
    return problems


def main() -> int:
    """main。."""  # noqa: D401
    parser = argparse.ArgumentParser(description="版本锚点单一来源同步/校验")
    parser.add_argument(
        "--check",
        action="store_true",
        help="只校验 (默认行为), 不一致非 0 退出",
    )
    parser.add_argument(
        "--write",
        action="store_true",
        help="把 version.json 的值写进各锚点文件",
    )
    args = parser.parse_args()
    problems = check(write=bool(args.write))
    if args.write:
        # 写入后复核: 仍剩下的才是修不掉的 (如锚点找不到), 写入成功的不再报
        problems = check(write=False)
    if problems:
        for line in problems:
            print(f"  ✗ {line}", file=sys.stderr)  # noqa: T201
        print(  # noqa: T201
            f"{len(problems)} 处不一致 —— 改 version.json 后跑 "
            "python3 scripts/sync_versions.py --write",
            file=sys.stderr,
        )
        return 1
    state = "已写入并复核一致" if args.write else "一致"
    print(f"version.json 与全部 {len(ANCHORS)} 个锚点{state}。")  # noqa: T201
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
