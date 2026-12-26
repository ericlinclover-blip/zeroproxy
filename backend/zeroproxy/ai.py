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
import math
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

from . import ai_core, config, services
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
    PRIMARY KEY (ts, node_id)
) WITHOUT ROWID;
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
    if "probe_ok" not in cols:
        conn.execute("ALTER TABLE ai_telemetry ADD COLUMN probe_ok INTEGER")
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

    conn.execute(
        "INSERT OR REPLACE INTO ai_telemetry"
        " (ts, node_id, lat_avg_1m, lat_p95_1m, lat_jitter_1m,"
        " hs_ok_rate_1h, hs_fail_streak, mins_since_fail, up_bps, down_bps,"
        " conn_count, is_current_exit, protocol, exit_ip_changed, probe_ok)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            ts, nid, lat, lat, jitter, hist_ok, streak, mins_since,
            up_bps, down_bps, conn_count, 1 if is_exit else 0,
            NODE_BY_ID[nid]["protocol"], exit_ip_changed, probe_ok,
        ),
    )
    preds = 0
    if probe_ok in (0, 1):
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
    results = {
        r["node"]: r for r in (probe.get("nodes") or []) if r.get("node") in NODE_IDS
    }

    up, down, exit_node = _traffic_rates(mem, by_node)
    conn_counts = _node_conn_counts(state)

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
        for nid in NODE_IDS:
            r = results.get(nid)
            # F6: 停用节点不进遥测/训练/评估样本, 杜绝停用节点被标为故障正例
            if not bool(nodes_cfg.get(nid, True)) or (r and r.get("kind") == "off"):
                continue
            r_cnt, p_cnt = _record_node_sample(
                conn, model, mem, ts=ts, nid=nid, result=r,
                up_bps=up[nid], down_bps=down[nid], conn_count=conn_counts.get(nid),
                is_exit=nid == exit_node, exit_ip_changed=exit_ip_changed,
            )
            rows += r_cnt
            preds += p_cnt

        labels = _backfill_labels(conn, now=ts)
        conn.commit()
        res = {"ts": ts, "rows": rows, "preds": preds, "labels": labels}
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


def _shadow_node_health(
    conn: sqlite3.Connection,
    now: int,
    latest_prob: dict[str, float],
) -> dict[str, dict[str, Any]]:
    """每节点最新遥测健康快照 (供连接场节点健康环绑真实数据)。."""
    rows = conn.execute(
        "SELECT t.node_id, t.ts, t.lat_avg_1m, t.hs_ok_rate_1h, t.hs_fail_streak, t.probe_ok"
        " FROM ai_telemetry t"
        " JOIN (SELECT node_id, MAX(ts) AS mts FROM ai_telemetry"
        "  WHERE ts >= ? GROUP BY node_id) m"
        " ON t.node_id = m.node_id AND t.ts = m.mts",
        (now - 86400,),
    ).fetchall()
    out: dict[str, dict[str, Any]] = {}
    for nid, ts, lat, hs, streak, pok in rows:
        if nid not in NODE_BY_ID:
            continue
        out[nid] = {
            "prob": latest_prob.get(nid),
            "probe_ok": _row_probe_ok(lat, pok),
            "lat_ms": round(lat, 1) if isinstance(lat, (int, float)) else None,
            "hs_ok_rate_1h": round(hs, 3) if isinstance(hs, (int, float)) else None,
            "hs_fail_streak": streak,
            "updated_ts": ts,
        }
    return out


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
    """回填影子指标、F7 展示资格与可选切换建议 (Phase 0 只建议不执行)。."""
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
    prob = out["prob"]
    if out["qualified"] and isinstance(prob, float) and prob > SUGGEST_PROB and out["prob_node"]:
        nodes_cfg = state.get("nodes") or {}
        alts = [
            (p, nid) for nid, p in latest_prob.items()
            if nid != out["prob_node"] and bool(nodes_cfg.get(nid, True))
        ]
        if alts:
            best = min(alts)
            out["suggestion"] = {"node_id": best[1], "name": NODE_BY_ID[best[1]]["name"]}


def shadow_report(days: int = 7, node: str | None = None) -> dict[str, Any]:
    """近 N 天影子预测质量汇总 (GET /api/ai/shadow 数据源, 连接场契约 + F7 门控)。.

    返回形态:
    - prob / prob_node / prob_series_60m / latest_infer_ts: 目标节点最新预测与序列。
    - auc / baseline_auc / qualified / false_alarm / recall / samples / positives / predicted:
      近 `days` 天预测质量与规则基线对比; 仅当样本≥MIN_QUALIFIED_SAMPLES 且
      AUC 严格高于规则基线 (>0.5) 时 qualified=True。
    - suggestion: 仅在 qualified=True 且 prob>0.85 时给最优备选 (F7 降噪硬门禁)。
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
        "auto_policy": {
            "auto_enabled": False,
            "auto_actions": ["switch_node", "refresh_subscription"],
            "auto_min_confidence": 0.88,
            "auto_cooldown_s": 900,
            "whitelist": ["switch_node", "restart_kernel", "refresh_subscription"],
        },
        "state": "攒数据中",
    }
    model = load_model()
    out["model_version"] = model.version if model.ok else "rule-baseline"
    out["fallback_active"] = not model.ok
    state: dict[str, Any] = {}
    with contextlib.suppress(Exception):
        with config.locked():
            state = config.load_state()
        ai_cfg = state.get("ai") or {}
        out["enabled"] = bool(ai_cfg.get("enabled", True))
        out["preferred_node"] = str(ai_cfg.get("preferred_node") or "")
        out["subscription_rev"] = int(ai_cfg.get("subscription_rev") or 0)
        out["auto_policy"] = {
            "auto_enabled": bool(ai_cfg.get("auto_enabled", False)),
            "auto_actions": list(ai_cfg.get("auto_actions") or ["switch_node", "refresh_subscription"]),
            "auto_min_confidence": float(ai_cfg.get("auto_min_confidence") or 0.88),
            "auto_cooldown_s": int(ai_cfg.get("auto_cooldown_s") or 900),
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
            out["traffic_rate_bps"] = _shadow_traffic_rate(conn, now)
            out["recent_decisions"] = conn.execute(
                "SELECT COUNT(*) FROM ai_decision WHERE ts >= ?", (since,),
            ).fetchone()[0]
        finally:
            conn.close()
    except Exception:  # noqa: BLE001 — 库缺失/损坏 → 全零诚实态
        return out
    _shadow_apply_metrics(out, rows, latest_prob, state)
    return out
