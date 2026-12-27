"""AI V2: 观测状态 / 事件合并 / 诊断卡 / 自动切换保持关闭。."""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from zeroproxy import ai, ai_brain, ai_observe, config

_BACKEND = Path(__file__).resolve().parents[1]
_ROOT = _BACKEND.parent
_SCRIPTS = _ROOT / "scripts" / "ai"


def _ts0() -> int:
    now = int(time.time())
    return now - now % 60


def test_unknown_udp_without_client_and_disabled_node(home: Any) -> None:  # noqa: ANN401, ARG001
    """Hysteria 2 无端侧样本记 unknown; 停用节点记 disabled, 都不进训练标签。."""
    ts = _ts0()
    conn = ai._connect()  # noqa: SLF001
    try:
        conn.execute(
            "INSERT INTO ai_telemetry (ts, node_id, probe_ok, protocol, tcp_retrans_rate)"
            " VALUES (?,?,?,?,?)",
            (ts, "hysteria2", 1, "Hysteria2", 0.20),
        )
        conn.commit()
        hy = ai_observe.classify_observation(conn, node_id="hysteria2", now=ts, enabled=True)
        off = ai_observe.classify_observation(conn, node_id="trojan", now=ts, enabled=False)
    finally:
        conn.close()
    assert hy["obs_state"] == "unknown"  # noqa: S101
    assert hy["missing_reason"] == "udp_needs_client_e2e"  # noqa: S101
    assert hy["trainable"] is False  # noqa: S101
    assert off["obs_state"] == "disabled"  # noqa: S101
    assert off["trainable"] is False  # noqa: S101


def test_client_fail_and_incident_merge(home: Any) -> None:  # noqa: ANN401, ARG001
    """连续两个心跳失败记 failed; 相邻分钟合并为同一 incident_id; 恢复后关闭。."""
    ts = _ts0()
    conn = ai._connect()  # noqa: SLF001
    try:
        first_id = None
        for i, t in enumerate((ts - 60, ts)):
            for hb in (t - 60, t):
                conn.execute(
                    "INSERT OR REPLACE INTO ai_client_telemetry"
                    " (ts, device_id, node_id, delay_ms, fail_rate, ok_count, fail_count, net_type, active)"
                    " VALUES (?,?,?,?,?,?,?,?,?)",
                    (hb, "dev-1", "trojan", None, 1.0, 0, 3, "wifi", 1),
                )
            conn.execute(
                "INSERT INTO ai_telemetry (ts, node_id, probe_ok, protocol, wan_rtt_ms, tcp_retrans_rate)"
                " VALUES (?,?,?,?,?,?)",
                (t, "trojan", 1, "Trojan", 40.0, 0.001),
            )
            obs = ai_observe.classify_observation(conn, node_id="trojan", now=t, enabled=True)
            iid = ai_observe.update_incident(conn, obs, now=t)
            assert obs["obs_state"] == "failed"  # noqa: S101
            if i == 0:
                first_id = iid
            else:
                assert iid == first_id  # noqa: S101
        conn.execute(
            "INSERT INTO ai_client_telemetry"
            " (ts, device_id, node_id, delay_ms, fail_rate, ok_count, fail_count, net_type, active)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (ts + 60, "dev-1", "trojan", 42.0, 0.0, 8, 0, "wifi", 1),
        )
        recovered = ai_observe.classify_observation(conn, node_id="trojan", now=ts + 60, enabled=True)
        ai_observe.update_incident(conn, recovered, now=ts + 60)
        row = conn.execute(
            "SELECT incident_id, ended_ts, recovered_ts FROM ai_incident WHERE node_id = 'trojan'",
        ).fetchone()
        count = conn.execute("SELECT COUNT(*) FROM ai_incident WHERE node_id = 'trojan'").fetchone()[0]
        conn.commit()
    finally:
        conn.close()
    assert recovered["obs_state"] == "healthy"  # noqa: S101
    assert count == 1  # noqa: S101
    assert row[0] == first_id  # noqa: S101
    assert row[1] is not None  # noqa: S101
    assert row[2] is not None  # noqa: S101


def test_stale_missing_not_treated_as_healthy(home: Any) -> None:  # noqa: ANN401, ARG001
    """过期采样记 unknown, 不得当成 0ms 或健康。."""
    ts = _ts0()
    conn = ai._connect()  # noqa: SLF001
    try:
        conn.execute(
            "INSERT INTO ai_telemetry (ts, node_id, lat_avg_1m, probe_ok, protocol)"
            " VALUES (?,?,?,?,?)",
            (ts - 600, "vless-reality", 12.0, 1, "VLESS-Reality"),
        )
        conn.commit()
        obs = ai_observe.classify_observation(conn, node_id="vless-reality", now=ts, enabled=True)
        feats = ai_observe.extract_v2_features(conn, node_id="vless-reality", now=ts, obs=obs)
    finally:
        conn.close()
    assert obs["obs_state"] == "unknown"  # noqa: S101
    assert feats["values"]["c_delay_p50_1m"] is None  # noqa: S101
    assert feats["mask"][feats["names"].index("c_delay_p50_1m")] == 0.0  # noqa: S101


def test_diagnosis_api_and_auto_stays_closed(client: Any, configured: Any) -> None:  # noqa: ANN401, ARG001
    """诊断卡契约含五要素字段; 自动动作在模型门前保持关闭。."""
    rep = client.get("/api/ai/diagnosis")
    assert rep.status_code == 200  # noqa: S101, PLR2004
    body = rep.json()
    assert body["ok"] is True  # noqa: S101
    assert body["auto_switch_allowed"] is False  # noqa: S101
    assert body["probability_calibrated"] is False  # noqa: S101
    assert body["cards"]  # noqa: S101
    card = body["cards"][0]
    for key in ("diagnosis", "evidence", "recommendation", "confidence", "freshness", "obs_state"):
        assert key in card  # noqa: S101
    blocked = client.post("/api/ai/auto-policy", json={"auto_enabled": True})
    assert blocked.status_code == 400  # noqa: S101, PLR2004
    shadow = client.get("/api/ai/shadow").json()
    assert shadow["model_gate_passed"] is False  # noqa: S101
    assert shadow["auto_policy"]["auto_cooldown_s"] >= 1800  # noqa: S101, PLR2004
    rn = client.get("/api/ai/routenet").json()
    assert rn["group_hints"][0]["score_kind"] == "rule_rank"  # noqa: S101
    assert rn["group_hints"][0]["confidence"] is None  # noqa: S101
    assert rn["learning_enabled"] is False  # noqa: S101
    assert "规则排序分" not in str(rn["group_hints"][0].get("reason") or "")  # noqa: S101
    client.cookies.clear()
    assert client.get("/api/ai/diagnosis").status_code == 401  # noqa: S101, PLR2004


def test_offline_export_train_evaluate_reproducible(home: Any, tmp_path: Any) -> None:  # noqa: ANN401, ARG001
    """离线导出不含敏感字段; 同一种子训练可复现; 样本不足不发布。."""
    ts = _ts0()
    conn = ai._connect()  # noqa: SLF001
    try:
        state = config.load_state()
        ai_observe.cycle_update(conn, state, now=ts)
        conn.commit()
        rows = ai_observe.export_rows(conn)
    finally:
        conn.close()
    blob = ai_observe.dumps_export(rows)
    for forbidden in ("http://", "https://", "token", "password"):
        assert forbidden not in blob  # noqa: S101
    data = tmp_path / "ds.jsonl"
    data.write_text(blob, encoding="utf-8")
    model_a = tmp_path / "m1.json"
    model_b = tmp_path / "m2.json"
    py = sys.executable
    for out in (model_a, model_b):
        subprocess.run(  # noqa: S603
            [py, str(_SCRIPTS / "train_healthnet.py"), "--data", str(data), "--out", str(out), "--seed", "7"],
            check=True,
            cwd=str(_ROOT),
        )
    a = json.loads(model_a.read_text(encoding="utf-8"))
    b = json.loads(model_b.read_text(encoding="utf-8"))
    assert a == b  # noqa: S101
    assert a["published"] is False  # noqa: S101
    ev = tmp_path / "eval.json"
    subprocess.run(  # noqa: S603
        [py, str(_SCRIPTS / "evaluate_healthnet.py"), "--data", str(data), "--model", str(model_a), "--out", str(ev)],
        check=True,
        cwd=str(_ROOT),
    )
    report = json.loads(ev.read_text(encoding="utf-8"))
    assert report["model_gate_passed"] is False  # noqa: S101
    assert "unknown_coverage" in report  # noqa: S101
    assert "by_protocol" in report  # noqa: S101


def _insert_server(  # noqa: PLR0913
    conn: Any,  # noqa: ANN401
    *,
    ts: int,
    node_id: str,
    protocol: str,
    probe_ok: int = 1,
    retrans: float = 0.001,
    rtt: float = 40.0,
) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO ai_telemetry (ts, node_id, probe_ok, protocol, wan_rtt_ms, tcp_retrans_rate)"
        " VALUES (?,?,?,?,?,?)",
        (ts, node_id, probe_ok, protocol, rtt, retrans),
    )


def _insert_client(  # noqa: PLR0913
    conn: Any,  # noqa: ANN401
    *,
    ts: int,
    node_id: str,
    delay_ms: float | None,
    fail_rate: float,
    ok_count: int,
    fail_count: int,
    net_type: str = "wifi",
    device_id: str = "dev-1",
) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO ai_client_telemetry"
        " (ts, device_id, node_id, delay_ms, fail_rate, ok_count, fail_count, net_type, active)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        (ts, device_id, node_id, delay_ms, fail_rate, ok_count, fail_count, net_type, 1),
    )


@pytest.mark.parametrize("node_id", list(config.NODE_IDS))
def test_protocol_replay_states(home: Any, node_id: str) -> None:  # noqa: ANN401, ARG001
    """每种协议回放正常、劣化、硬故障、过期、停用和恢复。."""
    ts = _ts0()
    protocol = str(config.NODE_BY_ID[node_id]["protocol"])
    udp = node_id == "hysteria2"
    conn = ai._connect()  # noqa: SLF001
    try:
        disabled = ai_observe.classify_observation(conn, node_id=node_id, now=ts, enabled=False)
        assert disabled["obs_state"] == "disabled"  # noqa: S101
        assert disabled["trainable"] is False  # noqa: S101

        _insert_server(conn, ts=ts - 600, node_id=node_id, protocol=protocol)
        stale = ai_observe.classify_observation(conn, node_id=node_id, now=ts, enabled=True)
        assert stale["obs_state"] == "unknown"  # noqa: S101
        feats = ai_observe.extract_v2_features(conn, node_id=node_id, now=ts, obs=stale)
        assert feats["values"]["c_delay_p50_1m"] is None  # noqa: S101

        _insert_server(conn, ts=ts, node_id=node_id, protocol=protocol, retrans=0.20)
        if udp:
            udp_only = ai_observe.classify_observation(conn, node_id=node_id, now=ts, enabled=True)
            assert udp_only["obs_state"] == "unknown"  # noqa: S101
            assert udp_only["missing_reason"] == "udp_needs_client_e2e"  # noqa: S101
        else:
            tcp_deg = ai_observe.classify_observation(conn, node_id=node_id, now=ts, enabled=True)
            assert tcp_deg["obs_state"] == "degraded"  # noqa: S101

        for offset in (120, 60, 0):
            _insert_client(
                conn, ts=ts - offset, node_id=node_id, delay_ms=42.0,
                fail_rate=0.0, ok_count=8, fail_count=0,
            )
        healthy = ai_observe.classify_observation(conn, node_id=node_id, now=ts, enabled=True)
        assert healthy["obs_state"] == "healthy"  # noqa: S101
        assert healthy["trainable"] is True  # noqa: S101

        for offset in (840, 780, 720, 660, 600, 540):
            _insert_client(
                conn, ts=ts - offset, node_id=node_id, delay_ms=40.0,
                fail_rate=0.0, ok_count=8, fail_count=0,
            )
        for offset in (120, 60, 0):
            _insert_client(
                conn, ts=ts - offset, node_id=node_id, delay_ms=220.0,
                fail_rate=0.0, ok_count=8, fail_count=0,
            )
        degraded = ai_observe.classify_observation(conn, node_id=node_id, now=ts, enabled=True)
        assert degraded["obs_state"] == "degraded"  # noqa: S101

        for hb in (ts - 60, ts):
            _insert_client(
                conn, ts=hb, node_id=node_id, delay_ms=None,
                fail_rate=1.0, ok_count=0, fail_count=3,
            )
        failed = ai_observe.classify_observation(conn, node_id=node_id, now=ts, enabled=True)
        assert failed["obs_state"] == "failed"  # noqa: S101
        first_id = ai_observe.update_incident(conn, failed, now=ts)
        _insert_client(
            conn, ts=ts + 60, node_id=node_id, delay_ms=None,
            fail_rate=1.0, ok_count=0, fail_count=3,
        )
        later = ai_observe.classify_observation(conn, node_id=node_id, now=ts + 60, enabled=True)
        second_id = ai_observe.update_incident(conn, later, now=ts + 60)
        assert later["obs_state"] == "failed"  # noqa: S101
        assert first_id == second_id  # noqa: S101

        recover_ts = ts + 360
        _insert_client(
            conn, ts=recover_ts, node_id=node_id, delay_ms=41.0,
            fail_rate=0.0, ok_count=8, fail_count=0,
        )
        recovered = ai_observe.classify_observation(
            conn, node_id=node_id, now=recover_ts, enabled=True,
        )
        ai_observe.update_incident(conn, recovered, now=recover_ts)
        count = conn.execute(
            "SELECT COUNT(*) FROM ai_incident WHERE node_id = ?", (node_id,),
        ).fetchone()[0]
        conn.commit()
    finally:
        conn.close()
    assert recovered["obs_state"] == "healthy"  # noqa: S101
    assert count == 1  # noqa: S101


def test_device_net_type_replay_does_not_change_obs_contract(home: Any) -> None:  # noqa: ANN401, ARG001
    """Mac/Windows/路由器共用节点级聚合口径; 网络类型变化不把缺失填成健康。."""
    ts = _ts0()
    conn = ai._connect()  # noqa: SLF001
    try:
        for device_id, net_type, node_id in (
            ("mac-1", "wifi", "vless-reality"),
            ("win-1", "ethernet", "trojan"),
            ("router-1", "unknown", "hysteria2"),
        ):
            _insert_client(
                conn, ts=ts, node_id=node_id, delay_ms=None if node_id == "hysteria2" else 45.0,
                fail_rate=0.0, ok_count=6, fail_count=0, net_type=net_type, device_id=device_id,
            )
            obs = ai_observe.classify_observation(conn, node_id=node_id, now=ts, enabled=True)
            assert obs["obs_state"] == "healthy"  # noqa: S101
            if net_type != "unknown":
                assert net_type in obs["net_types"]  # noqa: S101
        conn.commit()
    finally:
        conn.close()


def _seed_canary_pair(conn: Any, *, now: int, src_p95: float, dst_p95: float, attempts: int) -> None:  # noqa: ANN401
    for node_id, delay in (("trojan", src_p95), ("vless-reality", dst_p95)):
        ok = max(attempts - 1, 1)
        _insert_client(
            conn, ts=now, node_id=node_id, delay_ms=delay,
            fail_rate=0.0, ok_count=ok, fail_count=0,
        )
        _insert_server(conn, ts=now, node_id=node_id, protocol=str(config.NODE_BY_ID[node_id]["protocol"]))


def test_auto_canary_policy_boundaries(home: Any) -> None:  # noqa: ANN401, ARG001
    """P4 边界: 新鲜度、样本量、迟滞、双轮稳定; 冷却下限 30 分钟。."""
    now = _ts0()
    conn = ai._connect()  # noqa: SLF001
    try:
        stale = ai_brain.auto_canary_ready("trojan", "vless-reality", now=now)
        assert stale["ok"] is False  # noqa: S101

        _seed_canary_pair(conn, now=now, src_p95=200.0, dst_p95=40.0, attempts=4)
        conn.commit()
        few = ai_brain.auto_canary_ready("trojan", "vless-reality", now=now)
        assert few["ok"] is False  # noqa: S101
        assert "尝试不足" in str(few["reason"])  # noqa: S101

        conn.execute("DELETE FROM ai_client_telemetry")
        _seed_canary_pair(conn, now=now, src_p95=80.0, dst_p95=70.0, attempts=12)
        conn.commit()
        weak = ai_brain.auto_canary_ready("trojan", "vless-reality", now=now)
        assert weak["ok"] is False  # noqa: S101
        assert "迟滞" in str(weak["reason"])  # noqa: S101

        conn.execute("DELETE FROM ai_client_telemetry")
        _seed_canary_pair(conn, now=now, src_p95=200.0, dst_p95=40.0, attempts=12)
        conn.commit()
        unstable = ai_brain.auto_canary_ready("trojan", "vless-reality", now=now)
        assert unstable["ok"] is False  # noqa: S101
        assert "连续两个评估周期" in str(unstable["reason"])  # noqa: S101

        for t in (now - 60, now):
            conn.execute(
                "INSERT OR REPLACE INTO ai_prediction_v2"
                " (ts, node_id, model_version, feature_schema_version, outage_prob,"
                " degradation_prob, coverage, eval_deadline_ts, incident_id,"
                " outage_label, degradation_label, obs_state)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (t, "trojan", "rule-v2", "healthnet-v2.0", 0.9, 0.8, 1.0, t + 900, None, None, None, "failed"),
            )
        conn.commit()
        ready = ai_brain.auto_canary_ready("trojan", "vless-reality", now=now)
        assert ready["ok"] is True  # noqa: S101
    finally:
        conn.close()

    assert ai_brain.AUTO_CANARY_COOLDOWN_S >= 1800  # noqa: S101, PLR2004
    ai_brain.record_decision(
        kind="auto_execute",
        action="switch_node",
        source="rule-v2",
        actor="ai-auto",
        status="auto_executed",
        detail="cooldown seed",
        node_id="trojan",
        target_node_id="vless-reality",
        ts=now,
    )
    assert ai_brain._in_auto_cooldown(now + 60, 1800) is True  # noqa: S101, SLF001
    assert ai_brain._in_auto_cooldown(now + 1800, 1800) is False  # noqa: S101, SLF001


def test_auto_rollback_and_model_gate_block(home: Any, configured: Any) -> None:  # noqa: ANN401, ARG001
    """切换后恶化且原节点仍健康则回滚; 证据不足停手; 模型门未过禁止自动动作。."""
    now = int(time.time())
    conn = ai._connect()  # noqa: SLF001
    try:
        _insert_client(
            conn, ts=now, node_id="trojan", delay_ms=40.0,
            fail_rate=0.0, ok_count=12, fail_count=0,
        )
        _insert_client(
            conn, ts=now, node_id="vless-reality", delay_ms=220.0,
            fail_rate=0.4, ok_count=6, fail_count=6,
        )
        conn.commit()
    finally:
        conn.close()
    did = ai_brain.record_decision(
        kind="auto_execute",
        action="switch_node",
        source="rule-v2",
        actor="ai-auto",
        status="auto_executed",
        detail="seed auto switch",
        node_id="trojan",
        target_node_id="vless-reality",
        snapshot={"preferred_node": "trojan", "before_fail_rate": 0.0, "before_p95_ms": 40.0},
        ts=now - 180,
    )
    rolled = ai_brain.maybe_auto_rollback(config.load_state(), now=now)
    assert rolled is not None  # noqa: S101
    assert rolled.get("ok") is True  # noqa: S101
    conn = ai._connect()  # noqa: SLF001
    try:
        status = conn.execute("SELECT status FROM ai_decision WHERE id = ?", (did,)).fetchone()[0]
    finally:
        conn.close()
    assert status == "rolled_back"  # noqa: S101

    blocked_id = ai_brain.record_decision(
        kind="auto_execute",
        action="switch_node",
        source="rule-v2",
        actor="ai-auto",
        status="auto_executed",
        detail="seed auto switch 2",
        node_id="trojan",
        target_node_id="vless-reality",
        snapshot={"preferred_node": "trojan", "before_fail_rate": 0.0, "before_p95_ms": 40.0},
        ts=now - 180,
    )
    conn = ai._connect()  # noqa: SLF001
    try:
        conn.execute("DELETE FROM ai_client_telemetry WHERE node_id = 'trojan'")
        conn.commit()
    finally:
        conn.close()
    blocked = ai_brain.maybe_auto_rollback(config.load_state(), now=now)
    assert blocked is not None  # noqa: S101
    assert blocked.get("blocked") is True  # noqa: S101
    conn = ai._connect()  # noqa: SLF001
    try:
        still = conn.execute("SELECT status FROM ai_decision WHERE id = ?", (blocked_id,)).fetchone()[0]
    finally:
        conn.close()
    assert still == "auto_executed"  # noqa: S101

    st = config.load_state()
    st["ai"]["auto_enabled"] = True
    gate = ai_brain.maybe_auto_act(st, now=now + 2000)
    assert gate is not None and gate.get("blocked") is True  # noqa: PT018, S101


def test_preference_ledger_keeps_learning_closed(client: Any, configured: Any) -> None:  # noqa: ANN401, ARG001
    """用户采纳/拒绝只记账; 导出不含域名; RouteNet 学习保持关闭。."""
    denied = client.post("/api/ai/preference", json={"action": "reject"})
    # configured 已登录
    assert denied.status_code == 200  # noqa: S101, PLR2004
    bad = client.post("/api/ai/preference", json={"action": "learn-domain"})
    assert bad.status_code == 400  # noqa: S101, PLR2004
    exe = client.post("/api/ai/actions/execute", json={
        "action": "switch_node",
        "target_node_id": "trojan",
        "source_node_id": "vless-reality",
        "confirm": True,
        "reason": "诊断卡用户确认",
    })
    assert exe.status_code == 200  # noqa: S101, PLR2004
    rn = client.get("/api/ai/routenet").json()
    assert rn["learning_enabled"] is False  # noqa: S101
    assert rn["preference_signals"]["adopt"] >= 1  # noqa: S101
    assert rn["preference_signals"]["reject"] >= 1  # noqa: S101
    assert rn["preference_signals"]["learning_enabled"] is False  # noqa: S101
    conn = ai._connect()  # noqa: SLF001
    try:
        blob = ai_observe.dumps_export(ai_observe.export_rows(conn))
        rows = conn.execute(
            "SELECT action, source_node_id, target_node_id FROM ai_preference ORDER BY id",
        ).fetchall()
    finally:
        conn.close()
    for forbidden in ("http://", "https://", "chatgpt.com", "token", "password"):
        assert forbidden not in blob  # noqa: S101
        assert all(forbidden not in str(cell or "") for row in rows for cell in row)  # noqa: S101
    client.cookies.clear()
    assert client.post("/api/ai/preference", json={"action": "reject"}).status_code == 401  # noqa: S101, PLR2004


def test_multihead_train_and_event_metrics(tmp_path: Any) -> None:  # noqa: ANN401
    """合成标注集可训出故障/劣化两头; 评估输出事件级指标且不通过模型门。."""
    names = list(ai_observe.FEATURE_NAMES)
    rows = []
    for i in range(40):
        positive = i % 2 == 0
        feats = dict.fromkeys(names, 0.8 if positive else 0.1)
        mask = dict.fromkeys(names, 1.0)
        split = 20
        rows.append({
            "ts": 1_700_000_000 + i * 60,
            "node_id": "trojan" if i < split else "hysteria2",
            "protocol": "Trojan" if i < split else "Hysteria 2",
            "incident_id": f"inc-{i // 2}",
            "outage_label": 1 if positive else 0,
            "degradation_label": 1 if positive else 0,
            "obs_state": "failed" if positive else "healthy",
            "features": feats,
            "mask": mask,
        })
    data = tmp_path / "labeled.jsonl"
    data.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    model = tmp_path / "model.json"
    ev = tmp_path / "eval.json"
    py = sys.executable
    subprocess.run(  # noqa: S603
        [py, str(_SCRIPTS / "train_healthnet.py"), "--data", str(data), "--out", str(model), "--seed", "11"],
        check=True,
        cwd=str(_ROOT),
    )
    trained = json.loads(model.read_text(encoding="utf-8"))
    assert trained["published"] is False  # noqa: S101
    assert "outage_15m" in trained["mlp"]["heads"]  # noqa: S101
    assert "mlp_degrade" in trained  # noqa: S101
    subprocess.run(  # noqa: S603
        [py, str(_SCRIPTS / "evaluate_healthnet.py"), "--data", str(data), "--model", str(model), "--out", str(ev)],
        check=True,
        cwd=str(_ROOT),
    )
    report = json.loads(ev.read_text(encoding="utf-8"))
    assert report["model_gate_passed"] is False  # noqa: S101
    for key in ("pr_auc", "recall", "false_alarm_events", "brier", "reliability_bins", "lead_time_s"):
        assert key in report["models"]["rule"]  # noqa: S101
    assert "degradation" in report  # noqa: S101
    card = json.loads((_SCRIPTS / "model_card.json").read_text(encoding="utf-8"))
    assert card["model_gate_passed"] is False  # noqa: S101
    assert card["auto_switch_allowed"] is False  # noqa: S101
    assert card["routenet_learning_enabled"] is False  # noqa: S101
    assert card["model_sha256"]  # noqa: S101
