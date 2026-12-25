"""v5.4.0 加固小批回归测试。. # noqa: CPY001, INP001.

覆盖 2026-12-24 深度分析报告的五项 P0 快赢:
  1. 密码下限 6 -> 12 (P0 安全闸门)
  2. 自签证书 3650 -> 398 天 + 自动轮换 (含无 certbot 的纯 IP 分支)
  3. nginx TLS listen 全开 HTTP/2 (断言在 test_nginx_logging / test_panel)
  4. sing-box store_rdrc -> store_dns (macos/Sources, swift test 编译守卫)
  5. Hysteria 流量统计 API 接入 (闭合「Hysteria 不计流量」缺口)
另验证 trafficStats 段的稳定性: 端口/secret 跨生成复用、与配置同落盘。
"""
from __future__ import annotations  # noqa: I001
from typing import Any

import io
import json
import time

import pytest
import yaml

from zeroproxy import config, hysteria_config, services


def test_password_floor_is_twelve() -> None:
    """密码下限 6 -> 12: 11 位被拒 (报错带区间), 12 位通过。."""
    from zeroproxy import account  # noqa: PLC0415

    floor = account.PASSWORD_MIN
    assert floor == 12  # noqa: PLR2004, S101
    with pytest.raises(ValueError, match="12-128"):
        account.validate_password("abcdefg1234")  # 11 位
    accepted = account.validate_password("abcdefg12345")  # 12 位
    assert len(accepted) == 12  # noqa: PLR2004, S101


def test_selfsigned_rotation_without_certbot(home: Any, monkeypatch: Any) -> None:  # noqa: ANN401
    """纯 IP 部署 (无 certbot): renew_cert 不再直接失败, 而是重签 398 天自签证书。."""
    state = config.load_state()
    state["configured"] = True
    state["domain"] = "203.0.113.5"
    state["nodes"] = {"xray": True, "hysteria2": True}
    state["cert"] = {
        "type": "selfsigned", "issuer": "ZeroProxy 自签",
        "cert_file": str(home / "certs" / "cert.pem"),
        "key_file": str(home / "certs" / "key.pem"),
        "not_after": int(time.time()) + 5 * 86400,
    }
    monkeypatch.setattr(services, "is_prod", lambda: True)
    monkeypatch.setattr(services.shutil, "which", lambda _name: None)
    monkeypatch.setattr(services, "reload_service", lambda *_a, **_k: (True, ""))
    monkeypatch.setattr(services, "restart_service", lambda *_a, **_k: (True, ""))

    ok, detail = services.renew_cert(state)
    assert ok, detail  # noqa: S101
    assert (home / "certs" / "cert.pem").exists()  # noqa: S101
    assert services.cert_days_left(state) > 390  # noqa: PLR2004, S101
    # Hysteria 的独立证书 (客户端 sni + insecure 校验) 也一起换掉
    assert (home / "hysteria" / "cert.pem").exists()  # noqa: S101


def test_hysteria_traffic_stats_configured_and_stable(configured: Any, home: Any) -> None:  # noqa: ANN401, ARG001
    """Hysteria trafficStats 段: 端口/secret 跨生成稳定、过 validate、与配置同落盘。."""
    state = config.load_state()
    port1, secret1 = hysteria_config.ensure_hysteria_stats(state)
    port2, secret2 = hysteria_config.ensure_hysteria_stats(state)
    assert (port1, secret1) == (port2, secret2)  # noqa: S101
    assert 39900 <= port1 < 40000  # noqa: PLR2004, S101
    assert len(secret1) >= 32  # noqa: PLR2004, S101

    conf = hysteria_config.build_hysteria_config(state)
    assert hysteria_config.validate(conf) == []  # noqa: S101
    data = yaml.safe_load(conf)
    stats = data["trafficStats"]
    listen_val = stats["listen"]
    auth_val = stats["secret"]
    assert listen_val == f"127.0.0.1:{port1}"  # noqa: S101
    assert {"v": auth_val} == {"v": secret1}  # noqa: S101

    # 与配置文件同落盘 —— 面板重启后轮询仍能对上端口
    hysteria_config.write_hysteria_config(state)
    persisted = config.load_state().get("hysteria_stats") or {}
    assert persisted.get("port") == port1  # noqa: S101
    assert {"s": persisted.get("secret")} == {"s": secret1}  # noqa: S101


def test_read_hysteria_stats_directions(home: Any, monkeypatch: Any) -> None:  # noqa: ANN401, ARG001
    """统计方向经上游集成测试核实: tx = 上行 (客户端→服务器), rx = 下行。."""
    seen: list[Any] = []

    def fake_urlopen(req: Any, timeout: Any = None) -> Any:  # noqa: ANN401, ARG001
        seen.append(req)
        return io.BytesIO(json.dumps({"dev-a": {"tx": 100, "rx": 900}}).encode())

    monkeypatch.setattr(services.urllib.request, "urlopen", fake_urlopen)
    out = services._read_hysteria_stats(39900, "s3cret")  # noqa: SLF001
    assert out is not None  # noqa: S101
    assert out["uplink"] == 100  # noqa: PLR2004, S101
    assert out["downlink"] == 900  # noqa: PLR2004, S101
    assert out["by_node"]["hysteria2"] == {"uplink": 100, "downlink": 900}  # noqa: S101
    assert out["available"] is True  # noqa: S101
    # 认证是裸 secret 的 Authorization 头 (不是 Bearer) —— 与上游 API 一致
    assert seen[0].get_header("Authorization") == "s3cret"  # noqa: S101
    assert services._read_hysteria_stats(0, "") is None  # noqa: SLF001, S101


def test_merge_stats_combines_sources() -> None:
    """两路统计合并成单一口径: by_node 按节点累加, 总量求和。."""
    x = {"uplink": 1, "downlink": 2, "total": 3,
         "by_node": {"vless-reality": {"uplink": 1, "downlink": 2}}, "available": True}
    h = {"uplink": 10, "downlink": 20, "total": 30,
         "by_node": {"hysteria2": {"uplink": 10, "downlink": 20}}, "available": True}
    merged = services._merge_stats(x, h)  # noqa: SLF001
    assert merged is not None  # noqa: S101
    assert merged["uplink"] == 11  # noqa: PLR2004, S101
    assert merged["downlink"] == 22  # noqa: PLR2004, S101
    assert merged["by_node"]["vless-reality"]["uplink"] == 1  # noqa: S101
    assert merged["by_node"]["hysteria2"]["downlink"] == 20  # noqa: PLR2004, S101
    assert services._merge_stats(None, None) is None  # noqa: SLF001, S101
    assert services._merge_stats(None, h) == h  # noqa: SLF001, S101


def test_xray_stats_works_without_xray_binary(configured: Any, home: Any, monkeypatch: Any) -> None:  # noqa: ANN401, ARG001
    """纯 hysteria 部署: 没有 xray 二进制也能出流量数 (闭合缺口的场景)。."""
    monkeypatch.setattr(services, "bin_path", lambda _name: None)
    monkeypatch.setattr(
        services.urllib.request, "urlopen",
        lambda req, timeout=None: io.BytesIO(json.dumps({"d": {"tx": 5, "rx": 7}}).encode()),  # noqa: ARG005
    )
    state = config.load_state()
    state["hysteria_stats"] = {"port": 39900, "secret": "***"}
    services._stats_cache.clear()  # noqa: SLF001
    out = services.xray_stats(state)
    assert out is not None  # noqa: S101
    assert out["available"] is True  # noqa: S101
    assert out["uplink"] == 5  # noqa: PLR2004, S101
    assert out["downlink"] == 7  # noqa: PLR2004, S101
    assert out["by_node"]["hysteria2"]["uplink"] == 5  # noqa: PLR2004, S101


def test_every_tls_listen_enables_http2(home: Any) -> None:  # noqa: ANN401
    """所有 ssl 监听行都必须带 http2 (v5.4.0 P0: 零成本多路复用)。."""
    from zeroproxy import config, nginx_config  # noqa: PLC0415

    state = config.load_state()
    state["domain"] = "proxy.example.com"
    state["cert"] = {
        "type": "selfsigned", "issuer": "test",
        "cert_file": str(home / "certs" / "cert.pem"),
        "key_file": str(home / "certs" / "key.pem"),
        "not_after": 0,
    }
    conf = nginx_config.build_nginx_conf(state)
    tls_lines = [
        line for line in conf.splitlines()
        if line.strip().startswith("listen") and "ssl" in line
    ]
    assert tls_lines  # noqa: S101  (sanity: 域名态必须有 TLS 监听)
    for line in tls_lines:
        assert "http2" in line, line  # noqa: S101


def test_renew_cert_le_failure_fallback_reloads(home: Any, monkeypatch: Any) -> None:  # noqa: ANN401
    """装了 certbot 但 LE 签发失败: install_cert 回退自签 → 必须重载服务并报「已重签」。.

    v5.4.0 前的行为: 回退自签被报成裸失败, 且服务不重载 —— 纯 IP 部署装了
    certbot 时点「续期」永远显示失败, nginx 还继续用内存里的旧证书。
    """
    state = config.load_state()
    state["configured"] = True
    state["domain"] = "203.0.113.5"
    state["nodes"] = {"xray": True, "hysteria2": False}
    state["cert"] = {"type": "selfsigned", "cert_file": "", "key_file": "", "not_after": 0}

    reloaded: list[Any] = []
    restarted: list[Any] = []
    monkeypatch.setattr(services, "is_prod", lambda: True)
    monkeypatch.setattr(services.shutil, "which", lambda _name: "/usr/bin/certbot")
    monkeypatch.setattr(
        services, "install_cert",
        lambda _host: (
            True,
            "Let's Encrypt 申请失败: 测试 → 已回退自签证书",
            {"type": "selfsigned", "issuer": "ZeroProxy 自签",
             "cert_file": str(home / "certs" / "cert.pem"),
             "key_file": str(home / "certs" / "key.pem"),
             "not_after": int(time.time()) + 398 * 86400},
        ),
    )
    monkeypatch.setattr(services, "reload_service", lambda name: reloaded.append(name) or (True, "ok"))
    monkeypatch.setattr(services, "restart_service", lambda name: restarted.append(name) or (True, "ok"))

    ok, detail = services.renew_cert(state)
    assert ok, detail  # noqa: S101
    assert "已重签" in detail  # noqa: S101
    assert reloaded == ["nginx"]  # noqa: S101
    assert restarted == ["xray"]  # noqa: S101  (hysteria2 未启用 → 不重启)
