#!/usr/bin/env python3
"""从本机 ai.db 导出脱敏聚合样本和事件标签; 不访问网络。."""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from zeroproxy import ai, ai_observe, config  # noqa: E402


def main() -> int:
    """导出 JSONL 到 stdout 或 --out 文件。."""
    parser = argparse.ArgumentParser(description="Export local AI telemetry dataset")
    parser.add_argument("--home", default=os.environ.get("ZP_HOME", str(ROOT / "data")))
    parser.add_argument("--out", default="-")
    args = parser.parse_args()
    os.environ["ZP_HOME"] = args.home
    db = Path(config.paths()["ai_db"])
    if not db.is_file():
        print(f"ai.db 不存在: {db}", file=sys.stderr)
        return 2
    conn = ai._connect()  # noqa: SLF001
    try:
        rows = ai_observe.export_rows(conn)
    finally:
        conn.close()
    payload = ai_observe.dumps_export(rows)
    if args.out == "-":
        sys.stdout.write(payload)
    else:
        Path(args.out).write_text(payload, encoding="utf-8")
        print(f"exported {len(rows)} rows -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
