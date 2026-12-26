"""Wave 2-B 后端 P1-01 ~ P1-13 + PERF-1/3/4 + P1-29 回归测试套件。."""
from __future__ import annotations

import copy
import hashlib
import json
import os
import sqlite3
import stat
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from zeroproxy import (
    ai_core,
    apply,
    chain_quic,
    config,
    core_update,
    devices,
    geodata,
    main,
    router_client,
    services,
    share_links,
    update,
    wireguard,
)


# ---------------------------------------------------------------- P1-01 证书自动续期与自签轮换

def test_p1_01_cert_once_merges_cert_and_advances_marker(home: Path, monkeypatch: Any) -> None:
    """_cert_once() 必须把 renew_cert 更新后的 cert 并回 fresh, 且不拿旧 not_after 锁死后续轮换。."""
    old_na = int(time.time()) + 5 * 86400
    new_na = int(time.time()) + 398 * 86400
    state = config.load_state()
    state["configured"] = True
    state["domain"] = "1.2.3.4"
    state["cert"] = {
        "type": "selfsigned",
        "issuer": "ZeroProxy 自签",
        "cert_file": str(home / "certs" / "old.crt"),
        "key_file": str(home / "certs" / "old.key"),
        "not_after": old_na,
    }
    config.save_state(state)

    reapplied: list[dict] = []

    def fake_renew(st: dict) -> tuple[bool, str]:
        st["cert"] = {
            "type": "letsencrypt",
            "issuer": "Let's Encrypt",
            "cert_file": str(home / "certs" / "le.crt"),
            "key_file": str(home / "certs" / "le.key"),
            "not_after": new_na,
        }
        return True, "renewed"

    monkeypatch.setattr(services, "renew_cert", fake_renew)
    monkeypatch.setattr(services, "refresh_cert_expiry", lambda st: False)
    monkeypatch.setattr(apply, "reapply", lambda st: reapplied.append(st) or [])

    main._cert_once()  # noqa: SLF001

    fresh = config.load_state()
    assert fresh["cert"]["type"] == "letsencrypt"  # noqa: S101
    assert fresh["cert"]["not_after"] == new_na  # noqa: S101
    # marker 记录旧 not_after, 不会把新证书锁死
    assert fresh["cert"]["auto_renewed_not_after"] == old_na  # noqa: S101
    assert fresh["cert"]["auto_renewed_not_after"] != new_na  # noqa: S101
    assert len(reapplied) == 1  # noqa: S101


def test_p1_01_rotate_selfsigned_restarts_xray_via_xray_node_ids(home: Path, monkeypatch: Any) -> None:
    """rotate_selfsigned / _reload_after_selfsigned_reissue 必须按 XRAY_NODE_IDS 重启 xray 并汇总失败。."""
    restarted: list[str] = []
    monkeypatch.setattr(services, "generate_self_signed", lambda h, c, k: (True, "ok"))
    monkeypatch.setattr(services, "generate_hysteria_cert", lambda h: (True, "ok"))
    monkeypatch.setattr(services, "refresh_cert_expiry", lambda st: True)
    monkeypatch.setattr(services, "reload_service", lambda svc: (True, "reloaded"))

    def fake_restart(svc: str) -> tuple[bool, str]:
        restarted.append(svc)
        return (False, "xray failed") if svc == "xray" else (True, "ok")

    monkeypatch.setattr(services, "restart_service", fake_restart)

    st = {
        "domain": "1.2.3.4",
        "nodes": {"vless-reality": True, "hysteria2": True},
        "cert": {"type": "selfsigned", "cert_file": str(home / "c.crt"), "key_file": str(home / "c.key")},
    }
    ok, detail = services.rotate_selfsigned(st)
    assert "xray" in restarted and "hysteria2" in restarted  # noqa: PT018, S101
    assert ok is False  # noqa: S101
    assert "xray failed" in detail  # noqa: S101


def test_p1_01_ensure_cert_files_uses_disk_not_after_not_3650d(home: Path, monkeypatch: Any) -> None:
    """ensure_cert_files() 不应硬编码 3650 天, 必须回读磁盘真实 not_after (398 天)。."""
    expected_na = int(time.time()) + 398 * 86400
    monkeypatch.setattr(services, "generate_self_signed", lambda d, c, k: (True, "ok"))
    monkeypatch.setattr(services, "cert_not_after", lambda p: expected_na)
    st = {"domain": "example.com", "cert": {}}
    ok, _ = apply.ensure_cert_files(st)
    assert ok is True  # noqa: S101
    assert st["cert"]["not_after"] == expected_na  # noqa: S101


# ---------------------------------------------------------------- P1-02 state.db 权限与 WAL

def test_p1_02_state_db_permissions_journal_mode_and_traces(home: Path) -> None:
    """data_dir 0700、state.db 0600 + DELETE 模式、bootstrap_token 原子 0600、traces 含 state_db。."""
    st = config.load_state()
    st["configured"] = True
    config.save_state(st)

    p = config.paths()
    assert stat.S_IMODE(os.stat(p["data_dir"]).st_mode) == 0o700  # noqa: PTH116, S101
    assert stat.S_IMODE(os.stat(p["state_db"]).st_mode) == 0o600  # noqa: PTH116, S101
    assert not os.path.exists(p["state_db"] + "-wal")  # noqa: PTH110, S101

    conn = sqlite3.connect(p["state_db"])
    try:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
    finally:
        conn.close()
    assert str(mode).lower() == "delete"  # noqa: S101

    config.write_bootstrap_token("tok-secret-123")
    assert stat.S_IMODE(os.stat(p["bootstrap_token"]).st_mode) == 0o600  # noqa: PTH116, S101

    # 即使删除 state.json, 只要 state.db 在, initialization_traces() 仍须识别已初始化
    os.remove(p["state"])  # noqa: PTH107
    assert p["state_db"] in config.initialization_traces()  # noqa: S101


# ---------------------------------------------------------------- P1-03 + PERF-4 高敏端点限流与锁外 PBKDF2

def test_p1_03_perf4_sensitive_endpoint_rate_limits_audits_and_runs_pbkdf2_unlocked(
    client: Any, configured: Any, monkeypatch: Any,
) -> None:
    """高敏端点密码错误应触发审计+限流, 且 verify_password 在 config.locked() 之外执行。."""
    from zeroproxy import crypto  # noqa: PLC0415

    lock_states: list[bool] = []
    real_verify = crypto.verify_password

    def spying_verify(pw: str, hashed: str) -> bool:
        lock_states.append(config.lock_held_here())
        return real_verify(pw, hashed)

    monkeypatch.setattr(crypto, "verify_password", spying_verify)

    from zeroproxy.routes import common as routes_common  # noqa: PLC0415

    # 连续多次错误密码应记审计并触发 429 限流
    statuses = []
    for _ in range(routes_common.LOGIN_FREE_TRIES + 2):
        resp = client.post("/api/security/totp/setup", json={"current_password": "wrong-password-123"})
        statuses.append(resp.status_code)
    assert 403 in statuses  # noqa: S101
    assert 429 in statuses  # noqa: S101
    assert lock_states and all(held is False for held in lock_states)  # noqa: S101
    st = config.load_state()
    assert any(e.get("action") == "account_update_failed" for e in st.get("audit") or [])  # noqa: S101


# ---------------------------------------------------------------- P1-04 升级 flock 原子抢占

def test_p1_04_update_claim_job_prevents_concurrent_toctou(home: Path) -> None:
    """并发调用 update.claim_job() 仅允许一个胜出, 其余拒绝。."""
    results: list[bool] = []
    barrier = threading.Barrier(4)

    def worker(idx: int) -> None:
        barrier.wait()
        ok, _ = update.claim_job({
            "state": "queued",
            "started_at": int(time.time()),
            "finished_at": 0,
            "job_id": f"j-{idx}",
        })
        results.append(ok)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert results.count(True) == 1  # noqa: S101
    assert results.count(False) == 3  # noqa: S101


# ---------------------------------------------------------------- P1-05 + PERF-3 apply 回滚与提速

def test_p1_05_apply_rollback_restores_files_even_without_last_good(home: Path, monkeypatch: Any) -> None:
    """首次落地失败(无 runtime-last-good.json)时也必须先恢复 previous_files。."""
    p = config.paths()
    Path(p["xray_config"]).parent.mkdir(parents=True, exist_ok=True)
    Path(p["xray_config"]).write_text("OLD_XRAY_CONFIG", encoding="utf-8")

    st = config.load_state()
    st["configured"] = True
    st["domain"] = "example.com"
    config.save_state(st)

    def fake_gen_xray(state: dict, timeout: int = 0) -> tuple[bool, str]:
        Path(p["xray_config"]).write_text("NEW_BROKEN_CONFIG", encoding="utf-8")
        return True, "ok"

    monkeypatch.setattr(apply, "ensure_reality_settings", lambda s, t=0: (True, "ok"))
    monkeypatch.setattr(apply, "gen_xray", fake_gen_xray)
    monkeypatch.setattr(apply, "gen_nginx", lambda s, t=0: (True, "ok"))
    monkeypatch.setattr(apply, "gen_hysteria", lambda s, t=0: (True, "ok"))
    monkeypatch.setattr(apply, "gen_wireguard", lambda s, t=0: (True, "ok"))
    monkeypatch.setattr(apply, "restart_services", lambda s, t=0, changed=None: (False, "restart boom"))

    # 确保 runtime-last-good.json 不存在
    good = Path(p["data_dir"]) / "runtime-last-good.json"
    good.unlink(missing_ok=True)

    apply.reapply(st)
    assert Path(p["xray_config"]).read_text(encoding="utf-8") == "OLD_XRAY_CONFIG"  # noqa: S101


def test_p1_05_apply_cli_main_releases_config_lock_before_reapply(home: Path, monkeypatch: Any) -> None:
    """apply._main() 调 reapply() 时不得持有 config.locked() (杜绝锁序反转)。."""
    st = config.load_state()
    st["configured"] = True
    config.save_state(st)

    held_inside_reapply: list[bool] = []

    def fake_reapply(state: dict, *, restart_cores: bool = False) -> list[dict]:
        held_inside_reapply.append(config.lock_held_here())
        return [{"name": "ok", "ok": True, "detail": "done", "ms": 0}]

    monkeypatch.setattr(apply, "reapply", fake_reapply)
    rc = apply._main(["--quiet"])  # noqa: SLF001
    assert rc == 0  # noqa: S101
    assert held_inside_reapply == [False]  # noqa: S101


def test_perf3_open_firewall_ports_only_allows_missing_diff(monkeypatch: Any) -> None:
    """PERF-3: 已在 ufw status 中 ALLOW 的端口不得重复调用 ufw allow。."""
    calls: list[list[str]] = []
    monkeypatch.setattr(services.shutil, "which", lambda name: "/usr/sbin/ufw" if name == "ufw" else None)

    def fake_run(cmd: list[str], timeout: int = 10) -> tuple[bool, str]:
        calls.append(cmd)
        if cmd[1] == "status":
            return True, "Status: active\n\nTo Action From\n8443/tcp ALLOW Anywhere\n"
        return True, "Rule added"

    monkeypatch.setattr(services, "run", fake_run)
    msg = services.open_firewall_ports([8443, 8444], "tcp")
    assert "8443/tcp" in msg and "8444/tcp" in msg  # noqa: PT018, S101
    allow_calls = [c for c in calls if c[1] == "allow"]
    assert allow_calls == [["/usr/sbin/ufw", "allow", "8444/tcp"]]  # noqa: S101


# ---------------------------------------------------------------- P1-06 4 处 or {} 死分支

def test_p1_06_missing_device_returns_404_not_500(client: Any, configured: Any) -> None:
    """不存在的 device_id 在 toggle / update / credentials / diagnose 均须返回 404。."""
    r1 = client.post("/api/devices/nonexistent-id/toggle", json={"on": True})
    r2 = client.post("/api/devices/nonexistent-id", json={"name": "x"})
    r3 = client.post("/api/devices/nonexistent-id/credentials")
    r4 = client.post("/api/devices/nonexistent-id/diagnose")
    assert [r1.status_code, r2.status_code, r3.status_code, r4.status_code] == [404, 404, 404, 404]  # noqa: S101


# ---------------------------------------------------------------- P1-07 reality/auto-dest 四合一

def test_p1_07_reality_auto_dest_validation_audit_and_unlocked_probe(
    client: Any, configured: Any, monkeypatch: Any,
) -> None:
    """auto-dest 拒内网/非法格式、锁外探针、审计持久化且走 _reapply 串行锁。."""
    bad = client.post("/api/reality/auto-dest", json={"server_name": "evil.com", "dest": "127.0.0.1:443"})
    assert bad.status_code == 400  # noqa: S101
    bad2 = client.post("/api/reality/auto-dest", json={"server_name": "localhost", "dest": "10.0.0.1:443"})
    assert bad2.status_code == 400  # noqa: S101

    probe_locked: list[bool] = []
    monkeypatch.setattr(
        services,
        "candidate_reality_targets",
        lambda: (probe_locked.append(config.lock_held_here()), [{"server_name": "cdn.example.com", "dest": "cdn.example.com:443", "ok": True, "cert_safe": True}])[1],
    )
    reapply_called: list[str] = []
    from zeroproxy.routes import diagnostics as diag_mod  # noqa: PLC0415

    monkeypatch.setattr(diag_mod, "_reapply", lambda st, req=None: reapply_called.append(st["reality"]["server_name"]) or [])

    ok_resp = client.post("/api/reality/auto-dest", json={})
    assert ok_resp.status_code == 200  # noqa: S101
    assert probe_locked == [False]  # noqa: S101
    assert reapply_called == ["cdn.example.com"]  # noqa: S101
    st = config.load_state()
    assert any(e.get("detail_code") == "masking_prefer" for e in st.get("audit") or [])  # noqa: S101


# ---------------------------------------------------------------- P1-08 + PERF-1 O(M log M) AUC

def test_p1_08_perf1_shadow_metrics_exact_and_fast() -> None:
    """O(M log M) 排序秩和法与 O(P*N) 暴力法数学等价, 且 20,000 样本毫秒级完成。."""
    sample = [(0.9, 1), (0.5, 1), (0.5, 0), (0.5, 1), (0.2, 0), (0.8, 0), (0.9, 0), (0.1, 0)]
    pos = [p for p, y in sample if y == 1]
    neg = [p for p, y in sample if y == 0]
    naive_auc = (
        sum(1 for a in pos for b in neg if a > b) + 0.5 * sum(1 for a in pos for b in neg if a == b)
    ) / (len(pos) * len(neg))
    res = ai_core.shadow_metrics(sample)
    assert res["auc"] == pytest.approx(naive_auc, abs=1e-12)  # noqa: S101

    big = [((i % 100) / 100.0, 1 if i % 3 == 0 else 0) for i in range(20000)]
    t0 = time.perf_counter()
    big_res = ai_core.shadow_metrics(big)
    elapsed = time.perf_counter() - t0
    assert big_res["samples"] == 20000 and big_res["auc"] is not None  # noqa: PT018, S101
    assert elapsed < 1.0  # noqa: S101


# ---------------------------------------------------------------- P1-09 chain_quic 串行锁与登记顺序

def test_p1_09_chain_quic_spawn_registers_procs_before_pid_file(home: Path, monkeypatch: Any) -> None:
    """_spawn 必须先将进程写入 _PROCS 再写 .pid 文件, 且 sync() 受 _SYNC_LOCK 保护。."""
    assert hasattr(chain_quic, "_SYNC_LOCK")  # noqa: S101

    class FakeProc:
        pid = 999999

    seen_in_procs_when_writing_pid: list[bool] = []
    real_open = open

    def spy_open(path: Any, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
        if isinstance(path, str) and path.endswith(".pid") and "w" in mode:
            with chain_quic._LOCK:  # noqa: SLF001
                seen_in_procs_when_writing_pid.append("entry-1" in chain_quic._PROCS)  # noqa: SLF001
        return real_open(path, mode, *args, **kwargs)

    chain_quic._ensure_dir()  # noqa: SLF001
    monkeypatch.setattr(chain_quic, "binary", lambda: "/bin/true")
    monkeypatch.setattr(chain_quic.subprocess, "Popen", lambda *a, **kw: FakeProc())
    monkeypatch.setattr("builtins.open", spy_open)
    try:
        chain_quic._spawn("entry-1", "client", str(home / "c.yaml"), "fp123")  # noqa: SLF001
        assert seen_in_procs_when_writing_pid == [True]  # noqa: S101
    finally:
        with chain_quic._LOCK:  # noqa: SLF001
            chain_quic._PROCS.pop("entry-1", None)  # noqa: SLF001


# ---------------------------------------------------------------- P1-10 AI 主节点与三端同步

def test_p1_10_ai_preferred_node_changes_config_rev_and_clash_default(home: Path) -> None:
    """切换 ai.preferred_node / subscription_rev 必须刷新 config_rev 且 Clash 选择组优先该节点。."""
    st = config.load_state()
    st["configured"] = True
    st["domain"] = "example.com"
    rev_before = devices.config_rev(st)

    st["ai"] = {**(st.get("ai") or {}), "preferred_node": "trojan", "subscription_rev": 2}
    rev_after = devices.config_rev(st)
    assert rev_after != rev_before  # noqa: S101

    import yaml  # noqa: PLC0415

    clash = yaml.safe_load(share_links.clash_profile(st))
    select_group = next(g for g in clash["proxy-groups"] if g["name"] == share_links.G_SELECT)
    assert select_group["proxies"][0] != share_links.G_AUTO  # noqa: S101
    assert "Trojan" in select_group["proxies"][0]  # noqa: S101


# ---------------------------------------------------------------- P1-11 restore 失败回滚磁盘配置

def test_p1_11_restore_hard_failure_reapplies_original_state(
    client: Any, configured: Any, monkeypatch: Any,
) -> None:
    """restore() 校验失败回滚时不仅还原 state, 还要重新 _reapply(original) 还原磁盘配置。."""
    from zeroproxy.routes import maintenance as maint_mod  # noqa: PLC0415

    orig = config.load_state()
    backup_state = copy.deepcopy(orig)
    backup_state["domain"] = "restored.example.com"
    candidate = copy.deepcopy(backup_state)
    candidate.pop("sessions", None)
    candidate.pop("login_failures", None)
    checksum = hashlib.sha256(
        json.dumps(candidate, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
    ).hexdigest()
    payload = json.dumps({
        "format": maint_mod.BACKUP_FORMAT,
        "state_version": config.STATE_VERSION,
        "panel_version": "5.4.16",
        "exported_at": int(time.time()),
        "checksum": checksum,
        "state": backup_state,
    }).encode("utf-8")

    reapply_domains: list[str] = []

    def fake_reapply(st: dict, req: Any = None) -> list[dict]:
        reapply_domains.append(st["domain"])
        if len(reapply_domains) == 1:
            return [{"name": apply.STEP_NAMES[1], "ok": False, "detail": "xray -test failed", "abort": True}]
        return [{"name": "ok", "ok": True, "detail": "restored", "ms": 0}]

    monkeypatch.setattr(maint_mod, "_reapply", fake_reapply)
    resp = client.post("/api/restore", content=payload)
    assert resp.status_code == 500  # noqa: S101
    assert reapply_domains == ["restored.example.com", orig["domain"]]  # noqa: S101
    assert config.load_state()["domain"] == orig["domain"]  # noqa: S101


# ---------------------------------------------------------------- P1-12 geodata auto_tick 默认 validate=True

def test_p1_12_geodata_auto_tick_defaults_to_validate_true(monkeypatch: Any) -> None:
    """geodata.auto_tick() 默认必须开启 validate=True。."""
    seen: list[bool] = []
    monkeypatch.setattr(geodata, "wants_update", lambda st: True)
    monkeypatch.setattr(geodata, "sha256", lambda p: "abc")
    monkeypatch.setattr(
        geodata,
        "update",
        lambda st, *, validate=False: (seen.append(bool(validate)), (True, "ok", {}))[1],
    )
    geodata.auto_tick({})
    assert seen == [True]  # noqa: S101


# ---------------------------------------------------------------- P1-13 btf_sums_lookup TTL 刷新

def test_p1_13_btf_sums_lookup_refreshes_on_cache_miss_after_ttl(monkeypatch: Any) -> None:
    """缓存非空但缺少新资产时, 超过 TTL 后必须重新拉取而不是永久返回空串。."""
    old_cache = dict(router_client._BTF_SUMS_CACHE)  # noqa: SLF001
    old_at = router_client._BTF_SUMS_AT  # noqa: SLF001
    try:
        router_client._BTF_SUMS_CACHE.clear()  # noqa: SLF001
        router_client._BTF_SUMS_CACHE["old-kernel.tar.xz"] = "a" * 64  # noqa: SLF001
        router_client._BTF_SUMS_AT = 0.0  # noqa: SLF001

        class FakeResp:
            status = 200

            def read(self, n: int = -1) -> bytes:
                return f"{'b' * 64}  new-kernel.tar.xz\n".encode()

            def __enter__(self) -> FakeResp:
                return self

            def __exit__(self, *a: Any) -> None:
                pass

        monkeypatch.setattr(router_client.urllib.request, "urlopen", lambda req, timeout=10: FakeResp())
        got = router_client.btf_sums_lookup("new-kernel.tar.xz")
        assert got == "b" * 64  # noqa: S101
    finally:
        router_client._BTF_SUMS_CACHE.clear()  # noqa: SLF001
        router_client._BTF_SUMS_CACHE.update(old_cache)  # noqa: SLF001
        router_client._BTF_SUMS_AT = old_at  # noqa: SLF001


# ---------------------------------------------------------------- P1-29 后端 /latest 返回 sha256

def test_p1_29_latest_endpoints_include_sha256_field(client: Any, configured: Any, home: Path) -> None:
    """Mac / Windows /app/latest 元数据包含 sha256 字段 (有本地缓存包时返回 64 位 hex)。."""
    pair_resp = client.post("/api/devices/pair", json={"kind": "desktop"})
    assert pair_resp.status_code == 200  # noqa: S101
    code = pair_resp.json()["code"]
    st = config.load_state()
    dev, secret, err = devices.register(st, {"code": code, "name": "test-pc", "kind": "desktop"})
    assert dev is not None and not err  # noqa: PT018, S101
    dev_id = dev["id"]
    config.save_state(st)

    from zeroproxy import __version__ as zp_ver  # noqa: PLC0415

    win_cache = home / "data" / "windows-app" / f"ZeroProxy-windows-x64-v{zp_ver}.exe"
    win_cache.parent.mkdir(parents=True, exist_ok=True)
    blob = b"MZ" + b"X" * 2048
    win_cache.write_bytes(blob)

    resp = client.get(f"/c/windows/app/latest?device={dev_id}&k={secret}")
    assert resp.status_code == 200  # noqa: S101
    data = resp.json()
    assert data["sha256"] == hashlib.sha256(blob).hexdigest()  # noqa: S101
