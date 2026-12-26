"""全协议底层深度加固回归测试 (VLESS Reality / XHTTP / WS / Trojan / Hysteria 2 / dae / sysctl)."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
import yaml
from cryptography import x509
from cryptography.hazmat.primitives.asymmetric import ec

from zeroproxy import (
    chain_quic,
    config,
    dae_config,
    hysteria_config,
    nginx_config,
    services,
    share_links,
    xray_config,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_vless_reality_hardening_short_ids_max_time_diff_and_mptcp(
    client: Any, configured: Any,  # noqa: ANN401, ARG001
) -> None:
    """Reality: 有 short_id 时不混入空串、开启 maxTimeDiff 防重放、链式入站透传 MPTCP、URI 带 spx."""
    state = config.load_state()
    state["mptcp"] = True
    state["chain"]["exit"] = {"enabled": True, "port": 8447, "uuid": "11111111-1111-1111-1111-111111111111"}
    xcfg = xray_config.build_xray_config(state)

    rin = next(i for i in xcfg["inbounds"] if i["tag"] == "vless-reality")
    rs = rin["streamSettings"]["realitySettings"]
    assert rs["shortIds"] == [state["reality"]["short_id"]]  # noqa: S101
    assert "" not in rs["shortIds"]  # noqa: S101
    assert rs["maxTimeDiff"] == 60000  # noqa: PLR2004, S101

    cexit = next(i for i in xcfg["inbounds"] if i["tag"] == "chain-exit")
    assert cexit["streamSettings"]["sockopt"].get("tcpMptcp") is True  # noqa: S101

    lvl0 = xcfg["policy"]["levels"]["0"]
    assert lvl0["handshake"] == 4  # noqa: PLR2004, S101
    assert lvl0["connIdle"] == 300  # noqa: PLR2004, S101

    uri = share_links.share_links(state)["vless-reality"]
    qs = parse_qs(urlsplit(uri).query)
    assert qs["spx"] == ["/"]  # noqa: S101


def test_xhttp_singbox_compatibility_guard_and_server_post_cap(
    client: Any, configured: Any,  # noqa: ANN401, ARG001
) -> None:
    """XHTTP: 服务端限制单包大小; sing-box 仅在 auto/stream-one 输出兼容 http 传输, packet-up 自动跳过."""
    state = config.load_state()
    xcfg = xray_config.build_xray_config(state)
    xin = next(i for i in xcfg["inbounds"] if i["tag"] == "vless-xhttp")
    assert xin["streamSettings"]["xhttpSettings"]["scMaxEachPostBytes"] == 1000000  # noqa: PLR2004, S101

    sb_auto = json.loads(share_links.singbox_profile(state, next_gen=True))
    assert any(o.get("tag") == "ZeroProxy VLESS XHTTP Reality" for o in sb_auto["outbounds"])  # noqa: S101

    state["xhttp"]["mode"] = "packet-up"
    sb_pkt = json.loads(share_links.singbox_profile(state, next_gen=True))
    assert not any(o.get("tag") == "ZeroProxy VLESS XHTTP Reality" for o in sb_pkt["outbounds"])  # noqa: S101


def test_vless_ws_nginx_anti_probe_no_buffering_and_early_data(
    client: Any, configured: Any,  # noqa: ANN401, ARG001
) -> None:
    """WS: Nginx 拦截非 Upgrade 探针、关缓冲与票据; 客户端补 ALPN http/1.1 与 0-RTT Early Data."""
    state = config.load_state()
    conf = nginx_config.build_nginx_conf(state)
    assert 'if ($http_upgrade !~* "^websocket$")' in conf  # noqa: S101
    assert "proxy_buffering off;" in conf  # noqa: S101
    assert "proxy_cache off;" in conf  # noqa: S101
    assert "proxy_redirect off;" in conf  # noqa: S101
    assert "ssl_session_tickets off;" in conf  # noqa: S101
    assert "server_tokens off;" in conf  # noqa: S101

    uri = share_links.share_links(state)["vless-ws"]
    assert parse_qs(urlsplit(uri).query)["alpn"] == ["http/1.1"]  # noqa: S101

    clash = yaml.safe_load(share_links.clash_profile(state))
    ws_clash = next(p for p in clash["proxies"] if p.get("network") == "ws")
    assert ws_clash["alpn"] == ["http/1.1"]  # noqa: S101
    assert ws_clash["ws-opts"]["max-early-data"] == 2048  # noqa: PLR2004, S101
    assert ws_clash["ws-opts"]["early-data-header-name"] == "Sec-WebSocket-Protocol"  # noqa: S101

    sb = json.loads(share_links.singbox_profile(state, next_gen=True))
    ws_sb = next(o for o in sb["outbounds"] if o.get("tag") == "ZeroProxy VLESS WebSocket")
    assert ws_sb["tls"]["alpn"] == ["http/1.1"]  # noqa: S101
    assert ws_sb["transport"]["max_early_data"] == 2048  # noqa: PLR2004, S101
    assert ws_sb["transport"]["early_data_header_name"] == "Sec-WebSocket-Protocol"  # noqa: S101


def test_trojan_plaintext_fallback_tls_hardening_and_uri_fp(
    client: Any, configured: Any,  # noqa: ANN401, ARG001
) -> None:
    """Trojan: 明文 80 回落、TLS 1.2-1.3 + ALPN + rejectUnknownSni、URI 带 fp=chrome."""
    state = config.load_state()
    xcfg = xray_config.build_xray_config(state)
    tin = next(i for i in xcfg["inbounds"] if i["tag"] == "trojan")
    assert tin["settings"]["fallbacks"][0]["dest"].endswith(":80")  # noqa: S101
    tls = tin["streamSettings"]["tlsSettings"]
    assert tls["minVersion"] == "1.2"  # noqa: S101
    assert tls["maxVersion"] == "1.3"  # noqa: S101
    assert tls["alpn"] == ["http/1.1", "h2"]  # noqa: S101
    assert tls["rejectUnknownSni"] is True  # noqa: S101

    uri = share_links.share_links(state)["trojan"]
    assert parse_qs(urlsplit(uri).query)["fp"] == ["chrome"]  # noqa: S101


def test_hysteria2_le_cert_reuse_selfsigned_pin_ecdsa_and_bbr_sync(
    client: Any, configured: Any, tmp_path: Path,  # noqa: ANN401, ARG001
) -> None:
    """Hysteria 2: 自签 ECDSA P-256 + pinSHA256; 有 LE 真证书时优先复用并关闭 insecure; BBR 同步."""
    state = config.load_state()
    # 1. 自签证书升级为 ECDSA P-256
    c_file = tmp_path / "hy-cert.pem"
    k_file = tmp_path / "hy-key.pem"
    ok, _ = services.generate_self_signed("example.com", str(c_file), str(k_file))
    assert ok  # noqa: S101
    parsed_cert = x509.load_pem_x509_certificate(c_file.read_bytes())
    assert isinstance(parsed_cert.public_key(), ec.EllipticCurvePublicKey)  # noqa: S101

    # 2. 自签场景: 服务端用自签 + udpIdleTimeout=60s + URI 携带 pinSHA256 防 MITM
    p = config.paths()
    assert services.generate_self_signed(state["domain"], p["hysteria_cert"], p["hysteria_key"])[0]  # noqa: S101
    state["hysteria_congestion"] = "standard"
    hy_yaml = yaml.safe_load(hysteria_config.build_hysteria_config(state))
    assert hy_yaml["quic"]["udpIdleTimeout"] == "60s"  # noqa: S101
    assert "udpIdleTimeout: 60s" in chain_quic.server_config(state)  # noqa: S101

    hy_uri = share_links.share_links(state)["hysteria2"]
    hy_qs = parse_qs(urlsplit(hy_uri).query)
    assert hy_qs["insecure"] == ["1"]  # noqa: S101
    assert len(hy_qs["pinSHA256"][0]) == 64  # noqa: PLR2004, S101

    clash = yaml.safe_load(share_links.clash_profile(state))
    hy_clash = next(p for p in clash["proxies"] if p.get("type") == "hysteria2")
    assert hy_clash["alpn"] == ["h3"]  # noqa: S101
    assert hy_clash["bbr-profile"] == "standard"  # noqa: S101
    assert hy_clash["skip-cert-verify"] is True  # noqa: S101

    # 3. Let's Encrypt 真证书场景: 服务端复用 LE 证书, 全客户端关闭 insecure 零 MITM
    state["cert"] = {
        "type": "letsencrypt",
        "issuer": "Let's Encrypt",
        "cert_file": str(c_file),
        "key_file": str(k_file),
        "not_after": 9999999999,
    }
    hy_le_yaml = yaml.safe_load(hysteria_config.build_hysteria_config(state))
    assert hy_le_yaml["tls"]["cert"] == str(c_file)  # noqa: S101
    assert hy_le_yaml["tls"]["key"] == str(k_file)  # noqa: S101

    hy_le_uri = share_links.share_links(state)["hysteria2"]
    hy_le_qs = parse_qs(urlsplit(hy_le_uri).query)
    assert hy_le_qs["insecure"] == ["0"]  # noqa: S101
    assert "pinSHA256" not in hy_le_qs  # noqa: S101

    clash_le = yaml.safe_load(share_links.clash_profile(state))
    hy_clash_le = next(p for p in clash_le["proxies"] if p.get("type") == "hysteria2")
    assert hy_clash_le["skip-cert-verify"] is False  # noqa: S101

    sb_le = json.loads(share_links.singbox_profile(state, next_gen=True))
    hy_sb_le = next(o for o in sb_le["outbounds"] if o.get("type") == "hysteria2")
    assert hy_sb_le["tls"]["insecure"] is False  # noqa: S101
    assert hy_sb_le["tls"]["alpn"] == ["h3"]  # noqa: S101


def test_dae_uses_utls_and_scripts_keep_udp_sysctl_and_renew_hook_sync(
    client: Any, configured: Any,  # noqa: ANN401, ARG001
) -> None:
    """Dae 使用 uTLS 模拟 Chrome; install.sh/upgrade.sh/services.py 续期钩子与 UDP 调优完全同步."""
    state = config.load_state()
    text, _ = dae_config.render(state, "https://proxy.example.com")
    assert "tls_implementation: utls" in text  # noqa: S101
    assert "utls_imitate: chrome_auto" in text  # noqa: S101

    assert "systemctl restart hysteria2" in services.RENEW_HOOK_BODY  # noqa: S101
    for script_name in ("install.sh", "upgrade.sh"):
        script_text = (REPO_ROOT / script_name).read_text(encoding="utf-8")
        assert "systemctl restart hysteria2" in script_text  # noqa: S101
        assert "net.ipv4.udp_rmem_min = 16384" in script_text  # noqa: S101
        assert "net.core.optmem_max = 65536" in script_text  # noqa: S101


def test_singbox_real_binary_check_accepts_hardened_profiles(
    client: Any, configured: Any, tmp_path: Path,  # noqa: ANN401, ARG001
) -> None:
    """P1-19: 优先读 ZP_SINGBOX_BIN (CI 与本地通用), 兜底 PATH 或本地打包产物, 跑真实 sing-box check."""
    import os  # noqa: PLC0415
    import shutil  # noqa: PLC0415

    env_bin = os.environ.get("ZP_SINGBOX_BIN", "").strip()
    candidates = [
        Path(env_bin) if env_bin else None,
        Path(shutil.which("sing-box") or "") if shutil.which("sing-box") else None,
        REPO_ROOT / "macos" / "dist" / "ZeroProxy.app" / "Contents" / "Resources" / "bin" / "sing-box",
    ]
    sb_bin = next((p for p in candidates if p is not None and p.is_file()), None)
    if sb_bin is None:
        pytest.skip("需要真实 sing-box 二进制 (ZP_SINGBOX_BIN)")
    state = config.load_state()
    for name, body in (
        ("desktop.json", share_links.singbox_profile(state, next_gen=True)),
        ("android.json", share_links.singbox_android_profile(state)),
    ):
        cfg_file = tmp_path / name
        cfg_file.write_text(body, encoding="utf-8")
        proc = subprocess.run(  # noqa: S603
            [str(sb_bin), "check", "-c", str(cfg_file)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"{name}: {proc.stderr}"  # noqa: S101
