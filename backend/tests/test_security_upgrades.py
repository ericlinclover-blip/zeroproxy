"""v2.23.0 安全与供应链升级回归测试。. # noqa: CPY001, INP001.

覆盖:
  1. RFC 6238 TOTP 算法、时间步防重放、一次性恢复码、CLI 紧急关闭 (`z totp-reset`)
  2. 登录 2FA 闭环 (不泄露 2FA 状态的错误密码、totp_required 提示、防爆破限流、恢复码登录)
  3. TOTP 绑定/启用/防覆盖/重发恢复码/关闭全流程 + Dashboard 非敏感视图
  4. 在线会话查看与按 sid 精确踢出 (绝不返回原始 Cookie token)
  5. 主订阅令牌一键轮换 (旧 /sub/<old> 失效、新 /sub/<new> 生效、路由器设备凭据不受影响)
  6. state.json v7 -> v8 迁移与加密备份/恢复保留 TOTP 状态
  7. install.sh 官方 GitHub Release JSON + SHA-256 digest 解析与 HyNetworks 仓库迁移.
.
"""
from __future__ import annotations  # noqa: I001
from typing import Any

import base64
import contextlib
import json
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from zeroproxy import cli, config, main, totp

REPO_ROOT = Path(__file__).resolve().parents[2]
DOMAIN = "sec.example.com"
USERNAME = "admin"
PASSWORD = "StrongPassword!2026"  # noqa: S105



@contextlib.contextmanager
def _setup_client(tmp_path: Path, monkeypatch: Any) -> Any:  # noqa: ANN401
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("ZP_HOME", str(home))
    monkeypatch.setenv("ZP_GEODATA_AUTO", "0")
    monkeypatch.setenv("ZP_WIREGUARD_AUTO", "0")
    monkeypatch.setenv("ZP_CHANGE_GUARD_AUTO", "0")
    monkeypatch.setenv("ZP_PUBLIC_IP", "0")
    app = main.create_app()
    with TestClient(app) as client:
        res = client.post(
            "/api/setup",
            json={"domain": DOMAIN, "username": USERNAME, "password": PASSWORD},
        )
        assert res.status_code == 200, res.text  # noqa: PLR2004, S101
        yield client


def test_totp_rfc6238_vector_and_replay_protection() -> Any:  # noqa: ANN401
    # RFC 6238 SHA-1 test seed "12345678901234567890" -> Base32 GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ
    """test_totp_rfc6238_vector_and_replay_protection。."""
    secret = base64.b32encode(b"12345678901234567890").decode("ascii").rstrip("=")
    # RFC 6238 Appendix B: T=59 -> 94287082 (6 digits: 287082)
    assert totp.totp_code(secret, at=59) == "287082"  # noqa: S101
    # T=1111111109 -> 07081804 (6 digits: 081804)
    assert totp.totp_code(secret, at=1111111109) == "081804"  # noqa: S101

    # Skew ±1 works, and replay on same/older step is rejected
    step = totp.verify_totp(secret, "287082", at=59, last_step=-1)
    assert step == 1  # noqa: S101
    assert totp.verify_totp(secret, "287082", at=59, last_step=step) is None  # noqa: S101
    assert totp.verify_totp(secret, "287082", at=89, last_step=-1) == 1  # previous step within skew  # noqa: S101


def test_totp_full_lifecycle_login_recovery_and_cli_reset(tmp_path: Any, monkeypatch: Any) -> Any:  # noqa: ANN401
    """test_totp_full_lifecycle_login_recovery_and_cli_reset。."""
    with _setup_client(tmp_path, monkeypatch) as client:
        _run_totp_lifecycle(client, monkeypatch)


def _run_totp_lifecycle(client: TestClient, monkeypatch: Any) -> Any:  # noqa: ANN401

    # 1. Start setup requires correct current password
    bad_pw = client.post("/api/security/totp/setup", json={"current_password": "wrong"})
    assert bad_pw.status_code == 403  # noqa: PLR2004, S101

    setup_res = client.post("/api/security/totp/setup", json={"current_password": PASSWORD})
    assert setup_res.status_code == 200  # noqa: PLR2004, S101
    bundle = setup_res.json()
    secret = bundle["secret"]
    assert bundle["uri"].startswith("otpauth://totp/ZeroProxy:")  # noqa: S101
    assert bundle["qr_svg"].startswith("data:image/svg+xml;base64,")  # noqa: S101

    # 2. Invalid code fails to enable
    bad_en = client.post(
        "/api/security/totp/enable",
        json={"current_password": PASSWORD, "code": "000000"},
    )
    assert bad_en.status_code == 400  # noqa: PLR2004, S101

    # 3. Valid TOTP enables 2FA and returns 8 recovery codes once
    code_now = totp.totp_code(secret)
    en_res = client.post(
        "/api/security/totp/enable",
        json={"current_password": PASSWORD, "code": code_now},
    )
    assert en_res.status_code == 200, en_res.text  # noqa: PLR2004, S101
    en_body = en_res.json()
    recovery_codes = en_body["recovery_codes"]
    assert len(recovery_codes) == totp.RECOVERY_COUNT  # noqa: S101
    assert en_body["security"]["totp"]["enabled"] is True  # noqa: S101
    assert en_body["security"]["totp"]["recovery_remaining"] == totp.RECOVERY_COUNT  # noqa: S101
    # Dashboard must never expose raw TOTP secret or hashes
    assert secret not in json.dumps(en_body)  # noqa: S101

    # 4. Cannot overwrite active TOTP via /setup without disabling first
    dup_setup = client.post("/api/security/totp/setup", json={"current_password": PASSWORD})
    assert dup_setup.status_code == 409  # noqa: PLR2004, S101

    # 5. Logout and test login security invariants
    assert client.post("/api/logout").status_code == 200  # noqa: PLR2004, S101

    # Wrong password must NOT leak totp_required
    wrong_pw = client.post("/api/login", json={"username": USERNAME, "password": "wrong-password"})
    assert wrong_pw.status_code == 401  # noqa: PLR2004, S101
    assert not wrong_pw.json().get("totp_required")  # noqa: S101

    # Correct password without TOTP prompts totp_required
    need_2fa = client.post("/api/login", json={"username": USERNAME, "password": PASSWORD})
    assert need_2fa.status_code == 401  # noqa: PLR2004, S101
    assert need_2fa.json().get("totp_required") is True  # noqa: S101

    # Replaying the exact same step used during enable fails
    replay = client.post(
        "/api/login",
        json={"username": USERNAME, "password": PASSWORD, "totp_code": code_now},
    )
    assert replay.status_code == 401  # noqa: PLR2004, S101
    assert replay.json().get("totp_required") is True  # noqa: S101

    # Login with a single-use recovery code succeeds (case/hyphen insensitive)
    rec = recovery_codes[0]
    ok_rec = client.post(
        "/api/login",
        json={"username": USERNAME, "password": PASSWORD, "totp_code": rec.replace("-", "").lower()},
    )
    assert ok_rec.status_code == 200  # noqa: PLR2004, S101

    # Same recovery code cannot be reused
    assert client.post("/api/logout").status_code == 200  # noqa: PLR2004, S101
    reuse_rec = client.post(
        "/api/login",
        json={"username": USERNAME, "password": PASSWORD, "totp_code": rec},
    )
    assert reuse_rec.status_code == 401  # noqa: PLR2004, S101

    # 6. CLI emergency reset (`z totp-reset`) disables TOTP cleanly
    lines = []
    monkeypatch.setattr(cli, "_out", lines.append)
    assert cli.main(["totp-reset"]) == 0  # noqa: S101
    assert any("已关闭" in line for line in lines)  # noqa: S101
    assert totp.enabled(config.load_state()) is False  # noqa: S101

    # Now password-only login works again
    plain_login = client.post("/api/login", json={"username": USERNAME, "password": PASSWORD})
    assert plain_login.status_code == 200  # noqa: PLR2004, S101


def test_totp_regenerate_and_disable_via_api(tmp_path: Any, monkeypatch: Any) -> Any:  # noqa: ANN401
    """test_totp_regenerate_and_disable_via_api。."""
    with _setup_client(tmp_path, monkeypatch) as client:
        _run_totp_regen_disable(client, monkeypatch)


def _run_totp_regen_disable(client: TestClient, monkeypatch: Any) -> Any:  # noqa: ANN401
    setup_res = client.post("/api/security/totp/setup", json={"current_password": PASSWORD})
    secret = setup_res.json()["secret"]

    t0 = 1_760_000_000
    monkeypatch.setattr(totp.time, "time", lambda: float(t0))
    en = client.post(
        "/api/security/totp/enable",
        json={"current_password": PASSWORD, "code": totp.totp_code(secret, at=t0)},
    )
    assert en.status_code == 200  # noqa: PLR2004, S101
    old_codes = en.json()["recovery_codes"]

    # Advance 1 step (30s) and regenerate recovery codes
    t1 = t0 + 30
    monkeypatch.setattr(totp.time, "time", lambda: float(t1))
    regen = client.post(
        "/api/security/totp/recovery/regenerate",
        json={"current_password": PASSWORD, "code": totp.totp_code(secret, at=t1)},
    )
    assert regen.status_code == 200  # noqa: PLR2004, S101
    new_codes = regen.json()["recovery_codes"]
    assert len(new_codes) == totp.RECOVERY_COUNT  # noqa: S101
    assert set(new_codes) != set(old_codes)  # noqa: S101

    # Old recovery code cannot disable TOTP
    bad_dis = client.post(
        "/api/security/totp/disable",
        json={"current_password": PASSWORD, "code": old_codes[0]},
    )
    assert bad_dis.status_code == 400  # noqa: PLR2004, S101

    # New recovery code disables TOTP
    ok_dis = client.post(
        "/api/security/totp/disable",
        json={"current_password": PASSWORD, "code": new_codes[0]},
    )
    assert ok_dis.status_code == 200  # noqa: PLR2004, S101
    assert ok_dis.json()["security"]["totp"]["enabled"] is False  # noqa: S101


def test_active_sessions_listing_and_single_revocation(tmp_path: Any, monkeypatch: Any) -> Any:  # noqa: ANN401
    """test_active_sessions_listing_and_single_revocation。."""
    with _setup_client(tmp_path, monkeypatch) as client_a:
        _run_sessions_test(client_a)


def _run_sessions_test(client_a: TestClient) -> Any:  # noqa: ANN401
    client_b = TestClient(client_a.app)
    res_b = client_b.post(
        "/api/login",
        json={"username": USERNAME, "password": PASSWORD},
        headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X) Chrome/130.0"},
    )
    assert res_b.status_code == 200  # noqa: PLR2004, S101

    listed = client_a.get("/api/sessions")
    assert listed.status_code == 200  # noqa: PLR2004, S101
    sessions = listed.json()["sessions"]
    assert len(sessions) == 2  # noqa: PLR2004, S101
    assert sessions[0]["current"] is True  # noqa: S101
    other = [s for s in sessions if not s["current"]][0]  # noqa: RUF015
    assert other["ua"] == "Chrome · macOS"  # noqa: S101

    # Raw session cookie must never appear in response payload
    raw_tokens = list(config.load_state()["sessions"].keys())
    body_text = listed.text
    for tok in raw_tokens:
        assert tok not in body_text  # noqa: S101

    # Revoke only session B
    rev = client_a.delete(f"/api/sessions/{other['sid']}")
    assert rev.status_code == 200  # noqa: PLR2004, S101
    assert rev.json()["revoked_self"] is False  # noqa: S101
    assert len(rev.json()["sessions"]) == 1  # noqa: S101

    # Client A stays logged in, Client B is logged out
    assert client_a.get("/api/dashboard").status_code == 200  # noqa: PLR2004, S101
    assert client_b.get("/api/dashboard").status_code == 401  # noqa: PLR2004, S101

    # Unknown sid returns 404
    assert client_a.delete("/api/sessions/deadbeef0000").status_code == 404  # noqa: PLR2004, S101


def test_subscription_token_rotation_preserves_router_devices(tmp_path: Any, monkeypatch: Any) -> Any:  # noqa: ANN401
    """test_subscription_token_rotation_preserves_router_devices。."""
    with _setup_client(tmp_path, monkeypatch) as client:
        _run_sub_rotation(client)


def _run_sub_rotation(client: TestClient) -> Any:  # noqa: ANN401
    dash = client.get("/api/dashboard").json()
    old_sub_url = dash["subscription_url"]
    old_token = config.load_state()["subscription_token"]
    assert client.get(f"/sub/{old_token}").status_code == 200  # noqa: PLR2004, S101

    # Pair a router device
    pair_res = client.post("/api/devices/pair", json={"label": "home-router"})
    code = pair_res.json()["code"]
    reg = client.post("/c/pair", json={"code": code, "name": "home-router", "arch": "arm64"})
    assert reg.status_code == 200  # noqa: PLR2004, S101
    dev_id = reg.json()["id"]
    dev_secret = reg.json()["secret"]

    # Wrong password rejected
    assert client.post("/api/subscription/rotate", json={"current_password": "wrong"}).status_code == 403  # noqa: PLR2004, S101

    # Rotate master subscription token
    rot = client.post("/api/subscription/rotate", json={"current_password": PASSWORD})
    assert rot.status_code == 200  # noqa: PLR2004, S101
    new_sub_url = rot.json()["subscription_url"]
    new_token = config.load_state()["subscription_token"]
    assert new_token != old_token  # noqa: S101
    assert new_sub_url != old_sub_url  # noqa: S101

    # Old master subscription is immediately invalidated; new works
    assert client.get(f"/sub/{old_token}").status_code == 404  # noqa: PLR2004, S101
    assert client.get(f"/sub/{new_token}").status_code == 200  # noqa: PLR2004, S101

    # Router device subscription using independent secret still works!
    dev_sub = client.get(
        f"/c/sub/{dev_id}",
        headers={"Authorization": f"Bearer {dev_secret}"},
    )
    assert dev_sub.status_code == 200  # noqa: PLR2004, S101


def test_state_v7_migration_to_v8_and_encrypted_backup_preserves_totp(tmp_path: Any, monkeypatch: Any) -> Any:  # noqa: ANN401
    """test_state_v7_migration_to_v8_and_encrypted_backup_preserves_totp。."""
    with _setup_client(tmp_path, monkeypatch) as client:
        _run_v7_v8_backup(client)


def _run_v7_v8_backup(client: TestClient) -> Any:  # noqa: ANN401
    # Simulate loading a v7 state dict without admin.totp
    v7 = config.load_state()
    v7["version"] = 7
    v7["admin"].pop("totp", None)
    migrated = config.state_from(v7)
    assert migrated["version"] == config.STATE_VERSION  # noqa: S101
    assert config.STATE_VERSION >= 8  # noqa: PLR2004, S101
    assert migrated["admin"]["totp"]["enabled"] is False  # noqa: S101
    assert migrated["admin"]["totp"]["recovery_hashes"] == []  # noqa: S101

    # Enable TOTP, export encrypted backup, disable TOTP, restore backup -> TOTP restored
    secret = client.post("/api/security/totp/setup", json={"current_password": PASSWORD}).json()["secret"]
    en = client.post(
        "/api/security/totp/enable",
        json={"current_password": PASSWORD, "code": totp.totp_code(secret)},
    )
    assert en.status_code == 200  # noqa: PLR2004, S101
    passphrase = "backup-passphrase-2026"  # noqa: S105
    exp = client.post(
        "/api/backup?encrypt=1",
        headers={"X-ZP-Passphrase": passphrase},
    )
    assert exp.status_code == 200  # noqa: PLR2004, S101
    blob = exp.content

    with config.locked():
        st = config.load_state()
        totp.disable(st)
        config.save_state(st)
    assert totp.enabled(config.load_state()) is False  # noqa: S101

    res = client.post(
        "/api/restore",
        content=blob,
        headers={"X-ZP-Passphrase": passphrase},
    )
    assert res.status_code == 200, res.text  # noqa: PLR2004, S101
    assert totp.enabled(config.load_state()) is True  # noqa: S101


def test_install_sh_release_digest_parser_and_hynetworks_repo() -> Any:  # noqa: ANN401
    """test_install_sh_release_digest_parser_and_hynetworks_repo。."""
    inst_path = REPO_ROOT / "install.sh"
    text = inst_path.read_text(encoding="utf-8")
    assert "HyNetworks/hysteria" in text  # noqa: S101
    assert "apernet/hysteria" not in text  # noqa: S101
    assert "parse_release_asset" in text  # noqa: S101
    assert "ZP_DIRECT" in text  # noqa: S101

    # Syntax check
    proc = subprocess.run(["bash", "-n", str(inst_path)], capture_output=True, text=True, check=False)  # noqa: S603, S607
    assert proc.returncode == 0, proc.stderr  # noqa: S101

    # Functional test of parse_release_asset extracted from install.sh
    start = text.index("parse_release_asset() {")
    end = text.index("\n}", start) + 2
    fn_code = text[start:end]
    sample_release = json.dumps(
        {
            "tag_name": "v26.11.9",
            "assets": [
                {
                    "name": "Xray-linux-64.zip",
                    "browser_download_url": "https://github.com/XTLS/Xray-core/releases/download/v26.11.9/Xray-linux-64.zip",
                    "digest": "sha256:" + "a" * 64,
                },
                {
                    "name": "Xray-linux-arm64-v8a.zip",
                    "browser_download_url": "https://github.com/XTLS/Xray-core/releases/download/v26.11.9/Xray-linux-arm64-v8a.zip",
                    "digest": "sha256:" + "b" * 64,
                },
            ],
        },
    )
    out = subprocess.run(  # noqa: S603
        ["bash", "-c", f'{fn_code}\nparse_release_asset "^Xray-linux-64\\.zip$"'],  # noqa: S607
        input=sample_release,
        capture_output=True,
        text=True,
        check=True,
    )
    parts = out.stdout.strip().split("\t")
    assert parts == [  # noqa: S101
        "v26.11.9",
        "https://github.com/XTLS/Xray-core/releases/download/v26.11.9/Xray-linux-64.zip",
        "a" * 64,
    ]
