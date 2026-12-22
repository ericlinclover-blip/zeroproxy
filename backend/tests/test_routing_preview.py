import pytest  # noqa: D100, I001

from zeroproxy import share_links as links
from typing import Any


def preview(client: Any, *targets, **options) -> Any:  # noqa: ANN002, ANN003, ANN401
    """preview。."""
    response = client.post("/api/routing/preview", json={"targets": targets, **options})
    assert response.status_code == 200, response.text  # noqa: PLR2004, S101
    return response.json()


def test_batch_preview_keeps_the_saved_template_and_reports_unknown_rules(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_batch_preview_keeps_the_saved_template_and_reports_unknown_rules。."""
    initial = client.get("/api/dashboard").json()
    result = preview(client, "ChatGPT.com", "192.168.1.9", "bad domain", tpl="direct")
    ai, local, invalid = result["rows"]
    assert (result["current"], result["candidate"]) == ("smart", "direct")  # noqa: S101
    assert ai["current"]["group"] == links.G_AI  # noqa: S101
    assert ai["current"]["certainty"] == "estimated"  # noqa: S101
    assert "GEOSITE,category-ads-all" in ai["current"]["unresolved_rules"]  # noqa: S101
    assert ai["candidate"]["action"] == "direct"  # noqa: S101
    assert ai["candidate"]["matched_rule"] == "MATCH"  # noqa: S101
    assert local["current"]["action"] == "direct"  # noqa: S101
    assert invalid["error"]  # noqa: S101
    after = client.get("/api/dashboard").json()
    assert after["settings_revision"] == initial["settings_revision"]  # noqa: S101
    assert after["routing"]["template"] == "smart"  # noqa: S101


def test_router_management_rule_and_geo_degradation_follow_selected_scope(client: Any, configured: Any) -> Any:  # noqa: ANN401
    """test_router_management_rule_and_geo_degradation_follow_selected_scope。."""
    host = configured["domain"]
    standard = preview(client, host, "chatgpt.com", scope="clash")["rows"]
    router = preview(client, host, "chatgpt.com", scope="router-lite")["rows"]
    assert standard[0]["current"]["group"] != "DIRECT"  # noqa: S101
    assert router[0]["current"]["group"] == "DIRECT"  # noqa: S101
    assert router[0]["current"]["rule_index"] == 1  # noqa: S101
    assert router[0]["current"]["reason"] == "路由器面板管理地址直连"  # noqa: S101
    assert router[1]["current"]["group"] == standard[1]["current"]["group"]  # noqa: S101
    assert router[1]["current"]["certainty"] == "rule"  # noqa: S101


def test_singbox_preview_uses_generated_order_for_block_and_local_rules(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_singbox_preview_uses_generated_order_for_block_and_local_rules。."""
    response = client.post("/api/settings", json={"custom_rules": {"block": ["2001:db8::/32"]}})
    assert response.status_code == 200  # noqa: PLR2004, S101
    result = preview(client, "2001:db8::5", "192.168.1.9", "chatgpt.com", scope="singbox")["rows"]
    assert [row["current"]["backend"] for row in result] == ["sing-box"] * 3  # noqa: S101
    assert result[0]["current"]["action"] == "reject"  # noqa: S101
    assert result[0]["current"]["matched_rule"] == "ip_cidr:2001:db8::/32"  # noqa: S101
    assert result[1]["current"]["action"] == "direct"  # noqa: S101
    assert result[1]["current"]["matched_rule"] == "ip_is_private"  # noqa: S101
    assert result[2]["current"]["group"] == links.G_AI  # noqa: S101
    assert "rule-set:ads" in result[2]["current"]["unresolved_rules"]  # noqa: S101


@pytest.mark.parametrize("scope", ["clash", "router", "router-lite", "singbox"])
def test_rule_draft_replaces_saved_rules_only_in_candidate(client: Any, configured: Any, scope: Any) -> Any:  # noqa: ANN401, ARG001
    """test_rule_draft_replaces_saved_rules_only_in_candidate。."""
    from zeroproxy import config  # noqa: PLC0415

    assert client.post("/api/settings", json={"custom_rules": {"block": ["old.example.com"]}}).status_code == 200  # noqa: PLR2004, S101
    before = config.load_state()["routing"]
    result = preview(client, "old.example.com", "chatgpt.com", scope=scope,
                     custom_rules={"block": ["CHATGPT.COM"], "direct": ["chatgpt.com"]})
    removed, added = result["rows"]
    assert result["current"] == result["candidate"] == "smart"  # noqa: S101
    assert result["rules_changed"]  # noqa: S101
    assert removed["current"]["action"] == "reject"  # noqa: S101
    assert removed["candidate"]["action"] != "reject"  # noqa: S101
    assert added["current"]["group"] == links.G_AI  # noqa: S101
    assert added["candidate"]["action"] == "reject"  # noqa: S101
    assert config.load_state()["routing"] == before  # noqa: S101
    assert preview(client, "old.example.com", scope=scope, custom_rules={})["rules_changed"]  # noqa: S101
    assert not preview(client, "old.example.com", scope=scope,  # noqa: S101
                       custom_rules={"block": ["OLD.EXAMPLE.COM"]})["rules_changed"]


@pytest.mark.parametrize("payload", [
    {"targets": ["example.com"] * 13},
    {"targets": ["example.com"], "tpl": "unknown"},
    {"targets": ["example.com"], "scope": "unknown"},
    {"targets": ["example.com"], "custom_rules": {"unknown": ["example.com"]}},
    {"targets": ["example.com"], "custom_rules": {"block": ["bad domain"]}},
    {"targets": ["example.com"], "custom_rules": {"block": ["example.com"] * 2049}},
])
def test_rejects_invalid_batch_options(client: Any, configured: Any, payload: Any) -> Any:  # noqa: ANN401, ARG001
    """test_rejects_invalid_batch_options。."""
    assert client.post("/api/routing/preview", json=payload).status_code == 400  # noqa: PLR2004, S101


def test_preview_requires_sign_in(client: Any) -> Any:  # noqa: ANN401
    """test_preview_requires_sign_in。."""
    assert client.post("/api/routing/preview", json={"targets": ["example.com"]}).status_code == 401  # noqa: PLR2004, S101


def test_basic_protection_and_allowlist_preserve_the_geo_data_preference(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_basic_protection_and_allowlist_preserve_the_geo_data_preference。."""
    from zeroproxy import config  # noqa: PLC0415

    initial = config.load_state()["geodata"]
    response = client.post("/api/settings", json={
        "block_tracking": not initial["block_tracking"], "ad_allowlist": ["ads.example.com"],
    })
    assert response.status_code == 200  # noqa: PLR2004, S101
    updated = config.load_state()["geodata"]
    assert updated["enabled"] == initial["enabled"]  # noqa: S101
    assert updated.get("user_set") == initial.get("user_set")  # noqa: S101
    assert updated["ad_allowlist"] == ["ads.example.com"]  # noqa: S101
