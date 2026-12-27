#!/usr/bin/env python3
"""固定种子、可复现的离线训练: 规则 / 逻辑回归 / 小型 MLP 同台。不访问网络。."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
from pathlib import Path
from typing import Any

FEATURE_NAMES_FALLBACK = [
    "c_delay_p50_1m", "c_delay_p95_5m", "c_delay_p95_15m", "c_fail_rate_5m",
    "c_samples_5m", "c_delay_slope", "s_rtt", "s_jitter", "s_retrans", "s_delivery",
    "probe_ok", "hs_ok_rate_1h", "fail_streak", "mins_since_fail", "baseline_dev",
    "hour_sin", "hour_cos", "proto_udp", "net_wifi", "net_cellular",
    "fresh_client", "fresh_server", "mask_client", "mask_server", "mask_probe",
]


def _load_rows(path: Path) -> list[dict[str, Any]]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def _xy(rows: list[dict[str, Any]], label_key: str) -> tuple[list[list[float]], list[int], list[str]]:
    xs: list[list[float]] = []
    ys: list[int] = []
    incidents: list[str] = []
    names = FEATURE_NAMES_FALLBACK
    for row in rows:
        label = row.get(label_key)
        if label not in (0, 1):
            continue
        if row.get("obs_state") not in ("healthy", "degraded", "failed"):
            continue
        feats = row.get("features") or {}
        mask = row.get("mask") or {}
        vec = []
        for name in names:
            val = feats.get(name)
            m = mask.get(name, 0.0 if val is None else 1.0)
            vec.append(0.0 if val is None or not m else float(val))
        xs.append(vec)
        ys.append(int(label))
        incidents.append(str(row.get("incident_id") or f"row-{row.get('ts')}-{row.get('node_id')}"))
    return xs, ys, incidents


def _standardize(xs: list[list[float]]) -> tuple[list[list[float]], list[float], list[float]]:
    if not xs:
        return [], [], []
    dim = len(xs[0])
    mu = [sum(row[j] for row in xs) / len(xs) for j in range(dim)]
    sd = []
    for j in range(dim):
        var = sum((row[j] - mu[j]) ** 2 for row in xs) / max(len(xs) - 1, 1)
        sd.append(math.sqrt(var) if var > 1e-12 else 1.0)
    zs = [[(row[j] - mu[j]) / sd[j] for j in range(dim)] for row in xs]
    return zs, mu, sd


def train_logreg(xs: list[list[float]], ys: list[int], *, seed: int, epochs: int = 200) -> dict[str, Any]:
    """L2 正则逻辑回归, 纯 Python。."""
    rng = random.Random(seed)
    dim = len(xs[0]) if xs else 0
    w = [rng.uniform(-0.01, 0.01) for _ in range(dim)]
    b = 0.0
    lr = 0.05
    l2 = 0.01
    n = max(len(xs), 1)
    for _ in range(epochs):
        gw = [0.0] * dim
        gb = 0.0
        for x, y in zip(xs, ys, strict=True):
            z = b + sum(wj * xj for wj, xj in zip(w, x, strict=True))
            p = 1.0 / (1.0 + math.exp(-max(-60.0, min(60.0, z))))
            err = p - y
            gb += err
            for j in range(dim):
                gw[j] += err * x[j]
        b -= lr * (gb / n)
        for j in range(dim):
            w[j] -= lr * (gw[j] / n + l2 * w[j])
    return {"kind": "logreg", "w": w, "b": b}


def train_mlp(xs: list[list[float]], ys: list[int], *, seed: int, epochs: int = 80) -> dict[str, Any]:
    """小型单隐层 MLP, 纯 Python, 尺寸保持可在面板推理。."""
    rng = random.Random(seed + 7)
    dim = len(xs[0]) if xs else 0
    hidden = 16
    w1 = [[rng.uniform(-0.05, 0.05) for _ in range(hidden)] for _ in range(dim)]
    b1 = [0.0] * hidden
    w2 = [rng.uniform(-0.05, 0.05) for _ in range(hidden)]
    b2 = 0.0
    lr = 0.03
    n = max(len(xs), 1)
    for _ in range(epochs):
        for x, y in zip(xs, ys, strict=True):
            h = [max(0.0, b1[j] + sum(x[i] * w1[i][j] for i in range(dim))) for j in range(hidden)]
            z = b2 + sum(w2[j] * h[j] for j in range(hidden))
            p = 1.0 / (1.0 + math.exp(-max(-60.0, min(60.0, z))))
            err = (p - y) / n
            for j in range(hidden):
                w2[j] -= lr * err * h[j]
            b2 -= lr * err
            for j in range(hidden):
                if h[j] <= 0:
                    continue
                dh = err * w2[j]
                b1[j] -= lr * dh
                for i in range(dim):
                    w1[i][j] -= lr * dh * x[i]
    return {"kind": "mlp", "w1": w1, "b1": b1, "w2": w2, "b2": b2, "arch": f"{dim}-{hidden}-1"}


def main() -> int:
    """训练并写出模型文件; 样本不足时拒绝发布新权重。."""
    parser = argparse.ArgumentParser(description="Train HealthNet V2 offline")
    parser.add_argument("--data", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--seed", type=int, default=20261228)
    args = parser.parse_args()
    rows = _load_rows(Path(args.data))
    xs, ys, incidents = _xy(rows, "outage_label")
    payload: dict[str, Any] = {
        "seed": args.seed,
        "feature_schema_version": "healthnet-v2.0",
        "samples": len(xs),
        "incidents": len(set(incidents)),
        "published": False,
        "reason": "",
    }
    if len(xs) < 20 or len(set(ys)) < 2:
        payload["reason"] = "标注样本不足或缺少正负例, 不发布新模型"
        Path(args.out).write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(payload["reason"])
        return 0
    zs, mu, sd = _standardize(xs)
    logreg = train_logreg(zs, ys, seed=args.seed)
    mlp = train_mlp(zs, ys, seed=args.seed)
    mlp["heads"] = ["outage_15m"]
    payload.update({
        "mu": mu,
        "sd": sd,
        "logreg": logreg,
        "mlp": mlp,
        "published": False,
        "reason": "训练完成, 须经 evaluate_healthnet.py 事件级留出评估后才能考虑发布",
    })
    dxs, dys, dinc = _xy(rows, "degradation_label")
    if len(dxs) >= 20 and len(set(dys)) >= 2:
        dzs, dmu, dsd = _standardize(dxs)
        payload["degrade_mu"] = dmu
        payload["degrade_sd"] = dsd
        payload["logreg_degrade"] = train_logreg(dzs, dys, seed=args.seed + 1)
        degrade_mlp = train_mlp(dzs, dys, seed=args.seed + 1)
        degrade_mlp["heads"] = ["degradation_5m"]
        payload["mlp_degrade"] = degrade_mlp
        payload["degrade_samples"] = len(dxs)
        payload["degrade_incidents"] = len(set(dinc))
        mlp["heads"] = ["outage_15m", "degradation_5m"]
    raw = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    Path(args.out).write_text(raw, encoding="utf-8")
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    print(f"wrote {args.out} sha256={digest} samples={len(xs)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
