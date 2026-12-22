#!/usr/bin/env python3  # noqa: EXE001, RUF100
"""升面板版本号并重建 SHA256SUMS —— 发布流程的唯一入口。.

为什么要有它: __version__ 是 update.remote_version 的比较基准, 不升版
面板「检查更新」永远显示已是最新; SHA256SUMS 不重建 install.sh /
upgrade.sh 下载后校验就直接中止。过去两次推送都漏了一样, 所以把
「改版本号 + 重建清单」绑成一条命令。

用法:
    python3 scripts/bump_version.py patch   # 3.5.1 -> 3.5.2
    python3 scripts/bump_version.py minor   # 3.5.1 -> 3.6.0
    python3 scripts/bump_version.py major   # 3.5.1 -> 4.0.0
    python3 scripts/bump_version.py 3.7.0   # 指定版本.
.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INIT = ROOT / "backend" / "zeroproxy" / "__init__.py"


def main() -> int:  # noqa: D401, RUF100
    """main。."""  # noqa: D401
    if len(sys.argv) != 2:  # noqa: PLR2004
        print(__doc__, file=sys.stderr)  # noqa: T201
        return 2
    arg = sys.argv[1]
    text = INIT.read_text(encoding="utf-8")
    m = re.search(r'^__version__ = "(\d+)\.(\d+)\.(\d+)"$', text, re.M)  # noqa: FURB167
    if not m:
        msg = f"{INIT} 里找不到 __version__"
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
    INIT.write_text(text[: m.start()] + f'__version__ = "{new}"' + text[m.end():], encoding="utf-8")
    subprocess.run(["bash", str(ROOT / "scripts" / "gen_sha256sums.sh")], check=True)  # noqa: S603, S607
    print(f"__version__ -> {new}; SHA256SUMS 已重建。提交时记得把两者一起带上。")  # noqa: T201
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
