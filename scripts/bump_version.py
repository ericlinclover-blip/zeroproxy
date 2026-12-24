#!/usr/bin/env python3  # noqa: EXE001, RUF100
"""升面板版本号并重建 SHA256SUMS —— 发布流程的唯一入口。.

为什么要有它: __version__ 是 update.remote_version 的比较基准, 不升版
面板「检查更新」永远显示已是最新; SHA256SUMS 不重建 install.sh /
upgrade.sh 下载后校验就直接中止。过去两次推送都漏了一样, 所以把
「改版本号 + 重建清单」绑成一条命令。

版本单一来源 (2026-12-24 起): version.json 是全部版本锚点的唯一来源。
本命令 = 改 version.json 的 panel → sync_versions.py --write 同步全部锚点
(__init__.py 两处 / Swift appVersion / SCRIPT_VERSION / AGENT_VERSION 默认值 /
README 横幅版本号) → 重建 SHA256SUMS。防漂移门禁见
backend/tests/test_version_sources.py。

单独改 Mac / 路由器客户端 / zpcore 版本 (不动面板版本): 直接编辑
version.json 对应键 → python3 scripts/sync_versions.py --write。

用法:
    python3 scripts/bump_version.py patch   # 3.5.1 -> 3.5.2
    python3 scripts/bump_version.py minor   # 3.5.1 -> 3.6.0
    python3 scripts/bump_version.py major   # 3.5.1 -> 4.0.0
    python3 scripts/bump_version.py 3.7.0   # 指定版本.
.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERSION_JSON = ROOT / "version.json"


def main() -> int:  # noqa: D401, RUF100
    """main。."""  # noqa: D401
    if len(sys.argv) != 2:  # noqa: PLR2004
        print(__doc__, file=sys.stderr)  # noqa: T201
        return 2
    arg = sys.argv[1]
    data = json.loads(VERSION_JSON.read_text(encoding="utf-8"))
    m = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", str(data.get("panel", "")))
    if m is None:
        msg = f"version.json 的 panel 不是 x.y.z 形态: {data.get('panel')!r}"
        raise SystemExit(msg)
    major, minor, patch = (int(g) for g in m.groups())
    if arg == "patch":
        patch += 1
    elif arg == "minor":
        minor, patch = minor + 1, 0
    elif arg == "major":
        major, minor, patch = major + 1, 0, 0
    elif re.fullmatch(r"\d+\.\d+\.\d+", arg):
        major, minor, patch = (int(g) for g in arg.split("."))
    else:
        msg = f"未知参数: {arg} (patch | minor | major | x.y.z)"
        raise SystemExit(msg)
    new = f"{major}.{minor}.{patch}"
    data["panel"] = new
    VERSION_JSON.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    # 同步全部锚点 (__init__.py 两处 / Swift / SCRIPT_VERSION / AGENT_VERSION / README 横幅版本号)
    sync_cmd = [sys.executable, str(ROOT / "scripts" / "sync_versions.py"), "--write"]
    try:
        subprocess.run(sync_cmd, check=True)  # noqa: S603
        subprocess.run(["bash", str(ROOT / "scripts" / "gen_sha256sums.sh")], check=True)  # noqa: S603, S607
    except subprocess.CalledProcessError as exc:
        print(  # noqa: T201
            f"version.json 已改为 {new}, 但锚点同步 / 清单重建没走完 (exit {exc.returncode}): "
            "修好后重跑 python3 scripts/sync_versions.py --write && bash scripts/gen_sha256sums.sh",
            file=sys.stderr,
        )
        raise SystemExit(exc.returncode) from exc
    print(f"panel version -> {new}; version.json / 全部锚点 / SHA256SUMS 已更新。提交时记得一起带上; README 横幅文案与 CHANGELOG 条目由人撰写。")  # noqa: T201
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
