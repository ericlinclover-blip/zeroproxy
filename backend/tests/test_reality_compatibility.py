"""Subscription handshake compatibility with the pinned router core.."""  # noqa: CPY001, INP001.
import pytest  # noqa: I001

from zeroproxy import config, share_links
from typing import Any


@pytest.mark.parametrize("node", ["vless-reality", "vless-xhttp", "chain-hybrid-test"])
def test_mihomo_reality_hybrid_key_share_default_and_legacy_override(configured: Any, node: Any) -> Any:  # noqa: ANN401, ARG001
    """test_mihomo_reality_hybrid_key_share_default_and_legacy_override。."""
    state = config.load_state()
    state.setdefault("chain", {}).setdefault("entries", []).append({
        "id": "hybrid-test", "host": "198.51.100.1", "port": 8447,
        "uuid": state["uuid"], "local_port": 8446, "sni": "exit.example.com",
        "pbk": state["reality"]["public_key"], "sid": state["reality"]["short_id"],
        "enabled": True, "label": "compatibility test",
    })
    proxy = share_links._clash_proxy(state, node)  # noqa: SLF001
    assert proxy["reality-opts"].get("support-x25519mlkem768") is True  # noqa: S101
    expected_flow = "xtls-rprx-vision" if node == "vless-reality" else ""
    assert proxy.get("flow", "") == expected_flow  # noqa: S101
    state["reality"]["support_x25519mlkem768"] = False
    proxy = share_links._clash_proxy(state, node)  # noqa: SLF001
    assert proxy["reality-opts"]["support-x25519mlkem768"] is False  # noqa: S101


def test_non_reality_nodes_do_not_receive_reality_options(configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_non_reality_nodes_do_not_receive_reality_options。."""
    state = config.load_state()
    for node in ["vless-ws", "trojan", "hysteria2"]:
        assert "reality-opts" not in share_links._clash_proxy(state, node)  # noqa: S101, SLF001


def test_legacy_state_migrates_handshake_option_and_changes_device_revision(configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_legacy_state_migrates_handshake_option_and_changes_device_revision。."""
    from zeroproxy import devices  # noqa: PLC0415

    legacy = config.load_state()
    legacy["reality"].pop("support_x25519mlkem768", None)
    old_rev = devices.config_rev(legacy)
    config.save_state(legacy)
    migrated = config.load_state()
    assert migrated["reality"].get("support_x25519mlkem768") is True  # noqa: S101
    assert devices.config_rev(migrated) != old_rev  # noqa: S101
    migrated["reality"]["support_x25519mlkem768"] = False
    config.save_state(migrated)
    assert config.load_state()["reality"]["support_x25519mlkem768"] is False  # noqa: S101
