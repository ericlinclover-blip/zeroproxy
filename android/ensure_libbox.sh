#!/usr/bin/env bash
# 本地与 CI 都使用同一个锁定 AAR；不存在或摘要不符时重新下载并校验。
set -Eeuo pipefail

ANDROID_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
AAR="$ANDROID_DIR/.tools/libbox-1.14.10.aar"
EXPECTED_SIZE=120030612
EXPECTED_SHA256=f5cc11c29327651560d78cb1d70d46625d9da042c72099148e97b1215eca0fa7
URL="https://github.com/singbox-libbox/libbox-android/releases/download/1.14.10/libbox.aar"

sha256_file() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" | awk '{print $1}'
  else
    shasum -a 256 "$1" | awk '{print $1}'
  fi
}

verify() {
  local file="$1" actual_size actual_sha256
  actual_size="$(wc -c < "$file" | tr -d '[:space:]')"
  actual_sha256="$(sha256_file "$file")"
  if [[ "$actual_size" != "$EXPECTED_SIZE" || "$actual_sha256" != "$EXPECTED_SHA256" ]]; then
    echo "libbox AAR 校验失败: size=$actual_size sha256=$actual_sha256" >&2
    return 1
  fi
}

mkdir -p "$ANDROID_DIR/.tools"
if [[ -f "$AAR" ]] && verify "$AAR"; then
  echo "libbox AAR 已校验: $AAR"
  exit 0
fi

TMP="$AAR.tmp.$$"
trap 'rm -f "$TMP"' EXIT
curl -fL --retry 3 --connect-timeout 20 "$URL" -o "$TMP"
verify "$TMP"
mv -f "$TMP" "$AAR"
trap - EXIT
echo "libbox AAR 已下载并校验: $AAR"
