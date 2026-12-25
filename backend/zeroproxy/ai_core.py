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
        """row: ai_telemetry 一行 dict -> 特征向量（与训练管线严格一致）。"""
        lat = row.get("lat_avg_1m") or 0.0
        jit = row.get("lat_jitter_1m") or 0.0
        hs = row.get("hs_ok_rate_1h")
        hs = 1.0 if hs is None else hs
        base = row.get("lat_base") or max(lat, 1.0)
        ts = row.get("ts") or 0
        hour = (ts // 60 % 1440) / 1440 * 2 * math.pi
        return [lat / 500, jit / 100, hs, lat / max(base, 1) / 4,
                math.sin(hour), math.cos(hour), min(lat / 100, 5) / 5, 1 - hs]

    def predict(self, row):
        """返回故障概率 0-1；模型不可用返回 None。"""
        if not self.ok:
            return None
        x = [(v - m) / s for v, m, s in zip(self.features(row), self.mu, self.sd)]
        W1, b1, W2, b2, W3, b3 = self.layers
        h1 = [max(0.0, sum(x[i] * W1[i][j] for i in range(len(x))) + b1[j])
              for j in range(len(b1))]
        h2 = [max(0.0, sum(h1[i] * W2[i][j] for i in range(len(h1))) + b2[j])
              for j in range(len(b2))]
        z = sum(h2[i] * W3[i][0] for i in range(len(h2))) + b3[0]
        return 1.0 / (1.0 + math.exp(-z))

def shadow_metrics(pairs):
    """pairs: [(prob, label)] label 已回填部分 -> AUC/误报率/召回率。"""
    pairs = [(p, y) for p, y in pairs if p is not None and y is not None]
    if not pairs:
        return {"samples": 0, "state": "攒数据中"}
    pos = [p for p, y in pairs if y == 1]
    neg = [p for p, y in pairs if y == 0]
    auc = None
    if pos and neg:
        wins = sum(1 for a in pos for b in neg if a > b) + \
               0.5 * sum(1 for a in pos for b in neg if a == b)
        auc = wins / (len(pos) * len(neg))
    th = 0.85
    tp = sum(1 for p in pos if p > th); fp = sum(1 for p in neg if p > th)
    return {"samples": len(pairs), "positives": len(pos), "auc": auc,
            "recall_at_0.85": tp / len(pos) if pos else None,
            "false_alarm_at_0.85": fp / len(neg) if neg else None}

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
