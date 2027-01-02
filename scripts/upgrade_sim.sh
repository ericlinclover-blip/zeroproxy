#!/usr/bin/env bash
# ============================================================
#  一键升级 (upgrade.sh) 的可回归验证 —— 不需要 Linux / systemd / root。
#
#  做法: 先造一台"已部署的假机器" ($SIM/opt/zeroproxy):
#          * 旧代码 (git HEAD, 即升级前的版本) + 真实的 state.json (跑一次面板 setup 生成);
#          * 配置故意打回 install.sh 的占位状态 —— 复刻"服务全绿但节点全不通"的现场。
#        再用桩二进制顶掉本机没有的东西:
#          id        → 返回 0 (脚本要求 root)
#          systemctl → 直接成功 (本机没有 systemd)
#          curl      → fetch_tarball 时把"新代码 tarball"复制到 -o 指定的文件,
#                      探测 127.0.0.1:9900/api/info 时直接成功
#        然后跑**真实的 upgrade.sh**, 检查两条路径:
#          正常升级: 新代码就位 / state.json 密钥与节点配置原样保留 /
#                    配置按 state.json 重新落地 (占位配置被覆盖) / update.json = success
#          下载失败: 非 0 退出 / 代码回滚到升级前版本 / update.json = failed / 现有部署没被破坏
#
#  用法:
#      bash scripts/upgrade_sim.sh                # 默认用 .venv/bin/python
#      ZP_PYTHON=python3 bash scripts/upgrade_sim.sh
# ============================================================
set -Eeuo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON="${ZP_PYTHON:-$ROOT/.venv/bin/python}"
SIM="$(mktemp -d "${TMPDIR:-/tmp}/zp-upgrade-sim.XXXXXX")"
HOME_DIR="$SIM/opt/zeroproxy"
BIN_DIR="$SIM/bin"
FAILURES=0

ok()      { printf '  \033[1;32m✓\033[0m %s\n' "$1"; }
bad()     { printf '  \033[1;31m✗\033[0m %s\n' "$1"; FAILURES=$((FAILURES + 1)); }
section() { printf '\n\033[1;34m%s\033[0m\n' "$1"; }

trap 'rm -rf "$SIM"' EXIT

[ -x "$PYTHON" ] || PYTHON="$(command -v python3 || true)"
[ -n "$PYTHON" ] || { echo "找不到可用的 python3 (可用 ZP_PYTHON 指定)"; exit 2; }
"$PYTHON" -c 'import fastapi, yaml, cryptography' 2>/dev/null || {
  echo "缺少面板依赖 (fastapi / pyyaml / cryptography), 请用项目 venv: ZP_PYTHON=$ROOT/.venv/bin/python"
  exit 2
}

mkdir -p "$HOME_DIR"/{data,xray,hysteria,nginx,www,certs,geo,panel} "$BIN_DIR" "$SIM/systemd-units"

# ---------- 1. 旧代码 (git HEAD = 升级前的版本) ----------
section "[1] 造机器: 旧代码 + 真实 state.json"
OLD_SRC="$SIM/oldsrc"
mkdir -p "$OLD_SRC"
git -C "$ROOT" archive HEAD backend | tar -x -C "$OLD_SRC"
mkdir -p "$HOME_DIR/zeroproxy" "$HOME_DIR/static"
cp -R "$OLD_SRC/backend/zeroproxy/." "$HOME_DIR/zeroproxy/"
cp -R "$OLD_SRC/backend/static/." "$HOME_DIR/static/"
cp "$OLD_SRC/backend/requirements.txt" "$HOME_DIR/requirements.txt"
# 线上机器上 upgrade.sh 是装在 ZP_HOME 里、就地从那儿被拉起来的 —— 演练必须照做,
# 否则测不出「脚本在运行中把自己覆盖掉」这类只在真机上炸的坑 (v2.3.11 就是这么炸的)
git -C "$ROOT" show HEAD:upgrade.sh > "$HOME_DIR/upgrade.sh"
chmod +x "$HOME_DIR/upgrade.sh"
[ "$(git -C "$ROOT" show HEAD:uninstall.sh 2>/dev/null | head -c 2)" = "#!" ] \
  && git -C "$ROOT" show HEAD:uninstall.sh > "$HOME_DIR/uninstall.sh" || true
# 假机器也要有 venv: 优先直接借用项目 venv (依赖齐全); 否则造一个假的 venv/bin。
# 借用时必须确认**里面真的有 pip** —— 本仓库的 .venv 就是没装 pip 的 (用 uv 之类
# 创建的), 直接链过来会让「同步 Python 依赖」以 127 失败, 整场演练从第二步就跑偏,
# 报出一堆与升级逻辑无关的红 (踩过)。
if [ -x "$ROOT/.venv/bin/pip" ]; then
  ln -s "$ROOT/.venv" "$HOME_DIR/venv"
else
  mkdir -p "$HOME_DIR/venv/bin"
  printf '#!/bin/sh\nexit 0\n' > "$HOME_DIR/venv/bin/pip"
  # python 用一层 wrapper 而不是符号链接: 直接链到 venv 里的 python, CPython 会顺着
  # 符号链接解析回**系统**解释器, 于是 import cryptography 直接失败 (整场演练都变成
  # "命令执行失败", 与升级逻辑无关的红)。wrapper 里 exec 的是 venv 里那条真实路径。
  printf '#!/bin/sh\nexec "%s" "$@"\n' "$PYTHON" > "$HOME_DIR/venv/bin/python"
  chmod +x "$HOME_DIR/venv/bin/pip" "$HOME_DIR/venv/bin/python"
fi
echo "    升级前版本: v$(sed -n 's/^__version__ *= *"\([^"]*\)".*/\1/p' "$HOME_DIR/zeroproxy/__init__.py")"

# ---------- 2. 真实 state.json (用当前代码跑一次面板 setup) ----------
ZP_HOME="$HOME_DIR" ZP_SIM_ROOT="$ROOT" "$PYTHON" - <<'PY'
import os
import sys
from pathlib import Path

ROOT = Path(os.environ["ZP_SIM_ROOT"])
sys.path.insert(0, str(ROOT / "backend"))
os.environ["ZP_STATIC"] = str(ROOT / "backend" / "static")
os.environ.setdefault("ZP_PORT", "8899")
os.environ.setdefault("ZP_BIND_PORT", "9900")
os.environ.setdefault("ZP_GEODATA_AUTO", "0")

from fastapi.testclient import TestClient  # noqa: E402

from zeroproxy import config  # noqa: E402
from zeroproxy.main import create_app  # noqa: E402

config.write_bootstrap_token("sim-token")
with TestClient(create_app()) as client:
    resp = client.post(
        "/api/setup",
        json={"domain": "proxy.example.com", "username": "admin", "password": "s3cretpass-2026", "token": "sim-token"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["ok"] is True, resp.text
print("    state.json 已生成 (setup 全绿)")
PY

# 复刻线上现场: 配置被打回占位状态 (xray 无入站 / hysteria 用 changeme)
cat > "$HOME_DIR/xray/config.json" <<'JSON'
{"log": {"loglevel": "warning"}, "inbounds": [], "outbounds": [{"protocol": "freedom"}]}
JSON
cat > "$HOME_DIR/hysteria/config.yaml" <<'YAML'
# 占位配置, 面板完成部署后会被自动覆盖
listen: "127.0.0.1:30001"
auth:
  type: password
  password: "changeme"
YAML
cp "$HOME_DIR/data/state.json" "$SIM/state-before.json"
INBOUNDS_BEFORE="$(grep -c '"tag"' "$HOME_DIR/xray/config.json" || true)"
echo "    占位状态: xray 入站 $INBOUNDS_BEFORE 个, hysteria 口令 changeme"

# ---------- 3. "远端新代码" tarball (当前工作区) ----------
NEW_SRC="$SIM/newsrc/zeroproxy-main"
mkdir -p "$NEW_SRC"
cp -R "$ROOT/backend" "$ROOT/systemd" "$NEW_SRC/"
cp "$ROOT/upgrade.sh" "$ROOT/install.sh" "$NEW_SRC/"
[ -f "$ROOT/dev.sh" ] && cp "$ROOT/dev.sh" "$NEW_SRC/"
[ -f "$ROOT/uninstall.sh" ] && cp "$ROOT/uninstall.sh" "$NEW_SRC/"
rm -rf "$NEW_SRC/backend/zeroproxy/__pycache__" "$NEW_SRC/backend/zeroproxy"/*/__pycache__
# 保真 codeload 语义: tarball 只含 git 索引里的文件。制品出 git 之后 (方案 A),
# dist/ 只剩 SHA256SUMS —— 演练 tarball 必须同形, 否则与真实升级路径走样
# (真 tarball 没有 .gz, 演练却有), 「升级后面板惰性拉取制品」就永远测不到。
DIST_REL="backend/zeroproxy/client/agent/dist"
TRACKED_DIST="$(git -C "$ROOT" ls-files -- "$DIST_REL" 2>/dev/null || true)"
while IFS= read -r f; do
  rel="${f#"$NEW_SRC"/}"
  case $'\n'"$TRACKED_DIST"$'\n' in
    *$'\n'"$rel"$'\n'*) ;;
    *) rm -f "$f" ;;
  esac
done < <(find "$NEW_SRC/$DIST_REL" -type f 2>/dev/null)
# 发布清单: 由仓库脚本按同一份"待发代码树"生成, 并放进 tarball。
# upgrade.sh 会再从原始 raw 地址取一份 (演练里由桩 curl 提供) 做交叉比对 + 逐文件校验。
# 先在演练沙箱生成临时 Ed25519 测试钥匙对, 把公钥注入沙箱的 release_signing.py (绝不碰仓库),
# 再算 SHA256SUMS 并用该临时私钥签出 new.manifest.json。
"$PYTHON" - "$SIM/sim-key.pem" "$HOME_DIR/zeroproxy/release_signing.py" "$NEW_SRC/backend/zeroproxy/release_signing.py" <<'PY'
import base64, re, sys
from pathlib import Path
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

key_out, installed_rs, new_rs = sys.argv[1:4]
private = Ed25519PrivateKey.generate()
pem = private.private_bytes(
    serialization.Encoding.PEM,
    serialization.PrivateFormat.PKCS8,
    serialization.NoEncryption(),
)
Path(key_out).write_bytes(pem)
pub_b64 = base64.b64encode(
    private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
).decode()
snippet = f'\n    "sim-ephemeral-key": {{"public_key_b64": "{pub_b64}", "valid_from": 0, "valid_until": None, "revoked": False}},\n'
for target in (installed_rs, new_rs):
    p = Path(target)
    if p.is_file():
        txt = p.read_text(encoding="utf-8")
        txt = re.sub(r'(TRUSTED_KEYS:\s*dict\[str,\s*dict\]\s*=\s*\{)', r'\1' + snippet, txt, count=1)
        p.write_text(txt, encoding="utf-8")
PY
bash "$ROOT/scripts/gen_sha256sums.sh" "$NEW_SRC" "$SIM/new.SHA256SUMS" >/dev/null
cp "$SIM/new.SHA256SUMS" "$NEW_SRC/SHA256SUMS"
"$PYTHON" - "$SIM/sim-key.pem" "$SIM/new.SHA256SUMS" "$SIM/new.manifest.json" "$NEW_SRC/backend/zeroproxy/__init__.py" <<'PY'
import base64, hashlib, json, re, sys, time
from pathlib import Path
from cryptography.hazmat.primitives import serialization

key_path, sums_path, manifest_out, source_init = sys.argv[1:5]
private = serialization.load_pem_private_key(Path(key_path).read_bytes(), password=None)
raw = Path(sums_path).read_bytes()
version_match = re.search(r'^__version__ *= *"([^"]+)"', Path(source_init).read_text(encoding="utf-8"), re.MULTILINE)
if not version_match:
    raise SystemExit(f"无法从 {source_init} 读取面板版本")
version = version_match.group(1)
manifest = {
    "version": version,
    "tag": f"v{version}",
    "issued_at": int(time.time()),
    "key_id": "sim-ephemeral-key",
    "assets": {"SHA256SUMS": {"sha256": hashlib.sha256(raw).hexdigest(), "size": len(raw)}},
}
body = json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
manifest["signature"] = base64.b64encode(private.sign(body)).decode()
Path(manifest_out).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
Path(key_path).unlink(missing_ok=True)
PY
# 故意改坏一行 —— 用来演练"清单对不上 → 中止并回滚"
"$PYTHON" - "$SIM/new.SHA256SUMS" "$SIM/bad.SHA256SUMS" <<'PY'
import sys

lines = open(sys.argv[1], encoding="utf-8").read().splitlines()
first = lines[0]
hash_, path = first.split("  ", 1)
bad = ("1" if hash_[0] != "1" else "0") + hash_[1:]
lines[0] = f"{bad}  {path}"
open(sys.argv[2], "w", encoding="utf-8").write("\n".join(lines) + "\n")
PY
tar -czf "$SIM/new.tar.gz" -C "$SIM/newsrc" zeroproxy-main

# ---------- 4. 桩二进制 ----------
# 终端快捷命令要装进沙箱的 bin 目录, 别动真机的 /usr/local/bin (演练假扮 root,
# 真去写就写进去了)
export ZP_BIN_DIR="$BIN_DIR"
cat > "$BIN_DIR/id" <<'SH'
#!/bin/sh
[ "${1:-}" = "-u" ] && { echo 0; exit 0; }
exec /usr/bin/id "$@"
SH
cat > "$BIN_DIR/systemctl" <<'SH'
#!/bin/sh
exit 0
SH
cat > "$BIN_DIR/curl" <<'SH'
#!/bin/bash
out=""
url=""
while [ $# -gt 0 ]; do
  case "$1" in
    -o) out="$2"; shift 2 ;;
    -*) shift ;;
    *) url="$1"; shift ;;
  esac
done
COMMIT_SHA=1111111111111111111111111111111111111111
BLOB_SHA=2222222222222222222222222222222222222222
if [ -n "${ZP_SIM_CURL_LOG:-}" ]; then
  printf '%s\n' "$url" >> "$ZP_SIM_CURL_LOG"
fi
# 严格模式复现 GitHub commits API: 一行 JSON 里提交 sha 在前、文件 blob 在后。
# blob 的 archive / 清单必须 404; 只有提交 sha 才给包和 SHA256SUMS。
if [ "${ZP_SIM_STRICT_SHA:-0}" = "1" ]; then
  case "$url" in
    *"$BLOB_SHA"*) exit 22 ;;
  esac
  if [ -z "$out" ] && printf '%s' "$url" | grep -q 'api.github.com/.*/commits/'; then
    printf '{"sha":"%s","files":[{"filename":"scripts/bump_version.py","sha":"%s"}]}' \
      "$COMMIT_SHA" "$BLOB_SHA"
    exit 0
  fi
fi
if [ "${ZP_SIM_NO_SHA:-0}" = "1" ] && [ -z "$out" ] && printf '%s' "$url" | grep -qE 'api.github.com/.*/commits/|\.atom'; then
  exit 22
fi
# 新脚本必须先拿到提交 SHA 才下载。非严格模式也要回答 commits API, 否则升级会在下载前失败。
if [ -z "$out" ] && printf '%s' "$url" | grep -q 'api.github.com/.*/commits/'; then
  printf '{"sha":"%s"}\n' "$COMMIT_SHA"
  exit 0
fi
if [ -z "$out" ] && printf '%s' "$url" | grep -q '__init__.py'; then
  if [ -n "${ZP_SIM_REMOTE_VERSION:-}" ]; then
    printf '__version__ = "%s"\n' "$ZP_SIM_REMOTE_VERSION"
    exit 0
  fi
  exit 22
fi
if [ -n "$out" ]; then
  case "$url" in
    *manifest.json*)
      if [ "${ZP_SIM_NO_MANIFEST:-0}" = "1" ]; then exit 22; fi
      if [ -n "${ZP_SIM_MANIFEST:-}" ] && [ -f "${ZP_SIM_MANIFEST}" ]; then cp "$ZP_SIM_MANIFEST" "$out"; exit 0; fi
      exit 22 ;;
    *SHA256SUMS*)
      # 发布清单: 正常演练给真清单, ZP_SIM_BAD_SUMS=1 时给改坏的那份
      if [ "${ZP_SIM_BAD_SUMS:-0}" = "1" ] && [ -n "${ZP_SIM_SUMS_BAD:-}" ]; then
        cp "$ZP_SIM_SUMS_BAD" "$out"; exit 0
      fi
      if [ -n "${ZP_SIM_SUMS:-}" ]; then cp "$ZP_SIM_SUMS" "$out"; exit 0; fi
      exit 22 ;;
  esac
  if [ -n "${ZP_SIM_TARBALL:-}" ]; then cp "$ZP_SIM_TARBALL" "$out"; exit 0; fi
  exit 22                                  # 模拟 GitHub 不可达
fi
case "$url" in *127.0.0.1*/api/info*) exit 0 ;; esac
exit 0
SH
chmod +x "$BIN_DIR"/*

run_upgrade() { # run_upgrade <trigger> [tarball] [panel|file]
  # 跑的一律是 ZP_HOME 里那份 (线上就是它); 输出留档, 好在断言里查"脚本有没有报语法错"
  #   panel = 面板的起法 (脚本从 stdin 喂给 bash)
  #   file  = 命令行就地起法 (bash /opt/zeroproxy/upgrade.sh)
  local trigger="$1" tarball="${2:-}" mode="${3:-file}"
  local -a runner
  local self_dir=""
  if [ "$mode" = "panel" ]; then
    # 面板起法 (update.py stage_script): 先把脚本复制到私有临时目录, 再跑那份副本。
    # 副本必须换个 inode —— 就地执行 / `bash -s < 原文件` 都会因为脚本覆盖自己而读出语法错。
    STAGE="$(mktemp -d "${TMPDIR:-/tmp}/zeroproxy-update-sim.XXXXXX")"
    cp "$HOME_DIR/upgrade.sh" "$STAGE/upgrade.sh"
    chmod +x "$STAGE/upgrade.sh"
    runner=(/bin/bash "$STAGE/upgrade.sh")
    self_dir="$STAGE"
  else
    runner=(/bin/bash "$HOME_DIR/upgrade.sh")
  fi
  PATH="$BIN_DIR:$PATH" ZP_HOME="$HOME_DIR" ZP_TRIGGER="$trigger" \
    ZP_SIM_TARBALL="$tarball" ZP_SYSTEMD_DIR="$SIM/systemd-units" ZP_SELF_DIR="$self_dir" \
    ZP_SIM_SUMS="$SIM/new.SHA256SUMS" ZP_SIM_SUMS_BAD="$SIM/bad.SHA256SUMS" \
    ZP_SIM_MANIFEST="$SIM/new.manifest.json" \
    ZP_SIM_NO_MANIFEST="${SIM_NO_MANIFEST:-0}" \
    ZP_SIM_BAD_SUMS="${SIM_SERVE_BAD_SUMS:-0}" \
    ZP_SIM_STRICT_SHA="${ZP_SIM_STRICT_SHA:-0}" \
    ZP_SIM_NO_SHA="${ZP_SIM_NO_SHA:-0}" \
    ZP_SIM_REMOTE_VERSION="${ZP_SIM_REMOTE_VERSION:-}" \
    ZP_SIM_CURL_LOG="${ZP_SIM_CURL_LOG:-}" \
    ZP_LETSENCRYPT_DIR="$SIM/letsencrypt" \
    "${runner[@]}" 2>&1 | tee "$SIM/upgrade-$trigger-$mode.log"
  return "${PIPESTATUS[0]}"
}

#: 跑完一次升级后, 机器上的 upgrade.sh 已经是新版本了 —— 用来断言"脚本覆盖自己也不会炸"
no_script_error() { # no_script_error <日志>
  ! grep -qE "syntax error|unexpected token" "$1"
}

# 升级过程中每 50ms 采一次进度文件 —— 用来证明"进度是边跑边写的", 而不是跑完才写一次
watch_progress() { # watch_progress <间隔秒> <日志文件>
  ( while :; do
      if [ -f "$HOME_DIR/data/update.json" ]; then
        "$PYTHON" - "$HOME_DIR/data/update.json" >> "$2" 2>/dev/null <<'PY' || true
import json
import sys

try:
    d = json.load(open(sys.argv[1], encoding="utf-8"))
except Exception:
    raise SystemExit(0)
print(f'{d.get("state")}|{d.get("current")}|{len(d.get("steps") or [])}|{len(d.get("plan") or [])}')
PY
      fi
      sleep "$1"
    done ) &
  WATCH_PID=$!
}

# ---------- 5. 正常升级 ----------
section "[2] 正常升级 (真实 upgrade.sh, 面板起法: 从私有临时副本启动)"
WATCH_LOG="$SIM/progress-samples.txt"
: > "$WATCH_LOG"
watch_progress 0.05 "$WATCH_LOG"
set +e; run_upgrade sim "$SIM/new.tar.gz" panel; UPGRADE_RC=$?; set -e
kill "$WATCH_PID" 2>/dev/null || true
wait "$WATCH_PID" 2>/dev/null || true
echo "    退出码 $UPGRADE_RC"

section "[断言]"
[ "$UPGRADE_RC" = "0" ] && ok "upgrade.sh 退出码 0" || bad "upgrade.sh 退出码 $UPGRADE_RC (期望 0)"
SAMPLES="$(sort -u "$WATCH_LOG" | wc -l | tr -d ' ')"
MID="$(grep -c '^running|' "$WATCH_LOG" || true)"
STEPS_SEEN="$(sort -u "$WATCH_LOG" | sed -n 's/^running|.*|\([0-9]*\)|[0-9]*$/\1/p' | sort -n | tr '\n' ' ')"
if [ "${SAMPLES:-0}" -ge 3 ] && [ "${MID:-0}" -ge 2 ]; then
  ok "升级进度是边跑边写的 (采样到 $SAMPLES 种快照, $MID 次进行中; 完成步数依次为 ${STEPS_SEEN:-无})"
else
  bad "进度没有渐进写入 (只有 $SAMPLES 种状态, running 快照 $MID 次)"
fi
[ -f "$HOME_DIR/zeroproxy/apply.py" ] && ok "新代码已就位 (apply.py 存在)" || bad "新代码缺失 (没有 apply.py)"
[ -x "$HOME_DIR/upgrade.sh" ] && ok "upgrade.sh 随升级装到 ZP_HOME 且可执行" || bad "ZP_HOME/upgrade.sh 缺失或不可执行"
no_script_error "$SIM/upgrade-sim-panel.log" \
  && ok "升级全程无脚本错误 (老机器上的旧 upgrade.sh 也不炸 —— 跑的是副本, 不是会被覆盖的那份)" \
  || bad "升级过程里脚本报错: $(grep -m1 -E 'syntax error|unexpected token' "$SIM/upgrade-sim-panel.log")"

# ---------- 5b. 再就地升一次 (脚本会在运行中覆盖自己) ----------
section "[2b] 就地再升级一次 (bash /opt/zeroproxy/upgrade.sh)"
set +e; run_upgrade sim "$SIM/new.tar.gz" file; INPLACE_RC=$?; set -e
echo "    退出码 $INPLACE_RC"

section "[断言]"
[ "$INPLACE_RC" = "0" ] && ok "就地升级退出码 0" || bad "就地升级退出码 $INPLACE_RC (期望 0)"
no_script_error "$SIM/upgrade-sim-file.log" \
  && ok "就地执行也没被「覆盖自己」打断 (脚本先整份读进内存再跑)" \
  || bad "就地执行被自我覆盖打断: $(grep -m1 -E 'syntax error|unexpected token' "$SIM/upgrade-sim-file.log")"
if "$PYTHON" - "$HOME_DIR/data/update.json" <<'PY'
import json
import sys

data = json.load(open(sys.argv[1], encoding="utf-8"))
assert data["state"] == "success", data
assert data["current"] == "", data
assert data["plan"] == [s["name"] for s in data["steps"]], (data["plan"], data["steps"])
PY
then
  ok "就地升级后状态是 success 且 plan 与 steps 同序对齐"
else
  bad "就地升级后 update.json 内容不符合预期"
fi
# 忘记面板密码时的兜底入口: 就地升级跑的是**新**脚本, 这时该把 z 命令装好
# (沙箱里的 bin 目录; 第一次 [2] 跑的是老脚本, 那时还没有这个能力)
if [ -x "$BIN_DIR/z" ] && grep -q "ZeroProxy 终端快捷管理" "$BIN_DIR/z" 2>/dev/null; then
  ok "终端快捷命令 z 随升级装好 (忘记面板密码时的兜底入口)"
else
  bad "终端快捷命令 z 没装上"
fi

# ---------- 5c. 新脚本再走一次面板方式 (验证临时副本会自己收尾) ----------
section "[2c] 面板方式再升一次 (新脚本: 副本应自己清掉)"
set +e; run_upgrade sim "$SIM/new.tar.gz" panel; PANEL2_RC=$?; set -e
echo "    退出码 $PANEL2_RC"

section "[断言]"
[ "$PANEL2_RC" = "0" ] && ok "面板方式升级退出码 0" || bad "面板方式升级退出码 $PANEL2_RC (期望 0)"
no_script_error "$SIM/upgrade-sim-panel.log" \
  && ok "新脚本走面板方式也无脚本错误" \
  || bad "新脚本走面板方式报错: $(grep -m1 -E 'syntax error|unexpected token' "$SIM/upgrade-sim-panel.log")"
[ ! -d "$STAGE" ] && ok "临时副本已随升级收尾清掉 ($STAGE)" \
  || bad "临时副本残留: $STAGE"

# 供应链校验真的跑了 (不是只打印一句): 下载日志里要有逐文件校验通过那行
if grep -q "SHA256SUMS 逐文件校验通过" "$SIM/upgrade-sim-panel.log"; then
  ok "代码包按同 ref 的 SHA256SUMS 逐文件校验通过 (供应链锚点生效)"
else
  bad "升级日志里没有 SHA256SUMS 校验通过的记录"
fi

# 证书续期钩子 (P2-1): 续期成功后要 reload nginx + restart xray
HOOK="$SIM/letsencrypt/renewal-hooks/deploy/zeroproxy-reload.sh"
if [ -f "$HOOK" ]; then
  if [ -x "$HOOK" ] && grep -q "reload nginx" "$HOOK" && grep -q "restart xray" "$HOOK"; then
    ok "证书续期钩子随升级落盘且可执行 (reload nginx + restart xray)"
  else
    bad "证书续期钩子内容/权限不符合预期: $HOOK"
  fi
else
  bad "证书续期钩子缺失: $HOOK"
fi

# systemd 加固 (P2-13): 升级后的单元必须带沙箱字段, 且不降 User (不破坏既有部署)
UNIT_DIR="$SIM/systemd-units"
_assert_unit_has() { # _assert_unit_has <文件> <模式> <说明>
  if grep -qE "$2" "$UNIT_DIR/$1" 2>/dev/null; then
    ok "$3"
  else
    bad "$3 (缺字段: $2 · $1)"
  fi
}
_assert_unit_lacks() { # _assert_unit_lacks <文件> <模式> <说明>
  if grep -qE "$2" "$UNIT_DIR/$1" 2>/dev/null; then
    bad "$3 (不该出现的字段: $2 · $1)"
  else
    ok "$3"
  fi
}
_assert_unit_has zeroproxy.service 'NoNewPrivileges=yes' "面板单元带 NoNewPrivileges=yes"
_assert_unit_has zeroproxy.service 'ProtectSystem=strict' "面板单元带 ProtectSystem=strict"
_assert_unit_has zeroproxy.service 'ReadWritePaths=.*/etc/nginx.*/etc/letsencrypt.*/run' "面板单元写了 ReadWritePaths 白名单"
_assert_unit_has zeroproxy.service 'MemoryMax=' "面板单元带 MemoryMax (资源上限)"
_assert_unit_has zeroproxy.service 'PrivateTmp=yes' "面板单元带 PrivateTmp=yes"
_assert_unit_has xray.service 'NoNewPrivileges=yes' "Xray 单元带 NoNewPrivileges=yes"
_assert_unit_has xray.service 'ProtectSystem=strict' "Xray 单元带 ProtectSystem=strict"
_assert_unit_has hysteria2.service 'NoNewPrivileges=yes' "Hysteria 单元带 NoNewPrivileges=yes"
_assert_unit_has hysteria2.service 'ReadWritePaths=.*run' "Hysteria 单元允许写 /run (iptables 回退需要)"
# 能力收窄回归: Hysteria 端口跳跃要写 nftables/iptables (CAP_NET_ADMIN), Xray/ wg-quick
# 同样会碰内核网络能力。v2.12.15 收窄后 hysteria 起来就退出 -> 30001/udp 不监听 ->
# 升级在端口校验处回滚 (2026-10-30 三台真机)。这里钉住"不要再加回去"。
_assert_unit_lacks hysteria2.service '^CapabilityBoundingSet=' "Hysteria 单元不做能力收窄 (端口跳跃需要 NET_ADMIN)"
_assert_unit_lacks xray.service '^CapabilityBoundingSet=' "Xray 单元不做能力收窄"
_assert_unit_lacks zeroproxy-wg.service '^CapabilityBoundingSet=' "WireGuard 单元不做能力收窄 (wg-quick 要写 NAT)"
if grep -q '^User=' "$UNIT_DIR/zeroproxy.service" 2>/dev/null; then
  bad "面板单元不应降 User (会破坏既有部署的文件属主/权限)"
else
  ok "systemd 加固没有降 User (既有部署文件权限不受影响)"
fi

cp "$HOME_DIR/data/state.json" "$SIM/state-after.json"
if "$PYTHON" - "$SIM/state-before.json" "$SIM/state-after.json" <<'PY'
import base64
import json
import sys

before = json.load(open(sys.argv[1], encoding="utf-8"))
after = json.load(open(sys.argv[2], encoding="utf-8"))
# steps (面板进度) 与 updated_at (写盘时间戳) 每次保存都会变; 其余字段必须保持不变。
# 例外 (不是回归, 是产品语义): apply 的「重新生成 WireGuard 配置」会在密钥为空时**惰性
# 生成**一对合法密钥 (wireguard.py 只在无效/为空时生成, 不会覆盖已有密钥)。所以这里
# 允许 wireguard.server_private_key / server_public_key 从 "" 变成一对合法的 32 字节
# base64 密钥; 其它任何字段变化仍然算失败。
# Application verification metadata is intentionally refreshed during upgrade.
# Validate its exact schema, then compare all business fields unchanged.
runtime = after.get("runtime") or {}
assert set(runtime) <= {"applied_revision", "credentials_revision", "status", "rollback_state", "error", "checked_at", "verification"}
assert runtime.get("status") == "applied" and not runtime.get("error"), runtime
assert runtime.get("verification") == "dry-run", runtime
assert len(runtime.get("applied_revision", "")) == 24, runtime
assert len(runtime.get("credentials_revision", "")) == 24, runtime
assert runtime.get("checked_at", 0) > 0, runtime
strip = lambda d: {k: v for k, v in d.items() if k not in ("steps", "updated_at", "runtime")}
b, a = strip(before), strip(after)
LENIENT_WG = ("wireguard.server_private_key", "wireguard.server_public_key")


def wg_key_generated(old, new):
    """空 → 合法的 32 字节 base64 (curve25519) 才算"惰性生成"。"""
    if old not in ("", None):
        return False
    if not isinstance(new, str) or not new:
        return False
    try:
        return len(base64.b64decode(new, validate=True)) == 32
    except Exception:
        return False


changed = sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))
unexpected = []
wg_ok = []
for key in changed:
    if key == "wireguard" and isinstance(a.get("wireguard"), dict) and isinstance(b.get("wireguard"), dict):
        wa, wb = a["wireguard"], b["wireguard"]
        inner = sorted(k for k in set(wa) | set(wb) if wa.get(k) != wb.get(k))
        for ikey in inner:
            field = f"wireguard.{ikey}"
            if field in LENIENT_WG and wg_key_generated(wb.get(ikey), wa.get(ikey)):
                wg_ok.append(field)
                continue
            unexpected.append(field)
        continue
    unexpected.append(key)
if unexpected:
    raise SystemExit("字段发生变化: " + ", ".join(unexpected))
assert after.get("steps") and all(s["ok"] for s in after["steps"]), after.get("steps")
if wg_ok:
    print("    (允许的惰性生成: " + ", ".join(wg_ok) + " — 空 → 合法密钥)")
PY
then
  ok "state.json 的密钥 / 令牌 / 节点配置原样保留 (仅进度/验证元数据与 WireGuard 惰性生成变化)"
else
  bad "state.json 的关键字段被改动"
fi

INBOUNDS_AFTER="$(grep -c '"tag"' "$HOME_DIR/xray/config.json" || true)"
[ "${INBOUNDS_AFTER:-0}" -ge 4 ] && ok "xray 配置按 state.json 重新落地 (入站 $INBOUNDS_AFTER 个, 升级前 $INBOUNDS_BEFORE 个)" \
  || bad "xray 配置没落地 (入站 $INBOUNDS_AFTER 个)"
grep -q "proxy.example.com" "$HOME_DIR/nginx/zeroproxy.conf" && ok "nginx 配置按 state.json 重新落地" \
  || bad "nginx 配置没落地"
if grep -q 'password: "changeme"' "$HOME_DIR/hysteria/config.yaml"; then
  bad "hysteria 仍是占位配置 (没被重新落地)"
else
  ok "hysteria 配置按 state.json 重新落地 (占位口令已被真实口令覆盖)"
fi

if "$PYTHON" - "$HOME_DIR/data/update.json" <<'PY'
import json
import sys

data = json.load(open(sys.argv[1], encoding="utf-8"))
assert data["state"] == "success", data
assert data["trigger"] == "sim", data
names = [s["name"] for s in data["steps"]]
assert any("安装新代码" in n for n in names), names
assert any("重新生成配置" in n for n in names), names
assert all(s["ok"] for s in data["steps"]), data["steps"]
# 面板靠 plan 渲染"待执行 / 进行中 / 已完成", 名字必须和实际步骤一一对应且同序,
# 否则步骤清单会永远停在"待执行"。收尾时 current 也要清空。
plan = data.get("plan") or []
assert plan == names, f"plan 与 steps 对不上:\nplan={plan}\nsteps={names}"
assert data.get("current") == "", data.get("current")
print(f"    update.json: {data['message']} · {len(names)} 步全部成功 · plan 与 steps 同序对齐")
PY
then
  ok "升级进度写进 data/update.json (面板「程序更新」卡片读它)"
else
  bad "update.json 内容不符合预期"
fi

# 新脚本已经装进 ZP_HOME, 上面的进度断言也已经读完 update.json。
# 再用一份和线上一样的 commits JSON (提交 sha 在前、文件 blob 在后) 升一次:
# 必须去下提交快照、按这个提交取 SHA256SUMS, 不能去碰文件 blob。
section "[2c-sha] commits API 多 sha JSON 解析成提交本身, 而不是最后一个文件 blob"
: > "$SIM/curl-strict.log"
ZP_SIM_STRICT_SHA=1
ZP_SIM_CURL_LOG="$SIM/curl-strict.log"
set +e; run_upgrade sim-sha "$SIM/new.tar.gz" file; SHA_RC=$?; set -e
ZP_SIM_STRICT_SHA=0
ZP_SIM_CURL_LOG=""
echo "    退出码 $SHA_RC"
[ "$SHA_RC" = "0" ] && ok "多 sha JSON 下升级退出码 0" || bad "多 sha JSON 下升级退出码 $SHA_RC (期望 0)"
if grep -q "/archive/1111111111111111111111111111111111111111.tar.gz" "$SIM/curl-strict.log" \
   && grep -q "1111111111111111111111111111111111111111/SHA256SUMS" "$SIM/curl-strict.log" \
   && ! grep -q "2222222222222222222222222222222222222222" "$SIM/curl-strict.log"; then
  ok "下载和校验清单都钉在提交 SHA 上, 没有去要文件 blob"
else
  bad "提交 SHA 解析错了, curl 记录: $(tr '\n' ' ' < "$SIM/curl-strict.log")"
fi

BACKUP="$(ls -1dt "$HOME_DIR"/data/backups/code-* 2>/dev/null | head -1 || true)"
if [ -n "$BACKUP" ] && [ -f "$BACKUP/state.json" ] && [ -f "$BACKUP/state.db" ] && [ -d "$BACKUP/zeroproxy" ]; then
  ok "备份留存: $(basename "$BACKUP") (旧代码 + state.json + state.db)"
else
  bad "备份目录不符合预期: ${BACKUP:-无}"
fi

# 回滚面完整性 (P2-10): 备份里必须同时有依赖清单 / systemd 单元 / 脚本自身, 否则
# "回滚"只是把代码换回去, 旧代码可能配着新依赖/新单元, 面板照样起不来
if [ -f "$BACKUP/requirements.txt" ] && [ -f "$BACKUP/upgrade.sh" ] \
   && [ -f "$BACKUP/systemd/zeroproxy.service" ]; then
  ok "回滚备份覆盖 requirements.txt / systemd 单元 / upgrade.sh 自身 (完整运行版本回滚)"
else
  bad "回滚备份面不全 (缺 requirements/单元/upgrade.sh)"
fi

# ---------- 5e. 供应链校验失败: 必须中止并回滚 ----------
# 镜像把代码包换了, 而原始 raw 地址的 SHA256SUMS 对不上 —— 升级必须失败、代码保持原样。
section "[2d] 代码包与 SHA256SUMS 不符时中止并回滚"
VERSION_BEFORE_SUMS="$(sed -n 's/^__version__ *= *"\([^"]*\)".*/\1/p' "$HOME_DIR/zeroproxy/__init__.py")"
SIM_SERVE_BAD_SUMS=1
set +e; run_upgrade sim-badsums "$SIM/new.tar.gz" panel >/dev/null 2>&1; BADSUMS_RC=$?; set -e
SIM_SERVE_BAD_SUMS=0
echo "    退出码 $BADSUMS_RC"

section "[断言]"
[ "$BADSUMS_RC" != "0" ] && ok "SHA256SUMS 校验失败时升级返回非 0 ($BADSUMS_RC)" \
  || bad "SHA256SUMS 校验失败却返回 0"
if grep -qE "SHA256SUMS.*(校验失败|不一致)|清单不一致" "$SIM/upgrade-sim-badsums-panel.log"; then
  ok "日志里说清了失败原因是代码包 / SHA256SUMS 校验失败"
else
  bad "日志没写清 SHA256SUMS 校验失败"
fi
VERSION_AFTER_SUMS="$(sed -n 's/^__version__ *= *"\([^"]*\)".*/\1/p' "$HOME_DIR/zeroproxy/__init__.py")"
[ "$VERSION_BEFORE_SUMS" = "$VERSION_AFTER_SUMS" ] \
  && ok "校验失败后代码回滚到升级前版本 (v$VERSION_AFTER_SUMS)" \
  || bad "校验失败后代码没回滚: v$VERSION_BEFORE_SUMS → v$VERSION_AFTER_SUMS"
if "$PYTHON" - "$HOME_DIR/data/update.json" <<'PY'
import json
import sys

data = json.load(open(sys.argv[1], encoding="utf-8"))
assert data["state"] == "failed", data
blob = " ".join(
    [data.get("message") or ""]
    + [s.get("detail") or "" for s in data["steps"] if not s.get("ok")]
)
assert "SHA256SUMS" in blob and ("校验失败" in blob or "不一致" in blob), data
PY
then
  ok "校验失败落成 update.json=failed, 并且失败原因写进了进度文件"
else
  bad "校验失败没有写进 update.json, 或进度文件里看不到 SHA256SUMS 失败原因"
fi
NODES_AFTER_SUMS="$(grep -c '"tag"' "$HOME_DIR/xray/config.json" || true)"
[ "${NODES_AFTER_SUMS:-0}" -ge 4 ] && ok "校验失败没有破坏现有部署 (入站仍有 $NODES_AFTER_SUMS 个)" \
  || bad "校验失败把配置弄坏了 (入站 $NODES_AFTER_SUMS 个)"

# ---------- 5c-2. Wave B Ed25519 强制验签: 清单缺失拒绝 + shadow 逃生放行 ----------
section "[2e] Ed25519 发布签名清单缺失时强制拒绝, 逃生开关 shadow 降级放行"
SIM_NO_MANIFEST=1 run_upgrade sim-nosig "$SIM/new.tar.gz" panel >/dev/null || NOSIG_RC=$?
NOSIG_RC="${NOSIG_RC:-0}"
if [ "$NOSIG_RC" != "0" ]; then
  ok "强制模式下签名清单缺失拒绝升级 (退出码 $NOSIG_RC)"
else
  bad "强制模式下签名清单缺失却放行 (退出码 0)"
fi
if "$PYTHON" - "$HOME_DIR/data/update.json" <<'PY'
import json, sys
data = json.load(open(sys.argv[1], encoding="utf-8"))
assert data["state"] == "failed", data
blob = " ".join(
    [data.get("message") or ""]
    + [s.get("detail") or "" for s in data["steps"] if not s.get("ok")]
)
assert "Ed25519" in blob and "ZP_REF=v" in blob, data
PY
then
  ok "签名拦截写入 update.json=failed 且含人话原因与回滚指引"
else
  bad "签名拦截未写入 update.json 或缺少回滚指引"
fi
SIM_NO_MANIFEST=1 ZP_SIGNING_MODE=shadow run_upgrade sim-shadow "$SIM/new.tar.gz" panel >/dev/null && SHADOW_RC=0 || SHADOW_RC=$?
if [ "$SHADOW_RC" = "0" ]; then
  ok "逃生开关 ZP_SIGNING_MODE=shadow 降级放行成功"
else
  bad "逃生开关 shadow 降级失败 (退出码 $SHADOW_RC)"
fi

# ---------- 5d. apply 步骤内部失败: 失败原因必须写进 update.json ----------
# apply 自己还会再分几步 (生成 / 校验 / 重载 / 端口复查)。它失败时, 面板横幅引用的是
# update.json 里那一步的 detail —— 如果这里只写"命令执行失败, 详见日志", 用户就得去
# 翻日志里的那行 JSON。造一个坏 state 让 apply 内部某一步失败, 断言 detail 说得清。
section "[2c] apply 内部失败时, 失败原因写进 update.json"
cp -f "$HOME_DIR/data/state.json" "$SIM/state-keep.json"
"$PYTHON" - "$HOME_DIR/data/state.json" <<'PY'
import json
import sys

path = sys.argv[1]
data = json.load(open(path, encoding="utf-8"))
data["hysteria_password"] = 12345      # 非字符串 → 生成 Hysteria 2 配置必然抛异常
json.dump(data, open(path, "w", encoding="utf-8"), ensure_ascii=False)
PY
set +e; run_upgrade sim-applyfail "$SIM/new.tar.gz" panel >/dev/null 2>&1; APPLYFAIL_RC=$?; set -e
echo "    退出码 $APPLYFAIL_RC"

section "[断言]"
[ "$APPLYFAIL_RC" != "0" ] && ok "apply 内部失败时升级返回非 0 ($APPLYFAIL_RC)" || bad "apply 内部失败却返回 0"
APPLYFAIL_REASON="$("$PYTHON" - "$HOME_DIR/data/update.json" <<'PY'
import json
import sys

data = json.load(open(sys.argv[1], encoding="utf-8"))
assert data["state"] == "failed", data
for step in data["steps"]:
    if not step["ok"] and step["name"] == "按 state.json 重新生成配置并热重载":
        print(step.get("detail") or "")
        break
PY
)"
case "$APPLYFAIL_REASON" in
  *重新生成*|*校验*|*重载*|*端口*)
    ok "失败原因写进 update.json (面板横幅直接引用): $APPLYFAIL_REASON" ;;
  *)
    bad "update.json 没带内部失败步骤, detail='${APPLYFAIL_REASON:-空}'" ;;
esac
cp -f "$SIM/state-keep.json" "$HOME_DIR/data/state.json"   # 还原, 不影响后面的演练

# ---------- 6. 故障演练: 下载失败 ----------
section "[3] 故障演练: 代码下载失败 (桩 curl 返回 22)"
VERSION_BEFORE_FAIL="$(sed -n 's/^__version__ *= *"\([^"]*\)".*/\1/p' "$HOME_DIR/zeroproxy/__init__.py")"
set +e; run_upgrade sim-fail "" >/dev/null 2>&1; FAIL_RC=$?; set -e

section "[断言]"
[ "$FAIL_RC" != "0" ] && ok "下载失败时返回非 0 ($FAIL_RC)" || bad "下载失败却返回 0"
VERSION_AFTER_FAIL="$(sed -n 's/^__version__ *= *"\([^"]*\)".*/\1/p' "$HOME_DIR/zeroproxy/__init__.py")"
[ "$VERSION_BEFORE_FAIL" = "$VERSION_AFTER_FAIL" ] && ok "代码自动回滚到升级前版本 (v$VERSION_AFTER_FAIL)" \
  || bad "代码没回滚: v$VERSION_BEFORE_FAIL → v$VERSION_AFTER_FAIL"
if "$PYTHON" - "$HOME_DIR/data/update.json" <<'PY'
import json
import sys

data = json.load(open(sys.argv[1], encoding="utf-8"))
assert data["state"] == "failed", data
assert data["trigger"] == "sim-fail", data
blob = " ".join([data.get("message") or ""] + [s.get("detail") or "" for s in data["steps"]])
assert "下载" in blob, data
PY
then
  ok "update.json 记为 failed, 并且写明是下载失败"
else
  bad "失败状态没落盘, 或进度文件里看不到下载失败"
fi
NODES_AFTER_FAIL="$(grep -c '"tag"' "$HOME_DIR/xray/config.json" || true)"
[ "${NODES_AFTER_FAIL:-0}" -ge 4 ] && ok "失败的升级没有破坏现有部署 (入站仍有 $NODES_AFTER_FAIL 个)" \
  || bad "失败的升级把配置弄坏了 (入站 $NODES_AFTER_FAIL 个)"

# 拿不到提交 SHA 时不许改下分支包。分支包可能是 CDN 上的旧树。
section "[3b] 提交 SHA 全部读失败时中止, 不去下分支包"
: > "$SIM/curl-nosha.log"
ZP_SIM_NO_SHA=1
ZP_SIM_CURL_LOG="$SIM/curl-nosha.log"
set +e; run_upgrade sim-nosha "$SIM/new.tar.gz" file >/dev/null 2>&1; NOSHA_RC=$?; set -e
ZP_SIM_NO_SHA=0
ZP_SIM_CURL_LOG=""
[ "$NOSHA_RC" != "0" ] && ok "读不到提交 SHA 时升级返回非 0 ($NOSHA_RC)" \
  || bad "读不到提交 SHA 却返回 0"
if grep -q "refs/heads" "$SIM/curl-nosha.log"; then
  bad "读不到提交 SHA 仍去下载了分支包"
else
  ok "读不到提交 SHA 时没有改下分支包"
fi

section "[4] ZP_CHECK_ONLY 用退出码区分检查失败、有新版本、已是最新"
LOCAL_VER="$(sed -n 's/^__version__ *= *"\([^"]*\)".*/\1/p' "$HOME_DIR/zeroproxy/__init__.py")"
run_check() { # run_check <远端版本或空>
  PATH="$BIN_DIR:$PATH" ZP_HOME="$HOME_DIR" ZP_CHECK_ONLY=1 \
    ZP_SIM_REMOTE_VERSION="$1" ZP_SYSTEMD_DIR="$SIM/systemd-units" \
    bash "$HOME_DIR/upgrade.sh" >/dev/null 2>&1
}
set +e; run_check "$LOCAL_VER"; CHECK_SAME=$?; set -e
set +e; run_check "9.9.9"; CHECK_NEW=$?; set -e
set +e; run_check ""; CHECK_FAIL=$?; set -e
[ "$CHECK_SAME" = "0" ] && ok "远端版本不高于本地时退出码 0" || bad "已是最新却退出 $CHECK_SAME"
[ "$CHECK_NEW" = "2" ] && ok "远端有新版本时退出码 2" || bad "有新版本却退出 $CHECK_NEW"
[ "$CHECK_FAIL" = "1" ] && ok "读不到远端版本时退出码 1" || bad "检查失败却退出 $CHECK_FAIL"

echo
if [ "$FAILURES" = "0" ]; then
  echo "结论: 全部通过 — 成功与失败两条路径都符合预期"
else
  echo "结论: $FAILURES 项失败"
fi
exit "$FAILURES"
