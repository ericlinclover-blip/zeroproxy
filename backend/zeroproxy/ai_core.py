"""ZeroProxy AI 小核心 · 面板侧推理模块（春丽亲自操刀，2026-12-26）。
设计纪律：纯标准库（面板零新依赖）；权重缺失/损坏静默禁用；只预测不执行（影子模式）。
小太集成方式：把本文件放 backend/zeroproxy/ai_core.py，巡检每分钟调 predict() 写 ai_prediction。"""
import json
import math
import os

class HealthNet:
    def __init__(self, weights_path):
        self.ok = False
        try:
            with open(weights_path, encoding="utf-8") as f:
                w = json.load(f)
            self.mu, self.sd, self.layers = w["mu"], w["sd"], w["layers"]
            self.version = w.get("version", "unknown")
            self.ok = True
        except Exception:
            self.ok = False  # 静默禁用，回退规则，绝不影响主流程

    @staticmethod
    def features(row):
        """row: ai_telemetry 一行 dict -> 特征向量（缺失不再填 0 / 1.0 假健康值）。"""
        raw_lat = row.get("lat_avg_1m")
        raw_jit = row.get("lat_jitter_1m")
        raw_hs = row.get("hs_ok_rate_1h")
        probe_ok = row.get("probe_ok")
        failed = (probe_ok is False or probe_ok == 0) or (probe_ok is None and raw_lat is None)
        base = row.get("lat_base")
        if failed:
            base_v = float(base) if base is not None and base > 0 else 100.0
            lat = max(base_v * 4.0, 500.0) if raw_lat is None else float(raw_lat)
            jit = 100.0 if raw_jit is None else float(raw_jit)
            hs = 0.0 if raw_hs is None else min(float(raw_hs), 0.5)
        else:
            base_v = float(base) if base is not None and base > 0 else (
                float(raw_lat) if raw_lat is not None and raw_lat > 0 else 107.3
            )
            lat = base_v if raw_lat is None else float(raw_lat)
            jit = 8.9 if raw_jit is None else float(raw_jit)
            hs = 0.5 if raw_hs is None else float(raw_hs)
        ts = row.get("ts") or 0
        hour = (ts // 60 % 1440) / 1440 * 2 * math.pi
        return [lat / 500, jit / 100, hs, lat / max(base_v, 1.0) / 4,
                math.sin(hour), math.cos(hour), min(lat / 100, 5) / 5, 1 - hs]

    def _logit(self, x) -> float:
        W1, b1, W2, b2, W3, b3 = self.layers
        h1 = [max(0.0, sum(x[i] * W1[i][j] for i in range(len(x))) + b1[j])
              for j in range(len(b1))]
        h2 = [max(0.0, sum(h1[i] * W2[i][j] for i in range(len(h1))) + b2[j])
              for j in range(len(b2))]
        return sum(h2[i] * W3[i][0] for i in range(len(h2))) + b3[0]

    def predict(self, row):
        """返回故障概率 0-1；模型不可用返回 None。"""
        if not self.ok:
            return None
        x = [(v - m) / s for v, m, s in zip(self.features(row), self.mu, self.sd)]
        z = max(-60.0, min(60.0, self._logit(x)))
        return 1.0 / (1.0 + math.exp(-z))

    def explain(self, row):
        """基于真实权重的特征消融归因 -> 连接场特征贡献条数据源（零假数）。"""
        if not self.ok:
            return []
        x = [(v - m) / s for v, m, s in zip(self.features(row), self.mu, self.sd)]
        z0 = self._logit(x)
        groups = [
            ("latency", "延迟水平", (0, 6)),
            ("handshake", "握手率", (2, 7)),
            ("jitter", "延迟抖动", (1,)),
            ("baseline", "基线偏离", (3,)),
            ("schedule", "时段节律", (4, 5)),
        ]
        deltas = []
        for key, label, idxs in groups:
            ablated = list(x)
            for idx in idxs:
                ablated[idx] = 0.0
            delta = z0 - self._logit(ablated)
            deltas.append((key, label, delta))
        total = sum(abs(d) for _, _, d in deltas) or 1.0
        eps = 0.05
        out = []
        for key, label, delta in deltas:
            direction = "risk" if delta > eps else ("safe" if delta < -eps else "neutral")
            out.append({
                "key": key,
                "label": label,
                "impact": round(abs(delta) / total, 3),
                "delta": round(delta, 4),
                "direction": direction,
            })
        out.sort(key=lambda item: item["impact"], reverse=True)
        return out


def rule_baseline_prob(row):
    """确定性规则基线（连续失败 / 1h 握手率 / 延迟突刺），用于与 MLP 同台比 AUC。"""
    raw_lat = row.get("lat_avg_1m")
    raw_hs = row.get("hs_ok_rate_1h")
    probe_ok = row.get("probe_ok")
    streak = row.get("hs_fail_streak") or 0
    failed = (probe_ok is False or probe_ok == 0) or (probe_ok is None and raw_lat is None)
    streak_score = min(max(int(streak), 0) / 3.0, 1.0)
    hs_score = (1.0 - float(raw_hs)) if raw_hs is not None else (0.5 if failed else 0.0)
    cur_score = 0.45 if failed else 0.0
    spike = 0.0
    base = row.get("lat_base")
    if not failed and raw_lat is not None and base is not None and base > 0:
        spike = min(max((float(raw_lat) / float(base) - 1.5) / 3.0, 0.0), 0.3)
    return max(0.0, min(1.0, max(streak_score, hs_score, cur_score) + spike * 0.5))

def shadow_metrics(pairs):
    """pairs: [(prob, label)] label 已回填部分 -> AUC/误报率/召回率 (P1-08/PERF-1: O(M log M) 排序秩和法)。"""
    pairs = [(float(p), y) for p, y in pairs if p is not None and y is not None]
    if not pairs:
        return {"samples": 0, "state": "攒数据中"}
    pos = [p for p, y in pairs if y == 1]
    neg = [p for p, y in pairs if y == 0]
    auc = None
    if pos and neg:
        # 标准 Mann-Whitney U 排序秩和法: 相同概率取平均秩 (1-based), 与全笛卡尔积数学等价
        ranked = sorted(((p, y) for p, y in pairs if y in (0, 1)), key=lambda item: item[0])
        n_pos = len(pos)
        n_neg = len(neg)
        rank_sum_pos = 0.0
        i = 0
        m = len(ranked)
        while i < m:
            j = i + 1
            p_i = ranked[i][0]
            while j < m and ranked[j][0] == p_i:
                j += 1
            avg_rank = (i + 1 + j) * 0.5
            pos_in_tie = sum(1 for k in range(i, j) if ranked[k][1] == 1)
            rank_sum_pos += pos_in_tie * avg_rank
            i = j
        auc = (rank_sum_pos - n_pos * (n_pos + 1) * 0.5) / (n_pos * n_neg)
    th = 0.85
    tp = sum(1 for p in pos if p > th); fp = sum(1 for p in neg if p > th)
    return {"samples": len(pairs), "positives": len(pos), "auc": auc,
            "recall_at_0.85": tp / len(pos) if pos else None,
            "false_alarm_at_0.85": fp / len(neg) if neg else None}


def brier_score(pairs):
    """pairs: [(prob, label)] -> Brier score; 空样本返回 None。."""
    pairs = [(float(p), int(y)) for p, y in pairs if p is not None and y is not None]
    if not pairs:
        return None
    return sum((p - y) ** 2 for p, y in pairs) / len(pairs)


def reliability_bins(pairs, bins=10):
    """可靠性分桶: 报 p 的事件是否大约以频率 p 发生。."""
    pairs = [(float(p), int(y)) for p, y in pairs if p is not None and y is not None]
    if not pairs:
        return []
    out = []
    for i in range(bins):
        lo = i / bins
        hi = (i + 1) / bins
        bucket = [(p, y) for p, y in pairs if (p >= lo and (p < hi or (i == bins - 1 and p <= hi)))]
        if not bucket:
            out.append({"lo": lo, "hi": hi, "n": 0, "mean_prob": None, "mean_label": None})
            continue
        out.append({
            "lo": lo,
            "hi": hi,
            "n": len(bucket),
            "mean_prob": sum(p for p, _ in bucket) / len(bucket),
            "mean_label": sum(y for _, y in bucket) / len(bucket),
        })
    return out


if __name__ == "__main__":
    here = os.path.dirname(os.path.abspath(__file__))
    net = HealthNet(os.path.join(here, "healthnet-weights.json"))
    print("模型加载:", net.ok, net.version if net.ok else "")
    healthy = {"ts": 1766700000, "lat_avg_1m": 80, "lat_jitter_1m": 6,
               "hs_ok_rate_1h": 0.99, "lat_base": 80}
    dying = {"ts": 1766700000, "lat_avg_1m": 320, "lat_jitter_1m": 65,
             "hs_ok_rate_1h": 0.45, "lat_base": 80}
    print("健康节点故障概率:", round(net.predict(healthy), 4))
    print("濒危节点故障概率:", round(net.predict(dying), 4))
    print("权重缺失时:", HealthNet("/nonexistent.json").predict(healthy))
    print("影子评估示例:", shadow_metrics([(0.9, 1), (0.1, 0), (0.8, 1), (0.2, 0)]))
