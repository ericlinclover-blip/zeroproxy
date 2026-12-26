"""Wave 2-B 运维脚本与 CI 门禁 (P1-14 ~ P1-20) 回归测试。."""
from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_p1_14_install_ssh_guard_is_fail_closed() -> None:
    """install.sh 独立会话守卫取不到 SHA256SUMS 时必须保持 ZP_SELF_OK=0 (fail-closed)。."""
    text = (REPO_ROOT / "install.sh").read_text(encoding="utf-8")
    start = text.index('ZP_SELF="/tmp/zp-install-$$.sh"')
    end = text.index("# --- /ZP_SESSION_GUARD ---", start)
    guard = text[start:end]
    assert "ZP_SELF_OK=0" in guard  # noqa: S101
    assert "fail-closed" in guard  # noqa: S101
    assert "releases/latest" in guard  # noqa: S101
    # else 分支不得再置 ZP_SELF_OK=1
    else_block = guard.split("    else\n", 1)[1].split("    fi\n", 1)[0]
    assert "ZP_SELF_OK=1" not in else_block  # noqa: S101


def test_p1_15_p1_16_upgrade_no_restart_and_mutated_guard() -> None:
    """upgrade.sh 必须支持 ZP_NO_RESTART=1 正常收口, 且 MUTATED=0 时下载/校验失败不触发 rollback。."""
    text = (REPO_ROOT / "upgrade.sh").read_text(encoding="utf-8")
    assert "MUTATED=0" in text  # noqa: S101
    assert "MUTATED=1" in text  # noqa: S101
    assert 'if [ "${MUTATED:-0}" = "1" ]; then\n    rollback' in text  # noqa: S101
    step7 = text.split("# ---------- 7. 重启面板 ----------", 1)[1]
    no_restart_seg = step7.split('if [ "$ZP_NO_RESTART" = "1" ]; then', 1)[1].split("\nelse\n", 1)[0]
    assert "PANEL_READY=1" in no_restart_seg  # noqa: S101


def test_p1_17_uninstall_path_guard_and_argv_python() -> None:
    """uninstall.sh 拒绝危险路径且用 sys.argv[1] 传 state.json 给 Python。."""
    text = (REPO_ROOT / "uninstall.sh").read_text(encoding="utf-8")
    assert "sys.argv[1]" in text  # noqa: S101
    assert "open('$ZP_HOME" not in text  # noqa: S101
    assert '"/opt"' in text and '"/etc"' in text  # noqa: PT018, S101

    # 抽离路径护栏片段在 bash 里实测拦截 /、/opt、相对路径、..、非 zeroproxy 目录
    guard_start = text.index("# P1-17:")
    guard_end = text.index('ZP_HOME="$_zp_clean"', guard_start) + len('ZP_HOME="$_zp_clean"')
    guard_snippet = text[guard_start:guard_end]
    for bad in ("/", "/opt", "/etc", "relative/zeroproxy", "/opt/../etc/zeroproxy", "/var/random-dir"):
        proc = subprocess.run(  # noqa: S603
            ["/bin/bash", "-c", f'set -Eeuo pipefail\nZP_HOME="$1"\n{guard_snippet}\n', "_", bad],
            capture_output=True, text=True, check=False,
        )
        assert proc.returncode != 0, f"应拒绝危险路径 {bad}"  # noqa: S101
    good_proc = subprocess.run(  # noqa: S603
        ["/bin/bash", "-c", f'set -Eeuo pipefail\nZP_HOME="$1"\n{guard_snippet}\necho "$ZP_HOME"\n', "_", "/opt/zeroproxy/"],
        capture_output=True, text=True, check=False,
    )
    assert good_proc.returncode == 0 and good_proc.stdout.strip() == "/opt/zeroproxy"  # noqa: PT018, S101


def test_p1_18_p1_19_p1_20_check_yml_hard_gates_and_kernels() -> None:
    """check.yml: push 限 main、drill 硬门禁、python 装齐 4 内核、windows filter 含 share_links/clients。."""
    cfg = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "check.yml").read_text(encoding="utf-8"))
    # YAML 1.1 中 bare `on` 被解析为 bool True
    triggers = cfg.get("on") or cfg.get(True) or {}
    assert triggers["push"]["branches"] == ["main"]  # noqa: S101
    assert "continue-on-error" not in cfg["jobs"]["drill"]  # noqa: S101

    py_steps = cfg["jobs"]["python"]["steps"]
    fetch_step = next(s for s in py_steps if s.get("name") == "Fetch real kernel binaries")
    run_body = fetch_step["run"]
    for env_key in ("ZP_XRAY_BIN=", "ZP_HYSTERIA2_BIN=", "ZP_SINGBOX_BIN=", "ZP_MIHOMO_BIN="):
        assert env_key in run_body  # noqa: S101

    filter_step = next(s for s in cfg["jobs"]["changes"]["steps"] if s.get("id") == "filter")
    filters_yaml = filter_step["with"]["filters"]
    assert "backend/zeroproxy/share_links.py" in filters_yaml  # noqa: S101
    assert "backend/zeroproxy/routes/clients.py" in filters_yaml  # noqa: S101


def test_p1_20_release_step_ci_filters_push_event_and_rejects_all_skipped(monkeypatch: Any) -> None:  # noqa: ANN401
    """release.py step_ci 必须传 --event push 并拒绝除 changes 外全 skipped 的空跑 run。."""
    spec = importlib.util.spec_from_file_location("zp_release", REPO_ROOT / "scripts" / "release.py")
    assert spec is not None and spec.loader is not None  # noqa: PT018, S101
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    seen_cmds: list[list[str]] = []

    class FakeProc:
        def __init__(self, stdout: str) -> None:
            self.returncode = 0
            self.stdout = stdout
            self.stderr = ""

    def fake_run(args: list[str], **_kw: Any) -> FakeProc:  # noqa: ANN401
        seen_cmds.append(args)
        if args[:3] == ["gh", "run", "list"]:
            return FakeProc(json.dumps([{
                "databaseId": 999, "headSha": "deadbeef1234", "status": "completed", "conclusion": "success",
            }]))
        return FakeProc(json.dumps({
            "jobs": [
                {"name": "changes", "conclusion": "success"},
                {"name": "python", "conclusion": "skipped"},
            ],
        }))

    monkeypatch.setattr(mod, "run", fake_run)
    ok = mod.step_ci("deadbeef1234", timeout=30)
    assert ok is False  # noqa: S101
    assert "--event" in seen_cmds[0] and "push" in seen_cmds[0]  # noqa: PT018, S101
