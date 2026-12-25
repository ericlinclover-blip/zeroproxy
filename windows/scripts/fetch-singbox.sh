#!/usr/bin/env bash
# 下载并校验内嵌 sing-box (windows-amd64) + wintun.dll (TUN 驱动)。
#
# 与 scripts/build-macos-app.sh 的区别: 这里**钉版本 + 验 SHA256**。
# Mac 构建脚本只按版本名下载不验摘要 (已知缺口), Windows 版补上:
# 摘要与版本一起钉死在下方常量, 下载后逐一比对, 不符即失败退出。
# CI windows job 与本地构建都先跑本脚本, 再 tauri build。
# wintun.dll 单独从 wintun.net 拉 (sing-box 官方 zip 不含), 落在
# binaries/ 与 sing-box.exe 同目录 —— rust-tun 运行时 LoadLibrary 要求。
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
CACHE_DIR="$ROOT_DIR/.cache"
BIN_DIR="$ROOT_DIR/src-tauri/binaries"

# ── 钉版区 ─────────────────────────────────────────────────────────────
SINGBOX_VERSION="${ZP_SINGBOX_VERSION:-1.14.10}"
SINGBOX_TARGET="windows-amd64"
# sing-box-1.14.10-windows-amd64.zip 的 SHA256 (2026-12-25 从 GitHub Release 实测)
EXPECTED_SHA256="d7511909646e200c4e37ca518755d9c111d890eb41db7314e88c92c5f8005a77"

# wintun.dll —— TUN 适配器驱动 (sing-box 的 TUN 入站在运行时 LoadLibrary 加载,
# 必须与 sing-box.exe 同目录)。sing-box 官方 zip 不含它, 单独从 wintun.net 拉。
WINTUN_VERSION="${ZP_WINTUN_VERSION:-0.14.1}"
WINTUN_TARBALL="wintun-${WINTUN_VERSION}.zip"
WINTUN_URL="https://www.wintun.net/builds/${WINTUN_TARBALL}"
# wintun-0.14.1.zip 的 SHA256 (2026-12-25 与 wintun.net 页面公示值比对一致)
WINTUN_EXPECTED_SHA256="07c256185d6ee3652e09fa55c0b673e2624b565e02c4b9091c79ca7d2f24ef51"
# ────────────────────────────────────────────────────────────────────────

TARBALL="sing-box-${SINGBOX_VERSION}-${SINGBOX_TARGET}.zip"
URL="https://github.com/SagerNet/sing-box/releases/download/v${SINGBOX_VERSION}/${TARBALL}"

mkdir -p "$CACHE_DIR" "$BIN_DIR"

if [[ "${ZP_SINGBOX_FORCE:-}" != "1" && -s "$CACHE_DIR/$TARBALL" ]]; then
  echo "    sing-box zip 已缓存: $CACHE_DIR/$TARBALL"
else
  echo "==> 下载 $URL"
  curl -fL --retry 3 --connect-timeout 20 -o "$CACHE_DIR/$TARBALL.part" "$URL"
  mv "$CACHE_DIR/$TARBALL.part" "$CACHE_DIR/$TARBALL"
fi

# SHA256 校验 (macOS/Linux 用 shasum 或 sha256sum, Windows git-bash 用 sha256sum)
if command -v sha256sum >/dev/null 2>&1; then
  ACTUAL_SHA256="$(sha256sum "$CACHE_DIR/$TARBALL" | awk '{print $1}')"
else
  ACTUAL_SHA256="$(shasum -a 256 "$CACHE_DIR/$TARBALL" | awk '{print $1}')"
fi
if [[ "$ACTUAL_SHA256" != "$EXPECTED_SHA256" ]]; then
  echo "ERROR: SHA256 不符!" >&2
  echo "  期望: $EXPECTED_SHA256" >&2
  echo "  实际: $ACTUAL_SHA256" >&2
  echo "  文件: $CACHE_DIR/$TARBALL (删除后重跑, 或核对上游是否换了同版本资产)" >&2
  exit 1
fi
echo "    SHA256 校验通过: $ACTUAL_SHA256"

# Git Bash (MSYS) 的 pwd 产出 /d/a/... 式路径, powershell.exe 不认 ——
# windows job 首跑 Expand-Archive 即败在此。调 PowerShell 前转 Windows 路径;
# 非 MSYS 环境 (无 cygpath) 保持原样 (本地 Linux/macOS 不走此分支)。
to_win() {
  if command -v cygpath >/dev/null 2>&1; then
    cygpath -w "$1"
  else
    printf '%s' "$1"
  fi
}

# 解包: zip 内是 sing-box-<ver>-windows-amd64/{sing-box.exe, libcronet.dll, LICENSE}
EXTRACT_DIR="$CACHE_DIR/extract-${SINGBOX_VERSION}-${SINGBOX_TARGET}"
rm -rf "$EXTRACT_DIR"
mkdir -p "$EXTRACT_DIR"
if command -v unzip >/dev/null 2>&1; then
  unzip -q -o "$CACHE_DIR/$TARBALL" -d "$EXTRACT_DIR"
else
  # Windows 无 unzip 时退回 PowerShell
  powershell -NoProfile -Command "Expand-Archive -Force -LiteralPath '$(to_win "$CACHE_DIR/$TARBALL")' -DestinationPath '$(to_win "$EXTRACT_DIR")'"
fi

FOUND_EXE="$(find "$EXTRACT_DIR" -type f -name 'sing-box.exe' | head -n 1)"
if [[ -z "$FOUND_EXE" ]]; then
  echo "ERROR: zip 内未找到 sing-box.exe" >&2
  exit 1
fi
cp "$FOUND_EXE" "$BIN_DIR/sing-box.exe"

# sing-box.exe 依赖同目录 libcronet.dll (HTTP/3 后端), 一并拷出。
# 审查 MIN-9: 硬要求 —— tauri.conf.json resources 无条件打包 binaries/libcronet.dll,
# 缺失时容忍到这里只会在 tauri 构建阶段才炸 (或产出起不来的坏包), 不如当场报错。
FOUND_CRONET="$(find "$EXTRACT_DIR" -type f -name 'libcronet.dll' | head -n 1 || true)"
if [[ -z "$FOUND_CRONET" ]]; then
  echo "ERROR: zip 内未找到 libcronet.dll (sing-box.exe 的运行依赖, resources 打包必需)" >&2
  exit 1
fi
cp "$FOUND_CRONET" "$BIN_DIR/libcronet.dll"

# ── wintun.dll (TUN 驱动, 与 sing-box.exe 同目录) ──────────────────────
if [[ "${ZP_SINGBOX_FORCE:-}" != "1" && -s "$CACHE_DIR/$WINTUN_TARBALL" ]]; then
  echo "    wintun zip 已缓存: $CACHE_DIR/$WINTUN_TARBALL"
else
  echo "==> 下载 $WINTUN_URL"
  curl -fL --retry 3 --connect-timeout 20 -o "$CACHE_DIR/$WINTUN_TARBALL.part" "$WINTUN_URL"
  mv "$CACHE_DIR/$WINTUN_TARBALL.part" "$CACHE_DIR/$WINTUN_TARBALL"
fi

if command -v sha256sum >/dev/null 2>&1; then
  WINTUN_ACTUAL="$(sha256sum "$CACHE_DIR/$WINTUN_TARBALL" | awk '{print $1}')"
else
  WINTUN_ACTUAL="$(shasum -a 256 "$CACHE_DIR/$WINTUN_TARBALL" | awk '{print $1}')"
fi
if [[ "$WINTUN_ACTUAL" != "$WINTUN_EXPECTED_SHA256" ]]; then
  echo "ERROR: wintun SHA256 不符!" >&2
  echo "  期望: $WINTUN_EXPECTED_SHA256" >&2
  echo "  实际: $WINTUN_ACTUAL" >&2
  echo "  文件: $CACHE_DIR/$WINTUN_TARBALL (删除后重跑, 或核对 wintun.net 公示值)" >&2
  exit 1
fi
echo "    wintun SHA256 校验通过: $WINTUN_ACTUAL"

WINTUN_EXTRACT="$CACHE_DIR/extract-wintun-${WINTUN_VERSION}"
rm -rf "$WINTUN_EXTRACT"
mkdir -p "$WINTUN_EXTRACT"
if command -v unzip >/dev/null 2>&1; then
  unzip -q -o "$CACHE_DIR/$WINTUN_TARBALL" -d "$WINTUN_EXTRACT"
else
  powershell -NoProfile -Command "Expand-Archive -Force -LiteralPath '$(to_win "$CACHE_DIR/$WINTUN_TARBALL")' -DestinationPath '$(to_win "$WINTUN_EXTRACT")'"
fi

# zip 内布局: wintun/bin/{amd64,arm,arm64,x86}/wintun.dll —— 只取 amd64。
FOUND_WINTUN="$(find "$WINTUN_EXTRACT" -type f -path '*amd64*wintun.dll' | head -n 1)"
if [[ -z "$FOUND_WINTUN" ]]; then
  echo "ERROR: wintun zip 内未找到 amd64/wintun.dll (TUN 入站运行依赖, resources 打包必需)" >&2
  exit 1
fi
cp "$FOUND_WINTUN" "$BIN_DIR/wintun.dll"

echo "    sing-box ${SINGBOX_VERSION} (${SINGBOX_TARGET}) + wintun ${WINTUN_VERSION} 就绪: $BIN_DIR/"