"""AI 小核心 (Phase 0) 内环检查。.

覆盖: 独立 ai.db 两表 schema + WAL; minute_cycle 遥测/影子预测/标签回填;
连接数三平台解析器与端口映射; shadow_report 契约 (空态诚实/目标解析/建议阈值/
AUC 流转/开关传导); 90 天保留 + 行数封顶; GET /api/ai/shadow 鉴权;
ai_core 权重缺失静默禁用与 shadow_metrics 基准; 仪表盘 ai.enabled 传导。
.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from zeroproxy import ai, ai_core, config, services

if TYPE_CHECKING:
    import pytest

_BACKEND = Path(__file__).resolve().parents[1]
_WEIGHTS = _BACKEND / "zeroproxy" / "healthnet-weights.json"


def _stub_probes(monkeypatch: pytest.MonkeyPatch) -> None:
    """外部探测/流量/出口 IP/连接数全部打桩: ai_loop 用例离线确定跑。."""
    monkeypatch.setattr(services, "probe_all", lambda s: {"nodes": []})  # noqa: ARG005
    monkeypatch.setattr(services, "xray_stats", lambda s: {"by_node": {}})  # noqa: ARG005
    monkeypatch.setattr(services, "public_ip", dict)
    monkeypatch.setattr(ai, "_node_conn_counts", lambda s: {})  # noqa: ARG005


def test_ai_db_schema_wal_and_paths(home: Any) -> None:  # noqa: ANN401
    """ai.db 独立库: 两表 schema (14+5 列), WAL, 落 $ZP_HOME/data/ai, 建表幂等。."""
    db = Path(config.paths()["ai_db"])
    assert db == home / "data" / "ai" / "ai.db"  # noqa: S101
    conn = ai._connect()  # noqa: SLF001
    try:
        assert db.is_file()  # noqa: S101
        tables = {
            r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'",
            )
        }
        assert {  # noqa: S101
            "ai_telemetry", "ai_client_telemetry", "ai_prediction",
            "ai_incident", "ai_prediction_v2", "ai_preference",
        } <= tables
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"  # noqa: S101
        assert len(conn.execute("PRAGMA table_info(ai_telemetry)").fetchall()) == 19  # noqa: S101, PLR2004
        assert len(conn.execute("PRAGMA table_info(ai_prediction)").fetchall()) == 5  # noqa: S101, PLR2004
        assert len(conn.execute("PRAGMA table_info(ai_incident)").fetchall()) == 10  # noqa: S101, PLR2004
        assert len(conn.execute("PRAGMA table_info(ai_prediction_v2)").fetchall()) == 12  # noqa: S101, PLR2004
        assert len(conn.execute("PRAGMA table_info(ai_preference)").fetchall()) == 7  # noqa: S101, PLR2004
    finally:
        conn.close()
    # 幂等: 第二次连接不报错, 表还在
    conn2 = ai._connect()  # noqa: SLF001
    try:
        assert conn2.execute("SELECT COUNT(*) FROM ai_telemetry").fetchone()[0] == 0  # noqa: S101
    finally:
        conn2.close()


def test_minute_cycle_writes_and_backfills(home: Any, monkeypatch: Any) -> None:  # noqa: ANN401, ARG001
    """minute_cycle: 每周期 5 节点遥测 + 影子预测; 15 分钟后标签回填 (故障=1/健康=0)。."""
    state = config.load_state()
    model = ai.load_model()
    assert model.ok  # noqa: S101  # 真实权重随仓部署
    t0 = int(time.time())
    t0 -= t0 % 60

    ok_probe = {
        "nodes": [
            {"node": nid, "ok": True, "ms": 40.0 + i}
            for i, nid in enumerate(config.NODE_IDS)
        ],
    }
    trojan_down = {
        "nodes": [
            {"node": nid, "ok": nid != "trojan", "ms": 40.0 + i if nid != "trojan" else None}
            for i, nid in enumerate(config.NODE_IDS)
        ],
    }
    stats_a = {"by_node": {"vless-reality": {"uplink": 1000, "downlink": 2000}}}
    stats_b = {"by_node": {"vless-reality": {"uplink": 2000, "downlink": 4000}}}

    monkeypatch.setattr(services, "probe_all", lambda s: ok_probe)  # noqa: ARG005
    monkeypatch.setattr(services, "xray_stats", lambda s: stats_a)  # noqa: ARG005
    monkeypatch.setattr(services, "public_ip", lambda: {"ip": "203.0.113.7"})
    monkeypatch.setattr(
        ai, "_node_conn_counts", lambda s: {"vless-reality": 3, "trojan": 1},  # noqa: ARG005
    )

    mem = ai._CycleMemory()  # noqa: SLF001
    r1 = ai.minute_cycle(state, model, mem, now=t0)
    assert r1["rows"] == len(config.NODE_IDS)  # noqa: S101
    assert r1["preds"] == len(config.NODE_IDS)  # noqa: S101

    # 第二周期: trojan 失败 (lat NULL); vless-reality 流量增长 → 出口标记
    monkeypatch.setattr(services, "probe_all", lambda s: trojan_down)  # noqa: ARG005
    monkeypatch.setattr(services, "xray_stats", lambda s: stats_b)  # noqa: ARG005
    r2 = ai.minute_cycle(state, model, mem, now=t0 + 60)
    assert r2["rows"] == len(config.NODE_IDS)  # noqa: S101

    conn = ai._connect()  # noqa: SLF001
    try:
        exits = conn.execute(
            "SELECT node_id FROM ai_telemetry WHERE ts = ? AND is_current_exit = 1",
            (t0 + 60,),
        ).fetchall()
        assert [r[0] for r in exits] == ["vless-reality"]  # noqa: S101
        trojan_lat = conn.execute(
            "SELECT lat_avg_1m FROM ai_telemetry WHERE ts = ? AND node_id = 'trojan'",
            (t0 + 60,),
        ).fetchone()[0]
        assert trojan_lat is None  # noqa: S101
    finally:
        conn.close()

    # 第三周期 (t0+960): 回填 t0 与 t0+60 两批到期预测的标签
    monkeypatch.setattr(services, "probe_all", lambda s: ok_probe)  # noqa: ARG005
    r3 = ai.minute_cycle(state, model, mem, now=t0 + 960)
    assert r3["labels"] >= 2  # noqa: S101, PLR2004

    conn = ai._connect()  # noqa: SLF001
    try:
        labels_t0 = dict(
            conn.execute(
                "SELECT node_id, label FROM ai_prediction WHERE ts = ?", (t0,),
            ).fetchall(),
        )
        # t0 预测的观察窗 (t0, t0+900] 内有第二周期遥测: trojan 失败 → 1, 其余 → 0
        assert labels_t0["trojan"] == 1  # noqa: S101
        assert labels_t0["vless-reality"] == 0  # noqa: S101
        labels_t1 = dict(
            conn.execute(
                "SELECT node_id, label FROM ai_prediction WHERE ts = ?", (t0 + 60,),
            ).fetchall(),
        )
        # t0+60 预测的观察窗 (t0+60, t0+960] 内有第三周期遥测 (全健康) → 0
        assert labels_t1["trojan"] == 0  # noqa: S101
        # t0+960 预测未到期 → 保持 NULL (诚实, 不猜)
        pending = conn.execute(
            "SELECT COUNT(*) FROM ai_prediction WHERE ts = ? AND label IS NULL",
            (t0 + 960,),
        ).fetchone()[0]
        assert pending == len(config.NODE_IDS)  # noqa: S101
    finally:
        conn.close()


def test_conn_count_parsers() -> None:
    """连接数三平台解析: ss / netstat (点分与冒号端口) / lsof (local->remote)。."""
    assert ai._ss_counts(  # noqa: SLF001, S101
        "ESTAB 0 0 10.0.0.4:443 1.2.3.4:56789\n"
        "ESTAB 0 0 10.0.0.4:443 1.2.3.5:56790\n",
    ) == {443: 2}
    assert ai._netstat_counts(  # noqa: SLF001, S101
        "tcp4 0 0 127.0.0.1.443 127.0.0.1.5555 ESTABLISHED\n"
        "tcp4 0 0 10.0.0.4.443 1.2.3.4.5678 ESTABLISHED\n"
        "tcp4 0 0 *.* *.* LISTEN\n",
    ) == {443: 2}
    assert ai._lsof_counts(  # noqa: SLF001, S101
        "Xray 123 user 5u IPv4 0x1 0t0 TCP 10.0.0.4:443->1.2.3.4:5678 (ESTABLISHED)\n"
        "Xray 123 user 5u IPv4 0x2 0t0 TCP 10.0.0.4:443->1.2.3.5:5679 (ESTABLISHED)\n"
        "nginx 1 user 3u IPv4 0x3 0t0 TCP *:8899 (LISTEN)\n",
    ) == {443: 2}


def test_node_conn_counts_port_mapping(home: Any, monkeypatch: Any) -> None:  # noqa: ANN401, ARG001
    """连接数口径: 节点端口映射; hysteria2 是 UDP → None (诚实); 工具全缺 → 全 None。."""
    state = {"ports": {"reality": 443, "xhttp": 8443, "trojan": 9443, "ws_internal": 8081}}
    monkeypatch.setattr(
        ai, "_established_counts", lambda: {443: 5, 8443: 2, 9443: 1, 8081: 3, 9999: 7},
    )
    out = ai._node_conn_counts(state)  # noqa: SLF001
    assert out["vless-reality"] == 5  # noqa: S101, PLR2004
    assert out["vless-xhttp"] == 2  # noqa: S101, PLR2004
    assert out["trojan"] == 1  # noqa: S101
    assert out["vless-ws"] == 3  # noqa: S101, PLR2004
    assert out["hysteria2"] is None  # noqa: S101  # QUIC/UDP 不在 TCP 表
    assert set(out) == set(config.NODE_IDS)  # noqa: S101  # 未映射端口不串台
    monkeypatch.setattr(ai, "_established_counts", lambda: None)
    assert all(v is None for v in ai._node_conn_counts(state).values())  # noqa: S101, SLF001


def test_shadow_report_contract_suggestion_honesty(home: Any) -> None:  # noqa: ANN401, ARG001
    """shadow_report 契约: 空态诚实 / 目标解析 / 建议阈值 / AUC 流转 / 开关传导。."""
    # 1) 空态: 无行 → 诚实零值, 不抛错
    rep0 = ai.shadow_report()
    assert rep0["ok"] is True  # noqa: S101
    assert rep0["prob"] is None  # noqa: S101
    assert rep0["prob_node"] is None  # noqa: S101
    assert rep0["samples"] == 0  # noqa: S101
    assert rep0["state"] == "攒数据中"  # noqa: S101
    assert rep0["suggestion"] is None  # noqa: S101

    # 2) 手工造数: 未达资格门槛 (样本=2 < MIN_QUALIFIED_SAMPLES) 时即使 prob=0.92
    #    也不得产出 suggestion (F7 硬门禁)。
    now = int(time.time())
    ts = now - now % 60
    conn = ai._connect()  # noqa: SLF001
    conn.execute(
        "INSERT INTO ai_telemetry"
        " (ts, node_id, lat_avg_1m, conn_count, is_current_exit, protocol, probe_ok)"
        " VALUES (?,?,?,?,?,?,?)",
        (ts, "vless-reality", 42.0, 7, 1, "vless-reality", 1),
    )
    for nid, p, label in [
        ("vless-reality", 0.92, 1), ("trojan", 0.10, 0), ("hysteria2", 0.55, None),
    ]:
        conn.execute(
            "INSERT INTO ai_prediction (ts, node_id, model, prob, label)"
            " VALUES (?,?,?,?,?)",
            (ts, nid, "proto-0.1", p, label),
        )
    conn.commit()
    conn.close()

    rep = ai.shadow_report(node="vless-reality")
    assert {  # noqa: S101
        "ok", "enabled", "model_version", "prob", "prob_node", "prob_series_60m",
        "latest_infer_ts", "auc", "baseline_auc", "qualified", "false_alarm",
        "recall", "samples", "suggestion", "connections", "node_health",
        "contributions", "traffic_rate_bps", "state",
    } <= set(rep)
    assert rep["model_version"]  # noqa: S101  # 真实权重随仓部署
    assert rep["prob"] == 0.92  # noqa: S101, PLR2004
    assert rep["prob_node"] == "vless-reality"  # noqa: S101
    assert rep["latest_infer_ts"] == ts  # noqa: S101
    assert len(rep["prob_series_60m"]) >= 1  # noqa: S101
    assert rep["qualified"] is False  # noqa: S101  # 样本不足 → 未达资格
    assert rep["suggestion"] is None  # noqa: S101  # F7: 未达资格禁出切换建议
    assert rep["samples"] == 2  # noqa: S101, PLR2004
    assert rep["auc"] == 1.0  # noqa: S101
    assert rep["state"] == "ok"  # noqa: S101
    assert rep["connections"]["by_node"]["vless-reality"] == 7  # noqa: S101, PLR2004
    assert rep["connections"]["total"] == 7  # noqa: S101, PLR2004
    assert rep["node_health"]["vless-reality"]["probe_ok"] is True  # noqa: S101
    assert len(rep["contributions"]) == 5  # noqa: S101, PLR2004

    # 3) 无 node 参数 → 自动解析最近出口节点
    rep2 = ai.shadow_report()
    assert rep2["prob_node"] == "vless-reality"  # noqa: S101

    # 4) 未知 node 参数 → 回退自动出口解析 (不 500)
    rep4 = ai.shadow_report(node="missing")
    assert rep4["prob_node"] == "vless-reality"  # noqa: S101

    # 5) 开关关 → enabled 如实传导 (前端据此隐藏 AI 层)
    state = config.load_state()
    state["ai"]["enabled"] = False
    config.save_state(state)
    rep5 = ai.shadow_report()
    assert rep5["enabled"] is False  # noqa: S101


def test_shadow_report_qualified_suggestion_gate(home: Any) -> None:  # noqa: ANN401, ARG001
    """旧 AUC 门仍可 qualified, 但 proto-0.1 未校准前不得把影子分包装成切换建议。."""
    now = int(time.time())
    ts = now - now % 60
    conn = ai._connect()  # noqa: SLF001
    conn.execute(
        "INSERT INTO ai_telemetry (ts, node_id, lat_avg_1m, is_current_exit, probe_ok)"
        " VALUES (?,?,?,?,?)",
        (ts, "vless-reality", 80.0, 1, 1),
    )
    conn.execute(
        "INSERT INTO ai_prediction (ts, node_id, model, prob, label) VALUES (?,?,?,?,?)",
        (ts, "vless-reality", "proto-0.1", 0.92, 1),
    )
    conn.execute(
        "INSERT INTO ai_prediction (ts, node_id, model, prob, label) VALUES (?,?,?,?,?)",
        (ts, "trojan", "proto-0.1", 0.10, 0),
    )
    for i in range(1, ai.MIN_QUALIFIED_SAMPLES + 2):
        t_i = ts - i * 60
        is_pos = i % 2 == 1
        conn.execute(
            "INSERT OR REPLACE INTO ai_telemetry"
            " (ts, node_id, lat_avg_1m, hs_ok_rate_1h, hs_fail_streak, probe_ok)"
            " VALUES (?,?,?,?,?,?)",
            (t_i, "vless-reality", 80.0, 0.99, 0, 1),
        )
        conn.execute(
            "INSERT OR REPLACE INTO ai_prediction (ts, node_id, model, prob, label)"
            " VALUES (?,?,?,?,?)",
            (t_i, "vless-reality", "proto-0.1", 0.90 if is_pos else 0.05, 1 if is_pos else 0),
        )
    conn.commit()
    conn.close()

    rep_q = ai.shadow_report(node="vless-reality")
    assert rep_q["qualified"] is True  # noqa: S101
    assert rep_q["suggestion"] is None  # noqa: S101
    assert rep_q["probability_calibrated"] is False  # noqa: S101
    assert rep_q["model_gate_passed"] is False  # noqa: S101
    assert "合成数据" in str(rep_q.get("model_label") or "")  # noqa: S101

    # 即使影子分下降, 未校准模型仍然不出切换建议
    conn = ai._connect()  # noqa: SLF001
    conn.execute(
        "UPDATE ai_prediction SET prob = 0.50 WHERE ts = ? AND node_id = 'vless-reality'",
        (ts,),
    )
    conn.commit()
    conn.close()
    assert ai.shadow_report(node="vless-reality")["suggestion"] is None  # noqa: S101


def test_shadow_endpoint_auth_and_params(client: Any, configured: Any) -> None:  # noqa: ANN401, ARG001
    """GET /api/ai/shadow: 未登录 401; 登录 200 + 契约键; node 参数透传不 500。."""
    rep = client.get("/api/ai/shadow").json()
    assert rep["ok"] is True  # noqa: S101
    assert {"prob", "suggestion", "connections", "state"} <= set(rep)  # noqa: S101
    rep2 = client.get("/api/ai/shadow?node=trojan").json()
    assert rep2["ok"] is True  # noqa: S101
    rep3 = client.get("/api/ai/shadow?node=missing").json()
    assert rep3["ok"] is True  # noqa: S101
    client.cookies.clear()
    assert client.get("/api/ai/shadow").status_code == 401  # noqa: S101, PLR2004


def test_dashboard_exposes_ai_switch(client: Any, configured: Any) -> None:  # noqa: ANN401, ARG001
    """仪表盘 body 带 ai.enabled (连接场 AI 层与诊断影子卡的降级依据)。."""
    dash = client.get("/api/dashboard").json()
    assert dash["ai"]["enabled"] is True  # noqa: S101


def test_ai_loop_disabled_skips_writes(home: Any, monkeypatch: Any) -> None:  # noqa: ANN401, ARG001
    """开关关: 循环空转, 库零写入。."""
    state = config.load_state()
    state["ai"]["enabled"] = False
    config.save_state(state)
    _stub_probes(monkeypatch)
    monkeypatch.setattr(ai, "FIRST_DELAY", 0)
    monkeypatch.setattr(ai, "CYCLE_INTERVAL", 1)
    stop = threading.Event()
    th = threading.Thread(target=ai.ai_loop, args=(stop,), daemon=True)
    th.start()
    time.sleep(2.5)
    stop.set()
    th.join(timeout=5)
    conn = ai._connect()  # noqa: SLF001
    try:
        assert conn.execute("SELECT COUNT(*) FROM ai_telemetry").fetchone()[0] == 0  # noqa: S101
    finally:
        conn.close()


def test_ai_loop_enabled_writes_and_survives_errors(home: Any, monkeypatch: Any) -> None:  # noqa: ANN401, ARG001
    """开关开: 周期写库; minute_cycle 抛异常时静默吞掉, 循环不被拖垮。."""
    _stub_probes(monkeypatch)
    monkeypatch.setattr(ai, "FIRST_DELAY", 0)
    monkeypatch.setattr(ai, "CYCLE_INTERVAL", 1)
    stop = threading.Event()
    th = threading.Thread(target=ai.ai_loop, args=(stop,), daemon=True)
    th.start()
    time.sleep(2.5)
    conn = ai._connect()  # noqa: SLF001
    try:
        assert conn.execute("SELECT COUNT(*) FROM ai_telemetry").fetchone()[0] > 0  # noqa: S101
    finally:
        conn.close()

    def boom(state: Any, model: Any, mem: Any) -> Any:  # noqa: ANN401, ARG001
        msg = "cycle exploded"
        raise RuntimeError(msg)

    monkeypatch.setattr(ai, "minute_cycle", boom)
    time.sleep(2.2)
    assert th.is_alive()  # noqa: S101  # 异常被 suppress, 循环存活
    stop.set()
    th.join(timeout=5)


def test_cleanup_retention_and_row_cap(home: Any, monkeypatch: Any) -> None:  # noqa: ANN401, ARG001
    """清理: 超 90 天删除; 行数封顶滚动删最旧。."""
    now = int(time.time())
    old = now - ai.RETENTION_DAYS * 86400 - 60
    conn = ai._connect()  # noqa: SLF001
    try:
        conn.execute(
            "INSERT INTO ai_telemetry (ts, node_id) VALUES (?,?)", (old, "trojan"),
        )
        conn.execute(
            "INSERT INTO ai_prediction (ts, node_id, model, prob)"
            " VALUES (?,?,?,?)",
            (old, "trojan", "proto-0.1", 0.5),
        )
        conn.commit()
        assert ai._cleanup(conn, now=now) == 2  # noqa: S101, PLR2004, SLF001
        assert conn.execute("SELECT COUNT(*) FROM ai_telemetry").fetchone()[0] == 0  # noqa: S101
        monkeypatch.setattr(ai, "ROW_CAP", 3)
        for i in range(6):
            conn.execute(
                "INSERT INTO ai_telemetry (ts, node_id) VALUES (?,?)",
                (now - i * 60, "trojan"),
            )
        conn.commit()
        assert ai._cleanup(conn, now=now) == 3  # noqa: S101, PLR2004, SLF001
        assert conn.execute("SELECT COUNT(*) FROM ai_telemetry").fetchone()[0] == 3  # noqa: S101, PLR2004
        conn.commit()
    finally:
        conn.close()


def test_ai_core_silent_disable_and_metrics(tmp_path: Any) -> None:  # noqa: ANN401
    """ai_core: 权重缺失/损坏 → 静默禁用 (predict None); 真实权重 → prob ∈ (0,1)。."""
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    m = ai_core.HealthNet(str(broken))
    assert m.ok is False  # noqa: S101
    assert m.predict({"ts": 1, "lat_avg_1m": 40.0}) is None  # noqa: S101
    missing = ai_core.HealthNet(str(tmp_path / "missing.json"))
    assert missing.ok is False  # noqa: S101

    real = ai_core.HealthNet(str(_WEIGHTS))
    assert real.ok is True  # noqa: S101
    p = real.predict({
        "ts": 1766700000, "lat_avg_1m": 80, "lat_jitter_1m": 6,
        "hs_ok_rate_1h": 0.99, "lat_base": 80,
    })
    assert p is not None  # noqa: S101
    assert 0.0 < p < 1.0  # noqa: S101

    feats = ai_core.HealthNet.features({"ts": 1766700000, "lat_avg_1m": 80})
    assert len(feats) == 8  # noqa: S101, PLR2004

    met = ai_core.shadow_metrics([(0.9, 1), (0.86, 1), (0.2, 0), (0.1, 0)])
    assert met["samples"] == 4  # noqa: S101, PLR2004
    assert met["auc"] == 1.0  # noqa: S101
    assert met["recall_at_0.85"] == 1.0  # noqa: S101
    assert met["false_alarm_at_0.85"] == 0.0  # noqa: S101
    assert ai_core.shadow_metrics([])["samples"] == 0  # noqa: S101


def test_f6_probe_failure_raises_prob_and_hy2_disabled_not_polluted(
    home: Any, monkeypatch: Any,  # noqa: ANN401, ARG001
) -> None:
    """F6 语义回归: 探测失败 prob 上升而非下降; Hysteria 2 监听正常不标故障; 停用节点不入样本。."""
    real = ai_core.HealthNet(str(_WEIGHTS))
    assert real.ok  # noqa: S101

    # 1) 人为探测失败 (probe_ok=0, lat=None) 故障概率必须严格高于健康样本 (验收六问 #4)
    p_ok = real.predict({
        "ts": 1766700000, "lat_avg_1m": 80.0, "lat_jitter_1m": 6.0,
        "hs_ok_rate_1h": 0.99, "lat_base": 80.0, "probe_ok": 1,
    })
    p_fail = real.predict({
        "ts": 1766700000, "lat_avg_1m": None, "lat_jitter_1m": None,
        "hs_ok_rate_1h": 0.99, "lat_base": 80.0, "probe_ok": 0,
    })
    p_fail_no_hist = real.predict({
        "ts": 1766700000, "lat_avg_1m": None, "lat_jitter_1m": None,
        "hs_ok_rate_1h": None, "lat_base": 80.0, "probe_ok": 0,
    })
    assert p_ok is not None and p_fail is not None and p_fail_no_hist is not None  # noqa: PT018, S101
    assert p_fail > p_ok  # noqa: S101
    assert p_fail_no_hist > p_ok  # noqa: S101
    assert p_fail > 0.5  # noqa: S101, PLR2004

    # 特征归因 + 规则基线
    contrib = real.explain({
        "ts": 1766700000, "lat_avg_1m": 80.0, "lat_jitter_1m": 6.0,
        "hs_ok_rate_1h": 0.99, "lat_base": 80.0, "probe_ok": 1,
    })
    assert len(contrib) == 5  # noqa: S101, PLR2004
    base_fail = ai_core.rule_baseline_prob({"probe_ok": 0, "hs_fail_streak": 2})
    base_ok = ai_core.rule_baseline_prob(
        {"probe_ok": 1, "lat_avg_1m": 80.0, "hs_ok_rate_1h": 1.0, "hs_fail_streak": 0},
    )
    assert base_fail > base_ok  # noqa: S101

    # 2) Hysteria 2 浅探测 (ok=True, ms=None) 不得标故障; 停用节点 (trojan) 不入样本
    state = config.load_state()
    state["nodes"]["trojan"] = False
    t0 = int(time.time())
    t0 -= t0 % 60
    probe = {
        "nodes": [
            {"node": "vless-reality", "ok": True, "kind": "tcp", "ms": 42.0},
            {"node": "vless-xhttp", "ok": True, "kind": "tcp", "ms": 45.0},
            {"node": "vless-ws", "ok": False, "kind": "tls", "ms": None},
            {"node": "trojan", "ok": None, "kind": "off", "ms": None},
            {"node": "hysteria2", "ok": True, "kind": "udp", "ms": None},
        ],
    }
    monkeypatch.setattr(services, "probe_all", lambda s: probe)  # noqa: ARG005
    monkeypatch.setattr(services, "xray_stats", lambda s: {"by_node": {}})  # noqa: ARG005
    monkeypatch.setattr(services, "public_ip", dict)
    monkeypatch.setattr(ai, "_node_conn_counts", lambda s: {})  # noqa: ARG005

    mem = ai._CycleMemory()  # noqa: SLF001
    r1 = ai.minute_cycle(state, real, mem, now=t0)
    assert r1["rows"] == len(config.NODE_IDS) - 1  # noqa: S101  # trojan 停用不入库
    r2 = ai.minute_cycle(state, real, mem, now=t0 + 60)
    assert r2["rows"] == len(config.NODE_IDS) - 1  # noqa: S101
    # 15 分钟后回填 t0 标签
    ai.minute_cycle(state, real, mem, now=t0 + 960)

    conn = ai._connect()  # noqa: SLF001
    try:
        trojan_rows = conn.execute(
            "SELECT COUNT(*) FROM ai_telemetry WHERE node_id = 'trojan'",
        ).fetchone()[0]
        assert trojan_rows == 0  # noqa: S101
        labels = dict(
            conn.execute(
                "SELECT node_id, label FROM ai_prediction WHERE ts = ?", (t0,),
            ).fetchall(),
        )
        assert "trojan" not in labels  # noqa: S101
        assert labels["hysteria2"] == 0  # noqa: S101  # UDP 监听正常绝不标故障
        assert labels["vless-ws"] == 1  # noqa: S101  # 探测失败正确标故障
    finally:
        conn.close()


def test_f6_legacy_ai_db_migrates_probe_ok_column(home: Any) -> None:  # noqa: ANN401
    """旧版 14 列 ai_telemetry 库经 _connect() 自动无感迁移出 probe_ok 列。."""
    import sqlite3  # noqa: PLC0415

    db = home / "data" / "ai" / "ai.db"
    db.parent.mkdir(parents=True, exist_ok=True)
    raw = sqlite3.connect(db)
    raw.execute(
        "CREATE TABLE ai_telemetry (ts INTEGER NOT NULL, node_id TEXT NOT NULL,"
        " lat_avg_1m REAL, lat_p95_1m REAL, lat_jitter_1m REAL, hs_ok_rate_1h REAL,"
        " hs_fail_streak INTEGER, mins_since_fail INTEGER, up_bps REAL, down_bps REAL,"
        " conn_count INTEGER, is_current_exit INTEGER, protocol TEXT, exit_ip_changed INTEGER,"
        " PRIMARY KEY (ts, node_id)) WITHOUT ROWID",
    )
    raw.commit()
    raw.close()

    conn = ai._connect()  # noqa: SLF001
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(ai_telemetry)").fetchall()}
        assert "probe_ok" in cols  # noqa: S101
    finally:
        conn.close()


def test_ai_brain_execute_backfill_rollback_and_whitelist_guard(
    client: Any, configured: Any, monkeypatch: Any,  # noqa: ANN401, ARG001
) -> None:
    """AI 中央大脑闭环: 建议执行 → 探测回填 → 订阅顺序生效 → 一键回滚 + 非白名单拒绝。."""
    from zeroproxy import share_links  # noqa: PLC0415

    monkeypatch.setattr(
        services,
        "probe_node",
        lambda st, nid, timeout=3.5: {"node": nid, "ok": True, "kind": "tls", "ms": 36.0, "detail": "ok"},  # noqa: ARG005
    )

    # 1) 未显式确认 confirm=True → 400
    r0 = client.post(
        "/api/ai/actions/execute",
        json={"action": "switch_node", "target_node_id": "trojan", "confirm": False},
    )
    assert r0.status_code == 400  # noqa: S101, PLR2004

    # 2) 非白名单动作 (碰防火墙/凭据/删设备) → 400 硬拒绝
    for forbidden in ("modify_firewall", "change_port", "rotate_secret", "delete_device"):
        rf = client.post(
            "/api/ai/actions/execute",
            json={"action": forbidden, "confirm": True},
        )
        assert rf.status_code == 400  # noqa: S101, PLR2004

    # 3) 用户确认切换主力节点 → 探测回填 outcome_label=1 + 订阅顺序置顶 trojan + 写审计
    r1 = client.post(
        "/api/ai/actions/execute",
        json={
            "action": "switch_node",
            "target_node_id": "trojan",
            "source_node_id": "vless-reality",
            "prob": 0.92,
            "confidence": 0.92,
            "confirm": True,
        },
    )
    assert r1.status_code == 200  # noqa: S101, PLR2004
    body1 = r1.json()
    assert body1["ok"] is True  # noqa: S101
    assert body1["outcome_label"] == 1  # noqa: S101
    did = body1["decision_id"]

    st_after = config.load_state()
    assert st_after["ai"]["preferred_node"] == "trojan"  # noqa: S101
    assert share_links.enabled_links(st_after)[0][0] == "trojan"  # noqa: S101
    assert any(e.get("action") == "ai_switch_node" for e in st_after.get("audit", []))  # noqa: S101

    # 4) GET /api/ai/decisions 可查决策记录与可回滚标记
    decs = client.get("/api/ai/decisions?limit=10").json()
    assert decs["ok"] is True  # noqa: S101
    hit = next(d for d in decs["items"] if d["id"] == did)
    assert hit["outcome_label"] == 1  # noqa: S101
    assert hit["can_rollback"] is True  # noqa: S101

    # 5) 一键回滚 → 恢复原首选顺序并记录回滚审计
    rb = client.post(f"/api/ai/decisions/{did}/rollback")
    assert rb.status_code == 200  # noqa: S101, PLR2004
    assert config.load_state()["ai"]["preferred_node"] == ""  # noqa: S101
    assert share_links.enabled_links(config.load_state())[0][0] == "vless-reality"  # noqa: S101


def test_ai_brain_auto_policy_gate_cooldown_and_routenet_shadow(
    client: Any, configured: Any, monkeypatch: Any,  # noqa: ANN401, ARG001
) -> None:
    """白名单自动动作门禁 (AUC 未赢基线前禁开) + 冷却 + 模型失效规则回退 + RouteNet 影子接口。."""
    from zeroproxy import ai_brain  # noqa: PLC0415

    # 1) 默认关闭且未达资格时禁止开启 auto_enabled
    r_block = client.post("/api/ai/auto-policy", json={"auto_enabled": True})
    assert r_block.status_code == 400  # noqa: S101, PLR2004

    # 2) 即使状态被强改 auto_enabled=True, maybe_auto_act 在 unqualified 时也硬拦截落账
    st = config.load_state()
    st["ai"]["auto_enabled"] = True
    res_blk = ai_brain.maybe_auto_act(st, now=int(time.time()))
    assert res_blk is not None and res_blk.get("blocked") is True  # noqa: PT018, S101

    # 3) 模型失效 (ok=False) 时 minute_cycle 自动回退规则基线零降级
    monkeypatch.setattr(
        services,
        "probe_all",
        lambda s: {"nodes": [{"node": "vless-reality", "ok": False, "kind": "tcp", "ms": None}]},  # noqa: ARG005
    )
    monkeypatch.setattr(services, "xray_stats", lambda s: {"by_node": {}})  # noqa: ARG005
    monkeypatch.setattr(services, "public_ip", dict)
    monkeypatch.setattr(ai, "_node_conn_counts", lambda s: {})  # noqa: ARG005
    broken = ai_core.HealthNet("/nonexistent/weights.json")
    assert broken.ok is False  # noqa: S101
    cyc = ai.minute_cycle(config.load_state(), broken, ai._CycleMemory())  # noqa: SLF001
    assert cyc["preds"] >= 1  # noqa: S101

    # 4) RouteNet 影子接口返回分组建议 + 目标预览且不改分流配置
    before_routing = dict(config.load_state()["routing"])
    rn = client.get("/api/ai/routenet?target=chatgpt.com")
    assert rn.status_code == 200  # noqa: S101, PLR2004
    body = rn.json()
    assert body["ok"] is True  # noqa: S101
    assert body["mode"] == "shadow"  # noqa: S101
    assert len(body["group_hints"]) == 4  # noqa: S101, PLR2004
    assert body["target_preview"]["target"] == "chatgpt.com"  # noqa: S101
    assert config.load_state()["routing"] == before_routing  # noqa: S101


def test_phase_a_ss_tcp_info_aggregation_and_privacy(home: Any) -> None:  # noqa: ANN401, ARG001
    """Phase A: ss -Htin 按端口聚合真实 TCP RTT/抖动/重传/吞吐, 剔除回环且绝不存储源 IP/域名。."""
    sample_ss = (
        "0      0      10.0.0.5:443       203.0.113.42:51234\n"
        "\t cubic rtt:120.0/10.0 segs_out:200 data_segs_out:180 retrans:1/10 delivery_rate 8Mbps\n"
        "0      0      10.0.0.5:443       [2001:db8::9]:55001\n"
        "\t cubic rtt:160.0/20.0 segs_out:200 data_segs_out:190 retrans:0/6 send 4Mbps\n"
        "0      0      127.0.0.1:443      127.0.0.1:48000\n"
        "\t cubic rtt:0.4/0.1 segs_out:100 delivery_rate 100Mbps\n"
        "0      0      10.0.0.5:8443      198.51.100.7:41000\n"
        "\t cubic rtt:85.0/5.0 segs_out:100 delivery_rate 16Mbps"
    )
    agg = ai._ss_tcp_info(sample_ss)  # noqa: SLF001
    assert 443 in agg  # noqa: S101, PLR2004
    assert 8443 in agg  # noqa: S101, PLR2004
    p443 = agg[443]
    # 回环 127.0.0.1 计入 conn_count=3, 但绝不污染 WAN RTT (均值应为 (120+160)/2=140.0)
    assert p443["conn_count"] == 3  # noqa: S101, PLR2004
    assert p443["wan_samples"] == 2  # noqa: S101, PLR2004
    assert p443["wan_rtt_ms"] == 140.0  # noqa: S101, PLR2004
    assert p443["wan_jitter_ms"] == 15.0  # noqa: S101, PLR2004
    # 重传率 = (10+6) / (200+200) = 0.04
    assert p443["tcp_retrans_rate"] == 0.04  # noqa: S101, PLR2004
    # 吞吐 = (8Mbps + 4Mbps) / 8 = 1.5 MB/s
    assert p443["tcp_delivery_bps"] == 1_500_000.0  # noqa: S101, PLR2004
    # 隐私断言: 解析结果中绝不含任何源 IP
    raw_dump = str(agg)
    for ip in ("203.0.113.42", "2001:db8::9", "198.51.100.7", "127.0.0.1"):
        assert ip not in raw_dump  # noqa: S101


def test_phase_a_client_report_hysteria2_and_zero_drop_ai_hint(  # noqa: PLR0915
    client: Any, configured: Any, monkeypatch: Any,  # noqa: ANN401, ARG001
) -> None:
    """Phase A 全闭环: /c/report 端侧上报补齐 Hysteria2 + structural_rev 不变 + ai_hint 零断流热切。."""
    from zeroproxy import devices  # noqa: PLC0415

    monkeypatch.setattr(
        services,
        "probe_node",
        lambda st, nid, timeout=3.5: {"node": nid, "ok": True, "kind": "udp", "ms": None, "detail": "ok"},  # noqa: ARG005
    )

    # 1) 注册一台桌面设备
    pair_r = client.post("/api/devices/pair", json={"label": "MacBook-PhaseA"})
    assert pair_r.status_code == 200  # noqa: S101, PLR2004
    code = pair_r.json()["code"]
    p2 = client.post("/c/pair", json={"code": code, "kind": "desktop", "hostname": "MacBook", "os": "macOS"})
    assert p2.status_code == 200  # noqa: S101, PLR2004
    p2_body = p2.json()
    dev_id, dev_secret = p2_body["id"], p2_body["secret"]
    srev_init = p2_body["structural_rev"]
    assert len(srev_init) == 16  # noqa: S101, PLR2004

    # 2) 写入一条服务端 TCP 劣化样本 (vless-reality 高重传 6%) + 端侧心跳上报 Hysteria 2 健康 62ms
    now_ts = int(time.time())
    conn = ai._connect()  # noqa: SLF001
    try:
        conn.execute(
            "INSERT OR REPLACE INTO ai_telemetry"
            " (ts, node_id, lat_avg_1m, lat_p95_1m, probe_ok, wan_rtt_ms, wan_jitter_ms, tcp_retrans_rate, tcp_delivery_bps)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (now_ts, "vless-reality", 1.2, 1.2, 1, 220.0, 28.0, 0.06, 250_000.0),
        )
        conn.execute(
            "INSERT OR REPLACE INTO ai_telemetry"
            " (ts, node_id, lat_avg_1m, lat_p95_1m, probe_ok)"
            " VALUES (?,?,?,?,?)",
            (now_ts, "hysteria2", None, None, 1),
        )
        conn.commit()
    finally:
        conn.close()

    # 端侧心跳同时携带多余字段以校验服务端严格剥离不落盘
    hb1 = client.post(
        "/c/report",
        headers={"Authorization": f"Bearer {dev_secret}"},
        json={
            "device": dev_id,
            "actual": True,
            "healthy": True,
            "rev": p2_body["rev"],
            "applied_rev": p2_body["rev"],
            "net_type": "Wi-Fi",
            "node_metrics": [
                {"node": "ZeroProxy Hysteria 2", "delay_ms": 62, "ok_count": 5, "fail_count": 0, "active": False, "domain": "secret.example"},
                {"node": "ZeroProxy VLESS Reality", "delay_ms": 235, "ok_count": 3, "fail_count": 2, "active": True},
                {"node": "unknown-injected.example.com", "delay_ms": 10},
            ],
        },
    )
    assert hb1.status_code == 200  # noqa: S101, PLR2004
    hb1_body = hb1.json()
    assert hb1_body["structural_rev"] == srev_init  # noqa: S101
    assert hb1_body["ai_hint"]["enabled"] is False  # noqa: S101

    # 校验 ai_client_telemetry 仅存白名单节点聚合, 绝无域名或未知节点
    conn = ai._connect()  # noqa: SLF001
    try:
        ct_rows = conn.execute("SELECT node_id, delay_ms, fail_rate, net_type FROM ai_client_telemetry").fetchall()
    finally:
        conn.close()
    by_nid = {r[0]: r for r in ct_rows}
    assert set(by_nid) == {"hysteria2", "vless-reality"}  # noqa: S101
    assert by_nid["hysteria2"][1] == 62.0  # noqa: S101, PLR2004
    assert by_nid["hysteria2"][3] == "wifi"  # noqa: S101

    # 3) GET /api/ai/shadow 识别 Hysteria 2 端侧补齐, 并基于真实重传给出零断流热切建议
    rep = client.get("/api/ai/shadow?node=vless-reality").json()
    assert rep["wan_telemetry"]["tcp_ss_active"] is True  # noqa: S101
    assert rep["wan_telemetry"]["hysteria2_client_covered"] is True  # noqa: S101
    assert rep["node_health"]["hysteria2"]["ss_covered"] is False  # noqa: S101
    assert rep["node_health"]["hysteria2"]["client_delay_ms"] == 62.0  # noqa: S101, PLR2004
    assert rep["wan_suggestion"] is not None  # noqa: S101
    assert rep["wan_suggestion"]["node_id"] == "hysteria2"  # noqa: S101

    # 4) 执行 switch_node → structural_rev 保持不变 (不拉配置不重启内核!), 心跳下发 ai_hint epoch=1
    ex = client.post(
        "/api/ai/actions/execute",
        json={
            "action": "switch_node",
            "target_node_id": "hysteria2",
            "source_node_id": "vless-reality",
            "reason": rep["wan_suggestion"]["reason"],
            "confirm": True,
        },
    )
    assert ex.status_code == 200  # noqa: S101, PLR2004
    did = ex.json()["decision_id"]

    st_after = config.load_state()
    assert devices.config_rev_structural(st_after) == srev_init  # noqa: S101
    assert devices.config_rev(st_after) != p2_body["rev"]  # noqa: S101

    # 旧客户端兼容: 不传 node_metrics / net_type 照样 200 并拿到 ai_hint
    hb2 = client.post(
        "/c/report",
        headers={"Authorization": f"Bearer {dev_secret}"},
        json={"device": dev_id, "actual": True, "healthy": True, "rev": p2_body["rev"]},
    )
    assert hb2.status_code == 200  # noqa: S101, PLR2004
    hb2_body = hb2.json()
    assert hb2_body["structural_rev"] == srev_init  # noqa: S101
    hint = hb2_body["ai_hint"]
    assert hint["enabled"] is True  # noqa: S101
    assert hint["epoch"] == 1  # noqa: S101
    assert hint["zero_drop"] is True  # noqa: S101
    assert hint["targets"]["🚀 节点选择"] == "ZeroProxy Hysteria 2"  # noqa: S101

    # 战报包含真实前后延迟对比 (235ms -> 62ms = -173ms)
    rep2 = client.get("/api/ai/shadow?node=hysteria2").json()
    br = rep2["battle_report"]
    assert br["hot_switches"] == 1  # noqa: S101
    assert br["last_event"]["before_rtt_ms"] == 235.0  # noqa: S101, PLR2004
    assert br["last_event"]["after_rtt_ms"] == 62.0  # noqa: S101, PLR2004
    assert br["last_event"]["delta_rtt_ms"] == -173.0  # noqa: S101, PLR2004

    # 5) 零断流回滚 → structural_rev 仍不变, ai_hint epoch 递增至 2 且恢复自动选择
    rb = client.post(f"/api/ai/decisions/{did}/rollback")
    assert rb.status_code == 200  # noqa: S101, PLR2004
    st_rb = config.load_state()
    assert devices.config_rev_structural(st_rb) == srev_init  # noqa: S101
    hb3 = client.post(
        "/c/report",
        headers={"Authorization": f"Bearer {dev_secret}"},
        json={"device": dev_id, "actual": True, "healthy": True},
    ).json()
    assert hb3["ai_hint"]["epoch"] == 2  # noqa: S101, PLR2004
    assert hb3["ai_hint"]["mode"] == "rollback"  # noqa: S101
    assert hb3["ai_hint"]["targets"]["🚀 节点选择"] == "♻️ 自动选择"  # noqa: S101

    # 6) 显式 refresh_subscription → structural_rev 必须变化以触发完整配置同步
    ref = client.post(
        "/api/ai/actions/execute",
        json={"action": "refresh_subscription", "confirm": True},
    )
    assert ref.status_code == 200  # noqa: S101, PLR2004
    assert devices.config_rev_structural(config.load_state()) != srev_init  # noqa: S101
