"""ZeroProxy for Mac 零参数配对、.zpconnect 导出与 sing-box 订阅回归测试。."""
from __future__ import annotations

import base64
import hashlib
import json
import re
import subprocess
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from conftest import DOMAIN, PASSWORD, USERNAME

REPO_ROOT = Path(__file__).resolve().parents[2]
BUNDLED_SINGBOX = REPO_ROOT / "macos" / "dist" / "ZeroProxy.app" / "Contents" / "Resources" / "bin" / "sing-box"


def _login(client: Any) -> None:  # noqa: ANN401
    res = client.post("/api/login", json={"username": USERNAME, "password": PASSWORD})
    assert res.status_code == 200, res.text  # noqa: PLR2004, S101


def _decode_zpm1(code: str) -> dict[str, Any]:
    parts = code.split("~")
    assert len(parts) == 3 and parts[0] == "ZPM1"  # noqa: PLR2004, PT018, S101
    pad = "=" * ((4 - len(parts[1]) % 4) % 4)
    raw = base64.urlsafe_b64decode(parts[1] + pad)
    expected = hashlib.sha256(raw).hexdigest()[:6]
    assert parts[2] == expected  # noqa: S101
    return json.loads(raw.decode("utf-8"))


def test_pair_returns_mac_zero_param_bundle_and_profile(client: Any, configured: Any) -> None:  # noqa: ANN401, ARG001
    """POST /api/devices/pair returns deep link, ZPM1 code, and downloadable .zpconnect profile."""
    _login(client)
    res = client.post("/api/devices/pair", json={"label": "Mac"})
    assert res.status_code == 200, res.text  # noqa: PLR2004, S101
    data = res.json()

    assert data["deep_link"].startswith("zeroproxy://pair?")  # noqa: S101
    parsed = urlparse(data["deep_link"])
    qs = parse_qs(parsed.query)
    assert qs["code"] == [data["code"]]  # noqa: S101
    assert DOMAIN in qs["panel"][0]  # noqa: S101
    assert qs["insecure"][0] in ("0", "1")  # noqa: S101

    wire = _decode_zpm1(data["connect_code"])
    assert wire["c"] == data["code"]  # noqa: S101
    assert wire["d"] == DOMAIN  # noqa: S101
    assert wire["p"] == qs["panel"][0]  # noqa: S101

    prof_res = client.get(data["profile_url"])
    assert prof_res.status_code == 200, prof_res.text  # noqa: PLR2004, S101
    assert ".zpconnect" in prof_res.headers.get("content-disposition", "")  # noqa: S101
    prof = prof_res.json()
    assert prof["format"] == "zeroproxy-mac-connect"  # noqa: S101
    assert prof["code"] == data["code"]  # noqa: S101
    assert prof["domain"] == DOMAIN  # noqa: S101

    # Unknown code returns 404
    assert client.get("/api/devices/pair/NO_SUCH_CODE/profile").status_code == 404  # noqa: PLR2004, S101


def test_mac_desktop_pair_does_not_trigger_router_core_download(client: Any, configured: Any, monkeypatch: Any, tmp_path: Path) -> None:  # noqa: ANN401, ARG001
    """Pairing a Mac desktop device skips OpenWrt mihomo/geo downloads and returns sing-box subscription URL."""
    from zeroproxy.routes import clients as clients_route  # noqa: PLC0415

    called: list[str] = []
    monkeypatch.setattr(clients_route.router_client, "ensure_core_async", lambda *_a, **_kw: called.append("core"))
    monkeypatch.setattr(clients_route.router_client, "ensure_geo_async", lambda *_a, **_kw: called.append("geo"))

    _login(client)
    pair = client.post("/api/devices/pair", json={"label": "MacBook Pro"}).json()

    reg_res = client.post(
        "/c/pair",
        json={
            "code": pair["code"],
            "kind": "desktop",
            "hostname": "MacBook-Pro",
            "model": "Mac16,1",
            "arch": "arm64",
            "os": "macOS 15.3",
            "version": "1.0.0",
        },
    )
    assert reg_res.status_code == 200, reg_res.text  # noqa: PLR2004, S101
    reg = reg_res.json()
    assert reg["kind"] == "desktop"  # noqa: S101
    assert reg["domain"] == DOMAIN  # noqa: S101
    assert "format=singbox" in reg["sub_singbox"]  # noqa: S101
    assert called == []  # noqa: S101

    # Fetch sing-box 1.14+ subscription with Bearer secret
    sub_res = client.get(
        f"/c/sub/{reg['id']}?format=singbox-next&rules=smart",
        headers={"Authorization": f"Bearer {reg['secret']}"},
    )
    assert sub_res.status_code == 200, sub_res.text  # noqa: PLR2004, S101
    sb = sub_res.json()
    assert "outbounds" in sb and "route" in sb  # noqa: PT018, S101
    tags = {o.get("tag") for o in sb["outbounds"]}
    assert "🚀 节点选择" in tags  # noqa: S101
    assert "♻️ 自动选择" in tags  # noqa: S101
    assert sb["route"]["rules"][0] == {"action": "sniff"}  # noqa: S101

    # Heartbeat reports Mac online + connected
    hb = client.post(
        "/c/report",
        headers={"Authorization": f"Bearer {reg['secret']}"},
        json={
            "device": reg["id"],
            "actual": True,
            "rev": reg["rev"],
            "applied_rev": reg["rev"],
            "healthy": True,
            "version": "1.0.0",
            "arch": "arm64",
            "os": "macOS 15.3",
            "report": {"mode": "system-proxy", "node": "auto", "covered": "apps"},
        },
    )
    assert hb.status_code == 200, hb.text  # noqa: PLR2004, S101

    # If the bundled sing-box binary is built locally, validate patched runtime configs end-to-end
    if BUNDLED_SINGBOX.is_file():
        for mode in ("smartProxy", "enhancedTun"):
            patched = json.loads(json.dumps(sb))
            inbounds: list[dict[str, Any]] = [
                {"type": "mixed", "tag": "mixed-in", "listen": "127.0.0.1", "listen_port": 2080},
            ]
            if mode == "enhancedTun":
                inbounds.append({
                    "type": "tun",
                    "tag": "tun-in",
                    "address": ["172.19.0.1/30"],
                    "mtu": 1480,
                    "auto_route": True,
                    "strict_route": True,
                    "stack": "mixed",
                })
            patched["inbounds"] = inbounds
            patched.setdefault("experimental", {})
            patched["experimental"]["clash_api"] = {"external_controller": "127.0.0.1:19095", "secret": "testsecret"}
            patched["experimental"]["cache_file"] = {"enabled": True, "path": str(tmp_path / "zp-test-cache.db"), "store_rdrc": True}
            if mode == "enhancedTun":
                patched["route"]["rules"].insert(1, {"protocol": "dns", "action": "hijack-dns"})
                patched["dns"] = {
                    "servers": [
                        {"type": "local", "tag": "local-dns"},
                        {"type": "https", "tag": "proxy-dns", "server": "1.1.1.1", "path": "/dns-query", "detour": "🚀 节点选择"},
                    ],
                    "rules": [{"domain_suffix": ["lan", "local", "home.arpa"], "server": "local-dns"}],
                    "final": "proxy-dns",
                    "strategy": "prefer_ipv4",
                }
                patched["route"]["default_domain_resolver"] = "local-dns"
                patched["route"]["auto_detect_interface"] = True
            insert_at = 2 if mode == "enhancedTun" else 1
            patched["route"]["rules"].insert(insert_at, {"domain": [DOMAIN], "action": "route", "outbound": "direct"})

            proc = subprocess.run(  # noqa: S603
                [str(BUNDLED_SINGBOX), "check", "-c", "/dev/stdin"],
                input=json.dumps(patched),
                text=True,
                capture_output=True,
                check=False,
            )
            assert proc.returncode == 0, f"sing-box check failed ({mode}): {proc.stderr}"  # noqa: S101


def test_mac_app_download_endpoint_requires_auth_and_serves_dmg(client: Any, configured: Any, tmp_path: Path, monkeypatch: Any) -> None:  # noqa: ANN401, ARG001
    """GET /api/mac-app/download requires login and streams cached/built ZeroProxy-macOS-arm64.dmg."""
    from zeroproxy.routes import clients as clients_route  # noqa: PLC0415

    client.post("/api/logout")
    assert client.get("/api/mac-app/download").status_code == 401  # noqa: PLR2004, S101

    _login(client)
    fake_dmg = tmp_path / "ZeroProxy-macOS-arm64.dmg"
    fake_dmg.write_bytes(b"0" * 2048 + b"koly" + b"\x00" * 508)
    assert clients_route._valid_archive(fake_dmg, "dmg")  # noqa: S101, SLF001
    monkeypatch.setattr(clients_route, "_resolve_mac_app_archive", lambda _arch, _fmt="dmg": fake_dmg)

    res = client.get("/api/mac-app/download")
    assert res.status_code == 200  # noqa: PLR2004, S101
    assert res.headers.get("content-type", "").startswith("application/x-apple-diskimage")  # noqa: S101
    assert "ZeroProxy-macOS-arm64.dmg" in res.headers.get("content-disposition", "")  # noqa: S101


def test_mac_one_line_installer_script_and_pkg_endpoint(client: Any, configured: Any, tmp_path: Path, monkeypatch: Any) -> None:  # noqa: ANN401, ARG001
    """GET /c/mac/{code} emits a valid bash installer and /c/mac/{code}/pkg streams the ZIP gated by pair code."""
    from zeroproxy.routes import clients as clients_route  # noqa: PLC0415

    _login(client)
    pair = client.post("/api/devices/pair", json={"label": "Mac"}).json()
    code = pair["code"]
    assert f"/c/mac/{code}" in pair["mac_install_command"]  # noqa: S101
    assert "| bash" in pair["mac_install_command"]  # noqa: S101

    script_res = client.get(f"/c/mac/{code}")
    assert script_res.status_code == 200  # noqa: PLR2004, S101
    script_body = script_res.text
    assert f"/c/mac/{code}/pkg" in script_body  # noqa: S101
    assert "xattr -dr com.apple.quarantine" in script_body  # noqa: S101
    assert "zeroproxy://pair?" in script_body  # noqa: S101

    # Verify generated bash script passes real `bash -n` syntax check
    chk = subprocess.run(["bash", "-n"], input=script_body, text=True, capture_output=True, check=False)  # noqa: S607
    assert chk.returncode == 0, f"bash -n failed: {chk.stderr}"  # noqa: S101

    # Expired/unknown code returns readable error script (exits non-zero)
    bad = client.get("/c/mac/INVALID_CODE")
    assert bad.status_code == 200  # noqa: PLR2004, S101
    assert "exit 2" in bad.text  # noqa: S101

    # /c/mac/{code}/pkg streams ZIP when code is valid and 404 when invalid
    fake_zip = tmp_path / "ZeroProxy-macOS-arm64.zip"
    fake_zip.write_bytes(b"PK\x03\x04" + b"0" * 2048)
    monkeypatch.setattr(clients_route, "_resolve_mac_app_archive", lambda _arch, _fmt="zip": fake_zip)

    pkg_ok = client.get(f"/c/mac/{code}/pkg?arch=arm64")
    assert pkg_ok.status_code == 200  # noqa: PLR2004, S101
    assert pkg_ok.content.startswith(b"PK\x03\x04")  # noqa: S101
    assert client.get("/c/mac/INVALID_CODE/pkg").status_code == 404  # noqa: PLR2004, S101


def test_mac_in_app_update_heartbeat_and_device_download(client: Any, configured: Any, tmp_path: Path, monkeypatch: Any) -> None:  # noqa: ANN401, ARG001
    """Desktop heartbeat includes mac_app version; /c/mac/app/latest and /download enforce device Bearer auth."""
    from zeroproxy import __mac_app_version__  # noqa: PLC0415
    from zeroproxy.routes import clients as clients_route  # noqa: PLC0415

    _login(client)
    pair = client.post("/api/devices/pair", json={"label": "Mac"}).json()
    reg = client.post(
        "/c/pair",
        json={"code": pair["code"], "kind": "desktop", "hostname": "Mac", "arch": "arm64", "os": "macOS 15", "version": "1.2.0"},
    ).json()

    fake_zip = tmp_path / "ZeroProxy-macOS-arm64.zip"
    fake_zip.write_bytes(b"PK\x03\x04" + b"0" * 2048)
    monkeypatch.setattr(clients_route, "_desktop_update_ready", lambda *_a, **_k: (True, fake_zip, None, ""))
    monkeypatch.setattr(clients_route, "_resolve_mac_app_archive", lambda _arch, _fmt="zip": fake_zip)

    headers = {"Authorization": f"Bearer {reg['secret']}"}
    hb = client.post("/c/report", headers=headers, json={"device": reg["id"], "actual": False, "version": "1.2.0"})
    assert hb.status_code == 200, hb.text  # noqa: PLR2004, S101
    assert hb.json()["mac_app"]["version"] == __mac_app_version__  # noqa: S101
    assert hb.json()["mac_app"]["download_path"] == "/c/mac/app/download"  # noqa: S101

    latest = client.get(f"/c/mac/app/latest?device={reg['id']}", headers=headers)
    assert latest.status_code == 200  # noqa: PLR2004, S101
    assert latest.json()["version"] == __mac_app_version__  # noqa: S101

    assert client.get(f"/c/mac/app/latest?device={reg['id']}", headers={"Authorization": "Bearer wrong"}).status_code == 403  # noqa: PLR2004, S101

    dl = client.get(f"/c/mac/app/download?device={reg['id']}&arch=arm64", headers=headers)
    assert dl.status_code == 200  # noqa: PLR2004, S101
    assert dl.content.startswith(b"PK\x03\x04")  # noqa: S101
    assert client.get(f"/c/mac/app/download?device={reg['id']}", headers={"Authorization": "Bearer wrong"}).status_code == 403  # noqa: PLR2004, S101


def test_mac_client_self_reported_version_matches_panel() -> None:
    """ConnectionController.appVersion must equal __mac_app_version__.

    v5.3.11 bumped the panel's __mac_app_version__ to 1.3.3 but left the Swift
    constant at 1.3.2: every client then self-reported 1.3.2, saw a permanent
    "new version available" banner, and re-installing never silenced it.
    """
    from zeroproxy import __mac_app_version__  # noqa: PLC0415

    src = (
        REPO_ROOT / "macos" / "Sources" / "ZeroProxyMac" / "Services" / "ConnectionController.swift"
    ).read_text(encoding="utf-8")
    match = re.search(r'static let appVersion = "([^"]+)"', src)
    assert match is not None, "appVersion constant not found in ConnectionController.swift"  # noqa: S101
    assert match.group(1) == __mac_app_version__  # noqa: S101
