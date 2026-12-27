#!/usr/bin/env bash
# ============================================================
#  ZeroProxy 一键升级  —  Ubuntu / Debian
#
#  用法 (服务器上, root):
#    curl -fsSL https://raw.githubusercontent.com/ericlinclover-blip/zeroproxy/main/upgrade.sh | bash
#  受限网络上换成自建反代 (把原始地址整个拼在后面):
#    curl -fsSL https://github.i3.pub/https://raw.githubusercontent.com/ericlinclover-blip/zeroproxy/main/upgrade.sh | bash
#
#  面板里「程序更新 → 一键更新」调用的就是这个脚本, 两者行为完全一致。
#
#  特性:
#    - 只替换程序代码, state.json (密钥 / 口令哈希 / 订阅令牌 / 节点配置) 原样保留
#    - 升级前自动备份 state.json 与旧代码, 任何一步失败都自动回滚
#    - 升级后按 state.json 重新生成 xray / nginx / hysteria 配置并热重载
#      (不会像重跑 install.sh 那样把配置打回占位状态)
#    - 结束时用真实端口监听 + 面板接口做验证, 结果写进 data/update.json
#
#  可覆盖变量:
#    ZP_REF=main|v2.3        指定分支或 tag (默认 main)
#    ZP_REPO=owner/repo      改用 fork / 镜像仓库
#    ZP_UPDATE_CORE=1        同时把 Xray / Hysteria 2 二进制升到最新版
#    ZP_CHECK_ONLY=1         只检查版本, 不做任何改动
#    ZP_NO_RESTART=1         不重启面板进程 (仅命令行调试用)
#    ZP_ALLOW_UNVERIFIED=1   跳过代码包 SHA256SUMS 校验 (默认严格)
#
#  供应链校验: 下载代码包后用**同一 ref 的原始 raw 地址**另取一份仓库根 SHA256SUMS,
#  逐文件比对后才会替换代码 (镜像只承担传输); 不一致立即中止并回滚。
#  回滚是完整的运行版本回滚: 代码 + requirements.txt + systemd 单元 + 脚本自身 + state.json,
#  回滚后 daemon-reload、重新落地配置并复验 /api/info; 依赖按升级前的 pip freeze 快照装回。
# ============================================================
set -Eeuo pipefail

# ---------- 先把自己整份读进内存, 再开始干活 ----------
# bash 是**按文件偏移增量读取**脚本的, 而这个脚本在「安装新代码」那步会把自己覆盖成新版本:
# 覆盖之后 bash 继续从"新文件"的同一偏移往下读, 读到的就是另一段代码 → 解析错乱。
# 真机上的样子 (v2.3.10 升 v2.3.11): 打完「安装新代码」就
#   upgrade.sh: line 233: syntax error near unexpected token `then'
# 然后整次升级白跑 (好在有自动回滚)。这里先用内存里的那份继续执行, 从根上免疫覆盖自己。
# 只有"以文件方式执行"时才重入; `curl | bash` (脚本走 stdin) 和 `source` 都不受影响。
if [ "${ZP_SELF_IN_MEMORY:-0}" != "1" ] && [ -f "$0" ] && [ "${BASH_SOURCE[0]:-}" = "$0" ]; then
  ZP_SELF_IN_MEMORY=1 exec bash -c "$(<"$0")" "$0" "$@"
fi

# commit_sha <json>: 取提交本身的 SHA, 不是文件 blob。
# GitHub commits API 把整份 JSON 打成一行, 里面有几十个 "sha" (提交、树、父提交、
# 每个改动文件的 blob)。贪心 sed `.*"sha"` 会命中最后一个文件 blob —— v5.0.0 这次
# 提交改了 73 个文件, 实测最后一项是 scripts/bump_version.py 的 blob。按那个值去下
# archive/<blob>.tar.gz 和 raw/<blob>/SHA256SUMS 都是 404, 升级在「取不到校验清单」
# 处中止并回滚。commits 对象的第一个 sha 才是提交。
commit_sha() {
  local json="$1" sha=""
  if [ "${ZP_COMMIT_SHA_GREP_ONLY:-0}" != "1" ] && command -v python3 >/dev/null 2>&1; then
    sha="$(printf '%s' "$json" | python3 -c '
import json, sys
raw = sys.stdin.read()
try:
    data = json.loads(raw)
except Exception:
    data = None
sha = data.get("sha") if isinstance(data, dict) else ""
if isinstance(sha, str) and len(sha) == 40 and all(c in "0123456789abcdef" for c in sha):
    sys.stdout.write(sha)
' 2>/dev/null || true)"
  fi
  if [ -z "$sha" ]; then
    sha="$(printf '%s' "$json" | grep -oE '"sha"[[:space:]]*:[[:space:]]*"[0-9a-f]{40}"' \
      | head -1 | grep -oE '[0-9a-f]{40}' || true)"
  fi
  printf '%s' "$sha"
}

# 只有真正下到「这个提交的不可变快照」时, 才把校验清单也钉在这个 SHA 上。
# 退回分支 / tag / API tarball 时清单改跟 ref 走, 避免包和清单不是同一次提交。
note_fetched_sha() { # note_fetched_sha <实际下到的 url> <解析出的提交 sha>
  ZP_TARBALL_SHA=""
  [ -n "${2:-}" ] || return 0
  case "$1" in
    */archive/"$2".tar.gz|*/archive/"$2".tar.gz\?*) ZP_TARBALL_SHA="$2" ;;
  esac
}

# 回归入口: 只解析 stdin 里的 commits JSON, 不升级。ZP_PRINT_COMMIT_SHA=1 才进来。
if [ "${ZP_PRINT_COMMIT_SHA:-0}" = "1" ]; then
  commit_sha "$(cat)"
  printf '\n'
  exit 0
fi

# 提交 SHA: 先直连 api.github.com (反代不接 API, 不套前缀)。
# API 不通时改走 github.com 的 commits atom —— 这是反代接得住的地址, 顺序与
# GH_MIRRORS 相同。两条都失败就返回空, 调用方不得改下可能过期的分支包。
resolve_commit_sha() {
  local json sha prefix body atom
  json="$(curl -fsSL --max-time 20 "$GH_API/repos/$ZP_REPO/commits/$ZP_REF" 2>/dev/null || true)"
  sha="$(commit_sha "$json")"
  if [ -n "$sha" ]; then
    printf '%s' "$sha"
    return 0
  fi
  atom="https://github.com/$ZP_REPO/commits/$ZP_REF.atom"
  for prefix in "https://github.i3.pub/" "" "https://gh-proxy.com/" "https://hk.gh-proxy.com/"; do
    body="$(curl -fsSL --max-time 20 "${prefix}${atom}" 2>/dev/null || true)"
    sha="$(printf '%s' "$body" | sed -n 's/.*Commit\/\([0-9a-f]\{40\}\).*/\1/p' | head -1)"
    if [ -n "$sha" ]; then
      printf '%s' "$sha"
      return 0
    fi
  done
  return 1
}

# 远端面板版本: 与 update.py 的版本检查同一张镜像表, 取读到的最高版本号。
remote_panel_version() {
  local url text ver best="" prefix
  local -a urls=(
    "https://github.i3.pub/https://raw.githubusercontent.com/$ZP_REPO/$ZP_REF/backend/zeroproxy/__init__.py"
    "https://raw.githubusercontent.com/$ZP_REPO/$ZP_REF/backend/zeroproxy/__init__.py"
    "https://gh-proxy.com/https://raw.githubusercontent.com/$ZP_REPO/$ZP_REF/backend/zeroproxy/__init__.py"
    "https://cdn.jsdelivr.net/gh/$ZP_REPO@$ZP_REF/backend/zeroproxy/__init__.py"
    "https://fastly.jsdelivr.net/gh/$ZP_REPO@$ZP_REF/backend/zeroproxy/__init__.py"
  )
  for url in "${urls[@]}"; do
    text="$(curl -fsSL --max-time 8 "$url" 2>/dev/null || true)"
    ver="$(printf '%s' "$text" | sed -n 's/^__version__ *= *"\([^"]*\)".*/\1/p' | head -1)"
    [ -n "$ver" ] || continue
    if [ -z "$best" ] || [ "$(parse_version "$ver")" \> "$(parse_version "$best")" ]; then
      best="$ver"
    fi
  done
  [ -n "$best" ] || return 1
  printf '%s' "$best"
}

ZP_HOME="${ZP_HOME:-/opt/zeroproxy}"
ZP_REPO="${ZP_REPO:-ericlinclover-blip/zeroproxy}"
ZP_REF="${ZP_REF:-main}"
GH="https://github.com"
GH_API="https://api.github.com"
#: 代码下载的反代前缀 (按顺序回退)。内核二进制、分流数据库、版本号检查都有镜像, 只有
#: **升级脚本自己**以前只认 GitHub 直连 —— 受限网络上面板会卡在"下载新版本代码", 而
#: 更新通道恰恰是用户唯一的自救手段 (真机上就是这样: 面板停在旧版本, 点更新没反应)。
#: gh-proxy 这类反代对 /archive/<sha>.tar.gz 与分支 tarball 都直接透传。
#: **自建的反代排第一**, 与面板那边内核 / 分流数据两张表的策略一致 (运营方自己的反代
#: 比任何公共前缀都稳; README 8.52 那条)。受限线路上直连 GitHub 是"卡满超时再失败",
#: 排前面只是白吃预算 —— 而且升级是用户唯一的自救通道, 更不能卡在这一步。
GH_MIRRORS=("https://github.i3.pub/$GH" "$GH" "https://gh-proxy.com/$GH" "https://hk.gh-proxy.com/$GH")
VENV="$ZP_HOME/venv"
STATE_FILE="$ZP_HOME/data/state.json"
STATE_DB="$ZP_HOME/data/state.db"
STATE_LOCK="$ZP_HOME/data/state.lock"

# 状态快照必须和面板的 save_state 互斥: 面板用 data/state.lock 上 flock,
# 而且先写 state.db 再写 state.json。不持锁就拷, 可能拷到半截库;
# 回滚只换 JSON 时, 较新的库还会被 load_state 按 mtime 选回来。
# 本机没有 flock 命令 (macOS 演练), 用 Python 的 fcntl.flock, 与面板同一把锁。
state_python() {
  if [ -x "${VENV:-}/bin/python" ]; then
    printf '%s' "$VENV/bin/python"
  else
    command -v python3 || true
  fi
}

backup_state_files() { # backup_state_files <备份目录>
  local dest="$1" py
  py="$(state_python)"
  [ -n "$py" ] || return 1
  "$py" - "$ZP_HOME/data" "$dest" "$STATE_LOCK" <<'PY'
import fcntl, os, shutil, sys
data, dest, lock_path = sys.argv[1], sys.argv[2], sys.argv[3]
os.makedirs(data, exist_ok=True)
fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
try:
    fcntl.flock(fd, fcntl.LOCK_EX)
    for name in ("state.json", "state.db", "state.db-wal", "state.db-shm"):
        src = os.path.join(data, name)
        if os.path.isfile(src):
            shutil.copy2(src, os.path.join(dest, name))
finally:
    fcntl.flock(fd, fcntl.LOCK_UN)
    os.close(fd)
PY
}

restore_state_files() { # restore_state_files <备份目录>
  local src="$1" py
  py="$(state_python)"
  [ -n "$py" ] || return 1
  "$py" - "$ZP_HOME/data" "$src" "$STATE_LOCK" <<'PY'
import fcntl, os, shutil, sys
data, src, lock_path = sys.argv[1], sys.argv[2], sys.argv[3]
os.makedirs(data, exist_ok=True)
fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
try:
    fcntl.flock(fd, fcntl.LOCK_EX)
    # 先拿掉升级期间写下的库和 WAL, 否则 SQLite 会把新 WAL 重放到刚恢复的旧库上。
    for name in ("state.db", "state.db-wal", "state.db-shm"):
        path = os.path.join(data, name)
        if os.path.exists(path):
            os.remove(path)
    for name in ("state.db", "state.db-wal", "state.db-shm", "state.json"):
        copied = os.path.join(src, name)
        if os.path.isfile(copied):
            shutil.copy2(copied, os.path.join(data, name))
finally:
    fcntl.flock(fd, fcntl.LOCK_UN)
    os.close(fd)
PY
}
STATUS_FILE="$ZP_HOME/data/update.json"
LOG_FILE="$ZP_HOME/data/update.log"
BACKUP_DIR="$ZP_HOME/data/backups"
# 演练 / 容器环境可覆盖; 默认就是系统目录
SYSTEMD_DIR="${ZP_SYSTEMD_DIR:-/etc/systemd/system}"
LETSENCRYPT_DIR="${ZP_LETSENCRYPT_DIR:-/etc/letsencrypt}"
ZP_TRIGGER="${ZP_TRIGGER:-cli}"
ZP_UPDATE_CORE="${ZP_UPDATE_CORE:-0}"
ZP_CHECK_ONLY="${ZP_CHECK_ONLY:-0}"
ZP_NO_RESTART="${ZP_NO_RESTART:-0}"
#: 代码包校验总开关: 默认严格 (取不到/对不上 SHA256SUMS 就回滚); 只有明确知情才跳过。
ZP_ALLOW_UNVERIFIED="${ZP_ALLOW_UNVERIFIED:-0}"
# 日志与状态文件不含机密, 但统一收紧权限 (升级由 root 跑; 面板也是 root 读)
umask 022
# 带 PID: 同一秒内跑两次也不会撞名 (撞名会让 cp -r 把新代码套进旧备份, 回滚就退错版本)
STAMP="$(date +%Y%m%d-%H%M%S)-$$"

info() { printf '\033[1;34m[ZeroProxy]\033[0m %s\n' "$*"; }
ok()   { printf '\033[1;32m[ZeroProxy]\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[ZeroProxy]\033[0m %s\n' "$*"; }
# 按字符截断 (最多 $1 个字符): GNU cut -c 按字节切会把中文切成半个 UTF-8 序列,
# 落进 update.json 后前端 JSON.parse 失败。有 python3 就按字符切, 否则退回 cut。
zp_clip() {
  if command -v python3 >/dev/null 2>&1; then
    python3 -c 'import sys; print(sys.stdin.buffer.read().decode("utf-8", "ignore")[:int(sys.argv[1])], end="")' "$1"
  else
    cut -c1-"$1"
  fi
}
fail() {
  # 面板内升级由 systemd-run 把标准输出和标准错误都丢进 /dev/null (update.py)。
  # 原因只 printf 的话, 面板只能看到 on_exit 改写后的「升级中断 (退出码 1)」。
  printf '\033[1;31m[ZeroProxy]\033[0m %s\n' "$*" >&2
  FAIL_DETAIL="$(printf '%s' "$*" | tr '\n\r\t' '   ' | sed 's/  */ /g; s/^ //; s/ $//')"
  if [ -n "${LOG_FILE:-}" ]; then
    printf 'FAIL %s\n' "$FAIL_DETAIL" >> "$LOG_FILE" 2>/dev/null || true
  fi
  exit 1
}

# ---------- 供应链完整性 (P1-2) ----------
# 期望摘要来自同一 ref 的**原始 raw 地址** (独立于 tarball; 镜像只承担传输), 逐文件比对。
# 清单没有签名, 残余风险是"镜像同时伪造清单"; 但单个镜像投毒/坏缓存会被这里挡下。
sha256_file() { # sha256_file <文件> → 打印小写 hex; 没有可用工具时返回 1
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" | awk '{print $1}'
  elif command -v shasum >/dev/null 2>&1; then
    shasum -a 256 "$1" | awk '{print $1}'
  elif command -v openssl >/dev/null 2>&1; then
    openssl dgst -sha256 "$1" | sed 's/^.*= *//'
  else
    return 1
  fi
}

# verify_sums_file <清单> <根目录> [只校验的相对路径]
#   0 = 全部一致   2 = 有不一致/缺失   3 = 清单无效或没有可用条目
verify_sums_file() {
  local sums="$1" root="$2" only="${3:-}" line hash path actual n=0 bad=0 ok_n=0
  [ -s "$sums" ] || return 3
  while IFS= read -r line; do
    case "$line" in ""|"#"*) continue ;; esac
    hash="${line%% *}"
    path="${line#"$hash"}"
    path="${path# }"
    path="${path# }"
    path="${path#\*}"
    case "$hash" in *[!0-9a-fA-F]*) continue ;; esac
    [ "${#hash}" -eq 64 ] || continue
    [ -n "$only" ] && [ "$path" != "$only" ] && continue
    n=$((n + 1))
    if [ ! -f "$root/$path" ]; then
      printf '  缺少文件: %s\n' "$path" >&2
      bad=$((bad + 1))
      continue
    fi
    actual="$(sha256_file "$root/$path" 2>/dev/null || true)"
    [ -n "$actual" ] || continue
    ok_n=$((ok_n + 1))
    if [ "$actual" != "$hash" ]; then
      printf '  摘要不一致: %s\n' "$path" >&2
      bad=$((bad + 1))
    fi
  done < "$sums"
  [ "$n" -gt 0 ] || return 3
  [ "$bad" -eq 0 ] || return 2
  [ "$ok_n" -eq "$n" ] || return 3
  return 0
}

# fetch_zp_sums <输出文件> <ref>: 同一 ref 的原始 raw 地址取 SHA256SUMS (镜像只作传输)
fetch_zp_sums() {
  local out="$1" ref="$2" url p
  url="https://raw.githubusercontent.com/$ZP_REPO/$ref/SHA256SUMS"
  for p in "https://github.i3.pub/" "" "https://gh-proxy.com/" "https://hk.gh-proxy.com/"; do
    rm -f "$out"
    if command -v curl >/dev/null 2>&1; then
      curl -fsSL --connect-timeout 10 --max-time 120 -o "$out" "$p$url" 2>/dev/null \
        && [ -s "$out" ] && return 0
    else
      wget -q --timeout=60 --tries=1 -O "$out" "$p$url" 2>/dev/null \
        && [ -s "$out" ] && return 0
    fi
  done
  rm -f "$out"
  return 1
}

# fetch_release_manifest <输出文件> <版本号>: 从 Release 拉取离线 Ed25519 签名清单 manifest.json
fetch_release_manifest() {
  local out="$1" ver="$2" prefix url
  ver="${ver#v}"
  ver="${ver#V}"
  [ -n "$ver" ] || return 1
  for prefix in "${GH_MIRRORS[@]}"; do
    url="$prefix/$ZP_REPO/releases/download/v$ver/manifest.json"
    rm -f "$out"
    if command -v curl >/dev/null 2>&1; then
      curl -fsSL --connect-timeout 10 --max-time 60 -o "$out" "$url" 2>/dev/null \
        && [ -s "$out" ] && return 0
    else
      wget -q --timeout=60 --tries=1 -O "$out" "$url" 2>/dev/null \
        && [ -s "$out" ] && return 0
    fi
  done
  rm -f "$out"
  return 1
}

# resolve_signing_mode: 读取本地签名策略 (默认 enforce; 仅显式 shadow 才降级)
resolve_signing_mode() {
  if [ "${ZP_SIGNING_MODE:-}" = "shadow" ] || [ "${ZP_SIGNING_MODE:-}" = "enforce" ]; then
    printf '%s' "$ZP_SIGNING_MODE"
    return 0
  fi
  local py mode=""
  py="$(state_python)"
  if [ -n "$py" ] && [ -f "$ZP_HOME/zeroproxy/release_signing.py" ]; then
    mode="$(PYTHONPATH="$ZP_HOME" "$py" -m zeroproxy.release_signing mode --state-file "$STATE_FILE" 2>/dev/null || true)"
  fi
  if [ "$mode" = "shadow" ]; then
    printf 'shadow'
  else
    printf 'enforce'
  fi
}

# fetch_gh_asset <github.com 之后的路径> <输出>: 内核 / 复核产物走 GH_MIRRORS (自建反代优先)
fetch_gh_asset() {
  local path="$1" out="$2" prefix
  for prefix in "${GH_MIRRORS[@]}"; do
    rm -f "$out"
    if curl -fsSL --connect-timeout 10 --max-time 180 -o "$out" "$prefix/$path" 2>/dev/null \
       && [ -s "$out" ]; then
      return 0
    fi
  done
  rm -f "$out"
  return 1
}

# fetch_release_digest <owner/repo> <asset 名正则> → 打印官方 sha256 (拿不到就空)
# 只信任 api.github.com release JSON 的 assets[].digest 字段: 镜像/反代只负责传输,
# 不提供摘要 —— 否则"摘要与产物同源"等于没校验。
fetch_release_digest() {
  local repo="$1" pat="$2" json=""
  command -v python3 >/dev/null 2>&1 || return 0
  json="$(curl -fsSL --max-time 20 "$GH_API/repos/$repo/releases/latest" 2>/dev/null || true)"
  [ -n "$json" ] || return 0
  printf '%s' "$json" | python3 -c '
import json, re, sys
pat = re.compile(sys.argv[1])
try:
    rel = json.loads(sys.stdin.read() or "{}")
except Exception:
    sys.exit(0)
for a in rel.get("assets") or []:
    name = str(a.get("name") or "")
    digest = str(a.get("digest") or "").strip().lower()
    if pat.search(name) and re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        print(digest[7:])
        break
' "$pat" 2>/dev/null || true
}

# install_units <源码目录>: 落 systemd 单元; ZP_HOME 非默认值时同步替换单元里的路径
install_units() {
  local src="$1" f base repl
  repl="$(printf '%s' "$ZP_HOME" | sed -e 's/[\\&|]/\\&/g')"
  for f in "$src"/systemd/*.service; do
    [ -f "$f" ] || continue
    base="$(basename "$f")"
    if [ "$ZP_HOME" = "/opt/zeroproxy" ]; then
      cp -f "$f" "$SYSTEMD_DIR/$base"
    else
      sed "s|/opt/zeroproxy|$repl|g" "$f" > "$SYSTEMD_DIR/$base"
    fi
    chmod 644 "$SYSTEMD_DIR/$base" 2>/dev/null || true
  done
}

# 证书续期钩子 (P2-1): 与 install.sh / 面板 services.install_cert 落的是同一个文件, 内容一致
install_le_hook() {
  local dir="$LETSENCRYPT_DIR/renewal-hooks/deploy"
  local f="$LETSENCRYPT_DIR/renewal-hooks/deploy/zeroproxy-reload.sh"
  mkdir -p "$dir" || return 1
  cat > "$f" <<'HOOK'
#!/bin/sh
# ZeroProxy: Let's Encrypt 续期成功后让 nginx / Xray / Hysteria 2 用上新证书。
# 由 install.sh / upgrade.sh / 面板 services.install_cert 落盘, 内容保持一致。
# (--webroot 签发不会自动 reload, 没有这个钩子就要等到下一次手动续期/apply)
set -u
systemctl reload nginx 2>/dev/null || systemctl restart nginx 2>/dev/null || true
systemctl restart xray 2>/dev/null || true
systemctl restart hysteria2 2>/dev/null || true
HOOK
  chmod 755 "$f" || return 1
  [ -x "$f" ]
}

# 升级失败不留半成品: /tmp 里的下载物与解压目录统一清掉
cleanup_tmp() {
  rm -f /tmp/zp-upgrade.tar.gz /tmp/zp.SHA256SUMS /tmp/xray.zip /tmp/hysteria.tar.gz /tmp/hysteria /tmp/hysteria-dl /tmp/zp-shortcut.log 2>/dev/null || true
  rm -rf /tmp/zp-upgrade-src 2>/dev/null || true
  return 0
}

# ---------- 进度文件 (面板「程序更新」卡片读它) ----------
STEPS=()
PLAN=()
CURRENT=""
STATUS_STATE="running"
STATUS_MSG="升级进行中"
FAIL_DETAIL=""
FROM_VERSION="unknown"
TO_VERSION="unknown"
STARTED_AT="$(date +%s)"
FINISHED_AT=0
CODE_BACKUP=""
ROLLED_BACK=0

json_escape() {
  # 换行必须写成 \n。fail() 的说明是多行文本, 原样嵌进 update.json 会让整份进度
  # 变成非法 JSON, 面板读回来是空对象, 失败原因等于被吞掉。
  printf '%s' "$1" | awk '
    BEGIN { ORS = "" }
    {
      gsub(/\\/, "\\\\")
      gsub(/"/, "\\\"")
      gsub(/\r/, "\\r")
      gsub(/\t/, "\\t")
      if (NR > 1) printf "\\n"
      printf "%s", $0
    }
  '
}

steps_json() {
  local IFS=,
  printf '[%s]' "${STEPS[*]-}"
}

json_array() { # json_array <字符串...> → ["a","b"]
  local out="" it
  for it in "$@"; do
    [ -n "$it" ] || continue          # bash 3.2 下空数组会展开成一个空串, 这里挡掉
    out="${out:+$out,}\"$(json_escape "$it")\""
  done
  printf '[%s]' "$out"
}

#: 这次升级会依次做哪些事 —— 面板拿它渲染"待执行 / 进行中 / 已完成"的步骤清单。
#: 名字必须和下面 add_step 用的一字不差, 否则面板对不上号。
build_plan() {
  PLAN=("备份代码与 state.json" "下载新版本代码" "验证发布签名" "安装新代码" "同步 Python 依赖" "重载 systemd 单元" "安装证书续期钩子")
  # 终端快捷命令: 只有 root 装得了 (/usr/local/bin) —— 条件必须与下面执行处**完全一致**,
  # 否则计划清单与实际步骤对不上 (面板的"待执行/已完成"清单就会错位)
  if [ "$(id -u)" -eq 0 ] && [ -x "$VENV/bin/python" ]; then
    PLAN+=("安装终端快捷命令 (z)")
  fi
  [ "$ZP_UPDATE_CORE" = "1" ] && PLAN+=("升级 Xray Core" "升级 Hysteria 2")
  if [ -f "$STATE_FILE" ]; then
    PLAN+=("按 state.json 重新生成配置并热重载")
  else
    PLAN+=("跳过配置落地")
  fi
  if [ "$ZP_NO_RESTART" = "1" ]; then
    PLAN+=("重启面板")
  else
    PLAN+=("重启面板进程" "面板已就绪")
  fi
  return 0
}

write_status() {
  [ -d "$ZP_HOME/data" ] || return 0
  {
    printf '{\n'
    printf '  "state": "%s",\n' "$STATUS_STATE"
    printf '  "from": "%s",\n' "$(json_escape "$FROM_VERSION")"
    printf '  "to": "%s",\n' "$(json_escape "$TO_VERSION")"
    printf '  "trigger": "%s",\n' "$(json_escape "$ZP_TRIGGER")"
    printf '  "started_at": %s,\n' "$STARTED_AT"
    printf '  "finished_at": %s,\n' "$FINISHED_AT"
    printf '  "rolled_back": %s,\n' "$([ "$ROLLED_BACK" = "1" ] && echo true || echo false)"
    printf '  "current": "%s",\n' "$(json_escape "$CURRENT")"
    printf '  "message": "%s",\n' "$(json_escape "$STATUS_MSG")"
    printf '  "plan": %s,\n' "$(json_array "${PLAN[@]-}")"
    printf '  "steps": %s\n' "$(steps_json)"
    printf '}\n'
  } > "$STATUS_FILE.tmp" 2>/dev/null && mv -f "$STATUS_FILE.tmp" "$STATUS_FILE" 2>/dev/null || true
}

add_step() { # add_step <true|false> <名称> <说明>
  STEPS+=("{\"name\":\"$(json_escape "$2")\",\"ok\":$1,\"detail\":\"$(json_escape "$3")\"}")
  printf '%s %s | %s\n' "$([ "$1" = "true" ] && echo '  OK  ' || echo ' FAIL ')" "$2" "$3" >> "$LOG_FILE"
  write_status          # 面板每 2.5s 轮询一次, 每完成一步就落盘, 进度才是真的在动
}

begin_step() { # begin_step <名称>: 标记"正在做这一步"
  STATUS_MSG="$1"
  CURRENT="$1"
  write_status
}

step() { info "$1"; }
step_log() { info "$1"; printf '== %s\n' "$1" >> "$LOG_FILE"; }

read_version() { # read_version <文件>
  sed -n 's/^__version__ *= *"\([^"]*\)".*/\1/p' "$1" 2>/dev/null | head -1
}

parse_version() { # 输出 "002 003 000" 便于字符串比较
  printf '%s' "$1" | awk -F. '{printf "%03d %03d %03d", $1+0, $2+0, $3+0}'
}

#: 只在「意外退出」时兜底 (正常路径会自己把状态写成 success / failed)
#: 面板升级时脚本是从私有临时副本起的 (update.py 的 stage_script), 收尾要把那份副本删掉。
#: 只认自己的目录名样式, 免得环境变量被写坏时误删别的东西。
cleanup_self_dir() {
  [ -n "${ZP_SELF_DIR:-}" ] || return 0
  case "$ZP_SELF_DIR" in
    /tmp/zeroproxy-update-*|"${TMPDIR:-/tmp}"/zeroproxy-update-*|*/data/update-run/run-*) \
      rm -rf "$ZP_SELF_DIR" 2>/dev/null || true ;;
  esac
  return 0
}

SKIP_STATUS="${SKIP_STATUS:-0}"
MUTATED=0
on_exit() {
  local code=$?
  cleanup_self_dir
  cleanup_tmp
  if [ "$SKIP_STATUS" = "1" ] || [ "$STATUS_STATE" != "running" ]; then
    return 0
  fi
  FINISHED_AT="$(date +%s)"
  STATUS_STATE="failed"
  if [ -n "${FAIL_DETAIL:-}" ]; then
    STATUS_MSG="$FAIL_DETAIL"
    # 停在哪一步就记在哪一步 (下载 / 校验清单都还没 add_step, current 仍是这一步的名字)
    add_step false "${CURRENT:-升级中断}" "$FAIL_DETAIL"
  elif [ "${MUTATED:-0}" = "1" ]; then
    STATUS_MSG="升级中断 (退出码 $code), 已尝试回滚到升级前版本"
    add_step false "升级中断" "退出码 $code; 详见 $LOG_FILE"
  else
    STATUS_MSG="升级中断 (退出码 $code, 未改动现网代码)"
    add_step false "升级中断" "退出码 $code (现网未改动); 详见 $LOG_FILE"
  fi
  # P1-16: 仅在真正开始改写 $ZP_HOME 后才执行回滚; 下载/校验失败不覆写并发 state 且不重启服务
  if [ "${MUTATED:-0}" = "1" ]; then
    rollback
  else
    warn "失败发生在改动现网之前 (MUTATED=0), 保持现网代码与运行服务不变"
  fi
  write_status
  warn "升级失败, 详见 $LOG_FILE"
}

#: 回滚必须是**完整的运行版本回滚** (P2-10): 代码 + 依赖清单 + systemd 单元 + 脚本自身
#: + state.json 一起退回去, 然后 daemon-reload、重新落地配置、再验一次面板 readiness。
#: 之前只回滚代码与 state, 于是"旧代码 + 新依赖 + 新单元"照样起不来, 而且失败得静悄悄。
#: 依赖回滚按升级前拍的 pip freeze 快照装回 (精确版本, 尽力而为; 失败会写进报告)。
rollback() {
  ROLLED_BACK=1
  if [ -z "$CODE_BACKUP" ] || [ ! -d "$CODE_BACKUP" ]; then
    return 0
  fi
  warn "回滚到升级前的代码与运行版本 ..."
  rm -rf "$ZP_HOME/zeroproxy" "$ZP_HOME/static"
  if [ -d "$CODE_BACKUP/zeroproxy" ]; then cp -R "$CODE_BACKUP/zeroproxy" "$ZP_HOME/zeroproxy"; fi
  if [ -d "$CODE_BACKUP/static" ]; then cp -R "$CODE_BACKUP/static" "$ZP_HOME/static"; fi
  if [ -f "$CODE_BACKUP/state.json" ] || [ -f "$CODE_BACKUP/state.db" ]; then
    restore_state_files "$CODE_BACKUP" || warn "状态库回滚失败 (state.json / state.db)"
  fi
  # 依赖清单与脚本自身
  if [ -f "$CODE_BACKUP/requirements.txt" ]; then
    cp -f "$CODE_BACKUP/requirements.txt" "$ZP_HOME/requirements.txt"
  fi
  if [ -f "$CODE_BACKUP/requirements-runtime.lock" ]; then
    cp -f "$CODE_BACKUP/requirements-runtime.lock" "$ZP_HOME/requirements-runtime.lock"
  else
    rm -f "$ZP_HOME/requirements-runtime.lock"
  fi
  # 依赖回滚: 升级前拍的 pip freeze 快照按原样装回 (精确版本, 尽力而为)
  if [ -f "$CODE_BACKUP/pip-freeze.txt" ] && [ -x "$VENV/bin/pip" ]; then
    if "$VENV/bin/pip" install -q -r "$CODE_BACKUP/pip-freeze.txt" >>"$LOG_FILE" 2>&1; then
      ok "依赖已按升级前快照回滚"
    else
      warn "依赖回滚未完全成功 (详见 $LOG_FILE)"
    fi
  fi
  if [ -f "$CODE_BACKUP/upgrade.sh" ]; then
    cp -f "$CODE_BACKUP/upgrade.sh" "$ZP_HOME/upgrade.sh"
    chmod +x "$ZP_HOME/upgrade.sh" 2>/dev/null || true
  fi
  if [ -f "$CODE_BACKUP/uninstall.sh" ]; then
    cp -f "$CODE_BACKUP/uninstall.sh" "$ZP_HOME/uninstall.sh" 2>/dev/null || true
  fi
  # systemd 单元 (升级覆盖过 /etc/systemd/system, 这里按备份逐份换回)
  if [ -d "$CODE_BACKUP/systemd" ] && [ -d "$SYSTEMD_DIR" ]; then
    for _u in "$CODE_BACKUP"/systemd/*.service; do
      [ -f "$_u" ] || continue
      cp -f "$_u" "$SYSTEMD_DIR/$(basename "$_u")" 2>/dev/null || true
    done
    systemctl daemon-reload >/dev/null 2>&1 || true
  fi
  systemctl restart xray hysteria2 nginx zeroproxy >/dev/null 2>&1 || true
  # 回滚后复验: 先按 state.json 重新落地 (旧代码 + 旧配置), 再等面板接口就绪
  ROLLBACK_APPLY="ok"
  if [ -f "$STATE_FILE" ] && [ -x "$VENV/bin/python" ]; then
    if ! env ZP_HOME="$ZP_HOME" PYTHONPATH="$ZP_HOME" "$VENV/bin/python" -m zeroproxy.apply --quiet \
         >>"$LOG_FILE" 2>&1; then
      ROLLBACK_APPLY="apply 失败 (详见 $LOG_FILE)"
    fi
  fi
  ROLLBACK_READY=0
  for _ in $(seq 1 20); do
    if curl -fsS --max-time 3 "http://127.0.0.1:${ZP_BIND_PORT:-9900}/api/info" >/dev/null 2>&1; then
      ROLLBACK_READY=1
      break
    fi
    sleep 1
  done
  if [ "$ROLLBACK_READY" = "1" ]; then
    ok "已回滚 (备份保留在 $BACKUP_DIR); 面板接口已恢复"
  else
    warn "已回滚代码 / 单元 / 依赖清单, 但面板 20 秒内仍未就绪。可操作提示:"
    warn "  1) journalctl -u zeroproxy -n 50   看进程为什么起不来"
    warn "  2) $VENV/bin/pip install -r $ZP_HOME/requirements-runtime.lock   重装依赖 (或按备份里的 pip-freeze.txt 装回)"
    warn "  3) 备份在 $BACKUP_DIR; state.json 未被升级覆盖 (密钥/令牌原样保留)"
    warn "回滚后 apply: $ROLLBACK_APPLY"
  fi
}

run_step() { # run_step <名称> <命令...>
  local name="$1"; shift
  begin_step "$name"
  printf '== %s\n' "$name" >> "$LOG_FILE"
  local out rc
  if out="$("$@" 2>&1)"; then
    rc=0
  else
    rc=$?
  fi
  printf '%s\n' "$out" >> "$LOG_FILE"
  if [ "$rc" -eq 0 ]; then
    add_step true "$name" "完成"
    return 0
  fi
  # 命令内部往往还会再分几步 (apply 的 生成 → 校验 → 重载 → 端口复查)。失败时把
  # 第一条 `FAIL ...` 行挑出来写进 update.json —— 面板的失败横幅就能直接说清卡在
  # 哪一步、为什么, 不用让人去日志里翻那行 JSON。
  local reason
  reason="$(printf '%s\n' "$out" | sed -n 's/^ *FAIL *\(.*\)$/\1/p' | head -1 | zp_clip 200)"
  [ -n "$reason" ] || reason="命令执行失败 (退出码 $rc), 详见日志"
  add_step false "$name" "$reason"
  tail -n 5 "$LOG_FILE" | sed 's/^/    /' >&2
  return 1
}

# ============================================================
step_log "ZeroProxy 一键升级 (触发方式: $ZP_TRIGGER)"
[ "$(id -u)" -eq 0 ] || fail "请以 root 运行 (sudo bash upgrade.sh)"
[ -d "$ZP_HOME" ] || fail "未发现 $ZP_HOME — 这台机器还没有部署 ZeroProxy, 请先跑 install.sh"

FROM_VERSION="$(read_version "$ZP_HOME/zeroproxy/__init__.py")"
FROM_VERSION="${FROM_VERSION:-unknown}"
TO_VERSION="$FROM_VERSION"
mkdir -p "$ZP_HOME/data" "$BACKUP_DIR"
: > "$LOG_FILE"
# 先把状态落成 running 再说: 面板下一轮轮询就能看到"真的开始了", 而不是一直停在
# "升级任务已排队"。这一步也顺带把"脚本根本没起来"和"起来了但某步失败"区分开 ——
# 后者由 trap on_exit 写成 failed, 前者连这一行都写不出来。
STATUS_MSG="升级已开始"
CURRENT="准备中"
write_status

if [ -n "${ZP_REF_OVERRIDE:-}" ]; then ZP_REF="$ZP_REF_OVERRIDE"; fi

if [ ! -f "$STATE_FILE" ]; then
  warn "未发现 $STATE_FILE (面板尚未初始化)。升级会保留占位配置, 初始化请走面板页面。"
fi

# ---------- 0. 只检查版本 ----------
if [ "$ZP_CHECK_ONLY" = "1" ]; then
  SKIP_STATUS=1
  info "当前版本: v$FROM_VERSION"
  if ! REMOTE_VERSION="$(remote_panel_version)"; then
    warn "检查失败: 读不到远端版本 ($ZP_REPO@$ZP_REF)"
    cleanup_self_dir
    exit 1
  fi
  info "远端版本: v$REMOTE_VERSION ($ZP_REPO@$ZP_REF)"
  cleanup_self_dir
  if [ "$(parse_version "$REMOTE_VERSION")" \> "$(parse_version "$FROM_VERSION")" ]; then
    info "有新版本: v$FROM_VERSION → v$REMOTE_VERSION"
    exit 2
  fi
  info "已是最新"
  exit 0
fi

# ---------- 1. 备份 ----------
build_plan
begin_step "备份代码与 state.json"
CODE_BACKUP="$BACKUP_DIR/code-$STAMP"
rm -rf "$CODE_BACKUP"          # 保证目录不存在: 否则 cp -r 会套出 zeroproxy/zeroproxy
mkdir -p "$CODE_BACKUP"
cp -R "$ZP_HOME/zeroproxy" "$CODE_BACKUP/zeroproxy"
cp -R "$ZP_HOME/static" "$CODE_BACKUP/static"
if [ -f "$STATE_FILE" ] || [ -f "$STATE_DB" ]; then
  backup_state_files "$CODE_BACKUP" || fail "备份 state.json / state.db 失败"
fi
# P2-10: 升级会改的**运行版本组成**全部一起备份 —— 只备份代码与 state 的话,
# 回滚出来可能变成"旧代码 + 新依赖 + 新 systemd 单元", 面板照样起不来。
[ -f "$ZP_HOME/requirements.txt" ] && cp -f "$ZP_HOME/requirements.txt" "$CODE_BACKUP/requirements.txt"
[ -f "$ZP_HOME/requirements-runtime.lock" ] && cp -f "$ZP_HOME/requirements-runtime.lock" "$CODE_BACKUP/requirements-runtime.lock"

[ -f "$ZP_HOME/upgrade.sh" ] && cp -f "$ZP_HOME/upgrade.sh" "$CODE_BACKUP/upgrade.sh"
[ -f "$ZP_HOME/uninstall.sh" ] && cp -f "$ZP_HOME/uninstall.sh" "$CODE_BACKUP/uninstall.sh"
if [ -d "$SYSTEMD_DIR" ]; then
  mkdir -p "$CODE_BACKUP/systemd"
  for _u in "$SYSTEMD_DIR"/zeroproxy.service "$SYSTEMD_DIR"/xray.service \
            "$SYSTEMD_DIR"/hysteria2.service "$SYSTEMD_DIR"/zeroproxy-wg.service \
            "$SYSTEMD_DIR"/zeroproxy-wg-userspace.service; do
    [ -f "$_u" ] && cp -f "$_u" "$CODE_BACKUP/systemd/" 2>/dev/null || true
  done
fi
# 升级前的已装依赖快照: rollback 时按它装回 (快照里是精确版本)
"$VENV/bin/pip" freeze > "$CODE_BACKUP/pip-freeze.txt" 2>/dev/null || true
# 只保留最近 5 次备份, 避免长期占盘
if ls -1dt "$BACKUP_DIR"/code-* >/dev/null 2>&1; then
  ls -1dt "$BACKUP_DIR"/code-* 2>/dev/null | tail -n +6 | while read -r old; do rm -rf "$old"; done
fi
ok "已备份当前代码 / 依赖清单 / systemd 单元 / state.json 与 state.db → $CODE_BACKUP"
add_step true "备份代码与 state.json" "$(basename "$CODE_BACKUP") (最近 5 份自动保留; 含单元、依赖清单与 state.db)"

trap on_exit EXIT

# ---------- 2. 下载新代码 ----------
step_log "从 GitHub 下载面板代码 ($ZP_REPO @ $ZP_REF) ..."
begin_step "下载新版本代码"
fetch_tarball() { # fetch_tarball <输出文件>
  local out="$1" url err sha prefix
  err="$(mktemp)"
  ZP_TARBALL_SHA=""
  # 先把分支 / tag 解析成提交 SHA, 再按 SHA 下载 —— `archive/refs/heads/<分支>.tar.gz`
  # 在推送后会被 CDN 缓存一小会儿, 刚发完版就升级会**装到上一个版本的代码**
  # (面板上显示成 "v2.6.28 → v2.6.28", 用户以为没升级)。SHA 是不可变快照, 没有这个问题。
  # 拿不到 SHA 就中止, 不再改下可能过期的分支包。
  sha="$(resolve_commit_sha || true)"
  # 没有提交 SHA 就不下载: 分支包可能是 CDN 上的旧树, 不能当成这次升级成功。
  if [ -z "$sha" ]; then
    DL_ERR="读不到提交 SHA (api.github.com 直连与 github.com commits atom 都失败)"
    return 1
  fi
  # 只下这个提交的不可变快照。镜像顺序与 GH_MIRRORS 相同。
  local -a urls=()
  for prefix in "${GH_MIRRORS[@]}"; do
    urls+=("$prefix/$ZP_REPO/archive/$sha.tar.gz")
  done
  for url in "${urls[@]}"; do
    curl -fsSL --connect-timeout 10 --max-time 180 -o "$out" "$url" 2>"$err" || { rm -f "$out"; continue; }
    if tar -tzf "$out" >/dev/null 2>&1; then note_fetched_sha "$url" "$sha"; rm -f "$err"; return 0; fi
    rm -f "$out"
  done
  DL_ERR="$(tail -1 "$err" 2>/dev/null || true)"
  rm -f "$err"
  return 1
}

rm -f /tmp/zp-upgrade.tar.gz
rm -rf /tmp/zp-upgrade-src
if ! fetch_tarball /tmp/zp-upgrade.tar.gz; then
  fail "代码下载失败: ${DL_ERR:-无法访问 GitHub} (可用 ZP_REPO / ZP_REF 指定镜像仓库)"
fi
mkdir -p /tmp/zp-upgrade-src
tar -xzf /tmp/zp-upgrade.tar.gz -C /tmp/zp-upgrade-src
SRC_DIR="$(find /tmp/zp-upgrade-src -mindepth 1 -maxdepth 1 -type d | head -1)"
[ -f "$SRC_DIR/backend/zeroproxy/main.py" ] || fail "下载的代码不完整: $SRC_DIR"

# ---- 供应链校验 (P1-2): 逐文件比对同一 ref 的 SHA256SUMS ----
# 清单从原始 raw 地址独立取 (镜像只作传输); 任一条不一致就中止 → trap 回滚。
if [ "${ZP_ALLOW_UNVERIFIED:-0}" = "1" ]; then
  warn "ZP_ALLOW_UNVERIFIED=1: 跳过代码包 SHA256SUMS 校验 (不推荐)"
else
  _sums_ref="${ZP_TARBALL_SHA:-$ZP_REF}"
  rm -f /tmp/zp.SHA256SUMS
  if ! fetch_zp_sums /tmp/zp.SHA256SUMS "$_sums_ref"; then
    fail "取不到代码包校验清单 (SHA256SUMS): $ZP_REPO@$_sums_ref
       升级通道必须能独立取到清单; 应急可显式跳过 (不推荐): ZP_ALLOW_UNVERIFIED=1 bash upgrade.sh"
  fi
  if [ -f "$SRC_DIR/SHA256SUMS" ]; then
    _in_pkg="$(sha256_file "$SRC_DIR/SHA256SUMS" 2>/dev/null || true)"
    _raw="$(sha256_file /tmp/zp.SHA256SUMS 2>/dev/null || true)"
    if [ -n "$_in_pkg" ] && [ -n "$_raw" ] && [ "$_in_pkg" != "$_raw" ]; then
      fail "代码包内的 SHA256SUMS 与同 ref 的原始清单不一致 —— 镜像可能被篡改, 已中止升级"
    fi
  fi
  if ! verify_sums_file /tmp/zp.SHA256SUMS "$SRC_DIR"; then
    fail "代码包 SHA256SUMS 校验失败 (文件被改动 / 不完整) —— 已中止升级并回滚
       镜像可能被投毒; 换一个 ref 或镜像重试, 确认无风险时才用 ZP_ALLOW_UNVERIFIED=1。"
  fi
  ok "代码包已按 SHA256SUMS 逐文件校验通过 ($ZP_REPO@$_sums_ref)"
fi

TO_VERSION="$(read_version "$SRC_DIR/backend/zeroproxy/__init__.py")"
TO_VERSION="${TO_VERSION:-unknown}"
ok "代码已就绪 (v$FROM_VERSION → v$TO_VERSION)"
add_step true "下载新版本代码" "v$FROM_VERSION → v$TO_VERSION ($ZP_REPO @ $ZP_REF)"

# ---------- 2.5 验证 Ed25519 发布签名 (Wave B 强制 fail-closed) ----------
# 使用本机已安装的受信任 release_signing.py（绝不用刚下载未验签的新代码自验），
# 校对 Release manifest.json 的 Ed25519 签名 + SHA256SUMS 摘要；失败在 MUTATED=1 前中止。
begin_step "验证发布签名"
SIGNING_MODE="$(resolve_signing_mode)"
if [ "${ZP_ALLOW_UNVERIFIED:-0}" = "1" ]; then
  warn "ZP_ALLOW_UNVERIFIED=1: 跳过 Ed25519 发布签名验证 (不推荐)"
  add_step true "验证发布签名" "已通过 ZP_ALLOW_UNVERIFIED=1 跳过"
else
  _rollback_hint="当前版本（v${FROM_VERSION}）未被改动；如需锁定或回滚已签名版本，请执行：ZP_REF=v${FROM_VERSION} bash upgrade.sh（紧急逃生可将本地 state.json 的 release_signing.mode 临时设为 shadow）。"
  _sig_py="$(state_python)"
  rm -f /tmp/zp.manifest.json
  _sig_ok=0
  _sig_reason=""
  if [ -z "$_sig_py" ] || [ ! -f "$ZP_HOME/zeroproxy/release_signing.py" ]; then
    _sig_reason="本机缺少 release_signing.py 验签模块"
  elif ! fetch_release_manifest /tmp/zp.manifest.json "$TO_VERSION"; then
    _sig_reason="发布签名清单（v${TO_VERSION}/manifest.json）缺失或无法下载"
  else
    if _sig_out="$(PYTHONPATH="$ZP_HOME" "$_sig_py" -m zeroproxy.release_signing verify-file \
        --manifest /tmp/zp.manifest.json --asset-name SHA256SUMS --asset-file /tmp/zp.SHA256SUMS \
        --expected-version "$TO_VERSION" 2>&1)"; then
      _sig_ok=1
    else
      _sig_reason="$(printf '%s' "$_sig_out" | tr '\n\r\t' '   ' | zp_clip 160)"
    fi
  fi
  rm -f /tmp/zp.manifest.json
  if [ "$_sig_ok" = "1" ]; then
    ok "Ed25519 发布签名校验通过 (v$TO_VERSION · mode=$SIGNING_MODE)"
    add_step true "验证发布签名" "Ed25519 验签通过 (v$TO_VERSION)"
  elif [ "$SIGNING_MODE" = "shadow" ]; then
    warn "Ed25519 发布签名未通过（${_sig_reason}）—— 当前处于 shadow 紧急降级模式，放行继续升级"
    add_step true "验证发布签名" "影子降级放行（${_sig_reason}）"
  else
    fail "Ed25519 发布签名校验失败：${_sig_reason} —— 已拒绝升级。${_rollback_hint}"
  fi
fi

# ---------- 3. 替换代码 ----------
step_log "安装新代码 → $ZP_HOME ..."
begin_step "安装新代码"
# P1-16: 从此处起开始覆写 $ZP_HOME, 允许 on_exit 异常时触发完整回滚
MUTATED=1
rm -rf "$ZP_HOME/zeroproxy" "$ZP_HOME/static"
cp -R "$SRC_DIR/backend/zeroproxy" "$ZP_HOME/zeroproxy"
cp -R "$SRC_DIR/backend/static" "$ZP_HOME/static"
cp "$SRC_DIR/backend/requirements.txt" "$ZP_HOME/requirements.txt"
if [ -f "$SRC_DIR/backend/requirements-runtime.lock" ]; then
  cp "$SRC_DIR/backend/requirements-runtime.lock" "$ZP_HOME/requirements-runtime.lock"
fi
rm -rf "$ZP_HOME/zeroproxy/__pycache__" "$ZP_HOME/zeroproxy"/*/__pycache__
# .bak 等遗留件不随代码上服务器 (cp -r 整目录会把包目录里的历史备份一并带走)
find "$ZP_HOME/zeroproxy" -name '*.bak' -delete
# systemd 单元目录可被 ZP_SYSTEMD_DIR 覆盖 (容器 / 演练环境用; 默认就是系统目录)。
# ZP_HOME 不是 /opt/zeroproxy 时, install_units 会同步替换单元里的路径。
if [ -d "$SYSTEMD_DIR" ]; then
  install_units "$SRC_DIR"
else
  warn "未发现 $SYSTEMD_DIR, 跳过 systemd 单元安装 (非 systemd 环境)"
fi
cp "$SRC_DIR/upgrade.sh" "$ZP_HOME/upgrade.sh"
if [ -f "$SRC_DIR/uninstall.sh" ]; then
  cp "$SRC_DIR/uninstall.sh" "$ZP_HOME/uninstall.sh"
fi
chmod +x "$ZP_HOME/upgrade.sh" "$ZP_HOME/uninstall.sh" 2>/dev/null || true
rm -rf /tmp/zp-upgrade.tar.gz /tmp/zp-upgrade-src /tmp/zp.SHA256SUMS
add_step true "安装新代码" "v$FROM_VERSION → v$TO_VERSION ($ZP_HOME)"

# ---------- 4. 依赖 ----------
if [ -f "$ZP_HOME/requirements-runtime.lock" ]; then
  run_step "同步 Python 依赖" "$VENV/bin/pip" install -q -r "$ZP_HOME/requirements-runtime.lock"
else
  run_step "同步 Python 依赖" "$VENV/bin/pip" install -q -r "$ZP_HOME/requirements.txt"
fi
run_step "重载 systemd 单元" systemctl daemon-reload
# 同步低延迟内核网络参数 (仅真实 Linux 且 /etc/sysctl.d 可写时生效, 演练环境自动跳过)
if [ -z "${ZP_SYSCTL_SKIP:-}" ] && [ -d /etc/sysctl.d ] && [ -w /etc/sysctl.d ] && [ -r /proc/sys/net/ipv4/tcp_congestion_control ]; then
  _zp_cc="bbr"
  if grep -qw "bbr3" /proc/sys/net/ipv4/tcp_available_congestion_control 2>/dev/null; then
    _zp_cc="bbr3"
  fi
  cat > /etc/sysctl.d/99-zeroproxy.conf <<SYSCTL
# ZeroProxy 内核优化 (v2.24.0: 低延迟防膨胀 + 高吞吐 QUIC/TCP)
net.core.default_qdisc = fq
net.ipv4.tcp_congestion_control = ${_zp_cc}
net.core.rmem_default = 262144
net.core.wmem_default = 262144
net.core.rmem_max = 67108864
net.core.wmem_max = 67108864
net.core.optmem_max = 65536
net.core.netdev_max_backlog = 16384
net.core.somaxconn = 8192
net.ipv4.udp_rmem_min = 16384
net.ipv4.udp_wmem_min = 16384
net.ipv4.tcp_rmem = 4096 87380 67108864
net.ipv4.tcp_wmem = 4096 65536 67108864
net.ipv4.tcp_mtu_probing = 1
net.ipv4.tcp_fastopen = 3
net.ipv4.tcp_slow_start_after_idle = 0
net.ipv4.tcp_notsent_lowat = 16384
fs.file-max = 1000000
vm.swappiness = 10
SYSCTL
  sysctl --system >/dev/null 2>&1 || true
  if [ -w /proc/sys/net/mptcp/enabled ]; then
    sysctl -w net.mptcp.enabled=1 >/dev/null 2>&1 || true
  fi
fi
# 证书续期钩子 (P2-1): 老部署升级后也要有 —— 自动续期成功但 nginx / Xray 继续用旧证书
# 是"证书突然过期"的根因。内容与 install.sh / services.install_cert 保持一致。
begin_step "安装证书续期钩子"
if install_le_hook; then
  add_step true "安装证书续期钩子" "$LETSENCRYPT_DIR/renewal-hooks/deploy/zeroproxy-reload.sh"
else
  add_step false "安装证书续期钩子" "写入 $LETSENCRYPT_DIR 失败; 续期后需手动 reload nginx / restart xray"
fi
# 终端快捷管理 (z): 老部署升级完也要有 —— 它是"忘记面板密码"时的唯一兜底入口。
# 幂等, 内容随本版本刷新。条件与 build_plan 里那条一模一样 (清单要对得上号)。
if [ "$(id -u)" -eq 0 ] && [ -x "$VENV/bin/python" ]; then
  begin_step "安装终端快捷命令 (z)"
  _zp_home="$ZP_HOME"
  if ZP_HOME="$_zp_home" PYTHONPATH="$_zp_home" "$VENV/bin/python" \
      -m zeroproxy.cli install-shortcut >/tmp/zp-shortcut.log 2>&1; then
    add_step true "安装终端快捷命令 (z)" "$(tail -1 /tmp/zp-shortcut.log | zp_clip 120)"
  else
    add_step false "安装终端快捷命令 (z)" "$(tail -1 /tmp/zp-shortcut.log | zp_clip 120)"
  fi
  rm -f /tmp/zp-shortcut.log
fi

# ---------- 5. 可选: 升级内核二进制 ----------
if [ "$ZP_UPDATE_CORE" = "1" ]; then
  ARCH="$(dpkg --print-architecture 2>/dev/null || uname -m)"
  case "$ARCH" in
    x86_64|amd64) HY_ARCH="amd64" ;;
    aarch64|arm64) HY_ARCH="arm64" ;;
    armv7*|armhf)  HY_ARCH="armv7" ;;
    i386|i686)     HY_ARCH="386" ;;
    *)             HY_ARCH="$ARCH" ;;
  esac
  XRAY_ASSET="Xray-linux-$( [ "$HY_ARCH" = "arm64" ] && echo arm64-v8a || echo 64 ).zip"
  HY_ASSET="hysteria-linux-$HY_ARCH"
  step_log "升级 Xray / Hysteria 2 二进制 (ZP_UPDATE_CORE=1) ..."
  # 内核下载复用 GH_MIRRORS (F-08): 受限网络下"升级面板能过、升级内核卡死"就是这里
  # 只走 GitHub 直连造成的。镜像只作传输, 摘要仍用可选的固定常量校验。
  begin_step "升级 Xray Core"
  if fetch_gh_asset "XTLS/Xray-core/releases/latest/download/$XRAY_ASSET" /tmp/xray.zip; then
    case "$HY_ARCH" in
      arm64) _xray_sha_env="ZP_XRAY_SHA256_ARM64" ; _xray_asset_pat="^Xray-linux-arm64(-v8a)?\.zip$" ;;
      *)     _xray_sha_env="ZP_XRAY_SHA256_AMD64" ; _xray_asset_pat="^Xray-linux-64\.zip$" ;;
    esac
    _xray_expect="${!_xray_sha_env:-}"
    _xray_src="$_xray_sha_env"
    if [ -z "$_xray_expect" ]; then
      _xray_expect="$(fetch_release_digest XTLS/Xray-core "$_xray_asset_pat")"
      _xray_src="GitHub Release API digest"
    fi
    _xray_sha="$(sha256_file /tmp/xray.zip 2>/dev/null || true)"
    if [ -n "$_xray_expect" ] && [ "$(printf '%s' "$_xray_expect" | tr 'A-F' 'a-f')" != "$_xray_sha" ]; then
      warn "Xray 压缩包 SHA256 与 $_xray_src 不一致, 保留现有版本"
      add_step false "升级 Xray Core" "SHA256 校验失败, 已保留现有版本"
    elif [ -z "$_xray_expect" ] && [ "${ZP_ALLOW_UNVERIFIED:-0}" != "1" ]; then
      # fail-closed: 没有可信摘要就不装 —— "只 warn 然后解压到 /usr/local/bin" 等于
      # 把镜像投毒直接变成 root 代码执行 (旧行为)。
      warn "拿不到 Xray 官方 SHA256, 未安装 (实际 ${_xray_sha:-未知})"
      add_step false "升级 Xray Core" "拿不到官方 SHA256, 已保留现有版本 (可设 $_xray_sha_env=<hex> 或 ZP_ALLOW_UNVERIFIED=1)"
    elif unzip -t /tmp/xray.zip >/dev/null 2>&1 \
         && unzip -oq /tmp/xray.zip -d /usr/local/bin && chmod +x /usr/local/bin/xray; then
      _xray_note="SHA256 ✓ $_xray_src"
      [ -n "$_xray_expect" ] || _xray_note="未校验 ZP_ALLOW_UNVERIFIED=1"
      add_step true "升级 Xray Core" "$(/usr/local/bin/xray version 2>/dev/null | head -1) [$_xray_note]"
    else
      add_step false "升级 Xray Core" "压缩包解不开, 已保留现有版本"
    fi
    [ -n "$_xray_expect" ] || warn "未校验 Xray SHA256 (实际 ${_xray_sha:-未知}; 由 ZP_ALLOW_UNVERIFIED=1 显式放行)"
  else
    warn "Xray 下载失败 (镜像与直连都不通), 保留现有版本"
    add_step false "升级 Xray Core" "下载失败, 已保留现有版本"
  fi
  rm -f /tmp/xray.zip

  begin_step "升级 Hysteria 2"
  _hy_downloaded=0
  if fetch_gh_asset "HyNetworks/hysteria/releases/latest/download/$HY_ASSET" /tmp/hysteria-dl; then
    _hy_downloaded=1
  elif curl -fsSL --connect-timeout 10 --max-time 180 -o /tmp/hysteria-dl "https://download.hysteria.network/app/latest/$HY_ASSET" 2>/dev/null && [ -s /tmp/hysteria-dl ]; then
    _hy_downloaded=1
  fi

  if [ "$_hy_downloaded" = "1" ]; then
    case "$HY_ARCH" in
      arm64) _hy_sha_env="ZP_HYSTERIA_SHA256_ARM64" ;;
      *)     _hy_sha_env="ZP_HYSTERIA_SHA256_AMD64" ;;
    esac
    _hy_expect="${!_hy_sha_env:-}"
    _hy_src="$_hy_sha_env"
    if [ -z "$_hy_expect" ]; then
      _hy_expect="$(fetch_release_digest HyNetworks/hysteria "^hysteria-linux-${HY_ARCH}(-v[0-9]+(\.[0-9]+)*)?(\.tar\.gz)?$")"
      _hy_src="GitHub Release API digest"
    fi
    _hy_sha="$(sha256_file /tmp/hysteria-dl 2>/dev/null || true)"
    if [ -n "$_hy_expect" ] && [ "$(printf '%s' "$_hy_expect" | tr 'A-F' 'a-f')" != "$_hy_sha" ]; then
      warn "Hysteria 产物 SHA256 与 $_hy_src 不一致, 保留现有版本"
      add_step false "升级 Hysteria 2" "SHA256 校验失败, 已保留现有版本"
    elif [ -z "$_hy_expect" ] && [ "${ZP_ALLOW_UNVERIFIED:-0}" != "1" ]; then
      warn "拿不到 Hysteria 官方 SHA256, 未安装 (实际 ${_hy_sha:-未知})"
      add_step false "升级 Hysteria 2" "拿不到官方 SHA256, 已保留现有版本 (可设 $_hy_sha_env=<hex> 或 ZP_ALLOW_UNVERIFIED=1)"
    else
      cp -f /tmp/hysteria-dl /usr/local/bin/hysteria.tmp 2>/dev/null && chmod +x /usr/local/bin/hysteria.tmp 2>/dev/null || true
      _hy_note="SHA256 ✓ $_hy_src"
      [ -n "$_hy_expect" ] || _hy_note="未校验 ZP_ALLOW_UNVERIFIED=1"
      if [ -x /usr/local/bin/hysteria.tmp ] && /usr/local/bin/hysteria.tmp version >/dev/null 2>&1; then
        mv -f /usr/local/bin/hysteria.tmp /usr/local/bin/hysteria
        _hy_ver="$(/usr/local/bin/hysteria version 2>/dev/null | grep -iE 'version|v[0-9]' | head -1 | sed 's/^[ \t]*//')"
        [ -n "$_hy_ver" ] || _hy_ver="Hysteria 2"
        add_step true "升级 Hysteria 2" "$_hy_ver [$_hy_note]"
      elif tar -tzf /tmp/hysteria-dl >/dev/null 2>&1 \
           && tar -xzf /tmp/hysteria-dl -C /tmp hysteria \
           && install -m 755 /tmp/hysteria /usr/local/bin/hysteria; then
        _hy_ver="$(/usr/local/bin/hysteria version 2>/dev/null | grep -iE 'version|v[0-9]' | head -1 | sed 's/^[ \t]*//')"
        [ -n "$_hy_ver" ] || _hy_ver="Hysteria 2"
        add_step true "升级 Hysteria 2" "$_hy_ver [$_hy_note]"
      else
        warn "Hysteria 产物校验失败 (非有效可执行文件), 保留现有版本"
        add_step false "升级 Hysteria 2" "产物校验失败, 已保留现有版本"
      fi
      rm -f /usr/local/bin/hysteria.tmp 2>/dev/null || true
    fi
    [ -n "$_hy_expect" ] || warn "未校验 Hysteria SHA256 (实际 ${_hy_sha:-未知}; 由 ZP_ALLOW_UNVERIFIED=1 显式放行)"
  else
    warn "Hysteria 2 下载失败 (镜像、直连与官方源都不通), 保留现有版本"
    add_step false "升级 Hysteria 2" "下载失败, 已保留现有版本"
  fi
  rm -f /tmp/hysteria-dl /tmp/hysteria /tmp/hysteria.tar.gz
fi

# ---------- 6. 按现有配置重新落地 ----------
if [ -f "$STATE_FILE" ]; then
  # 不加 --quiet: 日志里留下逐步骤的 OK / FAIL 行 (失败时面板横幅直接引用 FAIL 行)
  run_step "按 state.json 重新生成配置并热重载" \
    env ZP_HOME="$ZP_HOME" PYTHONPATH="$ZP_HOME" "$VENV/bin/python" -m zeroproxy.apply
else
  begin_step "跳过配置落地"
  add_step true "跳过配置落地" "面板尚未初始化"
fi

# ---------- 7. 重启面板 ----------
if [ "$ZP_NO_RESTART" = "1" ]; then
  begin_step "重启面板"
  add_step true "重启面板" "已按 ZP_NO_RESTART=1 跳过"
  # P1-15: 显式置 PANEL_READY=1, 避免收尾误判 failed 并谎报已回滚
  PANEL_READY=1
else
  run_step "重启面板进程" systemctl restart zeroproxy
  step_log "等待面板就绪 ..."
  begin_step "面板已就绪"
  PANEL_READY=0
  for _ in $(seq 1 30); do
    if curl -fsS --max-time 3 "http://127.0.0.1:${ZP_BIND_PORT:-9900}/api/info" >/dev/null 2>&1; then PANEL_READY=1; break; fi
    sleep 1
  done
  if [ "$PANEL_READY" = "1" ]; then
    add_step true "面板已就绪" "http://127.0.0.1:${ZP_BIND_PORT:-9900}/api/info 可访问"
  else
    add_step false "面板已就绪" "等待 30s 仍无法访问面板接口"
    # 面板未就绪 → 回滚到升级前版本, 避免面板永久不可用
    STATUS_STATE="failed"
    STATUS_MSG="面板升级后未就绪, 已回滚到 v$FROM_VERSION"
    rollback
  fi
fi

# ---------- 8. 收尾 ----------
FINISHED_AT="$(date +%s)"
CURRENT=""
_steps_out="$(steps_json)"
if [ "${ROLLED_BACK:-0}" = "1" ] || [ "${PANEL_READY:-0}" != "1" ]; then
  STATUS_STATE="failed"
  STATUS_MSG="升级失败, 代码已自动回滚到升级前版本"
elif grep -q '"ok":false' <<< "$_steps_out"; then
  # 关键步骤失败判为 failed; 若仅可选步骤失败 (如内核下载未果但已保留现有可用内核),
  # 核心面板已就绪且可用, 判为 success (面板显示 "X 步有告警", 避免因可选内核网络波动阻断更新)
  if grep -qE '"name":"(下载新版本代码|安装新代码|同步 Python 依赖|重载 systemd 单元|按 state\.json 重新生成配置并热重载|面板已就绪)","ok":false' <<< "$_steps_out"; then
    STATUS_STATE="failed"
    STATUS_MSG="升级过程中关键步骤失败, 详见面板「程序更新」卡片"
  else
    STATUS_STATE="success"
    STATUS_MSG="升级完成 (部分可选步骤有告警): v$FROM_VERSION → v$TO_VERSION"
  fi
else
  STATUS_STATE="success"
  STATUS_MSG="升级完成: v$FROM_VERSION → v$TO_VERSION"
fi
write_status

echo
if [ "$STATUS_STATE" = "success" ]; then
  ok "=============================================="
  ok "  ZeroProxy 升级完成: v$FROM_VERSION → v$TO_VERSION"
  ok "  日志: $LOG_FILE"
  ok "  备份: $CODE_BACKUP (最近 5 份会自动保留)"
  ok "=============================================="
else
  warn "升级过程中有步骤失败, 请在面板「程序更新 → 一键更新」里查看详情, 或看 $LOG_FILE"
  exit 1
fi
