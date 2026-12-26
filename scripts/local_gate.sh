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
#    * shellcheck/JS/go: 本脚本 [4/6]-[6/6] 已对齐 CI (工具缺失时跳过并明示)。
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

echo "== [1/6] ruff (与 CI lint job 同命令) =="
"$RUFF" check backend/zeroproxy backend/tests \
  scripts/bump_version.py scripts/release.py scripts/sync_versions.py scripts/sign_release.py

echo "== [2/6] mypy (与 CI lint job 同) =="
"$MYPY" backend/zeroproxy/

if [ "${QUICK:-0}" = "1" ]; then
  echo "== [3/6] pytest: 跳过 (QUICK=1) =="
else
  echo "== [3/6] pytest (与 CI python job 同; 真内核测试本地 skip, 见头注) =="
  "$PY" -m pytest backend/tests -q -rs
fi

# Wave3 对齐 CI: shellcheck / JS 语法 / go test / 版本单源 (工具缺失则跳过并明示)
echo "== [4/6] shellcheck (与 CI shell job 同范围) =="
if command -v shellcheck >/dev/null; then
  shellcheck -S warning install.sh upgrade.sh uninstall.sh dev.sh \
    backend/zeroproxy/client/luci/cgi \
    backend/zeroproxy/client/router-install.sh \
    backend/zeroproxy/client/runtime/*.sh \
    scripts/*.sh
else
  echo "shellcheck 未安装, 跳过 (CI shell job 兜底)"
fi

echo "== [5/6] JS 语法 (backend/static + luci + windows/ui, 与 CI router job 同) =="
if command -v node >/dev/null; then
  "$PY" - <<'PYEOF'
import pathlib, subprocess
files = list(pathlib.Path('backend/static').rglob('*.js'))
files += list(pathlib.Path('backend/zeroproxy/client/luci').glob('*.js'))
files += list(pathlib.Path('windows/ui').glob('*.js'))
for path in files:
    source = path.read_text()
    if path.name == 'status.js' and 'luci' in path.parts:
        source = 'function luciModule(view, E) {\n' + source + '\n}'
    subprocess.run(['node', '--input-type=module', '--check'], input=source,
                   text=True, check=True)
print(f"JS syntax OK: {len(files)} files")
PYEOF
else
  echo "node 未安装, 跳过 (CI router job 兜底)"
fi

echo "== [6/6] go test + 版本单源 =="
if command -v go >/dev/null; then
  (cd backend/zeroproxy/client/agent && go test ./...)
else
  echo "go 未安装, 跳过 (CI router job 兜底)"
fi
"$PY" scripts/sync_versions.py --check

echo "== 本地门禁: 全绿 =="