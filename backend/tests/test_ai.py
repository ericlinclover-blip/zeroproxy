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
        assert {"ai_telemetry", "ai_prediction"} <= tables  # noqa: S101
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"  # noqa: S101
        assert len(conn.execute("PRAGMA table_info(ai_telemetry)").fetchall()) == 14  # noqa: S101, PLR2004
        assert len(conn.execute("PRAGMA table_info(ai_prediction)").fetchall()) == 5  # noqa: S101, PLR2004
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

    # 2) 手工造数: vless-reality 为出口 + prob 0.92 (label 1); trojan 0.10 (label 0);
    #    hysteria2 0.55 (未回填)。期望: 建议 → trojan (启用且 prob 最低备选)。
    now = int(time.time())
    ts = now - now % 60
    conn = ai._connect()  # noqa: SLF001
    conn.execute(
        "INSERT INTO ai_telemetry"
        " (ts, node_id, lat_avg_1m, conn_count, is_current_exit, protocol)"
        " VALUES (?,?,?,?,?,?)",
        (ts, "vless-reality", 42.0, 7, 1, "vless-reality"),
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
        "auc", "false_alarm", "recall", "samples", "suggestion", "connections",
        "state",
    } <= set(rep)
    assert rep["model_version"]  # noqa: S101  # 真实权重随仓部署
    assert rep["prob"] == 0.92  # noqa: S101, PLR2004
    assert rep["prob_node"] == "vless-reality"  # noqa: S101
    assert len(rep["prob_series_60m"]) >= 1  # noqa: S101
    assert rep["suggestion"] == {  # noqa: S101
        "node_id": "trojan",
        "name": config.NODE_BY_ID["trojan"]["name"],
    }
    assert rep["samples"] == 2  # noqa: S101, PLR2004
    assert rep["auc"] == 1.0  # noqa: S101
    assert rep["state"] == "ok"  # noqa: S101
    assert rep["connections"]["by_node"]["vless-reality"] == 7  # noqa: S101, PLR2004
    assert rep["connections"]["total"] == 7  # noqa: S101, PLR2004

    # 3) 无 node 参数 → 自动解析最近出口节点
    rep2 = ai.shadow_report()
    assert rep2["prob_node"] == "vless-reality"  # noqa: S101

    # 4) 未知 node 参数 → 回退自动出口解析 (不 500)
    rep4 = ai.shadow_report(node="missing")
    assert rep4["prob_node"] == "vless-reality"  # noqa: S101

    # 5) prob ≤ 0.85 → 无建议 (Phase 0 只建议在阈值之上)
    conn = ai._connect()  # noqa: SLF001
    conn.execute(
        "UPDATE ai_prediction SET prob = 0.50"
        " WHERE ts = ? AND node_id = 'vless-reality'",
        (ts,),
    )
    conn.commit()
    conn.close()
    rep3 = ai.shadow_report(node="vless-reality")
    assert rep3["suggestion"] is None  # noqa: S101

    # 6) 开关关 → enabled 如实传导 (前端据此隐藏 AI 层)
    state = config.load_state()
    state["ai"]["enabled"] = False
    config.save_state(state)
    rep5 = ai.shadow_report()
    assert rep5["enabled"] is False  # noqa: S101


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
