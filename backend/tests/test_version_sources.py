"""版本锚点单一来源守卫: version.json ↔ 各锚点文件必须一致..

为什么在既有守卫之外还要这一条: 既有守卫各管一角 —— CHANGELOG↔__version__
(test_devices.py 的 test_panel_version_is_bumped_when_the_changelog_says_so)、
Swift↔__mac_app_version__ (test_mac_client.py 的
test_mac_client_self_reported_version_matches_panel)、zpcore 注入
(test_devices.py 的 test_zpcore_version_number_has_exactly_one_source) ——
但 README 横幅、SCRIPT_VERSION、AGENT_VERSION 默认值此前无守卫, README 横幅
已实际漂移过一次 (v5.4.0 vs 代码 5.4.3, 2026-12-24 实查)。
sync_versions.check() 一次覆盖全部锚点; 本测试让 CI 在漂移当场红。
"""
from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any


def _load_sync_module() -> Any:  # noqa: ANN401
    """按路径加载 scripts/sync_versions.py (scripts 不是包, 不能 import)。."""
    from zeroproxy import router_client  # noqa: PLC0415

    repo = Path(router_client.__file__).resolve().parents[2]
    script = repo / "scripts" / "sync_versions.py"
    spec = importlib.util.spec_from_file_location("sync_versions", str(script))
    assert spec is not None  # noqa: S101
    assert spec.loader is not None  # noqa: S101
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_version_json_has_the_six_keys_in_semver_form() -> None:
    """version.json 形状: panel/mac_app/windows_app/android_app/client_script/agent 六键齐全且都是 x.y.z。."""
    module = _load_sync_module()
    versions = module.load_versions()
    assert set(versions) == {"panel", "mac_app", "windows_app", "android_app", "client_script", "agent"}  # noqa: S101


def test_every_version_anchor_matches_version_json() -> None:
    """全部锚点 (__init__.py×3 / Swift / Cargo.toml / tauri.conf.json / SCRIPT_VERSION / AGENT_VERSION / README 横幅) 一致。."""
    module = _load_sync_module()
    problems = module.check(write=False)
    assert problems == [], "version.json 与锚点漂移: " + "; ".join(problems)  # noqa: S101
