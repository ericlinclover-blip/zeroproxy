"""ZeroProxy AI 小核心 · 面板侧采集循环 (Phase 0, 2026-12-26)。.

规格: outputs/ZeroProxy-AI小核心-Phase0遥测规格-2026-12-26.md (春丽定)。
推理模块 ai_core.py 与权重 healthnet-weights.json 同为春丽交付, 随包分发。

设计纪律:
- 纯追加: ai_telemetry / ai_prediction 两表放独立 data/ai/ai.db (WAL),
  不进 state.db 的 kv/meta, 不碰 DB_SCHEMA_VERSION, 不经过 save_state 事务
  (与 store.py 的 mutate_state 白名单语义解耦)。
- 写失败静默丢弃: 整个分钟周期包在 try/except 里, 绝不影响主流程。
- 影子模式: 只记录不执行 —— 预测永不参与路由/重启决策。
- 复用现有数据: 延迟与流量来自 services.probe_all / xray_stats, 不新增探测。

每分钟数据流 (ai_loop → minute_cycle):
1. probe_all → 每节点 ms/ok → lat_avg_1m; lat_p95_1m = 同值 (每分钟单样本,
   p95 即该样本, 文档化近似); lat_jitter_1m = 本表近 ~10 分钟样本标准差
   (每分钟单样本 → 分钟内 std 恒 0, 用跨样本 std 近似, 文档化)。
2. xray_stats → 每节点累计 uplink/downlink → 分钟差分 → up_bps / down_bps
   (首分钟 NULL; 负差分 = 计数器重置 → NULL)。conn_count = 节点监听端口上
   established TCP 连接数 (ss/netstat, 见 _node_conn_counts); Hysteria 2 是
   QUIC/UDP 不在 TCP 表 → NULL, 工具缺失 → NULL (诚实, 不造 0)。
3. hs_ok_rate_1h / hs_fail_streak / mins_since_fail 从 ai_telemetry 自身
   历史派生 (lat NULL = 探测失败) —— 持久、抗重启。浅探测 (TCP/UDP 可达)
   作握手健康代理; 深度握手口径 Phase 1 再切。
4. is_current_exit = 本分钟 up+down 速率最大节点 = 1, 其余 0 (启发式:
   xray_stats 无按连接出口语义)。
5. exit_ip_changed = services.public_ip() 与内存前值对比 (重启首见 = 0)。
6. lat_base = 内存滚动基线 (近 60 分钟均值, 不含当前样本); ai_core.features()
   缺省回退 max(lat, 1)。

标签回填: ts ≤ now-15min 且 label NULL 的预测 → 该节点 [ts, ts+15min]
窗口内任一遥测行 lat NULL → 1 (真故障); 全在 → 0; 窗口无行 (面板宕机)
→ 留 NULL (诚实, 不猜)。

保留: 90 天 + 行数封顶 (每表 200 万行, 小时级检查, 滚动删最旧)。
"""

from __future__ import annotations

import contextlib
import json
import math
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

from . import ai_core, ai_observe, config, services
from .config import NODE_BY_ID, NODE_IDS

#: 遥测/预测保留天数 (规格: 90 天, 超期自动清理)
RETENTION_DAYS = 90
#: 单表行数封顶 (5 节点 x 1440 分 x 90 天 ≈ 65 万行; 200 万是宽松的上限保护)
ROW_CAP = 2_000_000
#: 保留清理检查间隔 (秒): 小时级足够, 不与分钟采集抢写锁
CLEANUP_INTERVAL = 3600
#: 标签回填延迟 (秒): 预测后等 15 分钟观察窗关闭才回填
LABEL_DELAY = 900
#: 建议条概率阈值 (契约: prob > 0.85 → 显示一键切换建议; Phase 0 只建议不执行)
SUGGEST_PROB = 0.85
#: 影子评估放开概率大数字与切换建议的最低已回填样本数 (F7)
MIN_QUALIFIED_SAMPLES = 20
#: 抖动窗口 (样本数) 与基线窗口 (样本数)
JITTER_WINDOW = 10
BASELINE_WINDOW = 60
#: 采集周期 (秒) 与首采延迟 (秒, 避开面板启动高峰, 与 geodata 同款纪律)
CYCLE_INTERVAL = 60
FIRST_DELAY = 60

_SCHEMA = """
CREATE TABLE IF NOT EXISTS ai_telemetry (
    ts               INTEGER NOT NULL,
    node_id          TEXT    NOT NULL,
    lat_avg_1m       REAL,
    lat_p95_1m       REAL,
    lat_jitter_1m    REAL,
    hs_ok_rate_1h    REAL,
    hs_fail_streak   INTEGER,
    mins_since_fail  INTEGER,
    up_bps           REAL,
    down_bps         REAL,
    conn_count       INTEGER,
    is_current_exit  INTEGER,
    protocol         TEXT,
    exit_ip_changed  INTEGER,
    probe_ok         INTEGER,
    wan_rtt_ms       REAL,
    wan_jitter_ms    REAL,
    tcp_retrans_rate REAL,
    tcp_delivery_bps REAL,
    PRIMARY KEY (ts, node_id)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS ai_client_telemetry (
    ts          INTEGER NOT NULL,
    device_id   TEXT    NOT NULL,
    node_id     TEXT    NOT NULL,
    delay_ms    REAL,
    fail_rate   REAL,
    ok_count    INTEGER,
    fail_count  INTEGER,
    net_type    TEXT,
    active      INTEGER,
    PRIMARY KEY (ts, device_id, node_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS idx_ai_client_tel_node_ts ON ai_client_telemetry (node_id, ts DESC);
CREATE TABLE IF NOT EXISTS ai_prediction (
    ts               INTEGER NOT NULL,
    node_id          TEXT    NOT NULL,
    model            TEXT    NOT NULL,
    prob             REAL    NOT NULL,
    label            INTEGER,
    PRIMARY KEY (ts, node_id)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS ai_decision (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    ts              INTEGER NOT NULL,
    kind            TEXT    NOT NULL,
    action          TEXT    NOT NULL,
    source          TEXT    NOT NULL,
    actor           TEXT    NOT NULL,
    node_id         TEXT,
    target_node_id  TEXT,
    prob            REAL,
    confidence      REAL,
    status          TEXT    NOT NULL,
    detail          TEXT    NOT NULL,
    snapshot_json   TEXT,
    outcome_label   INTEGER,
    outcome_detail  TEXT
);
CREATE INDEX IF NOT EXISTS idx_ai_decision_ts ON ai_decision (ts DESC);
CREATE TABLE IF NOT EXISTS ai_incident (
    incident_id         TEXT    NOT NULL,
    node_id             TEXT    NOT NULL,
    protocol            TEXT,
    started_ts          INTEGER NOT NULL,
    ended_ts            INTEGER,
    severity            TEXT    NOT NULL,
    evidence_source     TEXT,
    label_rule_version  TEXT    NOT NULL,
    recovered_ts        INTEGER,
    obs_state           TEXT,
    PRIMARY KEY (incident_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS idx_ai_incident_node_ts ON ai_incident (node_id, started_ts DESC);
CREATE TABLE IF NOT EXISTS ai_preference (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    ts              INTEGER NOT NULL,
    action          TEXT    NOT NULL,
    source_node_id  TEXT,
    target_node_id  TEXT,
    incident_id     TEXT,
    obs_state       TEXT
);
CREATE INDEX IF NOT EXISTS idx_ai_preference_ts ON ai_preference (ts DESC);
CREATE TABLE IF NOT EXISTS ai_prediction_v2 (
    ts                      INTEGER NOT NULL,
    node_id                 TEXT    NOT NULL,
    model_version           TEXT    NOT NULL,
    feature_schema_version  TEXT    NOT NULL,
    outage_prob             REAL,
    degradation_prob        REAL,
    coverage                REAL,
    eval_deadline_ts        INTEGER,
    incident_id             TEXT,
    outage_label            INTEGER,
    degradation_label       INTEGER,
    obs_state               TEXT,
    PRIMARY KEY (ts, node_id)
) WITHOUT ROWID;
"""


class _ModelHolder:
    """模型进程内缓存 (load_model 只真正加载一次; 测试用 _reset_model_cache 清)。."""

    model: ai_core.HealthNet | None = None


_MODEL = _ModelHolder()
_MODEL_LOCK = threading.Lock()


def _weights_candidates() -> list[str]:
    """权重候选路径: data/ai/ 运行时覆盖位优先, 包内主本回退。.

    主本 backend/zeroproxy/healthnet-weights.json 随 install.sh 的
    `cp -r backend/zeroproxy` 部署; 用户往 data/ai/ 放一份同名文件即可覆盖。
    """
    p = config.paths()
    return [
        str(Path(p["ai_dir"]) / "healthnet-weights.json"),
        str(Path(__file__).resolve().parent / "healthnet-weights.json"),
    ]


def load_model() -> ai_core.HealthNet:
    """加载模型 (进程内缓存一次)。全部候选缺失 → ok=False 静默禁用。.

    缓存语义 (review S1): 进程内只加载一次 —— 运行期往 data/ai/ 补或换权重文件,
    须重启面板才生效。Phase 0 权重随包分发并钉摘要, 热替换属边缘路径;
    后续若需要免重启热替换, 在 ai_loop 顺带 stat 权重 mtime 变化即调
    _reset_model_cache()。
    """
    with _MODEL_LOCK:
        if _MODEL.model is None:
            candidates = _weights_candidates()
            for cand in candidates:
                if Path(cand).exists():
                    _MODEL.model = ai_core.HealthNet(cand)
                    return _MODEL.model
            # 两个候选都不存在: HealthNet 对不存在的路径 ok=False, 静默禁用
            _MODEL.model = ai_core.HealthNet(candidates[-1])
        return _MODEL.model


def _reset_model_cache() -> None:
    """清空模型缓存 (测试用: 换 ZP_HOME / 换权重文件后需要重新加载)。."""
    with _MODEL_LOCK:
        _MODEL.model = None


def _connect() -> sqlite3.Connection:
    """连 ai.db (WAL) 并确保两表存在 —— 每周期都 IF NOT EXISTS, 旧库幂等补列。."""
    p = config.paths()
    Path(p["ai_dir"]).mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(p["ai_db"], timeout=5.0)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.executescript(_SCHEMA)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(ai_telemetry)").fetchall()}
    for col, col_type in (
        ("probe_ok", "INTEGER"),
        ("wan_rtt_ms", "REAL"),
        ("wan_jitter_ms", "REAL"),
        ("tcp_retrans_rate", "REAL"),
        ("tcp_delivery_bps", "REAL"),
    ):
        if col not in cols:
            conn.execute(f"ALTER TABLE ai_telemetry ADD COLUMN {col} {col_type}")
    with contextlib.suppress(OSError):
        Path(p["ai_db"]).chmod(0o600)
    return conn


def _stdev(values: list[float]) -> float | None:
    """样本标准差 (<2 个样本 → None, 诚实而非造 0)。."""
    if len(values) < 2:  # noqa: PLR2004
        return None
    mean = sum(values) / len(values)
    var = sum((v - mean) ** 2 for v in values) / (len(values) - 1)
    return math.sqrt(var)


class _CycleMemory:
    """跨分钟的内存滚动状态 (不持久化; 重启后首分钟相应字段为 NULL/0)。."""

    def __init__(self) -> None:
        #: node → 近 JITTER_WINDOW 个延迟样本 (抖动近似用)
        self.lat_window: dict[str, deque[float]] = {}
        #: node → 近 BASELINE_WINDOW 个延迟样本 (lat_base 滚动基线)
        self.lat_base: dict[str, deque[float]] = {}
        #: node → (uplink, downlink) 累计值上次快照 (分钟差分用)
        self.last_stats: dict[str, tuple[int, int]] = {}
        #: 出口 IP 前值与"是否已见过" (重启首见 → exit_ip_changed=0)
        self.last_ip = ""
        self.last_ip_seen = False


def _row_probe_ok(lat: float | None, probe_ok: int | None) -> bool | None:
    """单行遥测的统一健康判定: 1→True, 0→False, -1→None, 旧行(NULL)退回 lat 非空。."""
    if probe_ok == 1:
        return True
    if probe_ok == 0:
        return False
    if probe_ok == -1:
        return None
    return lat is not None


def _hs_history_stats(
    conn: sqlite3.Connection, node_id: str, ts: int,
) -> tuple[float | None, int | None, int | None]:
    """近 1 小时握手成功率 / 连续失败次数 / 距上次失败分钟数 (从本表历史派生)。.

    以 probe_ok 为准 (Hysteria 2 监听正常无 ms 仍算健康; probe_ok=-1 跳过不计);
    旧行无 probe_ok 时退回 lat 非空。无有效历史行 → 全 None (诚实不造 1.0)。
    """
    rows = conn.execute(
        "SELECT ts, lat_avg_1m, probe_ok FROM ai_telemetry"
        " WHERE node_id = ? AND ts >= ? AND ts < ? ORDER BY ts",
        (node_id, ts - 3600, ts),
    ).fetchall()
    valid = [
        (t, status)
        for t, lat, pok in rows
        if (status := _row_probe_ok(lat, pok)) is not None
    ]
    if not valid:
        return None, None, None
    ok = sum(1 for _, status in valid if status)
    hs_ok = ok / len(valid)
    streak = 0
    for _, status in reversed(valid):
        if not status:
            streak += 1
        else:
            break
    fail_times = [t for t, status in valid if not status]
    mins_since = (ts - max(fail_times)) // 60 if fail_times else None
    return hs_ok, streak, mins_since


def _backfill_labels(conn: sqlite3.Connection, *, now: int) -> int:
    """给到期预测回填标签, 返回回填条数。.

    规则 (F6 修正): 预测 ts ≤ now-15min 且 label NULL → 看该节点 (ts, ts+15min]
    窗口内有效遥测 (排除 probe_ok=-1 未观测):
    - 任一 probe_ok=0 (或旧行 probe_ok IS NULL 且 lat IS NULL) → 1 (真故障)
    - Hysteria 2 监听正常 (probe_ok=1, lat IS NULL) 不标故障 → 0
    - 窗口无有效行 → 留 NULL, 诚实不猜。
    """
    due = now - LABEL_DELAY
    rows = conn.execute(
        "SELECT ts, node_id FROM ai_prediction WHERE label IS NULL AND ts <= ? AND ts >= ?",
        (due, due - RETENTION_DAYS * 86400),
    ).fetchall()
    filled = 0
    for ts, node_id in rows:
        total, fails = conn.execute(
            "SELECT"
            " COALESCE(SUM(CASE WHEN probe_ok IS NULL OR probe_ok IN (0, 1) THEN 1 ELSE 0 END), 0),"
            " COALESCE(SUM(CASE WHEN probe_ok = 0 OR (probe_ok IS NULL AND lat_avg_1m IS NULL) THEN 1 ELSE 0 END), 0)"
            " FROM ai_telemetry WHERE node_id = ? AND ts > ? AND ts <= ?",
            (node_id, ts, ts + LABEL_DELAY),
        ).fetchone()
        if not total:
            continue  # 窗口无有效观察 → 留 NULL (诚实)
        label = 1 if fails else 0
        conn.execute(
            "UPDATE ai_prediction SET label = ? WHERE ts = ? AND node_id = ?",
            (label, ts, node_id),
        )
        filled += 1
    return filled


def _cleanup(conn: sqlite3.Connection, *, now: int) -> int:
    """90 天保留 + 行数封顶, 返回删除行数 (测试可断言)。."""
    cutoff = now - RETENTION_DAYS * 86400
    removed = 0
    # 表名来自固定元组而非用户输入, f-string 拼接安全 (S608)
    for table in ("ai_telemetry", "ai_prediction"):
        cur = conn.execute(f"DELETE FROM {table} WHERE ts < ?", (cutoff,))  # noqa: S608
        removed += max(cur.rowcount, 0)
        count = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]  # noqa: S608
        if count > ROW_CAP:
            # 滚动删最旧: 保留按 ts 降序的前 ROW_CAP 行
            conn.execute(
                f"DELETE FROM {table} WHERE (ts, node_id) IN ("  # noqa: S608
                f" SELECT ts, node_id FROM {table}"
                f" ORDER BY ts DESC, node_id DESC LIMIT -1 OFFSET ?)",
                (ROW_CAP,),
            )
            removed += count - ROW_CAP
    cur_ct = conn.execute("DELETE FROM ai_client_telemetry WHERE ts < ?", (cutoff,))
    removed += max(cur_ct.rowcount, 0)
    ct_count = conn.execute("SELECT COUNT(*) FROM ai_client_telemetry").fetchone()[0]
    if ct_count > ROW_CAP:
        conn.execute(
            "DELETE FROM ai_client_telemetry WHERE (ts, device_id, node_id) IN ("
            " SELECT ts, device_id, node_id FROM ai_client_telemetry"
            " ORDER BY ts DESC, device_id DESC, node_id DESC LIMIT -1 OFFSET ?)",
            (ROW_CAP,),
        )
        removed += ct_count - ROW_CAP
    cur_dec = conn.execute("DELETE FROM ai_decision WHERE ts < ?", (cutoff,))
    removed += max(cur_dec.rowcount, 0)
    dec_count = conn.execute("SELECT COUNT(*) FROM ai_decision").fetchone()[0]
    if dec_count > ROW_CAP:
        conn.execute(
            "DELETE FROM ai_decision WHERE id IN ("
            " SELECT id FROM ai_decision ORDER BY id DESC LIMIT -1 OFFSET ?)",
            (ROW_CAP,),
        )
        removed += dec_count - ROW_CAP
    cur_inc = conn.execute(
        "DELETE FROM ai_incident WHERE started_ts < ? AND (ended_ts IS NULL OR ended_ts < ?)",
        (cutoff, cutoff),
    )
    removed += max(cur_inc.rowcount, 0)
    cur_v2 = conn.execute("DELETE FROM ai_prediction_v2 WHERE ts < ?", (cutoff,))
    removed += max(cur_v2.rowcount, 0)
    v2_count = conn.execute("SELECT COUNT(*) FROM ai_prediction_v2").fetchone()[0]
    if v2_count > ROW_CAP:
        conn.execute(
            "DELETE FROM ai_prediction_v2 WHERE (ts, node_id) IN ("
            " SELECT ts, node_id FROM ai_prediction_v2"
            " ORDER BY ts DESC, node_id DESC LIMIT -1 OFFSET ?)",
            (ROW_CAP,),
        )
        removed += v2_count - ROW_CAP
    cur_pref = conn.execute("DELETE FROM ai_preference WHERE ts < ?", (cutoff,))
    removed += max(cur_pref.rowcount, 0)
    pref_count = conn.execute("SELECT COUNT(*) FROM ai_preference").fetchone()[0]
    if pref_count > ROW_CAP:
        conn.execute(
            "DELETE FROM ai_preference WHERE id IN ("
            " SELECT id FROM ai_preference ORDER BY id DESC LIMIT -1 OFFSET ?)",
            (ROW_CAP,),
        )
        removed += pref_count - ROW_CAP
    return removed


def _traffic_rates(
    mem: _CycleMemory, by_node: dict[str, Any],
) -> tuple[dict[str, float | None], dict[str, float | None], str | None]:
    """每节点 (up_bps, down_bps) 分钟差分 + 本分钟流量最大节点 (出口启发式)。.

    首分钟 (无上次快照) → NULL; 负差分 = 累计计数器重置 → NULL (诚实)。
    """
    up: dict[str, float | None] = {}
    down: dict[str, float | None] = {}
    rates: dict[str, float] = {}
    for nid in NODE_IDS:
        cur = by_node.get(nid) or {}
        up_cum = int(cur.get("uplink") or 0)
        down_cum = int(cur.get("downlink") or 0)
        prev = mem.last_stats.get(nid)
        mem.last_stats[nid] = (up_cum, down_cum)
        if prev is None:
            up[nid] = None
            down[nid] = None
        else:
            du, dd = up_cum - prev[0], down_cum - prev[1]
            up[nid] = float(du) if du >= 0 else None
            down[nid] = float(dd) if dd >= 0 else None
        rates[nid] = (up[nid] or 0.0) + (down[nid] or 0.0)
    has_traffic = any(rate > 0 for rate in rates.values())
    exit_node = max(rates, key=lambda key: rates[key]) if has_traffic else None
    return up, down, exit_node


#: 节点 → OS 监听端口键 (与 services._probe_target 同口径解析 state["ports"])
_CONN_PORT_KEYS = {
    "vless-reality": "reality",
    "vless-xhttp": "xhttp",
    "trojan": "trojan",
    "vless-ws": "ws_internal",  # nginx 回环上游口; WebSocket 长连接与客户端连接约 1:1
}

#: netstat 一行至少要有 5 个 token 才可能是 ESTABLISHED 连接行
#: (proto / recv-q / send-q / local / foreign / state, 取最保守下限)
_NETSTAT_MIN_TOKENS = 5


def _ss_counts(out: str) -> dict[int, int]:
    """解析 `ss -Htn state established`: 每行第一个 host:port 形态 token 是本地地址。."""
    counts: dict[int, int] = {}
    for line in out.splitlines():
        for token in line.split():
            head, sep, tail = token.rpartition(":")
            if sep and head and tail.isdigit():
                port = int(tail)
                counts[port] = counts.get(port, 0) + 1
                break
    return counts


def _netstat_counts(out: str) -> dict[int, int]:
    """解析 `netstat -an` 全量输出: 行尾 ESTABLISHED 的行, 倒数第 3 个 token 是本地地址。.

    macOS 端口是点分形态 (127.0.0.1.443), Linux 是冒号形态 (127.0.0.1:443), 两种都认。
    """
    counts: dict[int, int] = {}
    for line in out.splitlines():
        tokens = line.split()
        if len(tokens) >= _NETSTAT_MIN_TOKENS and tokens[-1] == "ESTABLISHED":
            local = tokens[-3]
            _, sep, tail = local.rpartition(":")
            if not (sep and tail.isdigit()):
                _, sep, tail = local.rpartition(".")
            if sep and tail.isdigit():
                port = int(tail)
                counts[port] = counts.get(port, 0) + 1
    return counts


def _lsof_counts(out: str) -> dict[int, int]:
    """解析 `lsof -iTCP -sTCP:ESTABLISHED -P -n`: NAME 列形如 local->remote (ESTABLISHED)。."""
    counts: dict[int, int] = {}
    for line in out.splitlines():
        if "->" not in line:
            continue
        tokens = line.split("->")[0].split()
        if not tokens:
            continue
        _, sep, tail = tokens[-1].rpartition(":")
        if sep and tail.isdigit():
            port = int(tail)
            counts[port] = counts.get(port, 0) + 1
    return counts


def _established_counts() -> dict[int, int] | None:
    """本机 established TCP 连接按本地端口计数; 工具缺失/全部失败 → None (诚实, 不造 0)。.

    平台工具按可靠性排序: macOS 用 lsof 为主 (部分机器上 netstat 的 `-p tcp`
    过滤与 TCP 节输出间歇性不可靠, 实测踩过), netstat 全量输出兜底;
    Linux 用 ss 为主, netstat 兜底。
    """
    if sys.platform == "darwin":
        lsof = shutil.which("lsof")
        if lsof:
            try:
                # lsof 的进程名/路径列可能混入非 UTF-8 字节 (实测踩过): 按字节读, replace 解码
                proc = subprocess.run(  # noqa: S603
                    [lsof, "-iTCP", "-sTCP:ESTABLISHED", "-P", "-n"],
                    capture_output=True, timeout=10, check=False,
                )
            except (OSError, subprocess.SubprocessError):
                proc = None
            if proc is not None and proc.returncode in (0, 1):
                # lsof 语义: rc=1 = 没有匹配连接 (输出仍有效, 不是错误)
                counts = _lsof_counts(proc.stdout.decode("utf-8", "replace"))
                if counts:
                    return counts
        netstat = shutil.which("netstat")
        if netstat:
            ok, out = services.run([netstat, "-an"], timeout=5)
            return _netstat_counts(out) if ok else None
        return None
    ss = shutil.which("ss")
    if ss:
        ok, out = services.run([ss, "-Htn", "state", "established"], timeout=5)
        if ok:
            return _ss_counts(out)
    netstat = shutil.which("netstat")
    if netstat:
        ok, out = services.run([netstat, "-an"], timeout=5)
        return _netstat_counts(out) if ok else None
    return None


#: 客户端上报网络类型白名单 (绝不接受自由文本)
_ALLOWED_NET_TYPES = frozenset({"wifi", "ethernet", "cellular", "unknown"})
#: 每次心跳最多接收节点指标条数与延迟/计数上限
_MAX_CLIENT_METRICS = 16
_MAX_CLIENT_DELAY_MS = 60000
_MAX_CLIENT_COUNT = 10000
#: 端侧 E2E 指标视为"新鲜"的窗口 (秒, 15 分钟)
CLIENT_FRESH_WINDOW = 900
#: 服务端 ss -Htin TCP 聚合视为"新鲜"的窗口 (秒, 15 分钟)
SERVER_WAN_FRESH_WINDOW = 900
#: Phase A 真实公网劣化提示阈值 (仅用于连接场人话建议, 不改动 HealthNet qualified 门禁)
WAN_RETRANS_WARN = 0.035
WAN_RTT_WARN_MS = 350.0
CLIENT_FAIL_WARN = 0.30

_SS_RTT_RE = re.compile(r"\brtt:([0-9.]+)/([0-9.]+)")
_SS_RETRANS_RE = re.compile(r"\bretrans:(\d+)/(\d+)")
_SS_SEGS_OUT_RE = re.compile(r"\b(?:data_)?segs_out:(\d+)")
_SS_RATE_RE = re.compile(r"\b(delivery_rate|send)\s+([0-9.]+)([KMG]?bps)\b")

_RATE_UNIT_MULT = {
    "bps": 1.0,
    "Kbps": 1e3,
    "Mbps": 1e6,
    "Gbps": 1e9,
}


def _split_host_port(token: str) -> tuple[str, int] | None:
    """解析 `host:port` 或 `[ipv6]:port`, 返回 (host, port)。."""
    head, sep, tail = token.rpartition(":")
    if not (sep and head and tail.isdigit()):
        return None
    host = head.strip("[]")
    if "%" in host:
        host = host.split("%", 1)[0]
    return host, int(tail)


def _is_loopback_host(host: str) -> bool:
    """仅在内存中判断对端是否为回环地址 (用于剔除本机回环连接, 绝不落盘任何 IP)。."""
    h = host.strip().lower().removeprefix("::ffff:")
    return h in {"::1", "localhost"} or h.startswith("127.")


def _parse_ss_rate_bps(val_str: str, unit: str) -> float | None:
    """将 ss 的速率字段 (bps/Kbps/Mbps/Gbps) 换算为 bytes/s。."""
    mult = _RATE_UNIT_MULT.get(unit)
    if mult is None:
        return None
    try:
        bits_per_sec = float(val_str) * mult
    except ValueError:
        return None
    if bits_per_sec < 0 or not math.isfinite(bits_per_sec):
        return None
    return bits_per_sec / 8.0


def _ss_parse_info_line(b: dict[str, Any], line: str) -> None:
    """解析单条 `ss -Htin` 缩进明细行并累加到端口聚合桶 (绝不存 IP/域名)。."""
    m_rtt = _SS_RTT_RE.search(line)
    if m_rtt:
        with contextlib.suppress(ValueError):
            rtt_v = float(m_rtt.group(1))
            jit_v = float(m_rtt.group(2))
            if rtt_v > 0:
                b["rtt_sum"] += rtt_v
                b["jitter_sum"] += max(0.0, jit_v)
                b["rtt_n"] += 1
    m_ret = _SS_RETRANS_RE.search(line)
    if m_ret:
        b["retrans_total"] += int(m_ret.group(2))
    segs_matches = [int(m.group(1)) for m in _SS_SEGS_OUT_RE.finditer(line)]
    if segs_matches:
        b["segs_out_total"] += max(segs_matches)
    rates = {m.group(1): (m.group(2), m.group(3)) for m in _SS_RATE_RE.finditer(line)}
    picked = rates.get("delivery_rate") or rates.get("send")
    if picked is not None:
        bps = _parse_ss_rate_bps(picked[0], picked[1])
        if bps is not None and bps > 0:
            b["delivery_sum"] += bps
            b["delivery_n"] += 1


def _ss_finalize_buckets(buckets: dict[int, dict[str, Any]]) -> dict[int, dict[str, Any]]:
    """将端口聚合桶换算为最终 RTT/抖动/重传率/吞吐字典。."""
    agg: dict[int, dict[str, Any]] = {}
    for port, b in buckets.items():
        rtt_n = int(b["rtt_n"])
        segs = int(b["segs_out_total"])
        retrans = int(b["retrans_total"])
        deliv_n = int(b["delivery_n"])
        retrans_rate: float | None = None
        if segs > 0:
            retrans_rate = round(min(1.0, max(0.0, retrans / segs)), 4)
        elif b["wan_samples"] > 0 and retrans > 0:
            retrans_rate = 1.0
        agg[port] = {
            "conn_count": int(b["conn_count"]),
            "wan_samples": int(b["wan_samples"]),
            "wan_rtt_ms": round(b["rtt_sum"] / rtt_n, 2) if rtt_n > 0 else None,
            "wan_jitter_ms": round(b["jitter_sum"] / rtt_n, 2) if rtt_n > 0 else None,
            "tcp_retrans_rate": retrans_rate,
            "tcp_delivery_bps": round(b["delivery_sum"], 1) if deliv_n > 0 else None,
        }
    return agg


def _ss_tcp_info(out: str) -> dict[int, dict[str, Any]]:
    """解析 `ss -Htin state established` 输出, 仅按本地监听端口聚合 TCP 公网指标。.

    隐私与边界纪律:
    - 对端地址只在内存中判定是否回环并立即丢弃, 绝不存储源 IP 明细、绝不存域名。
    - 仅覆盖 TCP established 连接; Hysteria 2 (QUIC/UDP) 不在 TCP 表内, 由端侧上报补齐。
    """
    buckets: dict[int, dict[str, Any]] = {}
    cur_port: int | None = None
    cur_wan = False

    for line in out.splitlines():
        if not line.strip():
            continue
        if line[0].isspace():
            if cur_port is not None and cur_wan:
                _ss_parse_info_line(buckets[cur_port], line)
            continue
        cur_port = None
        cur_wan = False
        addrs = [p for tok in line.split() if (p := _split_host_port(tok)) is not None][:2]
        if not addrs:
            continue
        local_port = addrs[0][1]
        peer_host = addrs[1][0] if len(addrs) >= 2 else ""  # noqa: PLR2004
        b = buckets.setdefault(
            local_port,
            {
                "conn_count": 0, "wan_samples": 0,
                "rtt_sum": 0.0, "jitter_sum": 0.0, "rtt_n": 0,
                "retrans_total": 0, "segs_out_total": 0,
                "delivery_sum": 0.0, "delivery_n": 0,
            },
        )
        b["conn_count"] += 1
        cur_port = local_port
        cur_wan = bool(peer_host) and not _is_loopback_host(peer_host)
        if cur_wan:
            b["wan_samples"] += 1

    return _ss_finalize_buckets(buckets)


def _node_tcp_metrics(state: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Linux 端用 `ss -Htin state established` 聚合每 TCP 节点公网 RTT/抖动/重传/吞吐。.

    非 Linux 或 ss 不可用时返回空字典 (静默降级, 绝不影响主流程);
    只覆盖 TCP 端口 (主力 4 个 TCP 节点 + 启用的链式入口), Hysteria 2 (QUIC/UDP) 不在此列。
    """
    if sys.platform != "linux":
        return {}
    ss = shutil.which("ss")
    if not ss:
        return {}
    ok, out = services.run([ss, "-Htin", "state", "established"], timeout=5)
    if not ok or not out:
        return {}
    by_port = _ss_tcp_info(out)
    ports = state.get("ports") or {}
    result: dict[str, dict[str, Any]] = {}
    for nid, key in _CONN_PORT_KEYS.items():
        port = int(ports.get(key) or 0)
        if port and port in by_port:
            result[nid] = by_port[port]
    for entry in (state.get("chain") or {}).get("entries") or []:
        if not isinstance(entry, dict) or not entry.get("enabled", True):
            continue
        eid = str(entry.get("id") or "").strip()
        lport = int(entry.get("local_port") or 0)
        if eid and lport and lport in by_port:
            result[f"chain-{eid}"] = by_port[lport]
    return result


def sanitize_net_type(raw: str | None) -> str:
    """规范化端侧网络类型 (wifi / ethernet / cellular / unknown)。."""
    val = str(raw or "").strip().lower()
    if val in _ALLOWED_NET_TYPES:
        return val
    if any(k in val for k in ("wi-fi", "wlan", "wireless")):
        return "wifi"
    if any(k in val for k in ("eth", "lan", "wired")):
        return "ethernet"
    if any(k in val for k in ("4g", "5g", "lte", "wwan", "mobile")):
        return "cellular"
    return "unknown"


def resolve_node_id(raw_name: str, state: dict[str, Any]) -> str | None:
    """将端侧代理名或节点 ID 映射为规范 node_id (绝不持久化未知自由文本)。."""
    text = str(raw_name or "").strip()
    if not text:
        return None
    if text in NODE_BY_ID:
        return text
    # 多服务器模式下代理名可能带 "domain · 节点名" 前缀; 单服默认带 "ZeroProxy " 前缀
    tail = text.rsplit(" · ", 1)[-1].strip() if " · " in text else text
    stripped = tail.removeprefix("ZeroProxy ").strip()
    lower_tail = stripped.lower()
    for nid, meta in NODE_BY_ID.items():
        if stripped == meta["name"] or lower_tail == meta["name"].lower() or lower_tail == nid:
            return nid
    # 链式节点匹配: "chain-<id>" 或 "链式 · <label>"
    entries = (state.get("chain") or {}).get("entries") or []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        eid = str(entry.get("id") or "").strip()
        if not eid:
            continue
        cid = f"chain-{eid}"
        label = str(entry.get("label") or entry.get("host") or eid).strip()
        if text == cid or tail == label or text.endswith(f"链式 · {label}"):
            return cid
    # 常见简称兜底
    aliases = {
        "hysteria 2": "hysteria2",
        "hysteria2": "hysteria2",
        "vless reality": "vless-reality",
        "reality": "vless-reality",
        "vless xhttp reality": "vless-xhttp",
        "vless xhttp": "vless-xhttp",
        "xhttp": "vless-xhttp",
        "vless websocket": "vless-ws",
        "vless ws": "vless-ws",
        "trojan": "trojan",
    }
    return aliases.get(lower_tail)


def _parse_client_metric_item(
    item: Any,  # noqa: ANN401
    state: dict[str, Any],
    seen_nodes: set[str],
) -> tuple[str, float | None, float | None, int | None, int | None, int] | None:
    """清洗单条端侧节点聚合指标 (丢弃未知字段与非法值)。."""
    if not isinstance(item, dict):
        return None
    nid = resolve_node_id(str(item.get("node") or item.get("node_id") or ""), state)
    if not nid or nid in seen_nodes:
        return None
    seen_nodes.add(nid)
    raw_delay = item.get("delay_ms")
    delay_ms: float | None = (
        round(float(raw_delay), 1)
        if isinstance(raw_delay, (int, float))
        and not isinstance(raw_delay, bool)
        and 0 < float(raw_delay) <= _MAX_CLIENT_DELAY_MS
        else None
    )
    raw_ok = item.get("ok_count")
    ok_cnt = (
        max(0, min(_MAX_CLIENT_COUNT, int(raw_ok)))
        if isinstance(raw_ok, int) and not isinstance(raw_ok, bool)
        else None
    )
    raw_fail = item.get("fail_count")
    fail_cnt = (
        max(0, min(_MAX_CLIENT_COUNT, int(raw_fail)))
        if isinstance(raw_fail, int) and not isinstance(raw_fail, bool)
        else None
    )
    raw_fr = item.get("fail_rate")
    fail_rate: float | None = None
    if isinstance(raw_fr, (int, float)) and not isinstance(raw_fr, bool):
        fail_rate = round(max(0.0, min(1.0, float(raw_fr))), 4)
    elif ok_cnt is not None and fail_cnt is not None and (ok_cnt + fail_cnt) > 0:
        fail_rate = round(fail_cnt / (ok_cnt + fail_cnt), 4)
    if delay_ms is None and fail_rate is None and ok_cnt is None and fail_cnt is None:
        return None
    return nid, delay_ms, fail_rate, ok_cnt, fail_cnt, (1 if item.get("active") else 0)


def record_client_telemetry(
    state: dict[str, Any],
    device_id: str,
    node_metrics: list[dict[str, Any]] | None,
    *,
    net_type: str = "",
    now: int | None = None,
) -> int:
    """写入端侧心跳上报的节点级聚合指标 (补齐 Hysteria 2 / QUIC 与真实端到端体验)。.

    隐私红线: 仅落盘 (device_id, node_id) 级聚合 delay_ms / fail_rate / ok / fail / net_type,
    拒绝且丢弃任何域名、URL 或源连接明细。
    """
    if not device_id or not node_metrics or not isinstance(node_metrics, list):
        return 0
    if not bool((state.get("ai") or {}).get("enabled", True)):
        return 0
    ts = int(now if now is not None else time.time())
    clean_net = sanitize_net_type(net_type)
    rows: list[tuple[Any, ...]] = []
    seen_nodes: set[str] = set()
    for item in node_metrics[:_MAX_CLIENT_METRICS]:
        parsed = _parse_client_metric_item(item, state, seen_nodes)
        if parsed is None:
            continue
        nid, delay_ms, fail_rate, ok_cnt, fail_cnt, active = parsed
        rows.append((ts, device_id[:64], nid, delay_ms, fail_rate, ok_cnt, fail_cnt, clean_net, active))
    if not rows:
        return 0
    conn = _connect()
    try:
        conn.executemany(
            "INSERT OR REPLACE INTO ai_client_telemetry"
            " (ts, device_id, node_id, delay_ms, fail_rate, ok_count, fail_count, net_type, active)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            rows,
        )
        conn.commit()
    finally:
        conn.close()
    return len(rows)


def _node_conn_counts(state: dict[str, Any]) -> dict[str, int | None]:
    """每节点活跃连接数 (连接场契约「粒子密度」的真实数据源)。.

    口径: 节点监听端口上的 established TCP 连接数。Hysteria 2 是 QUIC/UDP,
    TCP 表里没有它 → None (诚实, 不造 0); ss/netstat 都不可用 → 全 None。
    """
    out: dict[str, int | None] = dict.fromkeys(NODE_IDS)
    counts = _established_counts()
    if counts is None:
        return out
    ports = state.get("ports") or {}
    for nid, key in _CONN_PORT_KEYS.items():
        port = int(ports.get(key) or 0)
        if port:
            out[nid] = counts.get(port, 0)
    return out


def _record_node_sample(  # noqa: PLR0913 — 分钟采集单节点上下文
    conn: sqlite3.Connection,
    model: ai_core.HealthNet | None,
    mem: _CycleMemory,
    *,
    ts: int,
    nid: str,
    result: dict[str, Any] | None,
    up_bps: float | None,
    down_bps: float | None,
    conn_count: int | None,
    tcp_metrics: dict[str, Any] | None = None,
    is_exit: bool,
    exit_ip_changed: int,
) -> tuple[int, int]:
    """写入单节点遥测行与可选影子预测, 返回 (rows_written, preds_written)。."""
    raw_ok = result.get("ok") if result else None
    probe_ok = 1 if raw_ok is True else (0 if raw_ok is False else -1)
    ms = result.get("ms") if result else None
    lat = float(ms) if (probe_ok == 1 and ms is not None) else None

    win = mem.lat_window.setdefault(nid, deque(maxlen=JITTER_WINDOW))
    base = mem.lat_base.setdefault(nid, deque(maxlen=BASELINE_WINDOW))
    jitter = _stdev(list(win))
    lat_base = (sum(base) / len(base)) if base else None
    if lat is not None:
        win.append(lat)
        base.append(lat)

    hist_ok, hist_streak, mins_since = _hs_history_stats(conn, nid, ts)
    if probe_ok == 0:
        streak: int | None = (hist_streak or 0) + 1
        mins_since = 0
    elif probe_ok == 1:
        streak = 0
    else:
        streak = hist_streak

    wan_rtt = tcp_metrics.get("wan_rtt_ms") if tcp_metrics else None
    wan_jit = tcp_metrics.get("wan_jitter_ms") if tcp_metrics else None
    retrans_rate = tcp_metrics.get("tcp_retrans_rate") if tcp_metrics else None
    delivery_bps = tcp_metrics.get("tcp_delivery_bps") if tcp_metrics else None
    if conn_count is None and tcp_metrics and isinstance(tcp_metrics.get("conn_count"), int):
        conn_count = int(tcp_metrics["conn_count"])
    proto = NODE_BY_ID[nid]["protocol"] if nid in NODE_BY_ID else "VLESS-Chain"

    conn.execute(
        "INSERT OR REPLACE INTO ai_telemetry"
        " (ts, node_id, lat_avg_1m, lat_p95_1m, lat_jitter_1m,"
        " hs_ok_rate_1h, hs_fail_streak, mins_since_fail, up_bps, down_bps,"
        " conn_count, is_current_exit, protocol, exit_ip_changed, probe_ok,"
        " wan_rtt_ms, wan_jitter_ms, tcp_retrans_rate, tcp_delivery_bps)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            ts, nid, lat, lat, jitter, hist_ok, streak, mins_since,
            up_bps, down_bps, conn_count, 1 if is_exit else 0,
            proto, exit_ip_changed, probe_ok,
            wan_rtt, wan_jit, retrans_rate, delivery_bps,
        ),
    )
    preds = 0
    if nid in NODE_BY_ID and probe_ok in (0, 1):
        feat_row = {
            "ts": ts,
            "lat_avg_1m": lat,
            "lat_jitter_1m": jitter,
            "hs_ok_rate_1h": hist_ok,
            "hs_fail_streak": streak,
            "lat_base": lat_base,
            "probe_ok": probe_ok,
        }
        if model is not None and model.ok:
            prob = model.predict(feat_row)
            model_tag = model.version
        else:
            prob = ai_core.rule_baseline_prob(feat_row)
            model_tag = "rule-baseline"
        if prob is not None:
            conn.execute(
                "INSERT OR REPLACE INTO ai_prediction"
                " (ts, node_id, model, prob, label)"
                " VALUES (?,?,?,?,NULL)",
                (ts, nid, model_tag, prob),
            )
            preds = 1
    return 1, preds


def minute_cycle(
    state: dict[str, Any],
    model: ai_core.HealthNet | None,
    mem: _CycleMemory,
    *,
    now: int | None = None,
) -> dict[str, int]:
    """跑一个采集周期: 探测 → 遥测行 → 影子预测 → 标签回填, 原子提交。.

    返回 {"ts", "rows", "preds", "labels"} 供测试与观测; 任何一步失败由
    调用方 (ai_loop) 静默吞掉 —— 未提交的事务随连接关闭回滚, 库不会半新半旧。
    """
    ts = now if now is not None else int(time.time())
    ts -= ts % 60  # 对齐分钟
    probe = services.probe_all(state)
    stats = services.xray_stats(state) or {}
    by_node = stats.get("by_node") or {}
    chain_ids = [
        f"chain-{e['id']}"
        for e in ((state.get("chain") or {}).get("entries") or [])
        if isinstance(e, dict) and e.get("id") and e.get("enabled", True)
    ]
    all_nids = list(NODE_IDS) + chain_ids
    all_nid_set = set(all_nids)
    results = {
        r["node"]: r for r in (probe.get("nodes") or []) if r.get("node") in all_nid_set
    }

    up, down, exit_node = _traffic_rates(mem, by_node)
    conn_counts = _node_conn_counts(state)
    tcp_metrics = _node_tcp_metrics(state)

    # 出口 IP 变化 (public_ip() 只读缓存, 不做 I/O; 测试环境 ZP_PUBLIC_IP=0 恒空)
    cur_ip = str((services.public_ip() or {}).get("ip") or "")
    if not mem.last_ip_seen:
        exit_ip_changed = 0
        mem.last_ip_seen = True
    else:
        exit_ip_changed = 1 if (cur_ip and mem.last_ip and cur_ip != mem.last_ip) else 0
    if cur_ip:
        mem.last_ip = cur_ip

    nodes_cfg = state.get("nodes") or {}
    conn = _connect()
    try:
        rows = 0
        preds = 0
        for nid in all_nids:
            r = results.get(nid)
            # F6: 停用节点不进遥测/训练/评估样本, 杜绝停用节点被标为故障正例
            if nid in NODE_BY_ID and not bool(nodes_cfg.get(nid, True)):
                continue
            if r and r.get("kind") == "off":
                continue
            r_cnt, p_cnt = _record_node_sample(
                conn, model, mem, ts=ts, nid=nid, result=r,
                up_bps=up.get(nid), down_bps=down.get(nid),
                conn_count=conn_counts.get(nid),
                tcp_metrics=tcp_metrics.get(nid),
                is_exit=nid == exit_node, exit_ip_changed=exit_ip_changed,
            )
            rows += r_cnt
            preds += p_cnt

        labels = _backfill_labels(conn, now=ts)
        v2 = ai_observe.cycle_update(conn, state, now=ts)
        conn.commit()
        res = {
            "ts": ts, "rows": rows, "preds": preds, "labels": labels,
            "incidents": v2.get("incidents", 0),
            "preds_v2": v2.get("preds_v2", 0),
            "labels_v2": v2.get("labels_v2", 0),
        }
    finally:
        conn.close()
    # 白名单自动动作检查 (AUC 未赢规则基线前默认关闭; 异常静默吞掉不影响主循环)
    if bool((state.get("ai") or {}).get("auto_enabled", False)):
        with contextlib.suppress(Exception):
            from . import ai_brain  # noqa: PLC0415

            ai_brain.maybe_auto_act(state, now=ts)
    return res


def ai_loop(stop: threading.Event) -> None:
    """AI 小核心分钟循环 (main.py lifespan 启动; stop.set() 退出)。.

    开关关 (state["ai"]["enabled"] False) → 整周期跳过 (不写不预测);
    state 读不动 / 周期抛异常 → 静默等下一分钟, 绝不影响主流程。
    """
    model = load_model()
    mem = _CycleMemory()
    next_cycle = time.time() + FIRST_DELAY
    next_cleanup = time.time() + FIRST_DELAY
    while not stop.is_set():
        if stop.wait(1.0):
            break
        now = time.time()
        # 只在到期时才读 state (load_state 走 SQLite, 每秒读一次太奢侈);
        # 开关关 → 每分钟最多读一次, 开销可忽略。
        if now < next_cycle and now < next_cleanup:
            continue
        try:
            state = config.load_state()
        except Exception:  # noqa: BLE001, S112 — 首启/state 损坏时静默等下一分钟
            continue
        if now >= next_cycle:
            next_cycle = now + CYCLE_INTERVAL
            if bool((state.get("ai") or {}).get("enabled", True)):
                # 写失败静默丢弃 (规格纪律): 采集周期绝不能拖垮面板主流程
                with contextlib.suppress(Exception):
                    minute_cycle(state, model, mem)
        if now >= next_cleanup:
            next_cleanup = now + CLEANUP_INTERVAL
            with contextlib.suppress(Exception):
                conn = _connect()
                try:
                    _cleanup(conn, now=int(now))
                    conn.commit()
                finally:
                    conn.close()


def _shadow_latest_probs(conn: sqlite3.Connection, now: int) -> dict[str, float]:
    """每节点最新 prob (24h 内才算"最新"; 用于目标节点解析与 suggestion)。."""
    latest = conn.execute(
        "SELECT p.node_id, p.prob FROM ai_prediction p"
        " JOIN (SELECT node_id, MAX(ts) AS mts FROM ai_prediction"
        "  WHERE ts >= ? GROUP BY node_id) t"
        " ON p.node_id = t.node_id AND p.ts = t.mts",
        (now - 86400,),
    ).fetchall()
    return dict(latest)


def _shadow_resolve_target(conn: sqlite3.Connection, target: str | None) -> str | None:
    """目标节点: 参数优先; 无参数取最近 is_current_exit=1 的节点; 都无 → None。."""
    if target is not None:
        return target
    row = conn.execute(
        "SELECT node_id FROM ai_telemetry WHERE is_current_exit = 1"
        " ORDER BY ts DESC LIMIT 1",
    ).fetchone()
    return row[0] if row else None


def _shadow_node_series(conn: sqlite3.Connection, target: str, now: int) -> list[dict[str, Any]]:
    """目标节点近 60 分钟预测序列 (升序; 连接场趋势与放电事件的数据源)。."""
    series = conn.execute(
        "SELECT ts, prob FROM ai_prediction WHERE node_id = ? AND ts >= ?"
        " ORDER BY ts",
        (target, now - 3600),
    ).fetchall()
    return [{"ts": ts, "prob": prob} for ts, prob in series]


def _shadow_conn_counts(conn: sqlite3.Connection, now: int) -> dict[str, Any]:
    """每节点最近 conn_count (只看 2h 内: "当前活跃连接"更早的无意义)。."""
    rows = conn.execute(
        "SELECT t.node_id, t.conn_count FROM ai_telemetry t"
        " JOIN (SELECT node_id, MAX(ts) AS mts FROM ai_telemetry"
        "  WHERE ts >= ? GROUP BY node_id) m"
        " ON t.node_id = m.node_id AND t.ts = m.mts",
        (now - 7200,),
    ).fetchall()
    by_node: dict[str, int | None] = dict.fromkeys(NODE_IDS)
    for nid, cc in rows:
        if nid in by_node:
            by_node[nid] = cc
    seen = [cc for cc in by_node.values() if cc is not None]
    return {"total": sum(seen) if seen else None, "by_node": by_node}


def _shadow_baseline_auc(conn: sqlite3.Connection, since: int) -> float | None:
    """同窗口已回填样本的规则基线 AUC (与 MLP 同台比较, F7 门槛依据)。."""
    joined = conn.execute(
        "SELECT p.label, t.lat_avg_1m, t.hs_ok_rate_1h, t.hs_fail_streak, t.probe_ok"
        " FROM ai_prediction p"
        " LEFT JOIN ai_telemetry t ON p.ts = t.ts AND p.node_id = t.node_id"
        " WHERE p.ts >= ? AND p.label IS NOT NULL",
        (since,),
    ).fetchall()
    if not joined:
        return None
    pairs = [
        (
            ai_core.rule_baseline_prob(
                {
                    "lat_avg_1m": lat,
                    "hs_ok_rate_1h": hs,
                    "hs_fail_streak": streak,
                    "probe_ok": pok,
                },
            ),
            label,
        )
        for label, lat, hs, streak, pok in joined
    ]
    return ai_core.shadow_metrics(pairs).get("auc")


def _shadow_client_agg(conn: sqlite3.Connection, now: int) -> dict[str, dict[str, Any]]:
    """聚合最近 15 分钟内各端侧上报的节点 E2E 延迟/失败率/网络类型 (补齐 Hysteria 2)。."""
    rows = conn.execute(
        "SELECT node_id, delay_ms, fail_rate, ok_count, fail_count, net_type, ts"
        " FROM ai_client_telemetry WHERE ts >= ? ORDER BY ts DESC",
        (now - CLIENT_FRESH_WINDOW,),
    ).fetchall()
    buckets: dict[str, dict[str, Any]] = {}
    for nid, delay, fr, ok_c, fail_c, net_type, ts in rows:
        b = buckets.setdefault(
            nid,
            {
                "delays": [],
                "fail_rates": [],
                "ok_sum": 0,
                "fail_sum": 0,
                "net_types": set(),
                "samples": 0,
                "updated_ts": 0,
            },
        )
        b["samples"] += 1
        b["updated_ts"] = max(int(b["updated_ts"]), int(ts))
        if isinstance(delay, (int, float)) and delay > 0:
            b["delays"].append(float(delay))
        if isinstance(fr, (int, float)):
            b["fail_rates"].append(float(fr))
        if isinstance(ok_c, int):
            b["ok_sum"] += ok_c
        if isinstance(fail_c, int):
            b["fail_sum"] += fail_c
        if net_type and net_type != "unknown":
            b["net_types"].add(str(net_type))

    out: dict[str, dict[str, Any]] = {}
    for nid, b in buckets.items():
        delays = b["delays"]
        frs = b["fail_rates"]
        tot = int(b["ok_sum"]) + int(b["fail_sum"])
        if tot > 0:
            fail_rate: float | None = round(int(b["fail_sum"]) / tot, 4)
        elif frs:
            fail_rate = round(sum(frs) / len(frs), 4)
        else:
            fail_rate = None
        out[nid] = {
            "client_delay_ms": round(sum(delays) / len(delays), 1) if delays else None,
            "client_fail_rate": fail_rate,
            "client_samples": int(b["samples"]),
            "client_net_types": sorted(b["net_types"]),
            "client_updated_ts": int(b["updated_ts"]) if b["updated_ts"] else None,
        }
    return out


def _shadow_node_health(
    conn: sqlite3.Connection,
    now: int,
    latest_prob: dict[str, float],
) -> dict[str, dict[str, Any]]:
    """每节点最新遥测健康快照: 融合服务端 ss -Htin TCP 聚合 + 端侧 E2E 上报。."""
    rows = conn.execute(
        "SELECT t.node_id, t.ts, t.lat_avg_1m, t.hs_ok_rate_1h, t.hs_fail_streak, t.probe_ok,"
        " t.wan_rtt_ms, t.wan_jitter_ms, t.tcp_retrans_rate, t.tcp_delivery_bps"
        " FROM ai_telemetry t"
        " JOIN (SELECT node_id, MAX(ts) AS mts FROM ai_telemetry"
        "  WHERE ts >= ? GROUP BY node_id) m"
        " ON t.node_id = m.node_id AND t.ts = m.mts",
        (now - 86400,),
    ).fetchall()
    client_agg = _shadow_client_agg(conn, now)
    out: dict[str, dict[str, Any]] = {}
    for nid, ts, lat, hs, streak, pok, wan_rtt, wan_jit, retrans, deliv in rows:
        if nid not in NODE_BY_ID and not str(nid).startswith("chain-"):
            continue
        fresh_server = (now - int(ts)) <= SERVER_WAN_FRESH_WINDOW
        s_rtt = round(float(wan_rtt), 1) if (fresh_server and isinstance(wan_rtt, (int, float))) else None
        s_jit = round(float(wan_jit), 1) if (fresh_server and isinstance(wan_jit, (int, float))) else None
        s_ret = round(float(retrans), 4) if (fresh_server and isinstance(retrans, (int, float))) else None
        s_del = round(float(deliv), 1) if (fresh_server and isinstance(deliv, (int, float))) else None
        c = client_agg.get(nid) or {}
        c_delay = c.get("client_delay_ms")
        c_fail = c.get("client_fail_rate")
        has_client = c_delay is not None or c_fail is not None
        has_server = s_rtt is not None or s_ret is not None
        if has_client and has_server:
            src = "client+server"
        elif has_client:
            src = "client_e2e"
        elif has_server:
            src = "server_tcp_ss"
        else:
            src = "loopback_only"
        real_rtt = c_delay if c_delay is not None else s_rtt
        out[nid] = {
            "prob": latest_prob.get(nid),
            "probe_ok": _row_probe_ok(lat, pok),
            "lat_ms": round(lat, 1) if isinstance(lat, (int, float)) else None,
            "hs_ok_rate_1h": round(hs, 3) if isinstance(hs, (int, float)) else None,
            "hs_fail_streak": streak,
            "updated_ts": ts,
            "ss_covered": nid != "hysteria2",
            "wan_rtt_ms": s_rtt,
            "wan_jitter_ms": s_jit,
            "tcp_retrans_rate": s_ret,
            "tcp_delivery_bps": s_del,
            "client_delay_ms": c_delay,
            "client_fail_rate": c_fail,
            "client_samples": int(c.get("client_samples") or 0),
            "client_net_types": list(c.get("client_net_types") or []),
            "client_updated_ts": c.get("client_updated_ts"),
            "real_rtt_ms": real_rtt,
            "telemetry_source": src,
        }
    # 若某节点仅有端侧 E2E 上报 (尚无本分钟服务端遥测行), 也诚实补齐
    for nid, c in client_agg.items():
        if nid in out or (nid not in NODE_BY_ID and not str(nid).startswith("chain-")):
            continue
        out[nid] = {
            "prob": latest_prob.get(nid),
            "probe_ok": None,
            "lat_ms": None,
            "hs_ok_rate_1h": None,
            "hs_fail_streak": None,
            "updated_ts": c.get("client_updated_ts"),
            "ss_covered": nid != "hysteria2",
            "wan_rtt_ms": None,
            "wan_jitter_ms": None,
            "tcp_retrans_rate": None,
            "tcp_delivery_bps": None,
            "client_delay_ms": c.get("client_delay_ms"),
            "client_fail_rate": c.get("client_fail_rate"),
            "client_samples": int(c.get("client_samples") or 0),
            "client_net_types": list(c.get("client_net_types") or []),
            "client_updated_ts": c.get("client_updated_ts"),
            "real_rtt_ms": c.get("client_delay_ms"),
            "telemetry_source": "client_e2e",
        }
    return out


def latest_real_node_metrics(node_id: str, *, now: int | None = None) -> dict[str, Any]:
    """查询单节点最新真实公网指标 (供 ai_brain 切换前后记录实测 RTT/重传)。."""
    ts_now = int(now if now is not None else time.time())
    try:
        conn = _connect()
        try:
            nh = _shadow_node_health(conn, ts_now, {}).get(node_id) or {}
        finally:
            conn.close()
    except Exception:  # noqa: BLE001
        return {}
    return {
        "real_rtt_ms": nh.get("real_rtt_ms"),
        "wan_rtt_ms": nh.get("wan_rtt_ms"),
        "wan_jitter_ms": nh.get("wan_jitter_ms"),
        "tcp_retrans_rate": nh.get("tcp_retrans_rate"),
        "client_delay_ms": nh.get("client_delay_ms"),
        "client_fail_rate": nh.get("client_fail_rate"),
        "telemetry_source": nh.get("telemetry_source") or "loopback_only",
    }


def _shadow_battle_report(conn: sqlite3.Connection, since: int) -> dict[str, Any]:
    """基于 ai_decision 账本生成真实人话战报统计 (绝不编造任何未实测数字)。."""
    rows = conn.execute(
        "SELECT id, ts, kind, action, node_id, target_node_id, status, detail,"
        " snapshot_json, outcome_label, outcome_detail"
        " FROM ai_decision WHERE ts >= ? ORDER BY id DESC LIMIT 200",
        (since,),
    ).fetchall()
    total_switches = 0
    hot_switches = 0
    rollbacks = 0
    last_event: dict[str, Any] | None = None
    for did, ts, kind, action, src_id, dst_id, status, detail, snap_json, out_lbl, out_det in rows:
        snap: dict[str, Any] = {}
        if snap_json:
            with contextlib.suppress(json.JSONDecodeError, TypeError):
                parsed = json.loads(snap_json)
                if isinstance(parsed, dict):
                    snap = parsed
        if action == "switch_node" and status in ("executed", "auto_executed", "rolled_back"):
            if kind == "rollback":
                rollbacks += 1
            else:
                total_switches += 1
                if snap.get("zero_drop"):
                    hot_switches += 1
        elif kind == "rollback":
            rollbacks += 1
        if (
            last_event is None
            and kind != "rollback"
            and action == "switch_node"
            and status in ("executed", "auto_executed", "rolled_back")
        ):
            before_rtt = snap.get("before_rtt_ms")
            after_rtt = snap.get("after_rtt_ms")
            delta_rtt = (
                round(float(after_rtt) - float(before_rtt), 1)
                if isinstance(before_rtt, (int, float)) and isinstance(after_rtt, (int, float))
                else None
            )
            last_event = {
                "id": int(did),
                "ts": int(ts),
                "kind": str(kind),
                "action": str(action),
                "source_node_id": src_id or "",
                "source_node_name": NODE_BY_ID[src_id]["name"] if src_id in NODE_BY_ID else (src_id or ""),
                "target_node_id": dst_id or "",
                "target_node_name": NODE_BY_ID[dst_id]["name"] if dst_id in NODE_BY_ID else (dst_id or ""),
                "reason": str(snap.get("reason") or detail or ""),
                "before_rtt_ms": before_rtt,
                "after_rtt_ms": after_rtt,
                "delta_rtt_ms": delta_rtt,
                "before_retrans": snap.get("before_retrans"),
                "after_retrans": snap.get("after_retrans"),
                "outcome_label": out_lbl,
                "outcome_detail": out_det or "",
                "zero_drop": bool(snap.get("zero_drop", False)),
                "can_rollback": status in ("executed", "auto_executed"),
            }
    return {
        "total_switches": total_switches,
        "hot_switches": hot_switches,
        "rollbacks": rollbacks,
        "last_event": last_event,
    }


def _node_is_wan_healthy(nh: dict[str, Any]) -> bool:
    """判断备选节点在真实公网遥测口径下是否未明显劣化。."""
    if nh.get("probe_ok") is False:
        return False
    alt_fail = nh.get("client_fail_rate")
    alt_ret = nh.get("tcp_retrans_rate")
    if isinstance(alt_fail, (int, float)) and alt_fail >= CLIENT_FAIL_WARN:
        return False
    return not (isinstance(alt_ret, (int, float)) and alt_ret >= WAN_RETRANS_WARN)


def _pick_wan_suggestion(
    sel_id: str | None,
    sel_nh: dict[str, Any] | None,
    node_health: dict[str, dict[str, Any]],
    state: dict[str, Any],
) -> dict[str, Any] | None:
    """当真实公网重传/延迟/端侧失败率超阈值时挑选最健康备选节点。."""
    if not sel_id or not sel_nh:
        return None
    retrans = sel_nh.get("tcp_retrans_rate")
    c_fail = sel_nh.get("client_fail_rate")
    rtt = sel_nh.get("real_rtt_ms")
    degraded_parts: list[str] = []
    if isinstance(retrans, (int, float)) and retrans >= WAN_RETRANS_WARN:
        degraded_parts.append(f"TCP 重传 {round(float(retrans) * 100, 1)}%")
    if isinstance(c_fail, (int, float)) and c_fail >= CLIENT_FAIL_WARN:
        degraded_parts.append(f"端侧失败率 {round(float(c_fail) * 100)}%")
    if isinstance(rtt, (int, float)) and rtt >= WAN_RTT_WARN_MS:
        degraded_parts.append(f"公网延迟 {round(float(rtt))}ms")
    if not degraded_parts:
        return None
    nodes_cfg = state.get("nodes") or {}
    candidates = [
        (float(alt_rtt) if isinstance(alt_rtt := nh.get("real_rtt_ms"), (int, float)) else 9999.0, nid, nh)
        for nid in NODE_IDS
        if nid != sel_id and bool(nodes_cfg.get(nid, True)) and _node_is_wan_healthy(nh := (node_health.get(nid) or {}))
    ]
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0])
    _, best_id, best_nh = candidates[0]
    src_name = NODE_BY_ID[sel_id]["name"] if sel_id in NODE_BY_ID else sel_id
    return {
        "source_node_id": sel_id,
        "source_name": src_name,
        "node_id": best_id,
        "name": NODE_BY_ID[best_id]["name"],
        "reason": f"检测到「{src_name}」{' / '.join(degraded_parts)}",
        "source_rtt_ms": rtt,
        "target_rtt_ms": best_nh.get("real_rtt_ms"),
        "source_retrans": retrans,
    }


def _shadow_wan_summary(
    node_health: dict[str, dict[str, Any]],
    target: str | None,
    state: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """汇总真实公网感知覆盖面 + 基于真实 RTT/重传/端侧失败率的零断流切换建议。."""
    tcp_ss_nodes = [
        nid for nid, nh in node_health.items()
        if nh.get("ss_covered") and (nh.get("wan_rtt_ms") is not None or nh.get("tcp_retrans_rate") is not None)
    ]
    client_nodes = [
        nid for nid, nh in node_health.items()
        if nh.get("client_delay_ms") is not None or nh.get("client_fail_rate") is not None
    ]
    hy = node_health.get("hysteria2") or {}
    hy_client_ok = hy.get("client_delay_ms") is not None or hy.get("client_fail_rate") is not None
    sel_id = target or (str((state.get("ai") or {}).get("preferred_node") or "") or None)
    if sel_id not in node_health and node_health:
        sel_id = next(iter(node_health))
    sel_nh = node_health.get(sel_id) if sel_id else None
    selected = (
        {
            "node_id": sel_id,
            "name": NODE_BY_ID[sel_id]["name"] if sel_id in NODE_BY_ID else str(sel_id),
            "real_rtt_ms": sel_nh.get("real_rtt_ms"),
            "wan_rtt_ms": sel_nh.get("wan_rtt_ms"),
            "wan_jitter_ms": sel_nh.get("wan_jitter_ms"),
            "tcp_retrans_rate": sel_nh.get("tcp_retrans_rate"),
            "tcp_delivery_bps": sel_nh.get("tcp_delivery_bps"),
            "client_delay_ms": sel_nh.get("client_delay_ms"),
            "client_fail_rate": sel_nh.get("client_fail_rate"),
            "client_samples": sel_nh.get("client_samples", 0),
            "client_net_types": sel_nh.get("client_net_types") or [],
            "ss_covered": bool(sel_nh.get("ss_covered", True)),
            "telemetry_source": sel_nh.get("telemetry_source") or "loopback_only",
        }
        if sel_id and sel_nh
        else None
    )
    wan_suggestion = _pick_wan_suggestion(sel_id, sel_nh, node_health, state)
    summary = {
        "tcp_ss_active": bool(tcp_ss_nodes),
        "tcp_ss_nodes": tcp_ss_nodes,
        "client_e2e_active": bool(client_nodes),
        "client_e2e_nodes": client_nodes,
        "hysteria2_client_covered": hy_client_ok,
        "selected_node": selected,
    }
    return summary, wan_suggestion


def _shadow_contributions(
    conn: sqlite3.Connection,
    model: ai_core.HealthNet,
    target: str,
    now: int,
) -> list[dict[str, Any]]:
    """目标节点最新遥测的特征归因 (来自 HealthNet.explain, 无样本返回空列表)。."""
    if not model.ok:
        return []
    row = conn.execute(
        "SELECT ts, lat_avg_1m, lat_jitter_1m, hs_ok_rate_1h, hs_fail_streak, probe_ok"
        " FROM ai_telemetry WHERE node_id = ? AND ts >= ? ORDER BY ts DESC LIMIT 1",
        (target, now - 86400),
    ).fetchone()
    if not row:
        return []
    ts, lat, jit, hs, streak, pok = row
    base_row = conn.execute(
        "SELECT AVG(lat_avg_1m) FROM ("
        " SELECT lat_avg_1m FROM ai_telemetry"
        " WHERE node_id = ? AND ts < ? AND lat_avg_1m IS NOT NULL"
        " ORDER BY ts DESC LIMIT ?)",
        (target, ts, BASELINE_WINDOW),
    ).fetchone()
    lat_base = float(base_row[0]) if base_row and base_row[0] is not None else None
    return model.explain(
        {
            "ts": ts,
            "lat_avg_1m": lat,
            "lat_jitter_1m": jit,
            "hs_ok_rate_1h": hs,
            "hs_fail_streak": streak,
            "lat_base": lat_base,
            "probe_ok": pok,
        },
    )


def _shadow_traffic_rate(conn: sqlite3.Connection, now: int) -> float | None:
    """最近一次分钟采集的整机实时速率 (bytes/s), 无数据返回 None。."""
    row = conn.execute(
        "SELECT MAX(ts) FROM ai_telemetry WHERE ts >= ?"
        " AND (up_bps IS NOT NULL OR down_bps IS NOT NULL)",
        (now - 7200,),
    ).fetchone()
    if not row or row[0] is None:
        return None
    total = conn.execute(
        "SELECT SUM(COALESCE(up_bps, 0) + COALESCE(down_bps, 0))"
        " FROM ai_telemetry WHERE ts = ?",
        (row[0],),
    ).fetchone()[0]
    return round(float(total) / CYCLE_INTERVAL, 1) if total is not None else None


def _shadow_latest_infer_ts(conn: sqlite3.Connection, target: str | None, now: int) -> int | None:
    """目标节点 (或全局) 最近一次推理时间戳 (供连接场推理脉冲与时效绑定)。."""
    if target is not None:
        row = conn.execute(
            "SELECT MAX(ts) FROM ai_prediction WHERE node_id = ? AND ts >= ?",
            (target, now - 86400),
        ).fetchone()
        if row and row[0] is not None:
            return int(row[0])
    row = conn.execute(
        "SELECT MAX(ts) FROM ai_prediction WHERE ts >= ?",
        (now - 86400,),
    ).fetchone()
    return int(row[0]) if row and row[0] is not None else None


def _shadow_apply_metrics(
    out: dict[str, Any],
    rows: list[tuple[Any, Any]],
    latest_prob: dict[str, float],
    state: dict[str, Any],
) -> None:
    """回填影子指标与旧 AUC 资格; 未校准概率不再生成切换建议。."""
    if rows:
        metrics = ai_core.shadow_metrics([(p, y) for p, y in rows])
        out["samples"] = metrics.get("samples", 0)
        out["positives"] = metrics.get("positives", 0)
        out["auc"] = metrics.get("auc")
        out["false_alarm"] = metrics.get("false_alarm_at_0.85")
        out["recall"] = metrics.get("recall_at_0.85")
        if metrics.get("samples"):
            out["state"] = "ok"
    auc = out["auc"]
    base_auc = out["baseline_auc"]
    threshold = max(base_auc if isinstance(base_auc, float) else 0.5, 0.5)
    out["qualified"] = bool(
        out["samples"] >= MIN_QUALIFIED_SAMPLES
        and isinstance(auc, float)
        and auc > threshold,
    )
    # proto-0.1 概率未校准: 即使旧 AUC 门 qualified, 也不把影子分包装成切换建议。
    # 用户可见建议改由诊断卡 / wan_suggestion 的真实指标生成。
    out["suggestion"] = None
    del latest_prob, state


def shadow_report(days: int = 7, node: str | None = None) -> dict[str, Any]:  # noqa: PLR0915
    """近 N 天影子预测质量汇总 (GET /api/ai/shadow 数据源, 连接场契约 + F7 门控)。.

    返回形态:
    - prob / prob_node / prob_series_60m / latest_infer_ts: 目标节点最新预测与序列。
    - auc / baseline_auc / qualified / false_alarm / recall / samples / positives / predicted:
      近 `days` 天预测质量与规则基线对比; 仅当样本≥MIN_QUALIFIED_SAMPLES 且
      AUC 严格高于规则基线 (>0.5) 时 qualified=True。
    - suggestion: proto-0.1 未校准前恒为 None; 真实指标建议见 wan_suggestion 与诊断卡。
    - node_health / contributions / traffic_rate_bps / connections: 连接场可视化升级真实数据。
    - enabled / state / telemetry_rows: 开关与诚实空态标记。
    """
    now = int(time.time())
    since = now - days * 86400
    out: dict[str, Any] = {
        "ok": True,
        "enabled": True,
        "model_version": None,
        "fallback_active": False,
        "window_days": days,
        "since": since,
        "prob": None,
        "prob_node": None,
        "prob_series_60m": [],
        "latest_infer_ts": None,
        "samples": 0,
        "positives": 0,
        "predicted": 0,
        "auc": None,
        "baseline_auc": None,
        "qualified": False,
        "min_qualified_samples": MIN_QUALIFIED_SAMPLES,
        "false_alarm": None,
        "recall": None,
        "suggestion": None,
        "connections": {"total": None, "by_node": dict.fromkeys(NODE_IDS)},
        "node_health": {},
        "contributions": [],
        "traffic_rate_bps": None,
        "telemetry_rows": 0,
        "recent_decisions": 0,
        "preferred_node": "",
        "subscription_rev": 0,
        "hint_epoch": 0,
        "hint_mode": "",
        "hint_reason": "",
        "wan_telemetry": {
            "tcp_ss_active": False,
            "tcp_ss_nodes": [],
            "client_e2e_active": False,
            "client_e2e_nodes": [],
            "hysteria2_client_covered": False,
            "selected_node": None,
        },
        "wan_suggestion": None,
        "battle_report": {
            "total_switches": 0,
            "hot_switches": 0,
            "rollbacks": 0,
            "last_event": None,
        },
        "auto_policy": {
            "auto_enabled": False,
            "auto_actions": ["switch_node", "refresh_subscription"],
            "auto_min_confidence": 0.88,
            "auto_cooldown_s": 1800,
            "whitelist": ["switch_node", "restart_kernel", "refresh_subscription"],
        },
        "state": "攒数据中",
        "model_label": "合成数据验证模型 / 影子评估中",
        "probability_calibrated": False,
        "model_gate_passed": False,
        "shadow_only": True,
        "rule_model_version": "rule-v2",
        "label_rule_version": ai_observe.LABEL_RULE_VERSION,
        "feature_schema_version": ai_observe.FEATURE_SCHEMA_VERSION,
    }
    model = load_model()
    raw_version = model.version if model.ok else "rule-baseline"
    out["model_version"] = raw_version
    out["fallback_active"] = not model.ok
    if raw_version == "proto-0.1":
        out["model_label"] = "合成数据验证模型 / 影子评估中"
    elif raw_version == "rule-baseline":
        out["model_label"] = "规则基线 / 影子评估中"
    else:
        out["model_label"] = f"{raw_version} / 影子评估中"
    state: dict[str, Any] = {}
    with contextlib.suppress(Exception):
        with config.locked():
            state = config.load_state()
        ai_cfg = state.get("ai") or {}
        out["enabled"] = bool(ai_cfg.get("enabled", True))
        out["preferred_node"] = str(ai_cfg.get("preferred_node") or "")
        out["subscription_rev"] = int(ai_cfg.get("subscription_rev") or 0)
        out["hint_epoch"] = int(ai_cfg.get("hint_epoch") or 0)
        out["hint_mode"] = str(ai_cfg.get("hint_mode") or "")
        out["hint_reason"] = str(ai_cfg.get("hint_reason") or "")
        out["auto_policy"] = {
            "auto_enabled": bool(ai_cfg.get("auto_enabled", False)),
            "auto_actions": list(ai_cfg.get("auto_actions") or ["switch_node", "refresh_subscription"]),
            "auto_min_confidence": float(ai_cfg.get("auto_min_confidence") or 0.88),
            "auto_cooldown_s": max(1800, int(ai_cfg.get("auto_cooldown_s") or 1800)),
            "whitelist": ["switch_node", "restart_kernel", "refresh_subscription"],
        }
    target = node if node in NODE_IDS else None
    latest_prob: dict[str, float] = {}
    try:
        conn = _connect()
        try:
            out["telemetry_rows"] = conn.execute(
                "SELECT COUNT(*) FROM ai_telemetry",
            ).fetchone()[0]
            out["predicted"] = conn.execute(
                "SELECT COUNT(*) FROM ai_prediction WHERE ts >= ?", (since,),
            ).fetchone()[0]
            rows = conn.execute(
                "SELECT prob, label FROM ai_prediction WHERE ts >= ? AND label IS NOT NULL",
                (since,),
            ).fetchall()
            out["baseline_auc"] = _shadow_baseline_auc(conn, since)
            latest_prob = _shadow_latest_probs(conn, now)
            target = _shadow_resolve_target(conn, target)
            if target is not None:
                out["prob_node"] = target
                if target in latest_prob:
                    out["prob"] = latest_prob[target]
                out["prob_series_60m"] = _shadow_node_series(conn, target, now)
                out["contributions"] = _shadow_contributions(conn, model, target, now)
            out["latest_infer_ts"] = _shadow_latest_infer_ts(conn, target, now)
            out["connections"] = _shadow_conn_counts(conn, now)
            out["node_health"] = _shadow_node_health(conn, now, latest_prob)
            nodes_cfg = state.get("nodes") or {}
            for nid, nh in list(out["node_health"].items()):
                enabled = bool(nodes_cfg.get(nid, True)) if nid in NODE_BY_ID else True
                obs = ai_observe.classify_observation(
                    conn, node_id=nid, now=now, enabled=enabled,
                )
                nh["obs_state"] = obs.get("obs_state")
                nh["missing_reason"] = obs.get("missing_reason")
                nh["coverage"] = obs.get("coverage")
            out["traffic_rate_bps"] = _shadow_traffic_rate(conn, now)
            out["recent_decisions"] = conn.execute(
                "SELECT COUNT(*) FROM ai_decision WHERE ts >= ?", (since,),
            ).fetchone()[0]
            out["battle_report"] = _shadow_battle_report(conn, since)
            open_incidents: dict[str, str] = {}
            for nid in NODE_IDS:
                row_inc = conn.execute(
                    "SELECT incident_id FROM ai_incident WHERE node_id = ? AND ended_ts IS NULL"
                    " ORDER BY started_ts DESC LIMIT 1",
                    (nid,),
                ).fetchone()
                if row_inc:
                    open_incidents[nid] = str(row_inc[0])
            out["open_incidents"] = open_incidents
            out["rule_model_version"] = "rule-v2"
            wan_summary, wan_sug = _shadow_wan_summary(out["node_health"], target, state)
            out["wan_telemetry"] = wan_summary
            out["wan_suggestion"] = wan_sug
            gate = ai_observe.evaluate_model_gate(conn)
            out["model_gate"] = gate
            out["model_gate_passed"] = bool(gate.get("passed"))
            out["shadow_only"] = not bool(gate.get("passed"))
        finally:
            conn.close()
    except Exception:  # noqa: BLE001 — 库缺失/损坏 → 全零诚实态
        return out
    _shadow_apply_metrics(out, rows, latest_prob, state)
    return out


def diagnosis_report(node: str | None = None) -> dict[str, Any]:
    """诊断卡 API 数据源: 与 shadow / 决策账本共用事件与模型版本。."""
    now = int(time.time())
    state: dict[str, Any] = {}
    with contextlib.suppress(Exception), config.locked():
        state = config.load_state()
    battle_last = None
    try:
        conn = _connect()
        try:
            battle = _shadow_battle_report(conn, now - 7 * 86400)
            battle_last = battle.get("last_event")
            return ai_observe.diagnosis_report(
                conn, state, node=node, now=now, battle_last=battle_last,
            )
        finally:
            conn.close()
    except Exception:  # noqa: BLE001
        return {
            "ok": True,
            "generated_ts": now,
            "cards": [],
            "model_gate_passed": False,
            "auto_switch_allowed": False,
            "probability_calibrated": False,
            "shadow_model_label": "合成数据验证模型 / 影子评估中",
            "state": "诊断数据暂时不可用",
        }
