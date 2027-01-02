#!/usr/bin/env bash
set -euo pipefail

ANDROID_DIR="$(cd "$(dirname "$0")" && pwd)"
MODE="${1:-offline}"

case "$MODE" in
  offline)
    node "$ANDROID_DIR/check.js" --offline
    ;;
  online)
    node "$ANDROID_DIR/check.js" --online
    ;;
  build)
    bash "$ANDROID_DIR/ensure_libbox.sh"
    (cd "$ANDROID_DIR" && ./gradlew --no-daemon assembleDebug)
    ;;
  *)
    echo "usage: $0 [offline|online|build]" >&2
    exit 2
    ;;
esac
