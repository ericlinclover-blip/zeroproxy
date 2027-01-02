"""内核钉版来源守卫：install.sh 与 CI 必须使用同一固定版本."""

from __future__ import annotations

import re
from pathlib import Path


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _pin(text: str, name: str) -> str:
    match = re.search(rf'{name}="\$\{{{name}:-([^}}]+)\}}"', text, re.MULTILINE)
    assert match is not None, f"install.sh 缺少 {name} 钉版"  # noqa: S101
    return match.group(1)


def test_install_defaults_use_pinned_kernels() -> None:
    """安装脚本默认钉版，显式 latest 仍可由调用方选择."""
    text = (_repo_root() / "install.sh").read_text(encoding="utf-8")
    assert re.search(r'^XRAY_VERSION="\$\{XRAY_VERSION:-\$XRAY_PINNED\}"', text, re.MULTILINE)  # noqa: S101
    assert re.search(r'^HYSTERIA_VERSION="\$\{HYSTERIA_VERSION:-\$HYSTERIA_PINNED\}"', text, re.MULTILINE)  # noqa: S101
    assert _pin(text, "XRAY_PINNED")  # noqa: S101
    assert _pin(text, "HYSTERIA_PINNED")  # noqa: S101
    assert 'HY_DOWNLOAD_REL="releases/latest/download"' in text  # noqa: S101
    assert 'HY_DOWNLOAD_REL="releases/download/app/v${HYSTERIA_VERSION}"' in text  # noqa: S101


def test_ci_reads_pins_from_install_script() -> None:
    """CI 不再独立使用 releases/latest，避免安装与验收版本漂移."""
    workflow = (_repo_root() / ".github/workflows/check.yml").read_text(encoding="utf-8")
    assert "releases/latest/download/Xray-linux-64.zip" not in workflow  # noqa: S101
    assert "releases/latest/download/hysteria-linux-amd64" not in workflow  # noqa: S101
    assert "XRAY_PINNED" in workflow  # noqa: S101
    assert "HYSTERIA_PINNED" in workflow  # noqa: S101
    assert "releases/download/v${XRAY_VERSION}/Xray-linux-64.zip" in workflow  # noqa: S101
    assert "releases/download/app/v${HYSTERIA_VERSION}/hysteria-linux-amd64" in workflow  # noqa: S101
