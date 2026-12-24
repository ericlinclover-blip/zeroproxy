"""The connection field checks one route and preserves evidence boundaries.."""  # noqa: CPY001, INP001.
from zeroproxy import config, routes, services  # noqa: I001
from typing import Any


def test_field_check_only_starts_selected_client(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_field_check_only_starts_selected_client。."""
    calls = []
    def check(state: Any, node: Any) -> Any:  # noqa: ANN401, ARG001
        """check。."""
        calls.append(node)
        return {"node": node, "ok": True, "kind": "deep", "ms": 12, "detail": "round trip"}
    monkeypatch.setattr(services, "deep_probe_node", check)
    monkeypatch.setattr(services, "probe_all", lambda *a, **k: (_ for _ in ()).throw(AssertionError("all routes")))  # noqa: ARG005
    for node in ("vless-reality", "trojan"):
        body = client.get(f"/api/probe?deep=1&node={node}&force=1").json()
        assert body["scope"] == node  # noqa: S101
        assert [p["node"] for p in body["nodes"]] == [node]  # noqa: S101
        assert body["checked_at"] and body["chain_revision"]  # noqa: PT018, S101
        assert body["nodes"][0]["scope"] == "panel-protocol"  # noqa: S101
        assert body["nodes"][0]["address_family"] == ("IPv4" if node == "vless-reality" else None)  # noqa: S101
    assert calls == ["vless-reality", "trojan"]  # noqa: S101


def test_field_check_rejects_unknown_node_and_requires_login(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_field_check_rejects_unknown_node_and_requires_login。."""
    monkeypatch.setattr(services, "probe_node", lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not run")))  # noqa: ARG005
    assert client.get("/api/probe?node=missing").status_code == 404  # noqa: PLR2004, S101
    client.cookies.clear()
    assert client.get("/api/probe?node=vless-reality").status_code == 401  # noqa: PLR2004, S101


def test_field_udp_check_does_not_claim_deep_proof(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """无 hysteria 二进制时 hysteria2 的 deep=1 退回浅探测: UDP 结果不得冒充深度证明。."""
    monkeypatch.setattr(services, "bin_path", lambda name: None)  # noqa: ARG005
    body = client.get("/api/probe?node=hysteria2&deep=1&force=1").json()
    assert body["nodes"][0]["kind"] == "udp"  # noqa: S101
    assert body["nodes"][0]["scope"] == "server-listener"  # noqa: S101
    assert body["nodes"][0]["address_family"] is None  # noqa: S101


def test_field_hysteria2_deep_check_claims_panel_protocol(client: Any, configured: Any, monkeypatch: Any, tmp_path: Any) -> Any:  # noqa: ANN401, ARG001
    """有 hysteria 二进制时 hysteria2 的 deep=1 走 `hysteria ping`: 深度结果 + panel-protocol。."""
    stub = tmp_path / "fake-hysteria"
    stub.write_text(
        "#!/bin/sh\n"
        "echo '{\"level\":\"info\",\"msg\":\"ping mode\"}'\n"
        "echo '{\"level\":\"info\",\"msg\":\"connected\",\"time\":1.0,\"time\":\"45.5ms\"}'\n",
    )
    stub.chmod(0o755)
    monkeypatch.setenv("ZP_HYSTERIA2_BIN", str(stub))
    body = client.get("/api/probe?node=hysteria2&deep=1&force=1").json()
    assert body["nodes"][0]["kind"] == "deep"  # noqa: S101
    assert body["nodes"][0]["ok"] is True  # noqa: S101
    assert body["nodes"][0]["ms"] == 45.5  # noqa: PLR2004, S101
    assert body["nodes"][0]["scope"] == "panel-protocol"  # noqa: S101


def test_field_missing_core_remains_unknown(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_field_missing_core_remains_unknown。."""
    monkeypatch.setattr(services, "bin_path", lambda name: None)  # noqa: ARG005
    body = client.get("/api/probe?node=vless-reality&deep=1&force=1").json()
    assert body["nodes"][0]["ok"] is None  # noqa: S101
    assert "不可用" in body["nodes"][0]["detail"]  # noqa: S101


def test_field_drops_result_when_config_changes_during_probe(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_field_drops_result_when_config_changes_during_probe。."""
    def check(state: Any, node: Any) -> Any:  # noqa: ANN401, ARG001
        """check。."""
        with config.locked():
            current = config.load_state()
            current["ports"]["reality"] += 1
            config.save_state(current)
        return {"node": node, "ok": True, "kind": "deep"}
    monkeypatch.setattr(services, "deep_probe_node", check)
    response = client.get("/api/probe?node=vless-reality&deep=1&force=1")
    assert response.status_code == 409  # noqa: PLR2004, S101
    assert "配置已变化" in response.json()["error"]  # noqa: S101


def test_field_cache_does_not_cross_credentials_changed_in_same_second(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_field_cache_does_not_cross_credentials_changed_in_same_second。."""
    calls = []
    monkeypatch.setattr(services, "deep_probe_node", lambda state, node: calls.append(node) or {"node":node,"ok":True,"kind":"deep"})  # noqa: ARG005
    routes._PROBE_CACHE.clear()  # noqa: SLF001
    assert client.get("/api/probe?node=vless-reality&deep=1").status_code == 200  # noqa: PLR2004, S101
    with config.locked():
        state = config.load_state()
        state["uuid"] = "11111111-1111-1111-1111-111111111111"
        config.save_state(state)
    assert client.get("/api/probe?node=vless-reality&deep=1").status_code == 200  # noqa: PLR2004, S101
    assert len(calls) == 2  # noqa: PLR2004, S101


def test_field_probe_all_deep_survives_hysteria2_exception(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """probe_all 深路径的 hysteria2 体检抛异常 (二进制存在但不可执行) 时退异常条目, 不炸整个接口。."""
    monkeypatch.setattr(services, "is_prod", lambda: True)
    monkeypatch.setattr(services, "bin_path", lambda name: "/fake/xray" if name == "xray" else None)
    monkeypatch.setattr(services, "deep_probe_all", lambda state, timeout: [])  # noqa: ARG005

    def boom(state: Any, node: Any, timeout: Any) -> Any:  # noqa: ANN401, ARG001
        """boom。."""
        raise PermissionError("fake: 二进制不可执行")  # noqa: TRY003, EM101

    monkeypatch.setattr(services, "deep_probe_node", boom)
    monkeypatch.setattr(services, "tcp_connect_ms", lambda host, port, timeout: (True, 1.0, "stub"))  # noqa: ARG005
    result = services.probe_all(config.load_state(), timeout=1.0, deep=True)
    hy = [r for r in result["nodes"] if r["node"] == "hysteria2"]
    assert len(hy) == 1  # noqa: S101
    assert hy[0]["ok"] is False  # noqa: S101
    assert "深度体检异常" in hy[0]["detail"]  # noqa: S101
