"""链式代理 (入口 → 落地) 回归测试。. # noqa: CPY001, EXE002, INP001.

覆盖三件事:
  1. 配对码本身 —— 打包 / 解析 / 各类坏码的报错必须是给人看的中文;
  2. 面板接口 —— 落地端生成凭据、入口端"真实握手通过才落地"的闸门 (以及 force 兜底);
  3. 落地后的产物 —— Xray 配置里的入站 / 出站 / 路由、订阅三种格式、节点卡数据。.
.
"""
from __future__ import annotations  # noqa: I001
from typing import Any

import base64
import contextlib
import json
import os
import subprocess
import time
import uuid as uuid_mod
from urllib.parse import unquote

import pytest
from conftest import DOMAIN

from zeroproxy import chain, config, hysteria_config, share_links, xray_config

# ---------------------------------------------------------------- 工具

def _fake_code(state: dict, host: str = "203.0.113.9", port: int = 8447,
               label: str = "美国落地", **over) -> str:  # noqa: ANN003
    """造一个"另一台服务器"的配对码 (借本机 Reality 密钥, 只为字段合法)。."""
    reality = state["reality"]
    fields = {
        "host": host,
        "port": port,
        "uuid": str(uuid_mod.uuid4()),
        "pbk": reality["public_key"],
        "sid": reality["short_id"],
        "sni": reality["server_name"],
        "flow": "xtls-rprx-vision",
        "label": label,
    }
    fields.update(over)
    return chain.make_code(**fields)


def _ok_probe(exit_ip: str = "203.0.113.9") -> Any:  # noqa: ANN401
    return lambda target, timeout=10.0, state=None: {  # noqa: ARG005
        "ok": True,
        "probe_ok": True,
        "ms": 123.4,
        "exit_ip": exit_ip,
        "detail": f"链路通, 落地出口 IP {exit_ip}",
    }


def _bad_probe(detail: str = "连不上落地端 203.0.113.9:8447 — 超时") -> Any:  # noqa: ANN401
    return lambda target, timeout=10.0, state=None: {  # noqa: ARG005
        "ok": False, "probe_ok": True, "ms": None, "exit_ip": "", "detail": detail,
    }


def _sub(client: Any, configured: Any, fmt: str = "base64", extra: str = "") -> Any:  # noqa: ANN401
    path = configured["subscription_url"].split("testserver")[-1]
    response = client.get(f"{path}?format={fmt}{extra}")
    assert response.status_code == 200, response.text  # noqa: PLR2004, S101
    return response


#: 每次造一个新落地地址 —— 同一 host:port 会被判为"已连过"而拒绝 (见 test_entry_...)
_HOST_SEQ = iter(f"203.0.113.{n}" for n in range(10, 60))


def _add_entry(client: Any, monkeypatch: Any, host: str | None = None, **kwargs) -> dict:  # noqa: ANN003, ANN401
    host = host or next(_HOST_SEQ)
    monkeypatch.setattr(chain, "probe_target", _ok_probe(host))
    payload = {"code": _fake_code(config.load_state(), host=host)}
    payload.update(kwargs)
    response = client.post("/api/chain/entries", json=payload)
    assert response.status_code == 200, response.text  # noqa: PLR2004, S101
    return response.json()["chain"]["entries"][-1]


# ---------------------------------------------------------------- 配对码

def test_code_roundtrip() -> Any:  # noqa: ANN401
    """test_code_roundtrip。."""
    from zeroproxy import crypto  # noqa: PLC0415

    _, public_key, short_id = crypto.new_reality_keys()
    code = chain.make_code(
        host="us.example.com", port=8447, uuid=str(uuid_mod.uuid4()),
        pbk=public_key, sid=short_id, sni="www.cloudflare.com", label="美国落地",
    )
    assert code.startswith("ZPC1~") and code.count("~") == 2  # noqa: PLR2004, PT018, S101
    parsed = chain.parse_code(code)
    assert parsed["host"] == "us.example.com" and parsed["port"] == 8447  # noqa: PLR2004, PT018, S101
    assert parsed["pbk"] == public_key and parsed["sid"] == short_id  # noqa: PT018, S101
    assert parsed["sni"] == "www.cloudflare.com" and parsed["label"] == "美国落地"  # noqa: PT018, S101
    assert parsed["flow"] == ""  # noqa: S101
    # 复制粘贴最常见的"带空格 / 换行"要能自愈
    assert chain.parse_code(f"  {code[:20]}\n{code[20:]}  ")["port"] == 8447  # noqa: PLR2004, S101


@pytest.mark.parametrize(
    "text, hint",  # noqa: PT006
    [
        ("", "配对码为空"),
        ("hello world", "格式不对"),
        ("ZPC2~abc~123456", "格式不对"),
    ],
)
def test_code_rejects_obviously_broken(text: Any, hint: Any) -> Any:  # noqa: ANN401
    """test_code_rejects_obviously_broken。."""
    with pytest.raises(chain.CodeError) as exc:
        chain.parse_code(text)
    assert hint in str(exc.value)  # noqa: S101


def test_code_rejects_truncated_and_tampered() -> Any:  # noqa: ANN401
    """test_code_rejects_truncated_and_tampered。."""
    from zeroproxy import crypto  # noqa: PLC0415

    _, public_key, short_id = crypto.new_reality_keys()
    code = chain.make_code(
        host="1.2.3.4", port=443, uuid=str(uuid_mod.uuid4()),
        pbk=public_key, sid=short_id, sni="www.cloudflare.com",
    )
    with pytest.raises(chain.CodeError) as exc:
        chain.parse_code(code[:-6])          # 尾巴被截掉 → 校验和必然不匹配
    assert "校验和" in str(exc.value) or "损坏" in str(exc.value)  # noqa: S101

    head, payload, checksum = code.split("~")
    flipped = ("A" if payload[0] != "A" else "B") + payload[1:]
    with pytest.raises(chain.CodeError):
        chain.parse_code(f"{head}~{flipped}~{checksum}")


def test_code_rejects_fields_that_would_break_reality() -> Any:  # noqa: ANN401
    """坏字段要在"粘贴的那一刻"就说清楚, 不能等落地后握手失败。."""
    from zeroproxy import crypto  # noqa: PLC0415

    _, public_key, short_id = crypto.new_reality_keys()
    base = dict(host="1.2.3.4", port=443, uuid=str(uuid_mod.uuid4()),  # noqa: C408
                pbk=public_key, sid=short_id, sni="www.cloudflare.com")

    cases = [
        ({**base, "host": "not a host"}, "落地地址"),
        ({**base, "port": 70000}, "端口"),
        ({**base, "uuid": "nope"}, "UUID"),
        ({**base, "sni": "no"}, "SNI"),
        ({**base, "sid": "zzzz"}, "shortId"),
        ({**base, "sid": "abc"}, "shortId"),        # 奇数长度: Xray hex 解码必失败
        ({**base, "flow": "xtls-rprx-direct"}, "flow"),
        ({**base, "pbk": base64.urlsafe_b64encode(b"short").decode().rstrip("=")}, "公钥长度"),
        ({**base, "pbk": "!!!!"}, "公钥"),
    ]
    for fields, hint in cases:
        with pytest.raises(chain.CodeError) as exc:
            chain.parse_code(chain.make_code(**fields))
        assert hint in str(exc.value), (fields, str(exc.value))  # noqa: S101


def test_code_accepts_even_length_short_ids() -> Any:  # noqa: ANN401
    """奇数长度 shortId 会让整份 Xray 配置构建失败, 偶数长度 (含空) 都是合法的。."""
    from zeroproxy import crypto  # noqa: PLC0415

    _, public_key, _ = crypto.new_reality_keys()
    for sid in ("", "ab", "abcdef12"):
        code = chain.make_code(host="1.2.3.4", port=443, uuid=str(uuid_mod.uuid4()),
                               pbk=public_key, sid=sid, sni="www.cloudflare.com")
        assert chain.parse_code(code)["sid"] == sid  # noqa: S101


# ---------------------------------------------------------------- 落地端 (本机当出口)  # noqa: ERA001

def test_exit_generate_rotate_disable(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_exit_generate_rotate_disable。."""
    body = client.post("/api/chain/exit",
                       json={"action": "generate", "port": 8666, "label": "香港落地"}).json()
    ex = body["chain"]["exit"]
    assert ex["enabled"] and ex["port"] == 8666 and ex["label"] == "香港落地"  # noqa: PLR2004, PT018, S101
    parsed = chain.parse_code(ex["code"])
    assert parsed["host"] == DOMAIN and parsed["port"] == 8666 and parsed["label"] == "香港落地"  # noqa: PLR2004, PT018, S101
    first_uuid = parsed["uuid"]
    assert ex["credential"] == first_uuid[:8]  # noqa: S101
    # 步骤里要明确告诉用户"去放行端口", 而不是默默成功
    assert any(s["name"] == "放行落地端端口" for s in body["steps"])  # noqa: S101
    # 专用凭据与订阅凭据是两套
    assert first_uuid != config.load_state()["uuid"]  # noqa: S101

    inbound = next(i for i in xray_config.build_xray_config(config.load_state())["inbounds"]
                   if i["tag"] == "chain-exit")
    assert inbound["port"] == 8666 and inbound["streamSettings"]["security"] == "reality"  # noqa: PLR2004, PT018, S101
    assert inbound["settings"]["clients"][0]["id"] == first_uuid  # noqa: S101

    qr = client.get("/api/chain/exit/qr?img=svg")
    assert qr.status_code == 200 and qr.headers["content-type"].startswith("image/svg+xml")  # noqa: PLR2004, PT018, S101

    rotated = client.post("/api/chain/exit", json={"action": "rotate"}).json()["chain"]["exit"]
    assert chain.parse_code(rotated["code"])["uuid"] != first_uuid      # 旧码立即作废  # noqa: S101
    assert rotated["port"] == 8666                                     # 端口与名称保留  # noqa: PLR2004, S101

    off = client.post("/api/chain/exit", json={"action": "disable"}).json()["chain"]["exit"]
    assert off["enabled"] is False and off["code"] == ""  # noqa: PT018, S101
    tags = [i["tag"] for i in xray_config.build_xray_config(config.load_state())["inbounds"]]
    assert "chain-exit" not in tags  # noqa: S101
    assert client.get("/api/chain/exit/qr").status_code == 409  # noqa: PLR2004, S101


def test_exit_port_conflicts_and_bad_action(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_exit_port_conflicts_and_bad_action。."""
    client.post("/api/chain/exit", json={"action": "generate", "port": 8666})
    taken = config.load_state()["ports"]["trojan"]
    assert client.post("/api/chain/exit", json={"action": "generate", "port": taken}).status_code == 400  # noqa: PLR2004, S101
    assert client.post("/api/chain/exit", json={"action": "generate", "port": 70000}).status_code == 400  # noqa: PLR2004, S101
    assert client.post("/api/chain/exit", json={"action": "explode"}).status_code == 400  # noqa: PLR2004, S101
    assert client.post("/api/chain/exit", json={"action": "disable"}).status_code == 200  # noqa: PLR2004, S101
    # 关闭后重复关闭要给人话, 而不是静默成功
    assert client.post("/api/chain/exit", json={"action": "disable"}).status_code == 400  # noqa: PLR2004, S101
    # 端口 / 名称可以被改
    again = client.post("/api/chain/exit",
                        json={"action": "generate", "port": 8777, "label": "改过名"}).json()
    assert again["chain"]["exit"]["port"] == 8777 and again["chain"]["exit"]["label"] == "改过名"  # noqa: PLR2004, PT018, S101


def test_exit_rejects_ipv6_host(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """本机用 IPv6 初始化时, 配对码装不下这个地址 —— 生成时就该拦下说清楚。.

    parse_code 只认域名 / IPv4, 否则生成出来的码对方一律解析失败; 与其发出去一条
    "看着成功、粘过去报格式不对"的码, 不如当场提示换域名 / IPv4。.
    .
    """
    state = config.load_state()
    state["domain"] = "2001:db8::1"
    config.save_state(state)

    response = client.post("/api/chain/exit", json={"action": "generate", "port": 8666})
    assert response.status_code == 400, response.text  # noqa: PLR2004, S101
    assert "IPv6" in response.json()["error"]  # noqa: S101
    # 没生成成功 → 不能留下"看起来已开启"的落地端
    assert client.get("/api/dashboard").json()["chain"]["exit"]["enabled"] is False  # noqa: S101


def test_exit_disable_revokes_code_for_good(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """关闭落地端 = 配对码永久作废: 重新开启不会让旧码复活 (端口与名称沿用)。.

    面板上「关闭」的确认框写着"配对码作废 / 凭据会重新生成"; 如果重新开启时复用
    同一份 UUID, 泄露出去的旧码就会在开关一次之后重新能用 —— 与承诺不符。.
    .
    """
    first = client.post("/api/chain/exit",
                        json={"action": "generate", "port": 8666, "label": "香港落地"}).json()
    first_uuid = chain.parse_code(first["chain"]["exit"]["code"])["uuid"]

    off = client.post("/api/chain/exit", json={"action": "disable"}).json()["chain"]["exit"]
    assert off["enabled"] is False and off["code"] == ""  # noqa: PT018, S101
    assert off["port"] == 8666 and off["label"] == "香港落地"   # 端口与名称留着, 方便原样重开  # noqa: PLR2004, PT018, S101

    # 前端重新开启时会把回填的端口 / 名称一起发回来
    again = client.post("/api/chain/exit",
                        json={"action": "generate", "port": off["port"], "label": off["label"]}).json()
    ex = again["chain"]["exit"]
    assert ex["enabled"] is True and ex["port"] == 8666 and ex["label"] == "香港落地"  # noqa: PLR2004, PT018, S101
    assert chain.parse_code(ex["code"])["uuid"] != first_uuid          # 旧码永久失效  # noqa: S101
    # 停用期间端口必须真的处于"该关闭"清单里 (重启后要复查它不再监听)
    from zeroproxy import apply  # noqa: PLC0415

    client.post("/api/chain/exit", json={"action": "disable"})
    closed = [label for _, _, label in apply._ports_that_must_be_closed(config.load_state())]  # noqa: SLF001
    assert "链式落地端入站" in closed  # noqa: S101


# ---------------------------------------------------------------- 入口端 (连到落地)  # noqa: ERA001

def test_entry_add_lands_in_config_and_subscription(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401
    """test_entry_add_lands_in_config_and_subscription。."""
    entry = _add_entry(client, monkeypatch, label="美国落地")
    assert entry["host"].startswith("203.0.113.") and entry["port"] == 8447  # noqa: PLR2004, PT018, S101
    assert entry["enabled"] and entry["local_port"] >= chain.ENTRY_PORT_BASE  # noqa: PT018, S101
    assert entry["last_probe"]["exit_ip"] == entry["host"]  # noqa: S101
    nid = f"chain-{entry['id']}"

    state = config.load_state()
    cfg = xray_config.build_xray_config(state)
    inbound = next(i for i in cfg["inbounds"] if i["tag"] == nid)
    assert inbound["port"] == entry["local_port"]  # noqa: S101
    outbound = next(o for o in cfg["outbounds"] if o["tag"] == f"chain-out-{entry['id']}")
    assert outbound["settings"]["address"] == entry["host"]  # noqa: S101
    rule = [r for r in cfg["routing"]["rules"] if r.get("outboundTag") == f"chain-out-{entry['id']}"][0]  # noqa: RUF015
    assert rule["inboundTag"] == [nid]  # noqa: S101

    # 节点卡片: 链式标记 + 落地地址 + 最近探测  # noqa: ERA001
    node = next(n for n in client.get("/api/dashboard").json()["nodes"] if n["id"] == nid)
    assert node["chain"] is True and node["via"] == f"{entry['host']}:8447"  # noqa: PT018, S101
    assert node["port"] == entry["local_port"] and node["last_probe"]["exit_ip"] == entry["host"]  # noqa: PT018, S101

    # 客户端那侧: 就是订阅里多了一个普通 Reality 节点, 地址是**本机**
    link = share_links.share_links(state)[nid]
    assert link.startswith(f"vless://{state['uuid']}@{DOMAIN}:{entry['local_port']}")  # noqa: S101
    assert "security=reality" in link and "type=tcp" in link  # noqa: PT018, S101
    assert "flow=" in link and "flow=xtls-rprx-vision" not in link  # noqa: PT018, S101
    assert "packetEncoding=xudp" in link  # noqa: S101

    b64 = unquote(base64.b64decode(_sub(client, configured).text).decode())
    assert f"@{DOMAIN}:{entry['local_port']}" in b64 and "ZeroProxy 链式 · 美国落地" in b64  # noqa: PT018, S101
    clash = _sub(client, configured, "clash").text
    proxies = clash.split("proxies:")[1].split("proxy-groups:")[0]
    assert "ZeroProxy 链式 · 美国落地" in proxies  # noqa: S101
    assert f"port: {entry['local_port']}" in proxies  # noqa: S101
    assert entry["host"] not in proxies          # 客户端不该看到落地地址  # noqa: S101
    assert "reality-opts" in proxies  # noqa: S101
    singbox = json.loads(_sub(client, configured, "singbox").text)
    out = [o for o in singbox["outbounds"] if o.get("tag") == "ZeroProxy 链式 · 美国落地"][0]  # noqa: RUF015
    assert out["server_port"] == entry["local_port"] and out["tls"]["reality"]["enabled"] is True  # noqa: PT018, S101

    assert client.get(f"/api/nodes/{nid}/qr?size=4").headers["content-type"] == "image/png"  # noqa: S101
    # 落地后端口纳入"端口监听"检查
    from zeroproxy import apply  # noqa: PLC0415

    labels = [label for _, _, label in apply._wanted_ports(config.load_state())]  # noqa: SLF001
    assert any("接入站" in label or "入站" in label for label in labels)  # noqa: S101


def test_entry_probe_gate_and_force(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """探测说"连不通"时先拦一下 (带 needs_force), 用户确认后才硬加。."""
    code = _fake_code(config.load_state())
    monkeypatch.setattr(chain, "probe_target", _bad_probe())
    res = client.post("/api/chain/entries", json={"code": code})
    assert res.status_code == 400  # noqa: PLR2004, S101
    body = res.json()
    assert body["needs_force"] is True and body["probe"]["ok"] is False  # noqa: PT018, S101
    assert config.load_state()["chain"]["entries"] == []          # 没落地  # noqa: S101

    forced = client.post("/api/chain/entries", json={"code": code, "force": True})
    assert forced.status_code == 200, forced.text  # noqa: PLR2004, S101
    entry = forced.json()["chain"]["entries"][0]
    assert entry["last_probe"]["ok"] is False  # noqa: S101
    assert any(s.get("probe_observation") and s.get("probe_ok") is False and s.get("warning") for s in forced.json()["steps"])  # noqa: S101

    # 环境不允许探测 (没有 xray 二进制) 时不该拦住用户
    other = _fake_code(config.load_state(), host="198.51.100.7", label="备用")
    monkeypatch.setattr(
        chain, "probe_target",
        lambda target, timeout=10.0, state=None: {"ok": False, "probe_ok": False, "ms": None,  # noqa: ARG005
                                      "exit_ip": "", "detail": "TCP 可达, 但本机没有 xray 二进制"},
    )
    untested = client.post("/api/chain/entries", json={"code": other})
    assert untested.status_code == 200  # noqa: PLR2004, S101
    # "没测成"不是"没通过": 这一步不该在面板上标红, 但要留下 skipped 说明
    step = next(s for s in untested.json()["steps"] if s["name"].startswith("链路测试"))
    assert step["ok"] is True and step["skipped"] is True  # noqa: PT018, S101
    got = next(e for e in untested.json()["chain"]["entries"] if e["host"] == "198.51.100.7")
    assert got["last_probe"]["probe_ok"] is False and got["last_probe"]["ok"] is False  # noqa: PT018, S101
    # 同一个判断也要用在「测速」按钮上
    probed = client.post(f"/api/chain/entries/{got['id']}/probe")
    assert probed.status_code == 200  # noqa: PLR2004, S101
    assert probed.json()["steps"][0]["skipped"] is True  # noqa: S101
    assert probed.json()["steps"][0]["ok"] is True  # noqa: S101


def test_entry_rejects_bad_codes_and_self(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_entry_rejects_bad_codes_and_self。."""
    monkeypatch.setattr(chain, "probe_target", _ok_probe())
    empty = client.post("/api/chain/entries", json={"code": "  "})
    assert empty.status_code == 400 and "配对码为空" in empty.json()["error"]  # noqa: PLR2004, PT018, S101
    broken = client.post("/api/chain/entries", json={"code": "x"})
    assert broken.status_code == 400 and "格式不对" in broken.json()["error"]  # noqa: PLR2004, PT018, S101

    # 指向本机自己 = 死循环, 必须挡住  # noqa: ERA001
    client.post("/api/chain/exit", json={"action": "generate", "port": 8666})
    own = client.get("/api/dashboard").json()["chain"]["exit"]["code"]
    res = client.post("/api/chain/entries", json={"code": own})
    assert res.status_code == 400 and "本机自己" in res.json()["error"]  # noqa: PLR2004, PT018, S101

    # 同一个落地端别加两次
    code = _fake_code(config.load_state())
    assert client.post("/api/chain/entries", json={"code": code}).status_code == 200  # noqa: PLR2004, S101
    again = client.post("/api/chain/entries", json={"code": code})
    assert again.status_code == 400 and "已经连过" in again.json()["error"]  # noqa: PLR2004, PT018, S101


def test_entry_local_port_conflict(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_entry_local_port_conflict。."""
    monkeypatch.setattr(chain, "probe_target", _ok_probe())
    taken = int(config.load_state()["ports"]["reality"])
    res = client.post("/api/chain/entries",
                      json={"code": _fake_code(config.load_state()), "local_port": taken})
    assert res.status_code == 400 and "占用" in res.json()["error"]  # noqa: PLR2004, PT018, S101


def test_entry_revalidates_local_port_after_the_probe(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """握手探测跑在锁外 (好几秒), 期间端口可能被别的操作占走。.

    构造: 第一次挑端口时挑中 8446, 探测期间"另一条链"落地抢走了 8446;
    落地前必须重新校验, 最终条目不能落在 8446 上, 否则 `xray -test` 会撞端口失败。.
    .
    """
    real_pick_port = chain.pick_port
    picks: list[int] = []

    def fake_pick_port(state: Any, preferred: Any=None) -> Any:  # noqa: ANN401
        """fake_pick_port。."""
        if not picks:  # 第一次挑端口: 假装 8446 当时还空着
            picks.append(chain.ENTRY_PORT_BASE)
            return chain.ENTRY_PORT_BASE
        port = real_pick_port(state, preferred)
        picks.append(port)
        return port

    monkeypatch.setattr(chain, "pick_port", fake_pick_port)

    def stealing_probe(target: Any, timeout: Any=10.0, state: Any=None) -> Any:  # noqa: ANN401
        # 模拟探测期间另一条链落地, 抢走 8446
        """stealing_probe。."""
        with config.locked():
            state = config.load_state()
            state.setdefault("chain", {}).setdefault("entries", []).append(
                {"id": "intruder", "label": "抢端口", "local_port": chain.ENTRY_PORT_BASE},
            )
            config.save_state(state)
        return _ok_probe()(target, timeout)

    monkeypatch.setattr(chain, "probe_target", stealing_probe)

    res = client.post("/api/chain/entries", json={"code": _fake_code(config.load_state())})
    assert res.status_code == 200, res.text  # noqa: PLR2004, S101
    entry = res.json()["chain"]["entries"][-1]
    assert entry["local_port"] != chain.ENTRY_PORT_BASE, entry["local_port"]  # noqa: S101
    assert len(picks) == 2, picks  # 第一次挑中 8446, 落地前又重挑了一次  # noqa: PLR2004, S101


def test_entry_names_stay_unique_in_subscriptions(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401
    """两条链取同一个名字时, 订阅里的节点名必须自动区分开。.

    客户端把节点名当代理名 / 出站 tag: Clash 会丢掉重名项、sing-box 直接报
    duplicate tag, 整份订阅都导不进来 —— 所以落地时就要把名字去重。.
    .
    """
    monkeypatch.setattr(chain, "probe_target", _ok_probe())
    ids = []
    for host in ("203.0.113.70", "203.0.113.71"):
        res = client.post("/api/chain/entries",
                          json={"code": _fake_code(config.load_state(), host=host, label="美国落地")})
        assert res.status_code == 200, res.text  # noqa: PLR2004, S101
        ids.append(res.json()["chain"]["entries"][-1]["id"])

    state = config.load_state()
    names = [share_links.chain_node_name(e) for e in state["chain"]["entries"]]
    assert len(set(names)) == 2, names  # noqa: PLR2004, S101
    assert names[0] == "ZeroProxy 链式 · 美国落地" and names[1].startswith("ZeroProxy 链式 · 美国落地 (")  # noqa: PT018, S101

    # 三种订阅里都不能出现重名
    import yaml  # noqa: PLC0415

    clash = yaml.safe_load(_sub(client, configured, "clash").text)
    clash_names = [p["name"] for p in clash["proxies"]]
    assert len(set(clash_names)) == len(clash_names), clash_names  # noqa: S101
    singbox = json.loads(_sub(client, configured, "singbox").text)
    tags = [o["tag"] for o in singbox["outbounds"]]
    assert len(set(tags)) == len(tags), tags  # noqa: S101
    b64 = unquote(base64.b64decode(_sub(client, configured).text).decode())
    assert names[0] in b64 and names[1] in b64  # noqa: PT018, S101

    # 改名撞上已有名称时同样要自动区分
    body = client.post(f"/api/chain/entries/{ids[1]}", json={"label": "日本落地"}).json()
    assert [e["label"] for e in body["chain"]["entries"]][1] == "日本落地"  # noqa: S101
    body = client.post(f"/api/chain/entries/{ids[1]}", json={"label": "美国落地"}).json()
    assert [e["label"] for e in body["chain"]["entries"]] == ["美国落地", "美国落地 (2)"]  # noqa: S101


def test_entry_toggle_default_and_delete(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_entry_toggle_default_and_delete。."""
    first = _add_entry(client, monkeypatch, label="美国")
    second = _add_entry(client, monkeypatch, label="日本")
    id1, id2 = first["id"], second["id"]
    node1 = f"chain-{id1}"

    # 停用 → 订阅里消失, 配置里也没有它的入站
    client.post(f"/api/chain/entries/{id1}", json={"enabled": False})
    state = config.load_state()
    assert node1 not in share_links.share_links(state)  # noqa: S101
    assert node1 not in [i["tag"] for i in xray_config.build_xray_config(state)["inbounds"]]  # noqa: S101
    # 停用状态下不能设默认出口
    assert client.post(f"/api/chain/entries/{id1}", json={"default_out": True}).status_code == 400  # noqa: PLR2004, S101
    # 重新启用 → 订阅恢复
    client.post(f"/api/chain/entries/{id1}", json={"enabled": True})
    assert node1 in share_links.share_links(config.load_state())  # noqa: S101

    # 默认出口只改订阅默认路径; 主力入站仍从本机出网
    body = client.post(f"/api/chain/entries/{id1}", json={"default_out": True}).json()
    assert next(e for e in body["chain"]["entries"] if e["id"] == id1)["default_out"] is True  # noqa: S101
    cfg = xray_config.build_xray_config(config.load_state())
    main_reroute = [
        r for r in cfg["routing"]["rules"]
        if set(r.get("inboundTag") or []) & {"vless-reality", "vless-xhttp", "vless-ws", "trojan"}
        and (r.get("outboundTag") or "").startswith("chain-out-")
    ]
    assert main_reroute == []  # noqa: S101
    assert any(i.get("tag") == "chain-hy-in" for i in cfg["inbounds"]) is False  # noqa: S101
    hy = hysteria_config.build_hysteria_config(config.load_state())
    assert "127.0.0.1:39880" not in hy  # noqa: S101
    clash = share_links.clash_profile(config.load_state())
    assert "ZeroProxy 链式" in clash  # noqa: S101
    assert next(n for n in body["nodes"] if n["id"] == node1)["default_out"] is True  # noqa: S101

    # 同时只能有一个默认出口
    body = client.post(f"/api/chain/entries/{id2}", json={"default_out": True}).json()
    assert [e["default_out"] for e in body["chain"]["entries"]] == [False, True]  # noqa: S101

    # 停用默认出口那条 → 默认标记自动摘掉 (不能让流量偷偷走一条停用的链)
    body = client.post(f"/api/chain/entries/{id2}", json={"enabled": False}).json()
    assert body["chain"]["default_out"] == ""  # noqa: S101

    # 删除 → 配置里不再有它, 接口也回到 404
    body = client.delete(f"/api/chain/entries/{id1}").json()
    assert [e["id"] for e in body["chain"]["entries"]] == [id2]  # noqa: S101
    config.load_state()   # 删除后仍能正常读状态
    assert client.delete(f"/api/chain/entries/{id1}").status_code == 404  # noqa: PLR2004, S101


def test_toggle_node_endpoint_supports_chain(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_toggle_node_endpoint_supports_chain。."""
    entry = _add_entry(client, monkeypatch)
    nid = f"chain-{entry['id']}"
    body = client.post(f"/api/nodes/{nid}/toggle").json()
    assert next(e for e in body["chain"]["entries"])["enabled"] is False  # noqa: S101
    body = client.post(f"/api/nodes/{nid}/toggle").json()
    assert next(e for e in body["chain"]["entries"])["enabled"] is True  # noqa: S101
    assert client.post("/api/nodes/chain-nope/toggle").status_code == 404  # noqa: PLR2004, S101


def test_chain_probe_endpoint_updates_last_probe(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_chain_probe_endpoint_updates_last_probe。."""
    entry = _add_entry(client, monkeypatch)
    monkeypatch.setattr(chain, "probe_target", _ok_probe("198.51.100.9"))
    body = client.post(f"/api/chain/entries/{entry['id']}/probe").json()
    got = next(e for e in body["chain"]["entries"] if e["id"] == entry["id"])
    assert got["last_probe"]["exit_ip"] == "198.51.100.9"  # noqa: S101
    assert body["steps"][0]["name"].startswith("链路测速") and body["steps"][0]["ok"] is True  # noqa: PT018, S101
    assert client.post("/api/chain/entries/nope/probe").status_code == 404  # noqa: PLR2004, S101


def test_traffic_tags_include_enabled_chain_entries(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_traffic_tags_include_enabled_chain_entries。."""
    from zeroproxy import services  # noqa: PLC0415

    entry = _add_entry(client, monkeypatch)
    assert f"chain-{entry['id']}" in services.traffic_tags(config.load_state())  # noqa: S101
    client.post(f"/api/chain/entries/{entry['id']}", json={"enabled": False})
    assert f"chain-{entry['id']}" not in services.traffic_tags(config.load_state())  # noqa: S101


def _fake_http_over_socks5(parts: list[bytes], expect_host: bytes = b"echo.test") -> Any:  # noqa: ANN401
    """假 SOCKS5 + 分片 HTTP 响应 (每段之间隔 50ms, 模拟真实 TCP 分段)。."""
    import socket  # noqa: PLC0415
    import threading  # noqa: PLC0415
    import time  # noqa: PLC0415

    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)

    def recv_exact(conn: Any, n: Any) -> Any:  # noqa: ANN401
        """recv_exact。."""
        buf = b""
        while len(buf) < n:
            chunk = conn.recv(n - len(buf))
            if not chunk:
                break
            buf += chunk
        return buf

    def serve() -> Any:  # noqa: ANN401
        """serve。."""
        conn, _ = server.accept()
        conn.settimeout(3)
        try:
            recv_exact(conn, 3)
            conn.sendall(b"\x05\x00")
            recv_exact(conn, 4 + 1 + len(expect_host) + 2)
            conn.sendall(b"\x05\x00\x00\x01\x00\x00\x00\x00\x00\x00")
            with contextlib.suppress(OSError):
                    conn.recv(4096)          # 读掉 HTTP 请求
            for index, part in enumerate(parts):
                if index:
                    time.sleep(0.05)
                conn.sendall(part)
            time.sleep(0.2)
        except OSError:
            pass
        finally:
            conn.close()

    threading.Thread(target=serve, daemon=True).start()
    return server.getsockname()[1], server


def test_socks5_http_get_reads_full_body() -> Any:  # noqa: ANN401
    """出口 IP 的正文可能被拆成多个 TCP 分段 —— 只凭"正文非空"收工会把 IP 截断。.

    真机踩到过: 落地服务器的 IPv6 出口地址被读成 `2401:1fe0:6` 这样的半截, 面板上
    显示的"落地出口 IP"就是错的 (看起来像格式怪异的地址, 实际是被截断)。.
    .
    """
    from zeroproxy import services  # noqa: PLC0415

    body = b"2401:1fe0:600:1234:5678:9abc:def0:1234"
    head = b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nContent-Length: " + str(len(body)).encode() + b"\r\n\r\n"
    port, server = _fake_http_over_socks5([head + body[:12], body[12:]])
    try:
        text, detail = services.socks5_http_get(port, "echo.test", 80, "/", 3)
    finally:
        server.close()
    assert text == body.decode(), (text, detail)  # noqa: S101


def test_socks5_http_get_handles_chunked_body() -> Any:  # noqa: ANN401
    """分块传输的回显服务 (ifconfig.me/ip 就是) 也要还原成完整 IP, 不能带 chunk 头。."""
    from zeroproxy import services  # noqa: PLC0415

    body = b"2401:1fe0:600:1234:5678:9abc:def0:1234"
    chunked = b"".join(
        f"{len(part):x}\r\n".encode() + part + b"\r\n" for part in (body[:10], body[10:])
    ) + b"0\r\n\r\n"
    head = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\nConnection: close\r\n\r\n"
    port, server = _fake_http_over_socks5([head + chunked[:18], chunked[18:]])
    try:
        text, detail = services.socks5_http_get(port, "echo.test", 80, "/", 3)
    finally:
        server.close()
    assert text == body.decode(), (text, detail)  # noqa: S101


def test_diagnose_flags_unreachable_exit(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_diagnose_flags_unreachable_exit。."""
    from zeroproxy import services  # noqa: PLC0415

    entry = _add_entry(client, monkeypatch)
    monkeypatch.setattr(
        services, "tcp_connect_ms",
        lambda host, port, timeout=3.0: (False, None, "connection refused"),  # noqa: ARG005
    )
    checks = {c["name"]: c for c in client.get("/api/diagnose").json()["checks"]}
    assert checks["链式落地端可达性"]["ok"] is False  # noqa: S101
    assert entry["host"] in checks["链式落地端可达性"]["detail"]  # noqa: S101


def test_chain_kept_in_backup(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_chain_kept_in_backup。."""
    entry = _add_entry(client, monkeypatch, label="美国落地")
    # P2-5: 导出改成了 POST (GET 有副作用); 明文导出仍带完整 chain 段
    backup = client.post("/api/backup").json()
    assert backup["state"]["chain"]["entries"][0]["id"] == entry["id"]  # noqa: S101


def test_xray_config_with_real_binary_includes_chain(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """真实 Xray 校验带链式入站 / 出站的配置 (指定 ZP_XRAY_BIN 时才跑)。."""
    binary = os.environ.get("ZP_XRAY_BIN")
    if not binary or not os.path.exists(binary):  # noqa: PTH110
        pytest.skip("未提供 ZP_XRAY_BIN")
    monkeypatch.setenv("ZP_XRAY_BIN", binary)
    from zeroproxy import services  # noqa: PLC0415

    _add_entry(client, monkeypatch)
    client.post("/api/chain/exit", json={"action": "generate", "port": 8666})
    state = config.load_state()
    state["chain"]["entries"][0]["default_out"] = True
    config.save_state(state)
    xray_config.write_xray_config(config.load_state())
    ok, detail = services.xray_config_test()
    assert ok, detail  # noqa: S101


# ---------------------------------------------------------------- TCP 层调优 (v2.6.17)

def test_inbound_and_outbound_carry_tcp_sockopt(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """TFO / tcpNoDelay / keepAlive 必须真的落到配置里。.

    链式那条出站是整条链的瓶颈 (每条新连接都要跨洋握手一次), 少一个 sockopt
    就等于把 TFO 省下的那一个 RTT 又丢回去。.
    .
    """
    _add_entry(client, monkeypatch)
    cfg = xray_config.build_xray_config(config.load_state())
    inbound = next(i for i in cfg["inbounds"] if i["tag"] == "vless-reality")
    sockopt = inbound["streamSettings"]["sockopt"]
    assert "tcpFastOpen" not in sockopt  # noqa: S101
    assert sockopt["tcpNoDelay"] is True  # noqa: S101
    assert sockopt["tcpKeepAliveInterval"] == 15  # noqa: PLR2004, S101
    outbound = next(o for o in cfg["outbounds"] if str(o["tag"]).startswith("chain-out-"))
    assert outbound["streamSettings"]["sockopt"]["tcpFastOpen"] is True  # noqa: S101


def test_probe_uses_one_total_budget(monkeypatch: Any) -> Any:  # noqa: ANN401
    """三个回显服务不能各给一份超时 —— 那样面板上一次测速最长要等 18 秒。."""
    from zeroproxy import chain as chain_mod  # noqa: PLC0415
    from zeroproxy import services  # noqa: PLC0415

    calls: list[float] = []

    def slow(*args, **kwargs) -> Any:  # noqa: ANN002, ANN003, ANN401, ARG001
        """slow。."""
        calls.append(timeout := args[4] if len(args) > 4 else 6.0)  # noqa: PLR2004
        time.sleep(timeout)          # 每个回显服务都"用满"自己的那份
        return "", "超时"

    monkeypatch.setattr(services, "socks5_http_get", slow)
    started = time.monotonic()
    ip, detail = chain_mod.read_exit_ip(1080, timeout=3.0)
    cost = time.monotonic() - started
    assert ip == "" and detail  # noqa: PT018, S101
    assert cost < 6.0, f"总耗时 {cost:.1f}s, 说明超时没有被当成整段预算"  # noqa: PLR2004, S101
    assert len(calls) <= 2, f"试了 {len(calls)} 个回显服务, 预算没生效"  # noqa: PLR2004, S101


def test_warmup_targets_cover_main_and_enabled_entries(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """预热要盖住"客户端连的那一侧": 主力 Reality 入站 + 每条启用中的链式入站。."""
    from zeroproxy import chain as chain_mod  # noqa: PLC0415

    entry = _add_entry(client, monkeypatch)
    state = config.load_state()
    ports = [t["port"] for t in chain_mod.warmup_targets(state)]
    assert state["ports"]["reality"] in ports  # noqa: S101
    assert entry["local_port"] in ports  # noqa: S101
    # 目标是回环: 冷启动在服务端, 与客户端在哪无关
    assert {t["host"] for t in chain_mod.warmup_targets(state)} == {"127.0.0.1"}  # noqa: S101

    state["chain"]["entries"][0]["enabled"] = False
    assert entry["local_port"] not in [t["port"] for t in chain_mod.warmup_targets(state)]  # noqa: S101
    # 主力节点也关掉时就没有可预热的东西
    state["nodes"]["vless-reality"] = False
    assert chain_mod.warmup_targets(state) == []  # noqa: S101


def test_warmup_records_result_in_audit(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """预热在后台线程里跑, 结果落进操作记录 (不能默默失败)。."""
    from zeroproxy import chain as chain_mod  # noqa: PLC0415
    from zeroproxy import services  # noqa: PLC0415

    monkeypatch.setattr(services, "bin_path", lambda name: "/fake/xray" if name == "xray" else None)
    monkeypatch.setattr(chain_mod, "warmup", lambda state, timeout=0: (True, "8443 ✓ 0.1s (读到出口 IP)"))  # noqa: ARG005
    chain_mod.warmup_in_background(config.load_state())
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        rows = config.load_state()["audit"]
        if rows and rows[-1]["action"] == "chain_warmup":
            break
        time.sleep(0.05)
    assert rows[-1]["action"] == "chain_warmup"  # noqa: S101
    assert "8443" in rows[-1]["detail"]  # noqa: S101


def test_warm_one_retries_and_succeeds_when_port_listener_delayed(monkeypatch: Any) -> Any:  # noqa: ANN401
    """Xray 重启后前几百毫秒内核会直接报 ConnectionRefused, _warm_one 必须重试等待。."""
    from zeroproxy import chain as chain_mod  # noqa: PLC0415
    from zeroproxy import services  # noqa: PLC0415

    attempts = 0

    def mock_tcp(host: Any, port: Any, timeout: Any=0.5) -> Any:  # noqa: ANN401, ARG001
        """mock_tcp。."""
        nonlocal attempts
        attempts += 1
        if attempts < 3:  # noqa: PLR2004
            return False, -1.0, "ConnectionRefusedError: [Errno 111] Connection refused"
        return True, 0.5, "TCP 握手成功"

    monkeypatch.setattr(services, "tcp_connect_ms", mock_tcp)
    monkeypatch.setattr(chain_mod, "_wait_socks", lambda proc, port: "")  # noqa: ARG005
    monkeypatch.setattr(chain_mod, "read_exit_ip", lambda port, timeout: ("1.2.3.4", "HTTP 往返成功"))  # noqa: ARG005

    class FakeProc:
        """terminate。."""

        def terminate(self): pass  # noqa: ANN202
        """wait。"""
        def wait(self, timeout: Any=None): pass  # noqa: ANN202, ANN401
        """kill。"""
        def kill(self): pass  # noqa: ANN202

    monkeypatch.setattr(chain_mod.subprocess, "Popen", lambda *args, **kwargs: FakeProc())  # noqa: ARG005

    target = {
        "host": "127.0.0.1",
        "port": 8443,
        "uuid": "00000000-0000-0000-0000-000000000001",
        "pbk": "fake_pbk",
        "sid": "fake_sid",
        "sni": "fake.com",
        "flow": "xtls-rprx-vision",
    }
    ok, detail, cost = chain_mod._warm_one("/fake/xray", target, timeout=3.0)  # noqa: RUF059, SLF001
    assert ok is True  # noqa: S101
    assert attempts >= 3  # noqa: PLR2004, S101
    assert "读到出口 IP 1.2.3.4" in detail  # noqa: S101


def test_warm_one_fails_after_timeout_when_port_never_listens(monkeypatch: Any) -> Any:  # noqa: ANN401
    """端口真正未监听时, 重试至预算耗尽返回失败。."""
    from zeroproxy import chain as chain_mod  # noqa: PLC0415
    from zeroproxy import services  # noqa: PLC0415

    monkeypatch.setattr(
        services,
        "tcp_connect_ms",
        lambda host, port, timeout=0.5: (False, -1.0, "ConnectionRefusedError: [Errno 111] Connection refused"),  # noqa: ARG005
    )

    target = {
        "host": "127.0.0.1",
        "port": 8443,
        "uuid": "00000000-0000-0000-0000-000000000001",
        "pbk": "fake_pbk",
        "sid": "fake_sid",
        "sni": "fake.com",
        "flow": "xtls-rprx-vision",
    }
    ok, detail, cost = chain_mod._warm_one("/fake/xray", target, timeout=0.5)  # noqa: RUF059, SLF001
    assert ok is False  # noqa: S101
    assert "入口没在监听" in detail  # noqa: S101


# ---------------------------------------------------------------- 内层 QUIC (Hysteria 2)

def _v2_code(state: dict, host: str = "203.0.113.9", **over) -> str:  # noqa: ANN003
    reality = state["reality"]
    fields = {
        "host": host,
        "port": 8447,
        "uuid": str(uuid_mod.uuid4()),
        "pbk": reality["public_key"],
        "sid": reality["short_id"],
        "sni": reality["server_name"],
        "flow": "xtls-rprx-vision",
        "label": "美国落地",
        "hy_port": 8448,
        "hy_password": "quic-secret-1234",
        "hy_sni": "us.example.com",
    }
    fields.update(over)
    return chain.make_code(**fields)


def _v3_code(
    state: dict,
    host: str = "203.0.113.9",
    pin: str = "ab" * 32,
    **over,  # noqa: ANN003
) -> str:
    reality = state["reality"]
    fields = {
        "host": host,
        "port": 8447,
        "uuid": str(uuid_mod.uuid4()),
        "pbk": reality["public_key"],
        "sid": reality["short_id"],
        "sni": reality["server_name"],
        "flow": "xtls-rprx-vision",
        "label": "美国落地",
        "hy_port": 8448,
        "hy_password": "quic-secret-1234",
        "hy_sni": "us.example.com",
        "hy_cert_sha256": pin,
    }
    fields.update(over)
    return chain.make_code(**fields)


def test_code_v2_carries_quic_credentials(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_code_v2_carries_quic_credentials。."""
    code = _v2_code(config.load_state())
    parsed = chain.parse_code(code)
    assert parsed["hy_port"] == 8448 and parsed["hy_pw"] == "quic-secret-1234"  # noqa: PLR2004, PT018, S101
    assert parsed["hy_sni"] == "us.example.com"  # noqa: S101
    assert parsed["port"] == 8447 and parsed["label"] == "美国落地"  # noqa: PLR2004, PT018, S101
    payload = json.loads(base64.urlsafe_b64decode(code.split("~")[1] + "=="))
    assert payload["v"] == 2 and payload["y"]["p"] == 8448 and payload["r"]["p"] == 8447  # noqa: PLR2004, PT018, S101

    # v1 (老版本生成的码) 照样认, QUIC 字段为空 —— 面板据此把选项置灰
    v1 = chain.parse_code(_fake_code(config.load_state()))
    assert v1["hy_port"] == 0 and v1["hy_pw"] == "" and v1["hy_sni"] == ""  # noqa: PT018, S101


def test_code_v3_carries_the_exit_certificate_pin(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """A new QUIC pair code must carry the remote certificate identity."""
    pin = "0123456789abcdef" * 4
    code = _v3_code(config.load_state(), pin=pin)
    parsed = chain.parse_code(code)
    assert parsed["hy_cert_sha256"] == pin  # noqa: S101
    payload = json.loads(base64.urlsafe_b64decode(code.split("~")[1] + "=="))
    assert payload["v"] == 3 and payload["y"]["c"] == pin  # noqa: PLR2004, PT018, S101


def test_quic_pair_code_rejects_a_malformed_certificate_pin(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """test_quic_pair_code_rejects_a_malformed_certificate_pin。."""
    pin = "not-a-sha256"
    code = _v3_code(config.load_state(), pin=pin)
    with pytest.raises(chain.CodeError, match="证书指纹"):
        chain.parse_code(code)


def test_quic_client_uses_hysteria_certificate_pin_syntax() -> Any:  # noqa: ANN401
    """Hysteria's pin is `insecure: true` + top-level `pinSHA256`, not a cert mapping."""
    from zeroproxy import chain_quic  # noqa: PLC0415

    pin = "fedcba9876543210" * 4
    entry = {
        "host": "203.0.113.9",
        "hy_port": 8448,
        "hy_pw": "quic-secret",
        "hy_sni": "us.example.com",
        "hy_socks_port": 18470,
        "hy_cert_sha256": pin,
    }
    text = chain_quic.client_config(entry, {})
    assert "  insecure: true" in text  # noqa: S101
    assert f'  pinSHA256: "{pin}"' in text  # noqa: S101
    assert "sha256_cert" not in text  # noqa: S101


@pytest.mark.parametrize(
    "bad, hint",  # noqa: PT006
    [
        ({"p": 0, "w": "x", "n": "us.example.com"}, "QUIC 端口"),
        ({"p": 70000, "w": "x", "n": "us.example.com"}, "QUIC 端口"),
        ({"p": 8448, "w": "", "n": "us.example.com"}, "QUIC 密码"),
        ({"p": 8448, "w": "x", "n": "not a sni!"}, "QUIC SNI"),
    ],
)
def test_code_v2_rejects_broken_quic_fields(client: Any, configured: Any, bad: Any, hint: Any) -> Any:  # noqa: ANN401, ARG001
    """坏字段要在粘贴的那一刻说清楚, 不能等落地后客户端一直超时。."""
    reality = config.load_state()["reality"]
    payload = {
        "v": 2,
        "h": "203.0.113.9",
        "n": reality["server_name"],
        "l": "",
        "r": {
            "p": 8447,
            "u": str(uuid_mod.uuid4()),
            "k": reality["public_key"],
            "s": reality["short_id"],
            "f": "xtls-rprx-vision",
        },
        "y": bad,
    }
    raw = json.dumps(payload, separators=(",", ":")).encode()
    code = chain.CODE_SEP.join((chain.CODE_PREFIX, chain._b64e(raw), chain._checksum(raw)))  # noqa: SLF001
    with pytest.raises(chain.CodeError) as exc:
        chain.parse_code(code)
    assert hint in str(exc.value)  # noqa: S101


def test_exit_quic_toggle(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """落地端可以单独开关内层 QUIC; 配对码随之从 v1 变 v2, 关掉时密码一并作废。."""
    from zeroproxy import chain_quic  # noqa: PLC0415

    body = client.post(
        "/api/chain/exit",
        json={"action": "generate", "port": 8666, "hy_enabled": True, "hy_port": 8667},
    ).json()
    ex = body["chain"]["exit"]
    assert ex["enabled"] and ex["hy_enabled"] and ex["hy_port"] == 8667  # noqa: PLR2004, PT018, S101
    assert ex["hy_available"] is (chain_quic.binary() is not None)  # noqa: S101
    first = chain.parse_code(ex["code"])
    assert first["hy_port"] == 8667 and first["hy_pw"]  # noqa: PLR2004, PT018, S101
    from cryptography import x509  # noqa: PLC0415
    from cryptography.hazmat.primitives import hashes  # noqa: PLC0415

    with open(paths_of()["chain_quic_cert"], "rb") as fh:  # noqa: PTH123
        cert = x509.load_pem_x509_certificate(fh.read())
    expected_pin = cert.fingerprint(hashes.SHA256()).hex()
    assert first["hy_cert_sha256"] == expected_pin  # noqa: S101
    assert json.loads(base64.urlsafe_b64decode(ex["code"].split("~")[1] + "=="))["v"] == 3  # noqa: PLR2004, S101
    # 证书按配对码里的 SNI 现签: 两端对不上时 hysteria 服务端会直接 TLS 告警
    assert first["hy_sni"] == chain_quic.exit_sni(config.load_state())  # noqa: S101
    assert os.path.exists(paths_of()["chain_quic_cert"])  # noqa: PTH110, S101
    # 放行步骤里要有 UDP 端口, 否则用户会一直以为是别的问题
    assert any("UDP" in s["name"] for s in body["steps"])  # noqa: S101

    off = client.post("/api/chain/exit", json={"action": "generate", "hy_enabled": False}).json()
    assert off["chain"]["exit"]["hy_enabled"] is False  # noqa: S101
    assert chain.parse_code(off["chain"]["exit"]["code"])["hy_port"] == 0  # noqa: S101

    again = client.post("/api/chain/exit", json={"action": "generate", "hy_enabled": True}).json()
    assert chain.parse_code(again["chain"]["exit"]["code"])["hy_pw"] != first["hy_pw"]  # noqa: S101


def paths_of() -> Any:  # noqa: ANN401
    """paths_of。."""
    from zeroproxy.config import paths  # noqa: PLC0415

    return paths()


def test_entry_quic_transport_wiring(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """选 QUIC 内层: 入口出站变成本地 socks (交给面板托管的 hysteria 客户端)。."""
    from zeroproxy import chain_quic  # noqa: PLC0415

    monkeypatch.setattr(chain_quic, "binary", lambda: "/usr/local/bin/hysteria")
    monkeypatch.setattr(chain, "probe_target", _ok_probe("203.0.113.9"))
    response = client.post(
        "/api/chain/entries",
        json={"code": _v3_code(config.load_state()), "transport": "hysteria2"},
    )
    assert response.status_code == 200, response.text  # noqa: PLR2004, S101
    entry = response.json()["chain"]["entries"][-1]
    assert entry["transport"] == "hysteria2" and entry["hy_socks_port"] > 0  # noqa: PT018, S101
    saved = next(
        row for row in config.load_state()["chain"]["entries"]
        if row["id"] == entry["id"]
    )
    assert saved["hy_cert_sha256"] == "ab" * 32  # noqa: S101
    cfg = xray_config.build_xray_config(config.load_state())
    outbound = next(o for o in cfg["outbounds"] if o["tag"] == f"chain-out-{entry['id']}")
    assert outbound["protocol"] == "socks"  # noqa: S101
    assert outbound["settings"]["port"] == entry["hy_socks_port"]  # noqa: S101
    assert outbound["settings"]["address"] == "127.0.0.1"  # noqa: S101
    # 入口入站照旧是 VLESS Reality (客户端那一段不变)
    inbound = next(i for i in cfg["inbounds"] if i["tag"] == f"chain-{entry['id']}")
    assert inbound["streamSettings"]["security"] == "reality"  # noqa: S101

    # 切回 Reality: 出站变回 VLESS, 本地 socks 端口不再被引用
    back = client.post(
        f"/api/chain/entries/{entry['id']}", json={"transport": "reality"},
    ).json()
    same = back["chain"]["entries"][-1]
    assert same["transport"] == "reality"  # noqa: S101
    outbound = next(
        o for o in xray_config.build_xray_config(config.load_state())["outbounds"]
        if o["tag"] == f"chain-out-{entry['id']}"
    )
    assert outbound["protocol"] == "vless"  # noqa: S101


def test_entry_quic_rejects_a_legacy_code_without_certificate_pin(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_entry_quic_rejects_a_legacy_code_without_certificate_pin。."""
    from zeroproxy import chain_quic  # noqa: PLC0415

    monkeypatch.setattr(chain_quic, "binary", lambda: "/usr/local/bin/hysteria")
    monkeypatch.setattr(chain, "probe_target", _ok_probe("203.0.113.9"))
    response = client.post(
        "/api/chain/entries",
        json={"code": _v2_code(config.load_state()), "transport": "hysteria2"},
    )
    assert response.status_code == 400  # noqa: PLR2004, S101
    assert "证书指纹" in response.json()["error"]  # noqa: S101


def test_entry_quic_needs_credentials_and_binary(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """test_entry_quic_needs_credentials_and_binary。."""
    from zeroproxy import chain_quic  # noqa: PLC0415

    monkeypatch.setattr(chain, "probe_target", _ok_probe())
    # 配对码是 v1 (落地端没开 QUIC) → 明确拒绝, 而不是落一条注定不通的链
    no_creds = client.post(
        "/api/chain/entries",
        json={"code": _fake_code(config.load_state(), host="203.0.113.20"), "transport": "hysteria2"},
    )
    assert no_creds.status_code == 400 and "QUIC" in no_creds.json()["error"]  # noqa: PLR2004, PT018, S101

    monkeypatch.setattr(chain_quic, "binary", lambda: None)
    no_binary = client.post(
        "/api/chain/entries",
        json={"code": _v3_code(config.load_state(), host="203.0.113.21"), "transport": "hysteria2"},
    )
    assert no_binary.status_code == 400 and "hysteria" in no_binary.json()["error"]  # noqa: PLR2004, PT018, S101


HAVE_HYSTERIA = bool(os.environ.get("ZP_HYSTERIA2_BIN"))


@pytest.mark.skipif(not HAVE_HYSTERIA, reason="需要真实 hysteria 二进制 (ZP_HYSTERIA2_BIN)")
def test_quic_processes_start_and_stop(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """真机路径: 面板托管的两个 hysteria 进程按配置起来 / 按配置停掉。."""
    from zeroproxy import chain_quic  # noqa: PLC0415

    monkeypatch.setattr(chain, "probe_target", _ok_probe("203.0.113.9"))
    client.post("/api/chain/exit", json={"action": "generate", "port": 8666, "hy_enabled": True, "hy_port": 8667})
    pin = chain_quic.cert_sha256()
    assert len(pin) == 64  # noqa: PLR2004, S101
    entry = client.post(
        "/api/chain/entries",
        json={"code": _v3_code(config.load_state(), pin=pin), "transport": "hysteria2"},
    ).json()["chain"]["entries"][-1]
    try:
        ok, note = chain_quic.sync(config.load_state())
        assert ok, note  # noqa: S101
        assert chain_quic.running("exit") and chain_quic.running(f"entry-{entry['id']}")  # noqa: PT018, S101
        # 端口没被占: 落地端的证书也应该已经按 SNI 生成
        assert os.path.exists(paths_of()["chain_quic_cert"])  # noqa: PTH110, S101

        client.post(f"/api/chain/entries/{entry['id']}", json={"enabled": False})
        ok, _ = chain_quic.sync(config.load_state())
        assert ok  # noqa: S101
        assert not chain_quic.running(f"entry-{entry['id']}")  # noqa: S101
        assert chain_quic.running("exit")          # 落地端不受影响  # noqa: S101
    finally:
        chain_quic.stop_all()


# ---------------------------------------------------------------- 跨进程认领内层 QUIC

def test_quic_adopts_a_process_started_by_another_applier(home: Any) -> Any:  # noqa: ANN401, ARG001
    """Apply 由 upgrade.sh 拉起时是**独立进程**, 看不到面板内存里的 _PROCS。.

    落地端那个 UDP 端口此刻正被面板起的 hysteria 占着 —— 它必须"认领"那个进程, 而不是
    再起一个。抢的代价不是多一个进程: 新进程 bind 失败退出 → 整步「重载服务」判红 →
    upgrade.sh 在第 6 步回滚整次升级 → 那台机器**再也升不了级** (真机踩到过)。

    这里直接测认领的判据 (pid 活着 + 命令行指着我们的配置 + 配置指纹一致)。.
    .
    """
    from zeroproxy import chain_quic  # noqa: PLC0415

    work = chain_quic.work_dir()
    os.makedirs(work, exist_ok=True)  # noqa: PTH103
    cfg = os.path.join(work, "exit.yaml")  # noqa: PTH118
    with open(cfg, "w", encoding="utf-8") as fh:  # noqa: PTH123
        fh.write("listen: :8448\n")
    # 一个活着、命令行里带我们的配置目录与配置文件的进程。
    # 别用 `sh -c "sleep 30 # <路径>"` 来造: sh 会把这种单命令直接 exec 掉, 命令行
    # 只剩 `sleep 30`, 路径没了 (实测踩到)。这里让 python 常驻并把 cfg 作为参数带上。
    import sys  # noqa: PLC0415
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", cfg])  # noqa: S603
    try:
        fp = chain_quic._fingerprint("listen: :8448\n")  # noqa: SLF001
        assert chain_quic._already_running_elsewhere("exit", fp) is False   # 还没有 pid 文件  # noqa: S101, SLF001

        with open(chain_quic._pid_path("exit"), "w", encoding="utf-8") as fh:  # noqa: PTH123, SLF001
            fh.write(f"{proc.pid} {fp}")
        assert chain_quic._already_running_elsewhere("exit", fp) is True  # noqa: S101, SLF001
        # 配置变了 (指纹不同) 就不是"同一份配置", 该重启 —— 认领只认完全一致的
        assert chain_quic._already_running_elsewhere("exit", "另一个指纹") is False  # noqa: S101, SLF001

        # 老格式 (只有 pid, 没有指纹) 不能误判成"已经在跑", 否则改了配置也不会重启
        with open(chain_quic._pid_path("exit"), "w", encoding="utf-8") as fh:  # noqa: PTH123, SLF001
            fh.write(str(proc.pid))
        assert chain_quic._already_running_elsewhere("exit", fp) is False  # noqa: S101, SLF001
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:  # pragma: no cover - 兜底
            proc.kill()


def test_restart_step_survives_a_broken_inner_quic(configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """内层 QUIC 起不来, 不能让「重载服务」判红。.

    这一步判红 (`ok=False`) 会让 `python -m zeroproxy.apply` 以退出码 1 结束,
    upgrade.sh 于是在第 6 步回滚整次升级 —— 一个可选的链路功能把程序升级彻底卡死。
    核心服务 (nginx / xray / hysteria2) 的结果才决定成败; QUIC 的故障照旧写进说明,
    并另有出口: 面板链式卡片会显示"内层 QUIC 没在跑", 「一键诊断」有独立一项。.
    .
    """
    from zeroproxy import apply as zp_apply  # noqa: PLC0415
    from zeroproxy import chain as chain_mod  # noqa: PLC0415
    from zeroproxy import chain_quic  # noqa: PLC0415
    from zeroproxy import config as zp_config  # noqa: PLC0415

    monkeypatch.setattr(
        chain_quic, "sync",
        lambda state, restart_changed=True: (False, "落地端 QUIC 启动失败 (见 exit.log): bind: address already in use"),  # noqa: ARG005
    )
    monkeypatch.setattr(chain_mod, "warmup_in_background", lambda state: None)  # noqa: ARG005
    monkeypatch.setattr(zp_apply.services, "bin_path", lambda name: "/bin/true")  # noqa: ARG005
    monkeypatch.setattr(zp_apply.services, "service_state", lambda name: "active")  # noqa: ARG005
    monkeypatch.setattr(zp_apply.services, "restart_service", lambda name, timeout=0: (True, "已重启"))  # noqa: ARG005
    monkeypatch.setattr(zp_apply.services, "reload_service", lambda name, timeout=0: (True, "已重载"))  # noqa: ARG005

    ok, detail = zp_apply.restart_services(zp_config.load_state())
    assert ok is True, detail                              # 步骤成功 → 升级不会被回滚  # noqa: S101
    assert "QUIC" in detail and "✗" in detail              # 故障仍然如实写在说明里  # noqa: PT018, S101


def test_diagnose_reports_a_dead_inner_quic(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """既然「重载服务」不再因内层 QUIC 判红, 它的故障就必须在诊断里有独立一项。."""
    from zeroproxy import chain_quic  # noqa: PLC0415

    monkeypatch.setattr(chain, "probe_target", _ok_probe("203.0.113.9"))
    monkeypatch.setattr(chain_quic, "status", lambda state: {"exit": False})  # noqa: ARG005
    client.post("/api/chain/exit",
                json={"action": "generate", "port": 8666, "hy_enabled": True, "hy_port": 8667})

    checks = {c["name"]: c for c in client.get("/api/diagnose").json()["checks"]}
    assert "链式内层 QUIC" in checks, "要求跑内层 QUIC 却没起进程时, 诊断必须报出来"  # noqa: S101
    assert checks["链式内层 QUIC"]["ok"] is False  # noqa: S101
    assert checks["链式内层 QUIC"]["fixable"] is True  # noqa: S101


def test_quic_already_running_elsewhere_requires_matching_cmdline(monkeypatch: Any, tmp_path: Any) -> Any:  # noqa: ANN401
    """跨进程认领必须严格核对 PID 命令行属于自身 key.yaml，拒绝无关系统进程。."""
    from zeroproxy import chain_quic  # noqa: PLC0415

    monkeypatch.setattr(chain_quic, "work_dir", lambda: str(tmp_path))
    # 写一个假 pid
    key = "entry-test"
    with open(tmp_path / f"{key}.pid", "w") as fh:  # noqa: PTH123
        fh.write("99999\nfake-fingerprint\n")

    # 模拟系统存在 PID 99999，但其 cmdline 是无关进程 (如 systemd 或 python)  # noqa: RUF003
    monkeypatch.setattr(chain_quic, "_cmdline", lambda pid: "systemd --user")  # noqa: ARG005
    monkeypatch.setattr(chain_quic, "_port_in_use", lambda k: True)  # noqa: ARG005

    assert chain_quic._already_running_elsewhere(key, "fake-fingerprint") is False  # noqa: S101, SLF001
    assert chain_quic._already_running_elsewhere(key, "other-fingerprint") is False  # noqa: S101, SLF001

    # 匹配自身工作目录与 key.yaml 时方可认领
    our_cmd = f"/usr/local/bin/hysteria server -c {tmp_path}/{key}.yaml"
    monkeypatch.setattr(chain_quic, "_cmdline", lambda pid: our_cmd)  # noqa: ARG005
    assert chain_quic._already_running_elsewhere(key, "fake-fingerprint") is True  # noqa: S101, SLF001


# ---------------------------------------------------------------- P1-1 / P2-7 证书固定闭环

def _quic_entry(state: dict, **over) -> dict:  # noqa: ANN003
    """造一条 state 里的 QUIC 内层条目 (默认模拟旧 v2 配对码落地: 没有 pin)。."""
    entry = {
        "id": uuid_mod.uuid4().hex[:8],
        "label": "旧 QUIC 落地",
        "host": "203.0.113.77",
        "port": 8447,
        "uuid": str(uuid_mod.uuid4()),
        "pbk": state["reality"]["public_key"],
        "sid": state["reality"]["short_id"],
        "sni": state["reality"]["server_name"],
        "flow": "",
        "transport": "hysteria2",
        "hy_port": 8448,
        "hy_pw": "old-quic-secret",
        "hy_sni": "us.example.com",
        "hy_cert_sha256": "",
        "hy_socks_port": 18470,
        "local_port": 18466,
        "enabled": True,
        "default_out": False,
        "created_at": int(time.time()),
    }
    entry.update(over)
    return entry


def _with_entries(state: dict, *entries: dict) -> dict:
    state.setdefault("chain", {}).setdefault("entries", []).extend(entries)
    return state


def test_legacy_quic_entry_without_pin_is_flagged(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """旧 v2 配对码落地的 QUIC 条目没有证书指纹 → 诊断必须报出来 (P1-1)。.

    v2.12.12 只修了"新增条目"; state 里已存在的条目继续以 insecure 运行, 面板
    以前没有任何出口能看到它们。这里锁住 unpinned_quic_entries / diagnose_items。.
    .
    """
    state = config.load_state()
    legacy = _quic_entry(state)
    _with_entries(state, legacy)
    assert chain.unpinned_quic_entries(state) == [  # noqa: S101
        {"id": legacy["id"], "label": "旧 QUIC 落地", "host": "203.0.113.77", "port": 8448},
    ]
    items = {item["id"]: item for item in chain.diagnose_items(state)}
    assert items["chain_quic_pin"]["ok"] is False  # noqa: S101
    assert "证书指纹" in items["chain_quic_pin"]["detail"]  # noqa: S101
    assert "重新生成配对码" in items["chain_quic_pin"]["hint"]  # noqa: S101
    # 字段与 _diagnose 的项一套 (name 是给现前端渲染的兼容别名)
    assert {"id", "name", "title", "ok", "detail", "hint", "fixable"} <= set(items["chain_quic_pin"])  # noqa: S101

    # 有指纹的条目不再算"旧条目"
    legacy["hy_cert_sha256"] = "ab" * 32
    assert chain.unpinned_quic_entries(state) == []  # noqa: S101
    assert {i["id"]: i for i in chain.diagnose_items(state)}["chain_quic_pin"]["ok"] is True  # noqa: S101

    # 停用也照样是隐患: 重新启用后它又会以 insecure 跑起来
    legacy["hy_cert_sha256"] = ""
    legacy["enabled"] = False
    assert [e["id"] for e in chain.unpinned_quic_entries(state)] == [legacy["id"]]  # noqa: S101
    # Reality 内层条目与 QUIC 无关, 不进这个清单
    _with_entries(state, _quic_entry(state, transport="reality"))
    assert [e["id"] for e in chain.unpinned_quic_entries(state)] == [legacy["id"]]  # noqa: S101


def test_diagnose_does_not_compare_remote_pin_to_local_certificate(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """本机证书与远端 pin 互相独立；本机证书读取失败仍需要报告。."""
    from zeroproxy import chain_quic  # noqa: PLC0415

    monkeypatch.setattr(chain_quic, "cert_pin", lambda: ("f" * 64, ""))   # 落地端当前指纹
    state = config.load_state()
    state.setdefault("chain", {})["exit"] = {
        "enabled": True, "hy_enabled": True, "hy_password": "x",
        "hy_port": 8448, "port": 8447, "uuid": "u",
    }
    entry = _quic_entry(state, hy_cert_sha256="a" * 64)
    _with_entries(state, entry)
    items = {i["id"]: i for i in chain.diagnose_items(state)}
    assert items["chain_quic_pin_mismatch"]["ok"] is True  # noqa: S101
    assert "远端证书" in items["chain_quic_pin_mismatch"]["detail"]  # noqa: S101
    assert items["chain_quic_pin"]["ok"] is True  # noqa: S101
    # Local certificate unreadability remains actionable, independent of remote pins.
    monkeypatch.setattr(chain_quic, "cert_pin", lambda: ("", "证书读取失败"))
    items = {i["id"]: i for i in chain.diagnose_items(state)}
    assert items["chain_quic_pin_mismatch"]["ok"] is False  # noqa: S101
    assert "读取失败" in items["chain_quic_pin_mismatch"]["detail"]  # noqa: S101


def test_cert_pin_separates_not_configured_from_read_failure(configured: Any) -> Any:  # noqa: ANN401, ARG001
    """P3-2: "没开 QUIC"和"证书读不出来"必须能区分 (以前都静默返回空串)。."""
    from zeroproxy import chain_quic  # noqa: PLC0415

    p = paths_of()
    os.makedirs(os.path.dirname(p["chain_quic_cert"]), exist_ok=True)  # noqa: PTH103, PTH120
    # 文件不存在 = 这台机器还没配 QUIC 内层, 不是错误
    assert chain_quic.cert_pin() == ("", "")  # noqa: S101
    with open(p["chain_quic_cert"], "w", encoding="utf-8") as fh:  # noqa: PTH123
        fh.write("not a pem")
    pin, reason = chain_quic.cert_pin()
    assert pin == "" and "证书指纹读取失败" in reason  # noqa: PT018, S101
    assert chain_quic.cert_sha256() == ""  # noqa: S101
    with open(os.path.join(chain_quic.work_dir(), "panel.log"), encoding="utf-8") as fh:  # noqa: PTH118, PTH123
        assert "证书指纹读取失败" in fh.read()  # noqa: S101


def test_exit_cert_resign_is_recorded(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """P2-7: 落地端重签证书会让既有 pin 全部失效, 必须留痕并说出来。."""
    from zeroproxy import chain_quic  # noqa: PLC0415

    client.post(
        "/api/chain/exit",
        json={"action": "generate", "port": 8666, "hy_enabled": True, "hy_port": 8667},
    )
    first = chain_quic.cert_pin()[0]
    assert len(first) == 64  # noqa: PLR2004, S101
    monkeypatch.setattr(chain_quic, "_cert_sans", lambda path: set())   # 模拟 SAN 变化 → 重签  # noqa: ARG005
    ok, detail = chain_quic.ensure_exit_cert(config.load_state())
    assert ok is True  # noqa: S101
    assert "重签" in detail and "重新配对" in detail  # noqa: PT018, S101
    assert chain_quic.cert_pin()[0] != first  # noqa: S101
    with open(os.path.join(chain_quic.work_dir(), "panel.log"), encoding="utf-8") as fh:  # noqa: PTH118, PTH123
        assert "重签" in fh.read()  # noqa: S101


def test_chain_quic_does_not_spawn_an_unpinned_client(configured: Any) -> Any:  # noqa: ANN401, ARG001
    """没有 pin 的旧条目 → 不托管它的 hysteria 客户端 (宁可链路不通也不无校验运行)。."""
    from zeroproxy import chain_quic  # noqa: PLC0415

    state = config.load_state()
    legacy = _quic_entry(state)
    _with_entries(state, legacy)
    assert chain_quic.desired(state) == []  # noqa: S101
    legacy["hy_cert_sha256"] = "ab" * 32
    specs = chain_quic.desired(state)
    assert [s["key"] for s in specs] == [f"entry-{legacy['id']}"]  # noqa: S101
    assert f'pinSHA256: "{"ab" * 32}"' in specs[0]["yaml"]  # noqa: S101


def test_restart_step_skips_but_does_not_fail_on_an_enabled_unpinned_entry(configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """P1-1: 启用中的旧 v2 条目 → 跳过它的 QUIC 客户端 (fail-closed), 但**不判红**。.

    判红会让 `python -m zeroproxy.apply` 退出码 1 → upgrade.sh 回滚整次升级, 老部署
    就永远升不上来。安全兜底靠两处: 不生成 insecure 客户端 + 诊断里 chain_quic_pin
    仍是红项 (面板链式卡片也有 needs_repair 红条)。.
    .
    """
    from zeroproxy import apply as zp_apply  # noqa: PLC0415
    from zeroproxy import chain as chain_mod  # noqa: PLC0415
    from zeroproxy import chain_quic  # noqa: PLC0415

    state = config.load_state()
    legacy = _quic_entry(state)
    _with_entries(state, legacy)
    synced: list[int] = []
    monkeypatch.setattr(
        chain_quic, "sync",
        lambda state, restart_changed=True: synced.append(1) or (True, ""),  # noqa: ARG005
    )
    monkeypatch.setattr(chain_mod, "warmup_in_background", lambda state: None)  # noqa: ARG005
    monkeypatch.setattr(zp_apply.services, "bin_path", lambda name: "/bin/true")  # noqa: ARG005
    monkeypatch.setattr(zp_apply.services, "service_state", lambda name: "active")  # noqa: ARG005
    monkeypatch.setattr(zp_apply.services, "restart_service", lambda name, timeout=0: (True, "已重启"))  # noqa: ARG005
    monkeypatch.setattr(zp_apply.services, "reload_service", lambda name, timeout=0: (True, "已重载"))  # noqa: ARG005

    ok, detail = zp_apply.restart_services(state)
    assert ok is True, detail                       # 不阻断 apply / 升级  # noqa: S101
    assert "⚠" in detail and "缺少证书指纹" in detail and "重新配对" in detail  # noqa: PT018, S101
    assert synced == []                             # 没有生成无身份校验的客户端配置  # noqa: S101
    assert any(row["action"] == "chain_quic_pin_blocked" for row in state["audit"])  # noqa: S101
    # 诊断仍是红项 (真正的告警出口)  # noqa: ERA001
    assert {i["id"]: i for i in chain_mod.diagnose_items(state)}["chain_quic_pin"]["ok"] is False  # noqa: S101
    # verify_listeners 不会因为被跳过的 QUIC SOCKS 端口判红: 它不在"应当监听"清单里
    wanted = {port for port, _, _ in zp_apply._wanted_ports(state)}  # noqa: SLF001
    assert legacy["hy_socks_port"] not in wanted  # noqa: S101
    assert legacy["local_port"] in wanted           # 入口 Xray 入站照旧要验  # noqa: S101


def test_restart_step_only_warns_for_a_disabled_unpinned_quic_entry(configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """已停用的旧 QUIC 条目只提示, 不阻断 apply (升级回滚的代价太大)。."""
    from zeroproxy import apply as zp_apply  # noqa: PLC0415
    from zeroproxy import chain as chain_mod  # noqa: PLC0415
    from zeroproxy import chain_quic  # noqa: PLC0415

    state = config.load_state()
    _with_entries(state, _quic_entry(state, enabled=False))
    synced: list[int] = []
    monkeypatch.setattr(
        chain_quic, "sync",
        lambda state, restart_changed=True: synced.append(1) or (True, ""),  # noqa: ARG005
    )
    monkeypatch.setattr(chain_mod, "warmup_in_background", lambda state: None)  # noqa: ARG005
    monkeypatch.setattr(zp_apply.services, "bin_path", lambda name: "/bin/true")  # noqa: ARG005
    monkeypatch.setattr(zp_apply.services, "service_state", lambda name: "active")  # noqa: ARG005
    monkeypatch.setattr(zp_apply.services, "restart_service", lambda name, timeout=0: (True, "已重启"))  # noqa: ARG005
    monkeypatch.setattr(zp_apply.services, "reload_service", lambda name, timeout=0: (True, "已重载"))  # noqa: ARG005

    ok, detail = zp_apply.restart_services(state)
    assert ok is True, detail  # noqa: S101
    assert "缺少证书指纹" in detail and "重新启用前需要重新配对" in detail  # noqa: PT018, S101
    assert synced                     # 正常路径照旧跑  # noqa: S101


def test_hysteria_validate_rejects_broken_configs(configured: Any) -> Any:  # noqa: ANN401, ARG001
    """P2-12: 坏 YAML / 缺段必须在 apply 重启 Hysteria 之前被拦下。."""
    from zeroproxy import hysteria_config  # noqa: PLC0415

    good = hysteria_config.build_hysteria_config(config.load_state())
    assert hysteria_config.validate(good) == []  # noqa: S101
    bad_yaml = hysteria_config.validate("listen: [0.0.0.0:8443\n")
    assert bad_yaml and "YAML" in bad_yaml[0]  # noqa: PT018, S101
    missing = " ".join(hysteria_config.validate('listen: "0.0.0.0:8443"\n'))
    assert "auth" in missing and "tls" in missing  # noqa: PT018, S101
    wrong_auth = hysteria_config.validate(
        'listen: "0.0.0.0:8443"\n'
        'auth:\n  type: password\n  password: ""\n'
        "tls:\n  cert: /tmp/c.pem\n  key: /tmp/k.pem\n",
    )
    assert any("password" in problem for problem in wrong_auth)  # noqa: S101
    bad_listen = hysteria_config.validate(
        'listen: "0.0.0.0:99999"\n'
        'auth:\n  type: password\n  password: "x"\n'
        "tls:\n  cert: /tmp/c.pem\n  key: /tmp/k.pem\n",
    )
    assert any("端口" in problem for problem in bad_listen)  # noqa: S101


def test_apply_hysteria_step_fails_on_a_broken_generated_config(configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """生成器写出坏配置时, 该步必须失败 (不能只看证书文件在不在)。."""
    from zeroproxy import apply as zp_apply  # noqa: PLC0415
    from zeroproxy import hysteria_config  # noqa: PLC0415

    p = paths_of()

    def write_broken(state: dict) -> None:  # noqa: ARG001
        """write_broken。."""
        with open(p["hysteria_config"], "w", encoding="utf-8") as fh:  # noqa: PTH123
            fh.write("listen: [0.0.0.0:8443\n")

    monkeypatch.setattr(hysteria_config, "write_hysteria_config", write_broken)
    ok, detail = zp_apply.gen_hysteria(config.load_state())
    assert ok is False  # noqa: S101
    assert "校验" in detail and "YAML" in detail  # noqa: PT018, S101


@pytest.mark.parametrize("bad_version", [{"a": 1}, [1, 2], "v3"])
def test_code_rejects_a_non_numeric_version_with_code_error(configured: Any, bad_version: Any) -> Any:  # noqa: ANN401, ARG001
    """P3-1: `v` 是 dict/list 时以前抛 TypeError → 路由 500; 现在统一 CodeError。."""
    reality = config.load_state()["reality"]
    payload = {
        "v": bad_version,
        "h": "203.0.113.9",
        "n": reality["server_name"],
        "l": "",
        "p": 8447,
        "u": str(uuid_mod.uuid4()),
        "k": reality["public_key"],
        "s": reality["short_id"],
        "f": "xtls-rprx-vision",
    }
    raw = json.dumps(payload, separators=(",", ":")).encode()
    code = chain.CODE_SEP.join((chain.CODE_PREFIX, chain._b64e(raw), chain._checksum(raw)))  # noqa: SLF001
    with pytest.raises(chain.CodeError):
        chain.parse_code(code)


def test_restart_step_does_not_warn_about_unrelated_remote_pins(configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """角色混用时，不能因为本机和远端 pin 不同就报告远端证书失效。."""
    from zeroproxy import apply as zp_apply  # noqa: PLC0415
    from zeroproxy import chain as chain_mod  # noqa: PLC0415
    from zeroproxy import chain_quic  # noqa: PLC0415

    monkeypatch.setattr(chain_quic, "cert_pin", lambda: ("f" * 64, ""))   # 落地端重签后的新指纹
    state = config.load_state()
    state.setdefault("chain", {})["exit"] = {
        "enabled": True, "hy_enabled": True, "hy_password": "x",
        "hy_port": 8448, "port": 8447, "uuid": "u",
    }
    _with_entries(state, _quic_entry(state, hy_cert_sha256="a" * 64))
    synced: list[int] = []
    monkeypatch.setattr(
        chain_quic, "sync",
        lambda state, restart_changed=True: synced.append(1) or (True, ""),  # noqa: ARG005
    )
    monkeypatch.setattr(chain_mod, "warmup_in_background", lambda state: None)  # noqa: ARG005
    monkeypatch.setattr(zp_apply.services, "bin_path", lambda name: "/bin/true")  # noqa: ARG005
    monkeypatch.setattr(zp_apply.services, "service_state", lambda name: "active")  # noqa: ARG005
    monkeypatch.setattr(zp_apply.services, "restart_service", lambda name, timeout=0: (True, "已重启"))  # noqa: ARG005
    monkeypatch.setattr(zp_apply.services, "reload_service", lambda name, timeout=0: (True, "已重载"))  # noqa: ARG005

    ok, detail = zp_apply.restart_services(state)
    assert ok is True, detail                       # 不能因为 pin 过期把整步判红  # noqa: S101
    assert "过期" not in detail and "⚠" not in detail  # noqa: PT018, S101
    assert synced                                   # QUIC 进程照常对齐  # noqa: S101
    assert not any(row["action"] == "chain_quic_pin_warning" for row in state["audit"])  # noqa: S101


def test_diagnose_endpoint_reports_an_unpinned_legacy_quic_entry(client: Any, configured: Any) -> Any:  # noqa: ANN401, ARG001
    """端到端接线：state 里的旧 v2 QUIC 条目要出现在 /api/diagnose 的结果里。.

    routes.py 由 api-security 接线 (调 chain.diagnose_items), 这里锁住"函数名/字段
    约定"真的跑通 —— 只测 chain 侧会漏掉接线断了的情况。.
    .
    """
    state = config.load_state()
    _with_entries(state, _quic_entry(state))
    config.save_state(state)

    checks = {c["name"]: c for c in client.get("/api/diagnose").json()["checks"]}
    assert "链式 QUIC 证书固定" in checks, "旧 v2 QUIC 条目必须被一键诊断报出来"  # noqa: S101
    assert checks["链式 QUIC 证书固定"]["ok"] is False  # noqa: S101
    assert checks["链式 QUIC 证书固定"]["id"] == "chain_quic_pin"  # noqa: S101
    assert "证书指纹" in checks["链式 QUIC 证书固定"]["detail"]  # noqa: S101

    # 仪表盘的链式卡片同样要标记"需要重新配对"
    view = client.get("/api/dashboard").json()["chain"]
    entry = next(e for e in view["entries"] if e["host"] == "203.0.113.77")
    assert entry["pin_ok"] is False and entry["needs_repair"] is True  # noqa: PT018, S101


def test_used_ports_reserve_hy_bridge_and_skip_disabled_quic(home: Any) -> Any:  # noqa: ANN401, ARG001
    """QUIC 关掉时不再占 hy_port; 默认出口给 Hy2 的回环口始终预留。."""
    state = config.load_state()
    state["chain"]["exit"].update(enabled=True, port=8666, hy_enabled=False, hy_port=8667)
    used = chain.used_ports(state)
    assert 8666 in used  # noqa: PLR2004, S101
    assert 8667 not in used  # noqa: PLR2004, S101
    assert xray_config.CHAIN_HY_BRIDGE_PORT in used  # noqa: S101
    state["chain"]["exit"]["hy_enabled"] = True
    assert 8667 in chain.used_ports(state)  # noqa: PLR2004, S101


def test_points_at_self_covers_public_ip(home: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """配对码写成公网 IP 时也要拦住自连。."""
    from zeroproxy import services  # noqa: PLC0415

    state = config.load_state()
    state["domain"] = DOMAIN
    state["chain"]["exit"].update(enabled=True, port=8666)
    monkeypatch.setattr(services, "public_ip", lambda: {"ip": "198.51.100.20", "at": 1})
    assert chain.points_at_self(state, {"host": "198.51.100.20", "port": 8666})  # noqa: S101
    assert not chain.points_at_self(state, {"host": "198.51.100.21", "port": 8666})  # noqa: S101


def test_landing_names_pin_default_exit(home: Any) -> Any:  # noqa: ANN401, ARG001
    """落地组成员把默认出口排到第一位。."""
    state = config.load_state()
    state["chain"]["entries"] = [
        {"id": "hk", "label": "香港", "enabled": True, "default_out": False},
        {"id": "us", "label": "美国", "enabled": True, "default_out": True},
    ]
    names = ["ZeroProxy 链式 · 香港", "ZeroProxy 链式 · 美国", "ZeroProxy VLESS Reality"]
    assert share_links.landing_names_for(state, names) == [  # noqa: S101
        "ZeroProxy 链式 · 美国",
        "ZeroProxy 链式 · 香港",
    ]


def test_exit_peers_parses_ss_and_netstat_lines() -> Any:  # noqa: ANN401
    """套接字表两种写法都能抽出入口地址。."""
    assert chain._peer_host_from_socket_line(  # noqa: SLF001, S101
        "0 0 10.0.0.8:8447 203.0.113.9:54321", "8447",
    ) == "203.0.113.9"
    assert chain._peer_host_from_socket_line(  # noqa: SLF001, S101
        "tcp4  0  0  192.168.1.2.8447  198.51.100.8.54321  ESTABLISHED", "8447",
    ) == "198.51.100.8"
    assert chain._peer_host_from_socket_line(  # noqa: SLF001, S101
        "0 0 10.0.0.8:8447 127.0.0.1:9", "8447",
    ) == ""


def test_fallback_tick_switches_default_when_probe_fails(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401, ARG001
    """Fallback 只在默认出口探测失败时改道。."""
    first = _add_entry(client, monkeypatch, label="美国")
    second = _add_entry(client, monkeypatch, label="日本")
    client.post(f"/api/chain/entries/{first['id']}", json={"default_out": True})
    with config.locked():
        state = config.load_state()
        state["chain"]["failover"] = "fallback"
        config.save_state(state)

    def fake_probe(target: dict, timeout: float = 10.0, state: dict | None = None) -> dict:  # noqa: ARG001
        if target.get("host") == first["host"]:
            return {"ok": False, "probe_ok": True, "ms": None, "exit_ip": "", "detail": "down"}
        return {
            "ok": True, "probe_ok": True, "ms": 12.0, "tcp_ms": 8.0,
            "exit_ip": second["host"], "detail": "ok",
        }

    monkeypatch.setattr(chain, "probe_target", fake_probe)
    from zeroproxy import apply, change_guard  # noqa: PLC0415

    monkeypatch.setattr(change_guard, "active", lambda state: False)  # noqa: ARG005
    monkeypatch.setattr(apply, "reapply", lambda *_a, **_k: [])
    switched = chain.fallback_tick()
    assert switched  # noqa: S101
    entries = config.load_state()["chain"]["entries"]
    assert next(e for e in entries if e["id"] == first["id"])["default_out"] is False  # noqa: S101
    assert next(e for e in entries if e["id"] == second["id"])["default_out"] is True  # noqa: S101


def test_clash_landing_group_defaults_to_pinned_exit(client: Any, configured: Any, monkeypatch: Any) -> Any:  # noqa: ANN401
    """Clash 落地组默认成员是默认出口, 不再 fallback 自动换 IP。."""
    first = _add_entry(client, monkeypatch, label="香港")
    second = _add_entry(client, monkeypatch, label="美国")
    client.post(f"/api/chain/entries/{second['id']}", json={"default_out": True})
    clash = _sub(client, configured, "clash").text
    landing = clash.split("name: 🌍 落地节点")[1].split("name:")[0]
    assert "type: select" in landing  # noqa: S101
    us = f"ZeroProxy 链式 · {second['label']}"
    hk = f"ZeroProxy 链式 · {first['label']}"
    assert landing.find(us) < landing.find(hk)  # noqa: S101
