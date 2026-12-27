#!/usr/bin/env python3
"""规则 / 逻辑回归 / MLP 同表比较, 按事件分组输出错误案例。不访问网络。."""
from __future__ import annotations

import argparse
import json
import math
from collections import defaultdict
from pathlib import Path
from typing import Any


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _sigmoid(z: float) -> float:
    return 1.0 / (1.0 + math.exp(-max(-60.0, min(60.0, z))))


def _predict_logreg(model: dict[str, Any], x: list[float]) -> float:
    z = float(model["b"]) + sum(w * v for w, v in zip(model["w"], x, strict=True))
    return _sigmoid(z)


def _predict_mlp(model: dict[str, Any], x: list[float]) -> float:
    hidden = [
        max(0.0, model["b1"][j] + sum(x[i] * model["w1"][i][j] for i in range(len(x))))
        for j in range(len(model["b1"]))
    ]
    z = float(model["b2"]) + sum(model["w2"][j] * hidden[j] for j in range(len(hidden)))
    return _sigmoid(z)


def _rule_prob(row: dict[str, Any]) -> float:
    state = row.get("obs_state")
    if state == "failed":
        return 0.92
    if state == "degraded":
        return 0.70
    return 0.08


def _auc(pairs: list[tuple[float, int]]) -> float | None:
    pos = [p for p, y in pairs if y == 1]
    neg = [p for p, y in pairs if y == 0]
    if not pos or not neg:
        return None
    ranked = sorted(pairs, key=lambda item: item[0])
    rank_sum = 0.0
    i = 0
    while i < len(ranked):
        j = i + 1
        while j < len(ranked) and ranked[j][0] == ranked[i][0]:
            j += 1
        avg = (i + 1 + j) * 0.5
        rank_sum += avg * sum(1 for k in range(i, j) if ranked[k][1] == 1)
        i = j
    n_pos = len(pos)
    n_neg = len(neg)
    return (rank_sum - n_pos * (n_pos + 1) * 0.5) / (n_pos * n_neg)


def _brier(pairs: list[tuple[float, int]]) -> float | None:
    if not pairs:
        return None
    return sum((p - y) ** 2 for p, y in pairs) / len(pairs)


def _pr_auc(pairs: list[tuple[float, int]]) -> float | None:
    pos = sum(1 for _, y in pairs if y == 1)
    if not pairs or pos == 0:
        return None
    ranked = sorted(pairs, key=lambda item: item[0], reverse=True)
    tp = 0
    fp = 0
    prev_recall = 0.0
    auc = 0.0
    for _, label in ranked:
        if label == 1:
            tp += 1
        else:
            fp += 1
        recall = tp / pos
        precision = tp / (tp + fp)
        auc += precision * (recall - prev_recall)
        prev_recall = recall
    return auc


def _reliability_bins(pairs: list[tuple[float, int]], bins: int = 10) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for i in range(bins):
        lo = i / bins
        hi = (i + 1) / bins
        bucket = [
            (p, y) for p, y in pairs
            if p >= lo and (p < hi or (i == bins - 1 and p <= hi))
        ]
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


def _standardize_row(row: dict[str, Any], names: list[str], mu: list[float], sd: list[float]) -> list[float]:
    feats = row.get("features") or {}
    mask = row.get("mask") or {}
    vec = []
    for i, name in enumerate(names):
        val = feats.get(name)
        m = mask.get(name, 0.0 if val is None else 1.0)
        raw = 0.0 if val is None or not m else float(val)
        vec.append((raw - mu[i]) / sd[i])
    return vec


def _event_pairs(
    rows: list[dict[str, Any]],
    probs: list[float],
    label_key: str,
) -> list[tuple[float, int, str]]:
    grouped: dict[str, list[tuple[float, int]]] = defaultdict(list)
    for row, prob in zip(rows, probs, strict=True):
        key = str(row.get("incident_id") or f"solo-{row.get('ts')}-{row.get('node_id')}")
        grouped[key].append((prob, int(row[label_key])))
    events: list[tuple[float, int, str]] = []
    for key, items in grouped.items():
        events.append((max(p for p, _ in items), 1 if any(y == 1 for _, y in items) else 0, key))
    return events


def _lead_time_s(rows: list[dict[str, Any]], probs: list[float], threshold: float = 0.5) -> float | None:
    by_inc: dict[str, list[tuple[int, float, int]]] = defaultdict(list)
    for row, prob in zip(rows, probs, strict=True):
        key = str(row.get("incident_id") or "")
        if not key or row.get("outage_label") not in (0, 1):
            continue
        by_inc[key].append((int(row["ts"]), prob, int(row["outage_label"])))
    leads: list[float] = []
    for items in by_inc.values():
        items.sort()
        first_pos = next((ts for ts, _, y in items if y == 1), None)
        first_alert = next((ts for ts, p, _ in items if p >= threshold), None)
        if first_pos is None or first_alert is None:
            continue
        leads.append(float(first_pos - first_alert))
    if not leads:
        return None
    return sum(leads) / len(leads)


def _score_block(pairs: list[tuple[float, int]]) -> dict[str, Any]:
    labels = [y for _, y in pairs]
    preds = [1 if p >= 0.5 else 0 for p, _ in pairs]
    tp = sum(1 for y, hat in zip(labels, preds, strict=True) if y == 1 and hat == 1)
    fp = sum(1 for y, hat in zip(labels, preds, strict=True) if y == 0 and hat == 1)
    pos = sum(1 for y in labels if y == 1)
    return {
        "auc": _auc(pairs),
        "pr_auc": _pr_auc(pairs),
        "brier": _brier(pairs),
        "recall": (tp / pos) if pos else None,
        "false_alarm_events": fp,
        "n": len(pairs),
        "reliability_bins": _reliability_bins(pairs),
    }


def main() -> int:
    """按时间前推、事件分组评估; 相邻分钟不得拆到训练/验证两边。."""
    parser = argparse.ArgumentParser(description="Evaluate HealthNet V2")
    parser.add_argument("--data", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    all_rows = _load_jsonl(Path(args.data))
    rows = [r for r in all_rows if r.get("outage_label") in (0, 1)]
    model = json.loads(Path(args.model).read_text(encoding="utf-8"))
    names = [
        "c_delay_p50_1m", "c_delay_p95_5m", "c_delay_p95_15m", "c_fail_rate_5m",
        "c_samples_5m", "c_delay_slope", "s_rtt", "s_jitter", "s_retrans", "s_delivery",
        "probe_ok", "hs_ok_rate_1h", "fail_streak", "mins_since_fail", "baseline_dev",
        "hour_sin", "hour_cos", "proto_udp", "net_wifi", "net_cellular",
        "fresh_client", "fresh_server", "mask_client", "mask_server", "mask_probe",
    ]
    unknown_n = sum(1 for r in all_rows if r.get("obs_state") in ("unknown", "disabled"))
    incidents: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        incidents[str(row.get("incident_id") or f"solo-{row.get('ts')}-{row.get('node_id')}")].append(row)
    ordered = sorted(incidents.items(), key=lambda item: min(int(r["ts"]) for r in item[1]))
    cut = max(1, int(len(ordered) * 0.7)) if ordered else 0
    holdout = [row for _, group in ordered[cut:] for row in group]
    span_s = 0
    if all_rows:
        span_s = max(int(r["ts"]) for r in all_rows) - min(int(r["ts"]) for r in all_rows)
    report: dict[str, Any] = {
        "holdout_incidents": max(len(ordered) - cut, 0),
        "holdout_rows": len(holdout),
        "unknown_coverage": (unknown_n / len(all_rows)) if all_rows else None,
        "span_days": round(span_s / 86400, 3),
        "models": {},
        "by_protocol": {},
        "errors": [],
        "model_gate_passed": False,
        "notes": [
            "AUC 只作辅助指标",
            "样本量不足时停留影子模式",
            "本地评估不能替代 10 个独立部署实例",
            "验证集不足 14 天时不通过模型门",
        ],
    }
    if not holdout:
        report["notes"].append("留出集为空, 不发布新模型")
        Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print("holdout empty")
        return 0

    def score(name: str, probs: list[float]) -> None:
        event_pairs = [(p, y) for p, y, _ in _event_pairs(holdout, probs, "outage_label")]
        report["models"][name] = _score_block(event_pairs)
        report["models"][name]["lead_time_s"] = _lead_time_s(holdout, probs)
        proto_map: dict[str, list[tuple[float, int]]] = defaultdict(list)
        for row, prob in zip(holdout, probs, strict=True):
            proto_map[str(row.get("protocol") or "unknown")].append((prob, int(row["outage_label"])))
        report["by_protocol"][name] = {
            proto: {"auc": _auc(pairs), "n": len(pairs)} for proto, pairs in proto_map.items()
        }

    rule_probs = [_rule_prob(r) for r in holdout]
    score("rule", rule_probs)
    mu = model.get("mu") or [0.0] * len(names)
    sd = model.get("sd") or [1.0] * len(names)
    if model.get("logreg"):
        score("logreg", [_predict_logreg(model["logreg"], _standardize_row(r, names, mu, sd)) for r in holdout])
    if model.get("mlp"):
        mlp_probs = [_predict_mlp(model["mlp"], _standardize_row(r, names, mu, sd)) for r in holdout]
        score("mlp", mlp_probs)
        for row, prob in zip(holdout, mlp_probs, strict=True):
            pred = 1 if prob >= 0.5 else 0
            if pred != int(row["outage_label"]):
                report["errors"].append({
                    "ts": row.get("ts"),
                    "node_id": row.get("node_id"),
                    "incident_id": row.get("incident_id"),
                    "label": row.get("outage_label"),
                    "prob": round(prob, 4),
                    "obs_state": row.get("obs_state"),
                    "head": "outage_15m",
                })
    deg_rows = [r for r in holdout if r.get("degradation_label") in (0, 1)]
    if deg_rows:
        report["degradation"] = {}
        rule_deg = [_rule_prob(r) for r in deg_rows]
        report["degradation"]["rule"] = _score_block(
            [(p, y) for p, y, _ in _event_pairs(deg_rows, rule_deg, "degradation_label")],
        )
        dmu = model.get("degrade_mu") or mu
        dsd = model.get("degrade_sd") or sd
        if model.get("logreg_degrade"):
            deg_probs = [
                _predict_logreg(model["logreg_degrade"], _standardize_row(r, names, dmu, dsd))
                for r in deg_rows
            ]
            report["degradation"]["logreg"] = _score_block(
                [(p, y) for p, y, _ in _event_pairs(deg_rows, deg_probs, "degradation_label")],
            )
        if model.get("mlp_degrade"):
            deg_probs = [
                _predict_mlp(model["mlp_degrade"], _standardize_row(r, names, dmu, dsd))
                for r in deg_rows
            ]
            report["degradation"]["mlp"] = _score_block(
                [(p, y) for p, y, _ in _event_pairs(deg_rows, deg_probs, "degradation_label")],
            )
    rule_pr = (report["models"].get("rule") or {}).get("pr_auc")
    mlp_pr = (report["models"].get("mlp") or {}).get("pr_auc")
    if isinstance(rule_pr, float) and isinstance(mlp_pr, float):
        report["mlp_minus_rule_pr_auc"] = round(mlp_pr - rule_pr, 4)
    Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: {kk: vv for kk, vv in v.items() if kk != "reliability_bins"} for k, v in report["models"].items()}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
