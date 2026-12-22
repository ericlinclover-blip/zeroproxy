#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
MAC_DIR="$ROOT_DIR/macos"
CACHE_DIR="$MAC_DIR/.cache"
DIST_DIR="$MAC_DIR/dist"
APP_NAME="ZeroProxy"
APP_BUNDLE="$DIST_DIR/${APP_NAME}.app"

APP_VERSION="${ZP_MAC_VERSION:-1.0.0}"
SINGBOX_VERSION="${ZP_SINGBOX_VERSION:-1.14.10}"

HOST_ARCH="$(uname -m)"
if [[ "$HOST_ARCH" == "arm64" ]]; then
  TARGET_ARCH="${ZP_MAC_ARCH:-arm64}"
else
  TARGET_ARCH="${ZP_MAC_ARCH:-amd64}"
fi

mkdir -p "$CACHE_DIR" "$DIST_DIR"

echo "==> [1/5] Preparing sing-box v${SINGBOX_VERSION} (darwin-${TARGET_ARCH})"
SINGBOX_BIN=""
if [[ -n "${ZP_SINGBOX_BIN:-}" && -x "$ZP_SINGBOX_BIN" ]]; then
  SINGBOX_BIN="$ZP_SINGBOX_BIN"
else
  CACHED_SB="$CACHE_DIR/sing-box-${SINGBOX_VERSION}-darwin-${TARGET_ARCH}"
  if [[ ! -x "$CACHED_SB" ]]; then
    TARBALL="sing-box-${SINGBOX_VERSION}-darwin-${TARGET_ARCH}.tar.gz"
    URL="https://github.com/SagerNet/sing-box/releases/download/v${SINGBOX_VERSION}/${TARBALL}"
    echo "    Downloading $URL"
    curl -fL --retry 3 --connect-timeout 15 -o "$CACHE_DIR/$TARBALL" "$URL"
    EXTRACT_DIR="$CACHE_DIR/extract-${SINGBOX_VERSION}-${TARGET_ARCH}"
    rm -rf "$EXTRACT_DIR"
    mkdir -p "$EXTRACT_DIR"
    tar -xzf "$CACHE_DIR/$TARBALL" -C "$EXTRACT_DIR"
    FOUND="$(find "$EXTRACT_DIR" -type f -name sing-box | head -n 1)"
    if [[ -z "$FOUND" ]]; then
      echo "ERROR: sing-box binary not found inside $TARBALL" >&2
      exit 1
    fi
    cp "$FOUND" "$CACHED_SB"
    chmod +x "$CACHED_SB"
  fi
  SINGBOX_BIN="$CACHED_SB"
fi
echo "    sing-box ready: $("$SINGBOX_BIN" version | head -n 1)"

echo "==> [2/5] Generating Liquid Glass AppIcon.icns"
ICONSET_DIR="$CACHE_DIR/AppIcon.iconset"
ICNS_FILE="$CACHE_DIR/AppIcon.icns"
rm -rf "$ICONSET_DIR" "$ICNS_FILE"
swift "$MAC_DIR/scripts/gen_icon.swift" "$ICONSET_DIR"
iconutil -c icns "$ICONSET_DIR" -o "$ICNS_FILE"

echo "==> [3/5] Building ZeroProxyMac (Swift Release)"
(cd "$MAC_DIR" && swift build -c release)
BIN_DIR="$(cd "$MAC_DIR" && swift build -c release --show-bin-path)"
BUILT_EXE="$BIN_DIR/ZeroProxyMac"
if [[ ! -x "$BUILT_EXE" ]]; then
  echo "ERROR: compiled binary missing at $BUILT_EXE" >&2
  exit 1
fi

echo "==> [4/5] Assembling ${APP_BUNDLE}"
rm -rf "$APP_BUNDLE"
mkdir -p "$APP_BUNDLE/Contents/MacOS" "$APP_BUNDLE/Contents/Resources/bin"
cp "$BUILT_EXE" "$APP_BUNDLE/Contents/MacOS/ZeroProxy"
cp "$SINGBOX_BIN" "$APP_BUNDLE/Contents/Resources/bin/sing-box"
cp "$ICNS_FILE" "$APP_BUNDLE/Contents/Resources/AppIcon.icns"
chmod +x "$APP_BUNDLE/Contents/MacOS/ZeroProxy" "$APP_BUNDLE/Contents/Resources/bin/sing-box"

cat > "$APP_BUNDLE/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleDevelopmentRegion</key>
  <string>zh_CN</string>
  <key>CFBundleDisplayName</key>
  <string>ZeroProxy</string>
  <key>CFBundleExecutable</key>
  <string>ZeroProxy</string>
  <key>CFBundleIconFile</key>
  <string>AppIcon</string>
  <key>CFBundleIdentifier</key>
  <string>com.zeroproxy.mac</string>
  <key>CFBundleInfoDictionaryVersion</key>
  <string>6.0</string>
  <key>CFBundleName</key>
  <string>ZeroProxy</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>CFBundleShortVersionString</key>
  <string>${APP_VERSION}</string>
  <key>CFBundleVersion</key>
  <string>1</string>
  <key>LSApplicationCategoryType</key>
  <string>public.app-category.utilities</string>
  <key>LSMinimumSystemVersion</key>
  <string>14.0</string>
  <key>NSHighResolutionCapable</key>
  <true/>
  <key>NSAppTransportSecurity</key>
  <dict>
    <key>NSAllowsArbitraryLoads</key>
    <true/>
  </dict>
  <key>CFBundleURLTypes</key>
  <array>
    <dict>
      <key>CFBundleTypeRole</key>
      <string>Viewer</string>
      <key>CFBundleURLName</key>
      <string>com.zeroproxy.mac.pair</string>
      <key>CFBundleURLSchemes</key>
      <array>
        <string>zeroproxy</string>
      </array>
    </dict>
  </array>
  <key>CFBundleDocumentTypes</key>
  <array>
    <dict>
      <key>CFBundleTypeName</key>
      <string>ZeroProxy Connect Profile</string>
      <key>CFBundleTypeRole</key>
      <string>Viewer</string>
      <key>LSHandlerRank</key>
      <string>Owner</string>
      <key>LSItemContentTypes</key>
      <array>
        <string>com.zeroproxy.connect-profile</string>
      </array>
    </dict>
  </array>
  <key>UTExportedTypeDeclarations</key>
  <array>
    <dict>
      <key>UTTypeConformsTo</key>
      <array>
        <string>public.json</string>
      </array>
      <key>UTTypeDescription</key>
      <string>ZeroProxy Zero-Parameter Connect Profile</string>
      <key>UTTypeIdentifier</key>
      <string>com.zeroproxy.connect-profile</string>
      <key>UTTypeTagSpecification</key>
      <dict>
        <key>public.filename-extension</key>
        <array>
          <string>zpconnect</string>
        </array>
      </dict>
    </dict>
  </array>
</dict>
</plist>
EOF

echo "==> [5/5] Code signing ${APP_BUNDLE}"
SIGN_ID="${ZP_CODESIGN_ID:-}"
if [[ -z "$SIGN_ID" ]]; then
  SIGN_ID="$(security find-identity -v -p codesigning 2>/dev/null | awk -F'"' '/Apple Development|Developer ID Application/{print $2; exit}' || true)"
fi
if [[ -z "$SIGN_ID" ]]; then
  SIGN_ID="-"
fi
echo "    Using signing identity: $SIGN_ID"

codesign --force --sign "$SIGN_ID" "$APP_BUNDLE/Contents/Resources/bin/sing-box"
codesign --force --deep --sign "$SIGN_ID" "$APP_BUNDLE"
codesign --verify --deep --strict "$APP_BUNDLE"

ZIP_OUT="$DIST_DIR/${APP_NAME}-macOS-${TARGET_ARCH}.zip"
rm -f "$ZIP_OUT"
ditto -c -k --sequesterRsrc --keepParent "$APP_BUNDLE" "$ZIP_OUT"

echo ""
echo "Build succeeded:"
echo "  App: $APP_BUNDLE"
echo "  Zip: $ZIP_OUT"
