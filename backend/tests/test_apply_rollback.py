"""配置落地失败时，多服务文件与运行配置的回滚回归."""

from __future__ import annotations

import copy
from typing import Any

from zeroproxy import apply, config


def test_restart_failure_restores_all_generated_files_and_old_runtime(home: Any, monkeypatch: Any) -> None:  # noqa: ANN401
    """一次落地涉及多个服务时，失败后不能只恢复其中一份文件."""
    p = config.paths().copy()
    p["nginx_etc"] = str(home / "nginx" / "etc.conf")
    monkeypatch.setattr(apply, "paths", lambda: p)

    state = config.load_state()
    state.update(configured=True, domain="example.com")
    config.save_state(state)
    old_port = state["ports"]["reality"]
    good = {key: copy.deepcopy(state.get(key)) for key in config.RUNTIME_FIELDS}
    config.atomic_write_json(str(home / "data" / "runtime-last-good.json"), good)

    old_files = {
        "xray_config": "old-xray",
        "nginx_home": "old-nginx",
        "hysteria_config": "old-hysteria",
        "wireguard_config": "old-wireguard",
    }
    for key, text in old_files.items():
        path = p[key]
        config.atomic_write_text(path, text)

    desired = copy.deepcopy(state)
    desired["ports"]["reality"] = old_port + 1
    config.save_state(desired)

    monkeypatch.setattr(apply, "ensure_cert_files", lambda *args, **kwargs: (True, "ready"))  # noqa: ARG005
    monkeypatch.setattr(apply, "ensure_reality_settings", lambda *args, **kwargs: (True, "ready"))  # noqa: ARG005

    def fake_generator(path: str) -> Any:  # noqa: ANN401
        """生成一份可辨认的新配置文件."""
        def generate(_state: Any, _timeout: int = 0) -> tuple[bool, str]:  # noqa: ANN401
            """写新文件并返回成功."""
            config.atomic_write_text(path, "new-config")
            return True, "generated"
        return generate

    for name, key in (
        ("gen_xray", "xray_config"),
        ("gen_nginx", "nginx_home"),
        ("gen_hysteria", "hysteria_config"),
        ("gen_wireguard", "wireguard_config"),
    ):
        monkeypatch.setattr(apply, name, fake_generator(p[key]))

    restart_ports: list[int] = []

    def restart(state: Any, timeout: int = 0, changed: Any = None) -> tuple[bool, str]:  # noqa: ANN401, ARG001
        """第一次新服务启动失败，恢复旧服务时成功."""
        restart_ports.append(state["ports"]["reality"])
        if len(restart_ports) == 1:
            return False, "new startup failed"
        return True, "old configuration restored"

    monkeypatch.setattr(apply, "restart_services", restart)
    monkeypatch.setattr(apply, "verify_listeners", lambda *args, **kwargs: (True, "ready"))  # noqa: ARG005

    steps = apply.reapply(desired)

    assert apply.failures(steps)  # noqa: S101
    assert restart_ports == [old_port + 1, old_port]  # noqa: S101
    for key, text in old_files.items():
        with open(p[key], encoding="utf-8") as fh:  # noqa: PTH123
            assert fh.read() == text  # noqa: S101
    after = config.load_state()
    assert after["runtime"]["rollback_state"] == "restored"  # noqa: S101
    assert apply.subscription_state(after)["ports"]["reality"] == old_port  # noqa: S101
