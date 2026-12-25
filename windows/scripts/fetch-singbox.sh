#!/usr/bin/env bash
# 下载并校验内嵌 sing-box (windows-amd64)。
#
# 与 scripts/build-macos-app.sh 的区别: 这里**钉版本 + 验 SHA256**。
# Mac 构建脚本只按版本名下载不验摘要 (已知缺口), Windows 版补上:
# 摘要与版本一起钉死在下方常量, 下载后逐一比对, 不符即失败退出。
# CI windows job 与本地构建都先跑本脚本, 再 tauri build。
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
CACHE_DIR="$ROOT_DIR/.cache"
BIN_DIR="$ROOT_DIR/src-tauri/binaries"

# ── 钉版区 ─────────────────────────────────────────────────────────────
SINGBOX_VERSION="${ZP_SINGBOX_VERSION:-1.14.10}"
SINGBOX_TARGET="windows-amd64"
# sing-box-1.14.10-windows-amd64.zip 的 SHA256 (2026-12-25 从 GitHub Release 实测)
EXPECTED_SHA256="d7511909646e200c4e37ca518755d9c111d890eb41db7314e88c92c5f8005a77"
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

# 解包: zip 内是 sing-box-<ver>-windows-amd64/{sing-box.exe, libcronet.dll, LICENSE}
EXTRACT_DIR="$CACHE_DIR/extract-${SINGBOX_VERSION}-${SINGBOX_TARGET}"
rm -rf "$EXTRACT_DIR"
mkdir -p "$EXTRACT_DIR"
if command -v unzip >/dev/null 2>&1; then
  unzip -q -o "$CACHE_DIR/$TARBALL" -d "$EXTRACT_DIR"
else
  # Windows 无 unzip 时退回 PowerShell
  powershell -NoProfile -Command "Expand-Archive -Force -LiteralPath '$CACHE_DIR/$TARBALL' -DestinationPath '$EXTRACT_DIR'"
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

echo "    sing-box ${SINGBOX_VERSION} (${SINGBOX_TARGET}) 就绪: $BIN_DIR/"