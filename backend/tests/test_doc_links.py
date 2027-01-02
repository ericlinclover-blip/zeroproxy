"""现行文档相对链接守卫：归档移动后不能留下失效链接."""

from __future__ import annotations

import re
from pathlib import Path


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _missing_links(path: Path) -> list[str]:
    missing: list[str] = []
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        for target in re.findall(r"\[[^\]]*\]\(([^)]+)\)", line):
            clean = target.split("#", 1)[0]
            if not clean or clean.startswith(("http://", "https://", "mailto:", "#")):
                continue
            if not (path.parent / clean).resolve().exists():
                missing.append(f"{path.relative_to(_repo_root())}:{line_no} -> {target}")
    return missing


def test_current_documentation_links_exist() -> None:
    """README、功能地图、CHANGELOG 和索引的相对链接必须可解析."""
    root = _repo_root()
    files = [root / "README.md", root / "docs/FEATURE_MAP.md", root / "docs/CHANGELOG.md", root / "docs/INDEX.md"]
    missing = [item for path in files for item in _missing_links(path)]
    assert not missing, "失效文档链接: " + "; ".join(missing)  # noqa: S101
