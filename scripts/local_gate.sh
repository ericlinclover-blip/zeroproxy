#!/usr/bin/env bash
# ============================================================
#  local_gate.sh —— 本地代码门禁 (对齐 CI lint/python job 的可本地检查项)
#
#  为什么要有它: 2026-12-25 CI run 51684715629 的 lint job 红过一次 —— CI 除
#  ruff 外还跑 mypy, 而本地此前只跑 ruff, devices.py 的类型错误 (9053072 引入,
#  mypy 按首次赋值推断值域) 就这样漏到了线上。以后提交前跑本脚本。
#
#  查什么 (与 CI 逐项对齐):
#    1. ruff check —— 与 lint job 同一条命令 (同路径清单)
#    2. mypy       —— mypy backend/zeroproxy/ (与 lint job 同)
#    3. pytest     —— backend/tests -q -rs (与 python job 同)
#
#  本地与 CI 的已知差异 (本脚本不覆盖, 别在这里等它们):
#    * lockfile 漂移检查 (lint job 的 uv pip compile + diff): 需要 uv 与
#      requirements 改动, 只在依赖变更时才有意义 —— CI 兜底。
#    * 17 个真内核测试 (xray -test / 真 hysteria 进程): 本地默认 skip;
#      解锁方法见 CI python job: ZP_XRAY_BIN / ZP_HYSTERIA2_BIN 指向真二进制。
#    * shellcheck (shell job): 范围 = install/upgrade/uninstall/dev + cgi +
#      router-install.sh + runtime/*.sh, 不含本目录 —— 另一条路。
#    * drill / router / swift: 各自独立的 job。
#    * 本地 .venv 是 Python 3.14, CI 是 3.10/3.12 —— ruff/mypy 版本已对齐
#      (0.17.* / 2.5.*), 解释器差异由 CI 的 matrix 兜底。
#
#  用法:
#    bash scripts/local_gate.sh           # 全量 (~4-5 分钟)
#    QUICK=1 bash scripts/local_gate.sh   # 跳过 pytest (小改后的快速自查)
#
#  退出码: 任何一步非 0 即整体非 0 (set -e), 与 CI 的"红一处即红"一致。
# ============================================================
set -Eeuo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

# 工具解析: 优先仓库 .venv (与日常开发一致), 没有则回退 PATH 上的同名工具。
if [ -x .venv/bin/ruff ]; then
  RUFF=".venv/bin/ruff"; MYPY=".venv/bin/mypy"; PY=".venv/bin/python"
else
  RUFF="ruff"; MYPY="mypy"; PY="python3"
fi

echo "== [1/3] ruff (与 CI lint job 同命令) =="
"$RUFF" check backend/zeroproxy backend/tests \
  scripts/bump_version.py scripts/release.py scripts/sync_versions.py

echo "== [2/3] mypy (与 CI lint job 同) =="
"$MYPY" backend/zeroproxy/

if [ "${QUICK:-0}" = "1" ]; then
  echo "== [3/3] pytest: 跳过 (QUICK=1) =="
else
  echo "== [3/3] pytest (与 CI python job 同; 真内核测试本地 skip, 见头注) =="
  "$PY" -m pytest backend/tests -q -rs
fi

echo "== 本地门禁: 全绿 =="