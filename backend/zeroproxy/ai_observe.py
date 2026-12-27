"""AI 观测状态、事件合并、V2 标签与诊断卡。.

Network Copilot 主线: 用真实遥测回答「发生了什么 / 影响谁 / 依据 / 建议 / 结果」。
缺测、停用、协议不支持一律记 unknown/disabled, 禁止把缺失填成健康默认值。
"""
from __future__ import annotations

import hashlib
import json
import math
import time
from typing import TYPE_CHECKING, Any

from .config import NODE_BY_ID, NODE_IDS

if TYPE_CHECKING:
    import sqlite3

LABEL_RULE_VERSION = "v2-candidate-2026-12-28"
FEATURE_SCHEMA_VERSION = "healthnet-v2.0"
OBS_HEALTHY = "healthy"
OBS_DEGRADED = "degraded"
OBS_FAILED = "failed"
OBS_UNKNOWN = "unknown"
OBS_DISABLED = "disabled"
TRAINABLE_STATES = frozenset({OBS_HEALTHY, OBS_DEGRADED, OBS_FAILED})
INCIDENT_STATES = frozenset({OBS_DEGRADED, OBS_FAILED})

#: 动作门新鲜度 (秒); 展示层仍可用更宽的 15 分钟窗口
ACTION_FRESH_S = 90
OBS_STALE_S = 180
CLIENT_HEARTBEAT_FAILS = 2
PROBE_FAILS = 2
DEGRADE_CLIENT_SAMPLES = 3
DEGRADE_FAIL_ATTEMPTS = 20
DEGRADE_FAIL_RATE = 0.10
DEGRADE_P95_MULT = 1.5
DEGRADE_P95_ADD_MS = 80.0
INCIDENT_MERGE_GAP_S = 120
OUTAGE_HORIZON_S = 900
DEGRADE_HORIZON_S = 300
MODEL_GATE_MIN_INCIDENTS = 100
MODEL_GATE_MIN_DEPLOYMENTS = 10

FEATURE_NAMES: tuple[str, ...] = (
    "c_delay_p50_1m",
    "c_delay_p95_5m",
    "c_delay_p95_15m",
    "c_fail_rate_5m",
    "c_samples_5m",
    "c_delay_slope",
    "s_rtt",
    "s_jitter",
    "s_retrans",
    "s_delivery",
    "probe_ok",
    "hs_ok_rate_1h",
    "fail_streak",
    "mins_since_fail",
    "baseline_dev",
    "hour_sin",
    "hour_cos",
    "proto_udp",
    "net_wifi",
    "net_cellular",
    "fresh_client",
    "fresh_server",
    "mask_client",
    "mask_server",
    "mask_probe",
)


def _percentile(values: list[float], pct: float) -> float | None:
    """线性插值分位数; 空列表返回 None。."""
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (len(ordered) - 1) * pct
    lo = math.floor(rank)
    hi = math.ceil(rank)
    if lo == hi:
        return ordered[lo]
    weight = rank - lo
    return ordered[lo] * (1.0 - weight) + ordered[hi] * weight


def _is_udp_protocol(node_id: str, protocol: str | None) -> bool:
    """Hysteria 2 等 QUIC/UDP 路径不以 TCP 重传替代端侧观测。."""
    proto = (protocol or "").lower()
    return node_id == "hysteria2" or "hysteria" in proto or "quic" in proto or "udp" in proto


def _node_protocol(node_id: str, fallback: str | None = None) -> str:
    if node_id in NODE_BY_ID:
        return str(NODE_BY_ID[node_id].get("protocol") or fallback or "")
    return str(fallback or "")


def _node_name(node_id: str) -> str:
    if node_id in NODE_BY_ID:
        return str(NODE_BY_ID[node_id]["name"])
    return node_id


def incident_id_for(node_id: str, started_ts: int) -> str:
    """稳定事件编号: 节点 + 起始分钟, 相邻窗口复用同一 id。."""
    raw = f"{LABEL_RULE_VERSION}:{node_id}:{started_ts}"
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
    return f"inc-{digest}"


def _latest_server_row(conn: sqlite3.Connection, node_id: str, now: int) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT ts, lat_avg_1m, lat_p95_1m, lat_jitter_1m, hs_ok_rate_1h, hs_fail_streak,"
        " mins_since_fail, protocol, probe_ok, wan_rtt_ms, wan_jitter_ms,"
        " tcp_retrans_rate, tcp_delivery_bps"
        " FROM ai_telemetry WHERE node_id = ? AND ts <= ? ORDER BY ts DESC LIMIT 1",
        (node_id, now),
    ).fetchone()
    if not row:
        return None
    keys = (
        "ts", "lat_avg_1m", "lat_p95_1m", "lat_jitter_1m", "hs_ok_rate_1h", "hs_fail_streak",
        "mins_since_fail", "protocol", "probe_ok", "wan_rtt_ms", "wan_jitter_ms",
        "tcp_retrans_rate", "tcp_delivery_bps",
    )
    return dict(zip(keys, row, strict=True))


def _client_rows(
    conn: sqlite3.Connection, node_id: str, now: int, window_s: int,
) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT ts, device_id, delay_ms, fail_rate, ok_count, fail_count, net_type, active"
        " FROM ai_client_telemetry WHERE node_id = ? AND ts > ? AND ts <= ?"
        " ORDER BY ts ASC",
        (node_id, now - window_s, now),
    ).fetchall()
    out: list[dict[str, Any]] = []
    for ts, device_id, delay_ms, fail_rate, ok_count, fail_count, net_type, active in rows:
        out.append({
            "ts": int(ts),
            "device_id": str(device_id),
            "delay_ms": delay_ms,
            "fail_rate": fail_rate,
            "ok_count": ok_count,
            "fail_count": fail_count,
            "net_type": net_type,
            "active": active,
        })
    return out


def _probe_fail_streak(conn: sqlite3.Connection, node_id: str, now: int) -> int:
    rows = conn.execute(
        "SELECT probe_ok FROM ai_telemetry WHERE node_id = ? AND ts <= ?"
        " AND probe_ok IN (0, 1) ORDER BY ts DESC LIMIT 8",
        (node_id, now),
    ).fetchall()
    streak = 0
    for (probe_ok,) in rows:
        if probe_ok == 0:
            streak += 1
        else:
            break
    return streak


def _client_fail_streak(rows: list[dict[str, Any]]) -> int:
    """按心跳时间倒序统计连续失败周期; 无有效尝试的心跳跳过。."""
    by_ts: dict[int, list[dict[str, Any]]] = {}
    for row in rows:
        by_ts.setdefault(int(row["ts"]), []).append(row)
    streak = 0
    for ts in sorted(by_ts, reverse=True):
        attempts = 0
        fails = 0
        for row in by_ts[ts]:
            ok_c = int(row["ok_count"] or 0)
            fail_c = int(row["fail_count"] or 0)
            attempts += ok_c + fail_c
            fails += fail_c
            if attempts == 0 and isinstance(row.get("fail_rate"), (int, float)):
                attempts += 1
                if float(row["fail_rate"]) >= 1.0:
                    fails += 1
        if attempts <= 0:
            continue
        if fails >= attempts:
            streak += 1
        else:
            break
    return streak


def _client_attempt_stats(rows: list[dict[str, Any]]) -> tuple[int, int, float | None]:
    ok_sum = 0
    fail_sum = 0
    rates: list[float] = []
    for row in rows:
        ok_c = row.get("ok_count")
        fail_c = row.get("fail_count")
        if isinstance(ok_c, int):
            ok_sum += ok_c
        if isinstance(fail_c, int):
            fail_sum += fail_c
        if isinstance(row.get("fail_rate"), (int, float)):
            rates.append(float(row["fail_rate"]))
    attempts = ok_sum + fail_sum
    if attempts > 0:
        return attempts, fail_sum, fail_sum / attempts
    if rates:
        return len(rates), 0, sum(rates) / len(rates)
    return 0, 0, None


def classify_observation(  # noqa: C901, PLR0911, PLR0912, PLR0915
    conn: sqlite3.Connection,
    *,
    node_id: str,
    now: int,
    enabled: bool = True,
) -> dict[str, Any]:
    """把单节点当前观测收成 healthy/degraded/failed/unknown/disabled。."""
    protocol = _node_protocol(node_id)
    udp = _is_udp_protocol(node_id, protocol)
    base: dict[str, Any] = {
        "node_id": node_id,
        "protocol": protocol,
        "obs_state": OBS_UNKNOWN,
        "missing_reason": "",
        "trainable": False,
        "udp": udp,
        "coverage": 0.0,
        "client_fresh": False,
        "server_fresh": False,
        "client_samples": 0,
        "client_attempts_5m": 0,
        "client_fail_rate_5m": None,
        "client_p95_5m": None,
        "client_baseline_ms": None,
        "server_retrans": None,
        "server_rtt_ms": None,
        "probe_ok": None,
        "updated_ts": None,
        "evidence_source": "none",
        "net_types": [],
    }
    if not enabled:
        base["obs_state"] = OBS_DISABLED
        base["missing_reason"] = "node_disabled"
        return base

    server = _latest_server_row(conn, node_id, now)
    client_15 = _client_rows(conn, node_id, now, 900)
    client_5 = [r for r in client_15 if int(r["ts"]) > now - 300]
    client_1 = [r for r in client_15 if int(r["ts"]) > now - 60]
    latest_client_ts = max((int(r["ts"]) for r in client_15), default=None)
    latest_server_ts = int(server["ts"]) if server else None
    client_fresh = latest_client_ts is not None and (now - latest_client_ts) <= OBS_STALE_S
    server_fresh = latest_server_ts is not None and (now - latest_server_ts) <= OBS_STALE_S
    delays_5 = [float(r["delay_ms"]) for r in client_5 if isinstance(r.get("delay_ms"), (int, float))]
    delays_15 = [float(r["delay_ms"]) for r in client_15 if isinstance(r.get("delay_ms"), (int, float))]
    attempts_5, _fails_5, fail_rate_5 = _client_attempt_stats(client_5)
    p95_5 = _percentile(delays_5, 0.95)
    baseline = _percentile(delays_15, 0.50)
    net_types = sorted({
        str(r["net_type"]) for r in client_15
        if r.get("net_type") and r.get("net_type") != "unknown"
    })
    probe_ok = None
    if server is not None and server.get("probe_ok") in (0, 1):
        probe_ok = bool(server["probe_ok"])
    retrans = server.get("tcp_retrans_rate") if server and server_fresh else None
    wan_rtt = server.get("wan_rtt_ms") if server and server_fresh else None

    coverage_bits = 0
    coverage_total = 3
    if client_fresh:
        coverage_bits += 1
    if server_fresh and not udp:
        coverage_bits += 1
    if probe_ok is not None:
        coverage_bits += 1
    coverage = coverage_bits / coverage_total

    base.update({
        "client_fresh": client_fresh,
        "server_fresh": server_fresh,
        "client_samples": len(client_5),
        "client_attempts_5m": attempts_5,
        "client_fail_rate_5m": None if fail_rate_5 is None else round(fail_rate_5, 4),
        "client_p95_5m": None if p95_5 is None else round(p95_5, 1),
        "client_baseline_ms": None if baseline is None else round(baseline, 1),
        "server_retrans": None if not isinstance(retrans, (int, float)) else round(float(retrans), 4),
        "server_rtt_ms": None if not isinstance(wan_rtt, (int, float)) else round(float(wan_rtt), 1),
        "probe_ok": probe_ok,
        "updated_ts": max(t for t in (latest_client_ts, latest_server_ts) if t is not None)
        if (latest_client_ts or latest_server_ts) else None,
        "coverage": round(coverage, 3),
        "net_types": net_types,
        "client_1m_samples": len(client_1),
    })

    if udp and not client_fresh:
        base["obs_state"] = OBS_UNKNOWN
        base["missing_reason"] = "udp_needs_client_e2e"
        base["evidence_source"] = "none"
        return base
    if not client_fresh and not server_fresh and probe_ok is None:
        base["obs_state"] = OBS_UNKNOWN
        base["missing_reason"] = "stale_or_missing"
        return base

    client_fail_streak = _client_fail_streak(client_15) if client_fresh else 0
    probe_streak = _probe_fail_streak(conn, node_id, now) if server_fresh else 0
    if client_fail_streak >= CLIENT_HEARTBEAT_FAILS or probe_streak >= PROBE_FAILS:
        base["obs_state"] = OBS_FAILED
        base["trainable"] = True
        base["evidence_source"] = (
            "client_e2e" if client_fail_streak >= CLIENT_HEARTBEAT_FAILS else "server_probe"
        )
        base["missing_reason"] = ""
        return base

    degraded = False
    degrade_src = ""
    if (
        client_fresh
        and len(delays_5) >= DEGRADE_CLIENT_SAMPLES
        and p95_5 is not None
        and baseline is not None
        and baseline > 0
        and p95_5 > max(DEGRADE_P95_MULT * baseline, baseline + DEGRADE_P95_ADD_MS)
    ):
        degraded = True
        degrade_src = "client_e2e"
    if (
        client_fresh
        and attempts_5 >= DEGRADE_FAIL_ATTEMPTS
        and fail_rate_5 is not None
        and fail_rate_5 >= DEGRADE_FAIL_RATE
    ):
        degraded = True
        degrade_src = "client_e2e"
    if (
        not udp
        and server_fresh
        and isinstance(retrans, (int, float))
        and float(retrans) >= 0.035  # noqa: PLR2004
        and not client_fresh
    ):
        # 仅有服务端 TCP 劣化、没有端侧样本时标 degraded, 但根因保持不确定
        degraded = True
        degrade_src = "server_tcp_ss"
    if degraded:
        base["obs_state"] = OBS_DEGRADED
        base["trainable"] = True
        base["evidence_source"] = degrade_src
        return base

    enough = False
    if udp:
        enough = client_fresh and (len(delays_5) >= 1 or attempts_5 >= 1)
    else:
        enough = (client_fresh and (len(delays_5) >= 1 or attempts_5 >= 1)) or (
            server_fresh and probe_ok is True
        )
    if enough:
        base["obs_state"] = OBS_HEALTHY
        base["trainable"] = True
        if client_fresh and server_fresh:
            base["evidence_source"] = "client+server"
        elif client_fresh:
            base["evidence_source"] = "client_e2e"
        else:
            base["evidence_source"] = "server_probe"
        return base

    base["obs_state"] = OBS_UNKNOWN
    base["missing_reason"] = "insufficient_samples"
    return base


def _open_incident(conn: sqlite3.Connection, node_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT incident_id, started_ts, severity, ended_ts FROM ai_incident"
        " WHERE node_id = ? AND ended_ts IS NULL ORDER BY started_ts DESC LIMIT 1",
        (node_id,),
    ).fetchone()
    if not row:
        return None
    return {
        "incident_id": row[0],
        "started_ts": int(row[1]),
        "severity": row[2],
        "ended_ts": row[3],
    }


def _recent_closed_incident(
    conn: sqlite3.Connection, node_id: str, now: int,
) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT incident_id, started_ts, severity, ended_ts FROM ai_incident"
        " WHERE node_id = ? AND ended_ts IS NOT NULL AND ended_ts >= ?"
        " ORDER BY ended_ts DESC LIMIT 1",
        (node_id, now - INCIDENT_MERGE_GAP_S),
    ).fetchone()
    if not row:
        return None
    return {
        "incident_id": row[0],
        "started_ts": int(row[1]),
        "severity": row[2],
        "ended_ts": int(row[3]),
    }


def update_incident(
    conn: sqlite3.Connection,
    obs: dict[str, Any],
    *,
    now: int,
) -> str | None:
    """相邻劣化/故障窗口合并到同一 incident_id; 恢复后关闭事件。."""
    node_id = str(obs["node_id"])
    state = str(obs["obs_state"])
    open_inc = _open_incident(conn, node_id)
    if state in INCIDENT_STATES:
        severity = "failed" if state == OBS_FAILED else "degraded"
        if open_inc:
            if severity == "failed" and open_inc["severity"] != "failed":
                conn.execute(
                    "UPDATE ai_incident SET severity = ? WHERE incident_id = ?",
                    ("failed", open_inc["incident_id"]),
                )
            return str(open_inc["incident_id"])
        recent = _recent_closed_incident(conn, node_id, now)
        if recent:
            conn.execute(
                "UPDATE ai_incident SET ended_ts = NULL, recovered_ts = NULL, severity = ?"
                " WHERE incident_id = ?",
                (severity if severity == "failed" else recent["severity"], recent["incident_id"]),
            )
            return str(recent["incident_id"])
        started = now - (now % 60)
        iid = incident_id_for(node_id, started)
        conn.execute(
            "INSERT OR REPLACE INTO ai_incident"
            " (incident_id, node_id, protocol, started_ts, ended_ts, severity,"
            " evidence_source, label_rule_version, recovered_ts, obs_state)"
            " VALUES (?,?,?,?,NULL,?,?,?,NULL,?)",
            (
                iid, node_id, obs.get("protocol") or "", started, severity,
                obs.get("evidence_source") or "", LABEL_RULE_VERSION, state,
            ),
        )
        return iid
    if open_inc and state == OBS_HEALTHY:
        conn.execute(
            "UPDATE ai_incident SET ended_ts = ?, recovered_ts = ?, obs_state = ?"
            " WHERE incident_id = ?",
            (now, now, OBS_HEALTHY, open_inc["incident_id"]),
        )
        return str(open_inc["incident_id"])
    if open_inc:
        return str(open_inc["incident_id"])
    return None


def extract_v2_features(
    conn: sqlite3.Connection,
    *,
    node_id: str,
    now: int,
    obs: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """提取 V2 特征向量; 缺失保持 None, 另给 mask, 不填健康默认值。."""
    obs = obs or classify_observation(conn, node_id=node_id, now=now)
    server = _latest_server_row(conn, node_id, now)
    client_15 = _client_rows(conn, node_id, now, 900)
    client_5 = [r for r in client_15 if int(r["ts"]) > now - 300]
    client_1 = [r for r in client_15 if int(r["ts"]) > now - 60]
    delays_1 = [float(r["delay_ms"]) for r in client_1 if isinstance(r.get("delay_ms"), (int, float))]
    delays_5 = [float(r["delay_ms"]) for r in client_5 if isinstance(r.get("delay_ms"), (int, float))]
    delays_15 = [float(r["delay_ms"]) for r in client_15 if isinstance(r.get("delay_ms"), (int, float))]
    _attempts, _fails, fail_rate = _client_attempt_stats(client_5)
    slope = None
    if len(delays_5) >= 2:  # noqa: PLR2004
        slope = (delays_5[-1] - delays_5[0]) / max(len(delays_5) - 1, 1)
    lat_base = None
    if server and isinstance(server.get("lat_avg_1m"), (int, float)):
        hist = conn.execute(
            "SELECT lat_avg_1m FROM ai_telemetry WHERE node_id = ? AND ts < ? AND ts >= ?"
            " AND lat_avg_1m IS NOT NULL ORDER BY ts DESC LIMIT 60",
            (node_id, now, now - 3600),
        ).fetchall()
        vals = [float(v[0]) for v in hist]
        if vals:
            lat_base = sum(vals) / len(vals)
    baseline_dev = None
    if server and isinstance(server.get("lat_avg_1m"), (int, float)) and lat_base:
        baseline_dev = float(server["lat_avg_1m"]) / max(lat_base, 1.0)
    hour = ((now // 60) % 1440) / 1440 * 2 * math.pi
    net_types = obs.get("net_types") or []
    values: dict[str, float | None] = {
        "c_delay_p50_1m": _percentile(delays_1, 0.50),
        "c_delay_p95_5m": _percentile(delays_5, 0.95),
        "c_delay_p95_15m": _percentile(delays_15, 0.95),
        "c_fail_rate_5m": fail_rate,
        "c_samples_5m": float(len(client_5)) if client_5 else None,
        "c_delay_slope": slope,
        "s_rtt": server.get("wan_rtt_ms") if server else None,
        "s_jitter": server.get("wan_jitter_ms") if server else None,
        "s_retrans": server.get("tcp_retrans_rate") if server else None,
        "s_delivery": server.get("tcp_delivery_bps") if server else None,
        "probe_ok": None if not server or server.get("probe_ok") not in (0, 1) else float(server["probe_ok"]),
        "hs_ok_rate_1h": server.get("hs_ok_rate_1h") if server else None,
        "fail_streak": None if not server or server.get("hs_fail_streak") is None else float(server["hs_fail_streak"]),
        "mins_since_fail": None if not server or server.get("mins_since_fail") is None else float(server["mins_since_fail"]),
        "baseline_dev": baseline_dev,
        "hour_sin": math.sin(hour),
        "hour_cos": math.cos(hour),
        "proto_udp": 1.0 if obs.get("udp") else 0.0,
        "net_wifi": 1.0 if "wifi" in net_types else (0.0 if net_types else None),
        "net_cellular": 1.0 if "cellular" in net_types else (0.0 if net_types else None),
        "fresh_client": 1.0 if obs.get("client_fresh") else 0.0,
        "fresh_server": 1.0 if obs.get("server_fresh") else 0.0,
        "mask_client": 1.0 if obs.get("client_fresh") else 0.0,
        "mask_server": 1.0 if obs.get("server_fresh") and not obs.get("udp") else 0.0,
        "mask_probe": 1.0 if obs.get("probe_ok") is not None else 0.0,
    }
    vector = []
    mask = []
    for name in FEATURE_NAMES:
        val = values.get(name)
        if val is None:
            vector.append(0.0)
            mask.append(0.0)
        else:
            vector.append(float(val))
            mask.append(1.0)
    return {
        "feature_schema_version": FEATURE_SCHEMA_VERSION,
        "names": list(FEATURE_NAMES),
        "values": values,
        "vector": vector,
        "mask": mask,
        "coverage": float(obs.get("coverage") or 0.0),
    }


def rule_v2_probs(obs: dict[str, Any]) -> tuple[float | None, float | None]:
    """规则基线: 连续失败 / 端侧失败率 / 相对基线突刺。未知观测不给概率。."""
    state = obs.get("obs_state")
    if state in (OBS_UNKNOWN, OBS_DISABLED):
        return None, None
    if state == OBS_FAILED:
        return 0.92, 0.80
    fail_rate = obs.get("client_fail_rate_5m")
    p95 = obs.get("client_p95_5m")
    baseline = obs.get("client_baseline_ms")
    degrade = 0.12
    if isinstance(fail_rate, (int, float)):
        degrade = max(degrade, min(0.95, float(fail_rate) * 4.0))
    if (
        isinstance(p95, (int, float))
        and isinstance(baseline, (int, float))
        and baseline > 0
        and p95 > max(DEGRADE_P95_MULT * baseline, baseline + DEGRADE_P95_ADD_MS)
    ):
        degrade = max(degrade, 0.74)
    if state == OBS_DEGRADED:
        degrade = max(degrade, 0.70)
        return 0.28, min(0.95, degrade)
    return 0.08, min(0.40, degrade)


def write_prediction_v2(  # noqa: PLR0913
    conn: sqlite3.Connection,
    *,
    ts: int,
    node_id: str,
    obs: dict[str, Any],
    incident_id: str | None,
    model_version: str = "rule-v2",
) -> None:
    """写入 V2 影子预测; 未知/停用不写概率。."""
    outage, degrade = rule_v2_probs(obs)
    if outage is None and degrade is None:
        return
    conn.execute(
        "INSERT OR REPLACE INTO ai_prediction_v2"
        " (ts, node_id, model_version, feature_schema_version, outage_prob,"
        " degradation_prob, coverage, eval_deadline_ts, incident_id,"
        " outage_label, degradation_label, obs_state)"
        " VALUES (?,?,?,?,?,?,?,?,?,NULL,NULL,?)",
        (
            ts, node_id, model_version, FEATURE_SCHEMA_VERSION, outage, degrade,
            obs.get("coverage"), ts + OUTAGE_HORIZON_S, incident_id, obs.get("obs_state"),
        ),
    )


def _window_states(
    conn: sqlite3.Connection, node_id: str, start: int, end: int,
) -> list[str]:
    rows = conn.execute(
        "SELECT obs_state FROM ai_prediction_v2 WHERE node_id = ? AND ts > ? AND ts <= ?",
        (node_id, start, end),
    ).fetchall()
    return [str(r[0]) for r in rows if r[0]]


def backfill_v2_labels(conn: sqlite3.Connection, *, now: int) -> int:
    """观察窗关闭后回填 outage_15m / degradation_5m; 全程 unknown 则留 NULL。."""
    filled = 0
    due_outage = conn.execute(
        "SELECT ts, node_id FROM ai_prediction_v2"
        " WHERE outage_label IS NULL AND ts <= ?",
        (now - OUTAGE_HORIZON_S,),
    ).fetchall()
    for ts, node_id in due_outage:
        states = _window_states(conn, node_id, int(ts), int(ts) + OUTAGE_HORIZON_S)
        trainable = [s for s in states if s in TRAINABLE_STATES]
        if not trainable:
            continue
        label = 1 if OBS_FAILED in trainable else 0
        conn.execute(
            "UPDATE ai_prediction_v2 SET outage_label = ? WHERE ts = ? AND node_id = ?",
            (label, ts, node_id),
        )
        filled += 1
    due_deg = conn.execute(
        "SELECT ts, node_id FROM ai_prediction_v2"
        " WHERE degradation_label IS NULL AND ts <= ?",
        (now - DEGRADE_HORIZON_S,),
    ).fetchall()
    for ts, node_id in due_deg:
        states = _window_states(conn, node_id, int(ts), int(ts) + DEGRADE_HORIZON_S)
        trainable = [s for s in states if s in TRAINABLE_STATES]
        if not trainable:
            continue
        label = 1 if any(s in INCIDENT_STATES for s in trainable) else 0
        conn.execute(
            "UPDATE ai_prediction_v2 SET degradation_label = ? WHERE ts = ? AND node_id = ?",
            (label, ts, node_id),
        )
        filled += 1
    return filled


def cycle_update(
    conn: sqlite3.Connection,
    state: dict[str, Any],
    *,
    now: int,
) -> dict[str, int]:
    """分钟周期: 分类观测 → 合并事件 → 写 V2 预测 → 回填标签。."""
    nodes_cfg = state.get("nodes") or {}
    incidents = 0
    preds = 0
    node_ids = list(NODE_IDS)
    for nid in node_ids:
        enabled = bool(nodes_cfg.get(nid, True))
        obs = classify_observation(conn, node_id=nid, now=now, enabled=enabled)
        iid = update_incident(conn, obs, now=now)
        if iid:
            incidents += 1
        if enabled:
            write_prediction_v2(conn, ts=now, node_id=nid, obs=obs, incident_id=iid)
            preds += 1
    labels = backfill_v2_labels(conn, now=now)
    return {"incidents": incidents, "preds_v2": preds, "labels_v2": labels}


def evaluate_model_gate(conn: sqlite3.Connection) -> dict[str, Any]:
    """模型门: 事件数/部署数不足时停留影子模式。本地单实例不能冒充 10 个部署。."""
    incident_n = conn.execute(
        "SELECT COUNT(*) FROM ai_incident WHERE severity IN ('failed', 'degraded')",
    ).fetchone()[0]
    labeled = conn.execute(
        "SELECT COUNT(*) FROM ai_prediction_v2 WHERE outage_label IS NOT NULL",
    ).fetchone()[0]
    reasons: list[str] = []
    if int(incident_n) < MODEL_GATE_MIN_INCIDENTS:
        reasons.append(
            f"独立故障/劣化事件 {int(incident_n)} < {MODEL_GATE_MIN_INCIDENTS}",
        )
    reasons.append(
        f"当前只能核对本机 1 个部署实例, 模型门要求至少 {MODEL_GATE_MIN_DEPLOYMENTS} 个",
    )
    reasons.append("proto-0.1 仍是合成数据验证模型, 概率未校准")
    return {
        "passed": False,
        "incident_count": int(incident_n),
        "labeled_v2": int(labeled),
        "deployment_count": 1,
        "min_incidents": MODEL_GATE_MIN_INCIDENTS,
        "min_deployments": MODEL_GATE_MIN_DEPLOYMENTS,
        "reasons": reasons,
        "shadow_only": True,
    }


def _freshness_payload(obs: dict[str, Any], now: int) -> dict[str, Any]:
    updated = obs.get("updated_ts")
    age = (now - int(updated)) if isinstance(updated, int) else None
    return {
        "updated_ts": updated,
        "age_s": age,
        "client_fresh": bool(obs.get("client_fresh")),
        "server_fresh": bool(obs.get("server_fresh")),
        "coverage": obs.get("coverage"),
        "action_fresh": bool(age is not None and age <= ACTION_FRESH_S),
    }


def _evidence_items(obs: dict[str, Any]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    if obs.get("client_fail_rate_5m") is not None:
        items.append({
            "metric": "端侧失败率",
            "value": obs["client_fail_rate_5m"],
            "window": "近 5 分钟",
            "source": "client_e2e",
        })
    if obs.get("client_p95_5m") is not None:
        items.append({
            "metric": "端侧延迟 P95",
            "value": obs["client_p95_5m"],
            "unit": "ms",
            "window": "近 5 分钟",
            "source": "client_e2e",
        })
    if obs.get("server_retrans") is not None:
        items.append({
            "metric": "服务端 TCP 重传率",
            "value": obs["server_retrans"],
            "window": "最近一次新鲜聚合",
            "source": "server_tcp_ss",
        })
    if obs.get("server_rtt_ms") is not None:
        items.append({
            "metric": "服务端 TCP RTT",
            "value": obs["server_rtt_ms"],
            "unit": "ms",
            "window": "最近一次新鲜聚合",
            "source": "server_tcp_ss",
        })
    if obs.get("probe_ok") is not None and len(items) < 4:  # noqa: PLR2004
        items.append({
            "metric": "服务端探测",
            "value": "成功" if obs["probe_ok"] else "失败",
            "window": "最近一次有效探测",
            "source": "server_probe",
        })
    return items[:4]


def _root_cause_text(obs: dict[str, Any]) -> tuple[str, str]:  # noqa: C901, PLR0911
    """返回 (判断, 置信口径)。证据不足时明确未知, 不猜根因。."""
    state = obs.get("obs_state")
    if state == OBS_DISABLED:
        return "该节点已停用，不参与健康判断。", "unknown"
    if state == OBS_UNKNOWN:
        reason = obs.get("missing_reason")
        if reason == "udp_needs_client_e2e":
            return "当前没有可用观测。Hysteria 2 需要端侧实测，不能用 TCP 重传替代。", "unknown"
        if reason == "stale_or_missing":
            return "采样过期或数据不足，暂不能判断。", "unknown"
        return "数据不足，暂不能判断。", "unknown"
    client_bad = (
        isinstance(obs.get("client_fail_rate_5m"), (int, float))
        and float(obs["client_fail_rate_5m"]) >= DEGRADE_FAIL_RATE
    ) or (state in INCIDENT_STATES and obs.get("evidence_source") == "client_e2e")
    server_retrans_high = (
        isinstance(obs.get("server_retrans"), (int, float))
        and float(obs["server_retrans"]) >= 0.035  # noqa: PLR2004
    )
    if state == OBS_HEALTHY:
        return "有足够新鲜观测，未达到劣化条件。", "supported"
    if client_bad and not server_retrans_high and obs.get("server_fresh"):
        return (
            (
                "检测到当前节点的端侧失败率或延迟连续升高；服务器 TCP 重传没有同步升高，"
                "现有证据更支持「客户端到服务器路径劣化」。"
            ),
            "supported",
        )
    if server_retrans_high and not obs.get("client_fresh"):
        return "服务端 TCP 重传升高，但缺少新鲜端侧样本，暂不能判断用户侧是否受影响。", "uncertain"
    if server_retrans_high:
        return "服务端 TCP 重传与端侧指标同时异常，现有证据更支持路径质量下降。", "supported"
    if state == OBS_FAILED:
        return "连续有效探测或端侧心跳报告连接失败。", "supported"
    if state == OBS_DEGRADED:
        return "出现持续质量下降，但现有样本还不足以判定为完全断开。", "uncertain"
    return "暂不能判断。", "unknown"


def _pick_backup(
    current_id: str,
    observations: dict[str, dict[str, Any]],
    state: dict[str, Any],
) -> dict[str, Any] | None:
    nodes_cfg = state.get("nodes") or {}
    ranked: list[tuple[int, float, str]] = []
    for nid, obs in observations.items():
        if nid == current_id or not bool(nodes_cfg.get(nid, True)):
            continue
        if obs.get("obs_state") != OBS_HEALTHY:
            continue
        fresh = 0 if obs.get("client_fresh") else 1
        delay = obs.get("client_p95_5m")
        delay_v = float(delay) if isinstance(delay, (int, float)) else 9999.0
        ranked.append((fresh, delay_v, nid))
    if not ranked:
        return None
    ranked.sort()
    best = ranked[0][2]
    return {
        "node_id": best,
        "name": _node_name(best),
        "has_fresh_client": bool(observations[best].get("client_fresh")),
    }


def build_diagnosis_card(  # noqa: PLR0913
    *,
    obs: dict[str, Any],
    observations: dict[str, dict[str, Any]],
    state: dict[str, Any],
    now: int,
    incident_id: str | None,
    battle_last: dict[str, Any] | None,
    model_gate: dict[str, Any],
) -> dict[str, Any]:
    """单节点诊断卡: 五要素全部由实时观测生成。."""
    node_id = str(obs["node_id"])
    diagnosis, confidence = _root_cause_text(obs)
    evidence = _evidence_items(obs)
    backup = None
    recommendation: dict[str, Any] | None = None
    if obs.get("obs_state") in INCIDENT_STATES:
        backup = _pick_backup(node_id, observations, state)
        if backup and backup.get("has_fresh_client"):
            recommendation = {
                "action": "switch_node",
                "target_node_id": backup["node_id"],
                "target_name": backup["name"],
                "affects": "new_connections",
                "requires_confirm": True,
                "text": (
                    f"备用节点「{backup['name']}」有新鲜端侧样本。"
                    f"建议将新连接切至备用节点。切换后继续观察并记录实测变化。"
                ),
            }
        elif backup:
            recommendation = {
                "action": "observe",
                "target_node_id": backup["node_id"],
                "target_name": backup["name"],
                "affects": "none",
                "requires_confirm": False,
                "text": (
                    f"备用节点「{backup['name']}」目前没有新鲜端侧样本，"
                    "先继续观察，不建议仅凭服务端探测切换。"
                ),
            }
        else:
            recommendation = {
                "action": "observe",
                "affects": "none",
                "requires_confirm": False,
                "text": "暂无更健康的备用节点。建议继续观察，并核对该节点是否被停用或客户端是否在上报。",
            }
    elif obs.get("obs_state") == OBS_UNKNOWN:
        recommendation = {
            "action": "observe",
            "affects": "none",
            "requires_confirm": False,
            "text": "先补齐端侧上报或等待下一次有效探测，再判断是否需要切换。",
        }
    outcome = None
    if battle_last and (
        battle_last.get("source_node_id") == node_id or battle_last.get("target_node_id") == node_id
    ):
        outcome = {
            "decision_id": battle_last.get("id"),
            "before_rtt_ms": battle_last.get("before_rtt_ms"),
            "after_rtt_ms": battle_last.get("after_rtt_ms"),
            "before_retrans": battle_last.get("before_retrans"),
            "after_retrans": battle_last.get("after_retrans"),
            "can_rollback": bool(battle_last.get("can_rollback")),
        }
    headline = {
        OBS_FAILED: "节点持续故障",
        OBS_DEGRADED: "节点质量下降",
        OBS_UNKNOWN: "数据不足",
        OBS_DISABLED: "节点已停用",
        OBS_HEALTHY: "观测正常",
    }.get(str(obs.get("obs_state")), "暂不能判断")
    return {
        "incident_id": incident_id,
        "node_id": node_id,
        "node_name": _node_name(node_id),
        "obs_state": obs.get("obs_state"),
        "headline": headline,
        "diagnosis": diagnosis,
        "scope": {
            "node_id": node_id,
            "node_name": _node_name(node_id),
            "protocol": obs.get("protocol"),
            "net_types": obs.get("net_types") or [],
            "updated_ts": obs.get("updated_ts"),
        },
        "evidence": evidence,
        "recommendation": recommendation,
        "confidence": confidence,
        "freshness": _freshness_payload(obs, now),
        "coverage": obs.get("coverage"),
        "model_version": "rule-v2",
        "feature_schema_version": FEATURE_SCHEMA_VERSION,
        "label_rule_version": LABEL_RULE_VERSION,
        "probability_calibrated": False,
        "model_gate_passed": bool(model_gate.get("passed")),
        "outcome": outcome,
        "missing_reason": obs.get("missing_reason") or "",
    }


def diagnosis_report(
    conn: sqlite3.Connection,
    state: dict[str, Any],
    *,
    node: str | None = None,
    now: int | None = None,
    battle_last: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """诊断卡汇总: 异常节点优先; 全健康时给一张覆盖说明卡。."""
    ts = int(now if now is not None else time.time())
    nodes_cfg = state.get("nodes") or {}
    observations: dict[str, dict[str, Any]] = {}
    incidents: dict[str, str | None] = {}
    for nid in NODE_IDS:
        enabled = bool(nodes_cfg.get(nid, True))
        obs = classify_observation(conn, node_id=nid, now=ts, enabled=enabled)
        observations[nid] = obs
        open_inc = _open_incident(conn, nid)
        incidents[nid] = str(open_inc["incident_id"]) if open_inc else None
    gate = evaluate_model_gate(conn)
    wanted = [node] if node in observations else list(NODE_IDS)
    cards = [
        build_diagnosis_card(
            obs=observations[nid],
            observations=observations,
            state=state,
            now=ts,
            incident_id=incidents.get(nid),
            battle_last=battle_last,
            model_gate=gate,
        )
        for nid in wanted
        if nid in observations
    ]
    cards.sort(key=lambda c: {"failed": 0, "degraded": 1, "unknown": 2, "disabled": 3, "healthy": 4}.get(
        str(c.get("obs_state")), 9,
    ))
    unknown_n = sum(1 for o in observations.values() if o.get("obs_state") == OBS_UNKNOWN)
    return {
        "ok": True,
        "generated_ts": ts,
        "model_version": "rule-v2",
        "shadow_model_version": "proto-0.1",
        "shadow_model_label": "合成数据验证模型 / 影子评估中",
        "probability_calibrated": False,
        "model_gate": gate,
        "auto_switch_allowed": False,
        "cards": cards,
        "unknown_nodes": unknown_n,
        "label_rule_version": LABEL_RULE_VERSION,
        "feature_schema_version": FEATURE_SCHEMA_VERSION,
    }


def export_rows(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """导出脱敏聚合样本: 不含域名、URL、源 IP、令牌或流量正文。."""
    rows = conn.execute(
        "SELECT ts, node_id, model_version, feature_schema_version, outage_prob,"
        " degradation_prob, coverage, incident_id, outage_label, degradation_label, obs_state"
        " FROM ai_prediction_v2 ORDER BY ts ASC, node_id ASC",
    ).fetchall()
    out: list[dict[str, Any]] = []
    for rec in rows:
        ts, node_id = int(rec[0]), str(rec[1])
        feats = extract_v2_features(conn, node_id=node_id, now=ts)
        incident = rec[7]
        anon_incident = None
        if incident:
            anon_incident = hashlib.sha256(str(incident).encode("utf-8")).hexdigest()[:16]
        out.append({
            "ts": ts,
            "node_id": node_id,
            "protocol": _node_protocol(node_id),
            "model_version": rec[2],
            "feature_schema_version": rec[3],
            "outage_prob": rec[4],
            "degradation_prob": rec[5],
            "coverage": rec[6],
            "incident_id": anon_incident,
            "outage_label": rec[8],
            "degradation_label": rec[9],
            "obs_state": rec[10],
            "features": feats["values"],
            "mask": dict(zip(FEATURE_NAMES, feats["mask"], strict=True)),
        })
    return out


def dumps_export(rows: list[dict[str, Any]]) -> str:
    """JSONL 导出。."""
    return "".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in rows)
