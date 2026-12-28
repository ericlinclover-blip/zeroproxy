"""出口模式: 主力节点保持入口身份, 客户端可随时切回入口网络。."""
from __future__ import annotations  # noqa: I001
from typing import Any

import base64
import json
from urllib.parse import unquote

import yaml
from test_chain import _add_entry

from zeroproxy import config, dae_config, hysteria_config, share_links, xray_config


def test_default_out_does_not_rewrite_main_inbounds(client: Any, configured: Any, monkeypatch: Any) -> None:  # noqa: ANN401, ARG001
    """设为默认出口后, 主力入站与 Hy2 仍从本机出网。."""
    entry = _add_entry(client, monkeypatch, label="美国")
    body = client.post(f"/api/chain/entries/{entry['id']}", json={"default_out": True}).json()
    assert next(e for e in body["chain"]["entries"] if e["id"] == entry["id"])["default_out"] is True  # noqa: S101
    cfg = xray_config.build_xray_config(config.load_state())
    main_reroute = [
        r for r in cfg["routing"]["rules"]
        if set(r.get("inboundTag") or []) & {"vless-reality", "vless-xhttp", "vless-ws", "trojan"}
        and str(r.get("outboundTag") or "").startswith("chain-out-")
    ]
    assert main_reroute == []  # noqa: S101
    assert not any(i.get("tag") == "chain-hy-in" for i in cfg["inbounds"])  # noqa: S101
    assert "127.0.0.1:39880" not in hysteria_config.build_hysteria_config(config.load_state())  # noqa: S101
    chain_rule = next(
        r for r in cfg["routing"]["rules"]
        if r.get("inboundTag") == [f"chain-{entry['id']}"]
    )
    assert chain_rule["outboundTag"] == f"chain-out-{entry['id']}"  # noqa: S101


def test_auto_pool_excludes_chain_nodes_and_exit_modes_change_default_path(
    client: Any, configured: Any, monkeypatch: Any,  # noqa: ANN401, ARG001
) -> None:
    """自动选择只含入口节点; 出口模式改变默认路径, 链式节点仍可手选。."""
    entry = _add_entry(client, monkeypatch, label="香港")
    client.post(f"/api/chain/entries/{entry['id']}", json={"default_out": True})
    state = config.load_state()
    clash = yaml.safe_load(share_links.clash_profile(state))
    groups = {g["name"]: g for g in clash["proxy-groups"]}
    auto = groups[share_links.G_AUTO]["proxies"]
    assert auto  # noqa: S101
    assert all("链式" not in name for name in auto)  # noqa: S101
    assert groups[share_links.G_SELECT]["proxies"][0] == share_links.chain_node_name(entry)  # noqa: S101

    entry_clash = yaml.safe_load(share_links.clash_profile(state, exit_mode="entry"))
    entry_groups = {g["name"]: g for g in entry_clash["proxy-groups"]}
    # 入口模式下默认走「🚪 入口服务器」, 但保留链式节点在「🌍 落地节点」中, 无需换订阅随时切回链式
    # 且绝不能把 G_SELECT 放回 G_LANDING (G_SELECT 已含 G_LANDING, 双向引用会成环)
    assert entry_groups[share_links.G_LANDING]["proxies"][0] == share_links.G_ENTRY  # noqa: S101
    assert share_links.chain_node_name(entry) in entry_groups[share_links.G_LANDING]["proxies"]  # noqa: S101
    assert share_links.G_SELECT not in entry_groups[share_links.G_LANDING]["proxies"]  # noqa: S101
    assert entry_groups[share_links.G_SELECT]["proxies"][0] == share_links.G_ENTRY  # noqa: S101
    assert entry_groups[share_links.G_STREAMING]["proxies"][0] == share_links.G_ENTRY  # noqa: S101
    assert all("链式" not in n for n in entry_groups[share_links.G_ENTRY]["proxies"])  # noqa: S101

    smart_clash = yaml.safe_load(share_links.clash_profile(state, exit_mode="smart"))
    smart_groups = {g["name"]: g for g in smart_clash["proxy-groups"]}
    assert smart_groups[share_links.G_SELECT]["proxies"][0] == share_links.G_ENTRY  # noqa: S101
    assert smart_groups[share_links.G_LANDING]["proxies"][0] == share_links.chain_node_name(entry)  # noqa: S101
    assert share_links.G_ENTRY in smart_groups[share_links.G_LANDING]["proxies"]  # noqa: S101

    raw = base64.b64decode(share_links.subscription_b64(state, "landing")).decode()
    first = unquote(raw.splitlines()[0])
    assert "链式" in first or share_links.chain_node_name(entry) in first  # noqa: S101

    sb = json.loads(share_links.singbox_profile(state, "smart", next_gen=True, exit_mode="entry"))
    auto_out = next(o for o in sb["outbounds"] if o.get("tag") == share_links.G_AUTO)
    assert all("链式" not in tag for tag in auto_out["outbounds"])  # noqa: S101
    entry_out = next(o for o in sb["outbounds"] if o.get("tag") == share_links.G_ENTRY)
    assert all("链式" not in tag for tag in entry_out["outbounds"])  # noqa: S101
    landing = next(o for o in sb["outbounds"] if o.get("tag") == share_links.G_LANDING)
    assert landing["default"] == share_links.G_ENTRY  # noqa: S101
    assert share_links.chain_node_name(entry) in landing["outbounds"]  # noqa: S101
    assert share_links.G_SELECT not in landing["outbounds"]  # noqa: S101


def _assert_no_group_cycle(graph: dict[str, list[str]]) -> None:
    """DFS 检测代理策略组图绝对无环 (sing-box 1.14+ 静态环检测会 FATAL 拒启)。."""
    visiting: set[str] = set()
    visited: set[str] = set()

    def dfs(node: str, trail: list[str]) -> None:
        if node in visited:
            return
        if node in visiting:
            msg = f"circular outbound dependency: {' -> '.join([*trail, node])}"
            raise AssertionError(msg)
        visiting.add(node)
        for nxt in graph.get(node, ()):
            if nxt in graph:
                dfs(nxt, [*trail, node])
        visiting.remove(node)
        visited.add(node)

    for key in graph:
        dfs(key, [])


def test_chained_profiles_have_no_circular_outbound_dependency_and_pass_singbox_check(
    client: Any, configured: Any, monkeypatch: Any, tmp_path: Any,  # noqa: ANN401, ARG001
) -> None:
    """链式启用后, 全部分流模板与出口组合在 Clash / sing-box 均无策略组循环依赖, 且通过真实 sing-box check。."""
    import shutil  # noqa: PLC0415
    import subprocess  # noqa: PLC0415
    from pathlib import Path  # noqa: PLC0415

    entry = _add_entry(client, monkeypatch, label="美国落地")
    client.post(f"/api/chain/entries/{entry['id']}", json={"default_out": True})
    state = config.load_state()

    repo_root = Path(__file__).resolve().parents[2]
    sb_candidates = sorted((repo_root / "macos/.cache").glob("sing-box-*"))
    sb_bin = next((str(p) for p in sb_candidates if p.is_file() and p.stat().st_mode & 0o111), None) or shutil.which("sing-box")

    for tpl in ("smart", "precision", "global", "direct"):
        for ex in (None, "entry", "smart", "landing"):
            clash = yaml.safe_load(share_links.clash_profile(state, tpl, exit_mode=ex))
            clash_graph = {g["name"]: list(g.get("proxies") or []) for g in clash["proxy-groups"]}
            _assert_no_group_cycle(clash_graph)

            for raw_fn in (
                share_links.singbox_desktop_profile,
                share_links.singbox_mobile_profile,
                share_links.singbox_android_profile,
            ):
                sb = json.loads(raw_fn(state, template=tpl, exit_mode=ex))
                sb_graph = {
                    o["tag"]: list(o.get("outbounds") or [])
                    for o in sb["outbounds"]
                    if o.get("type") in ("selector", "urltest")
                }
                _assert_no_group_cycle(sb_graph)
                if sb_bin and raw_fn is share_links.singbox_desktop_profile:
                    sb["inbounds"] = [{"type": "mixed", "tag": "mixed-in", "listen": "127.0.0.1", "listen_port": 2080}]
                    sb.setdefault("experimental", {})["clash_api"] = {"external_controller": "127.0.0.1:19095", "secret": "test"}
                    cfg_file = tmp_path / f"sb-{tpl}-{ex}.json"
                    cfg_file.write_text(json.dumps(sb), encoding="utf-8")
                    res = subprocess.run([sb_bin, "check", "-c", str(cfg_file)], capture_output=True, text=True, check=False)  # noqa: S603
                    assert res.returncode == 0, f"sing-box check failed ({tpl}/{ex}): {res.stderr}"  # noqa: S101


def test_subscription_exit_query_and_device_override(
    client: Any, configured: Any, monkeypatch: Any,  # noqa: ANN401
) -> None:
    """订阅 ?exit= 与设备 exit_mode 都能切回入口; 显式 URL 参数优先。."""
    entry = _add_entry(client, monkeypatch, label="日本")
    client.post(f"/api/chain/entries/{entry['id']}", json={"default_out": True})
    token = configured["subscription_url"].rstrip("/").split("/")[-1]
    landing = yaml.safe_load(client.get(f"/sub/{token}?format=clash").text)
    landing_groups = {g["name"]: g for g in landing["proxy-groups"]}
    assert landing_groups[share_links.G_SELECT]["proxies"][0] == share_links.chain_node_name(entry)  # noqa: S101

    entry_sub = yaml.safe_load(client.get(f"/sub/{token}?format=clash&exit=entry").text)
    entry_groups = {g["name"]: g for g in entry_sub["proxy-groups"]}
    assert entry_groups[share_links.G_LANDING]["proxies"][0] == share_links.G_ENTRY  # noqa: S101
    assert share_links.chain_node_name(entry) in entry_groups[share_links.G_LANDING]["proxies"]  # noqa: S101

    pair = client.post("/api/devices/pair", json={"label": "书房路由"}).json()
    reg = client.post("/c/pair", json={"code": pair["code"], "kind": "router", "hostname": "owrt"}).json()
    patched = client.post(f"/api/devices/{reg['id']}", json={"exit_mode": "entry"})
    assert patched.status_code == 200, patched.text  # noqa: PLR2004, S101
    assert patched.json()["device"]["exit_mode"] == "entry"  # noqa: S101
    router = yaml.safe_load(
        client.get(
            f"/c/sub/{reg['id']}?format=clash",
            headers={"Authorization": f"Bearer {reg['secret']}"},
        ).text,
    )
    router_groups = {g["name"]: g for g in router["proxy-groups"]}
    assert router_groups[share_links.G_LANDING]["proxies"][0] == share_links.G_ENTRY  # noqa: S101
    assert share_links.chain_node_name(entry) in router_groups[share_links.G_LANDING]["proxies"]  # noqa: S101

    # 官方客户端显式 ?exit= 可以覆盖设备上的跟随/其它档, 便于本机切回入口。
    client.post(f"/api/devices/{reg['id']}", json={"exit_mode": "landing"})
    overridden = yaml.safe_load(
        client.get(
            f"/c/sub/{reg['id']}?format=clash&exit=entry",
            headers={"Authorization": f"Bearer {reg['secret']}"},
        ).text,
    )
    over_groups = {g["name"]: g for g in overridden["proxy-groups"]}
    assert over_groups[share_links.G_LANDING]["proxies"][0] == share_links.G_ENTRY  # noqa: S101


def test_dae_entry_mode_keeps_ai_on_proxy(client: Any, configured: Any, monkeypatch: Any) -> None:  # noqa: ANN401, ARG001
    """入口直出时, dae 的 AI / 流媒体规则走 proxy 而不是 landing。."""
    entry = _add_entry(client, monkeypatch, label="美国")
    client.post(f"/api/chain/entries/{entry['id']}", json={"default_out": True})
    state = config.load_state()
    landing_cfg, _ = dae_config.render(state, "https://panel.example.com", template="smart")
    assert "-> landing" in landing_cfg  # noqa: S101
    entry_cfg, _ = dae_config.render(state, "https://panel.example.com", template="smart", exit_mode="entry")
    assert "fallback: proxy" in entry_cfg  # noqa: S101
    assert "domain(suffix: 'openai.com') -> landing" not in entry_cfg  # noqa: S101


def test_ai_hint_targets_entry_group_when_chain_active_and_structural_rev_ignores_exit_mode(
    client: Any, configured: Any, monkeypatch: Any,  # noqa: ANN401, ARG001
) -> None:
    """链式存在时 AI 热切只改「🚪 入口服务器」; 切换单设备出口不触发 structural_rev 全网重载。."""
    from zeroproxy import ai_brain, devices  # noqa: PLC0415

    entry = _add_entry(client, monkeypatch, label="新加坡")
    client.post(f"/api/chain/entries/{entry['id']}", json={"default_out": True})

    state = config.load_state()
    state["ai"] = {
        **(state.get("ai") or {}),
        "enabled": True,
        "hint_epoch": 1,
        "preferred_node": "trojan",
        "hint_mode": "switch",
    }
    hint = ai_brain.build_ai_hint(state)
    assert hint["enabled"] is True  # noqa: S101
    assert share_links.G_ENTRY in hint["targets"]  # noqa: S101
    assert share_links.G_SELECT not in hint["targets"]  # noqa: S101

    pair = client.post("/api/devices/pair", json={"label": "MacBook"}).json()
    reg = client.post(
        "/c/pair",
        json={"code": pair["code"], "kind": "desktop", "hostname": "mbp", "os": "macOS 15", "arch": "arm64"},
    ).json()
    srev_before = devices.config_rev_structural(config.load_state())
    rev_before = devices.config_rev(config.load_state())
    hb = client.post(
        "/c/report",
        json={
            "device": reg["id"],
            "actual": True,
            "rev": reg["rev"],
            "applied_rev": reg["rev"],
            "healthy": True,
            "set_exit_mode": "entry",
            "report": {"mode": "system-proxy", "covered": "apps", "node": "ZeroProxy VLESS Reality"},
        },
        headers={"Authorization": f"Bearer {reg['secret']}"},
    )
    assert hb.status_code == 200, hb.text  # noqa: PLR2004, S101
    hb_body = hb.json()
    assert hb_body["exit_mode"] == "entry"  # noqa: S101
    assert hb_body["exit_effective"] == "entry"  # noqa: S101
    assert hb_body["has_chain"] is True  # noqa: S101
    assert hb_body["default_chain"] == share_links.chain_node_name(entry)  # noqa: S101
    assert devices.config_rev(config.load_state()) != rev_before  # noqa: S101
    assert devices.config_rev_structural(config.load_state()) == srev_before  # noqa: S101

    # 桌面端系统代理模式 (covered=apps) 正确计入 taking_over / connected
    dev_list = client.get("/api/devices").json()["devices"]["items"]
    mac_dev = next(d for d in dev_list if d["id"] == reg["id"])
    assert mac_dev["taking_over"] is True  # noqa: S101
    assert mac_dev["connected"] is True  # noqa: S101


def test_ios_singbox_profile_and_qr_and_deep_link_exit_injection(
    client: Any, configured: Any, tmp_path: Any,  # noqa: ANN401
) -> None:
    """校验 iOS sing-box (SFI) 订阅、二维码与前端深链出口注入全链路。."""
    import shutil  # noqa: PLC0415
    import subprocess  # noqa: PLC0415
    from pathlib import Path  # noqa: PLC0415

    token = configured["subscription_url"].rstrip("/").split("/")[-1]
    assert "singbox_ios" in configured["subscription_formats"]  # noqa: S101
    assert "singbox_ios" in configured["deep_links"]  # noqa: S101

    ios_resp = client.get(f"/sub/{token}?format=singbox&client=ios&exit=entry")
    assert ios_resp.status_code == 200, ios_resp.text  # noqa: PLR2004, S101
    assert 'filename="zeroproxy-ios.json"' in ios_resp.headers.get("content-disposition", "")  # noqa: S101
    ios_cfg = ios_resp.json()
    assert ios_cfg["inbounds"][0]["type"] == "tun"  # noqa: S101
    assert ios_cfg["route"]["default_domain_resolver"] == "local-dns"  # noqa: S101

    qr_resp = client.get("/api/subscription/qr?format=singbox&client=ios&exit=entry&img=svg")
    assert qr_resp.status_code == 200  # noqa: PLR2004, S101
    assert "svg" in qr_resp.headers.get("content-type", "")  # noqa: S101

    # 用真实 Node.js 校验 withSubExitDeep 对 Shadowrocket / QX / Clash / sing-box 深链都正确写入 ?exit=
    clients_js = (Path(__file__).parents[1] / "static/app/views/clients.js").read_text(encoding="utf-8")
    start = clients_js.index("const SUB_EXIT_KEY")
    end = clients_js.index("let diagnosticTimer")
    snippet = clients_js[start:end].replace("export function ", "function ")
    script = tmp_path / "deep.mjs"
    script.write_text(
        "import assert from 'node:assert/strict';\n"
        "const store = { 'zp-sub-exit': 'entry' };\n"
        "globalThis.localStorage = { getItem: (k) => store[k] || '' };\n"
        + snippet
        + "\nconst sr = "
        + json.dumps(configured["deep_links"]["shadowrocket"])
        + ";\nconst qx = "
        + json.dumps(configured["deep_links"]["quantumultx"])
        + ";\nconst cl = "
        + json.dumps(configured["deep_links"]["clash"])
        + ";\nconst sfi = "
        + json.dumps(configured["deep_links"]["singbox_ios"])
        + ";\nconst srOut = withSubExitDeep(sr);\n"
        "const srB64 = srOut.slice('shadowrocket://add/sub://'.length).split('?')[0];\n"
        "assert.ok(decodeBase64Url(srB64).includes('?exit=entry'), srOut);\n"
        "const qxOut = withSubExitDeep(qx);\n"
        "assert.ok(decodeURIComponent(qxOut).includes('?exit=entry'), qxOut);\n"
        "const clOut = withSubExitDeep(cl);\n"
        "assert.ok(decodeURIComponent(clOut).includes('&exit=entry'), clOut);\n"
        "const sfiOut = withSubExitDeep(sfi);\n"
        "assert.ok(decodeURIComponent(sfiOut).includes('&exit=entry'), sfiOut);\n"
        "assert.ok(sfiOut.endsWith('#ZeroProxy'), sfiOut);\n"
        "console.log('deep OK');\n",
        encoding="utf-8",
    )
    proc = subprocess.run(  # noqa: S603
        [shutil.which("node") or "node", str(script)],
        capture_output=True, text=True, timeout=10, check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr  # noqa: S101
    assert "deep OK" in proc.stdout  # noqa: S101


def test_independent_grant_code_is_readable_in_chain_js_and_mac_connect_uses_anchor_handoff(
    client: Any, configured: Any,  # noqa: ANN401, ARG001
) -> None:
    """独立入口授权配对码必须在页面 DOM 可读 (data-grant-code), 且 Mac 一键连接使用 <a> 唤起与兜底提示。."""
    from pathlib import Path  # noqa: PLC0415

    chain_js = (Path(__file__).parents[1] / "static/app/views/chain.js").read_text(encoding="utf-8")
    assert 'data-grant-code="${escAttr(g.id)}"' in chain_js  # noqa: S101
    assert "${esc(g.code)}" in chain_js  # noqa: S101

    clients_js = (Path(__file__).parents[1] / "static/app/views/clients.js").read_text(encoding="utf-8")
    mac_fn = clients_js[clients_js.index("async function connectMacApp()"):clients_js.index("async function connectWindowsApp()")]
    assert 'document.createElement("a")' in mac_fn  # noqa: S101
    assert "window.location.href" not in mac_fn  # noqa: S101
    assert "visibilitychange" in mac_fn  # noqa: S101
