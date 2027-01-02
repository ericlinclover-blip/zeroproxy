#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
MAC_DIR="$ROOT_DIR/macos"
CACHE_DIR="$MAC_DIR/.cache"
DIST_DIR="$MAC_DIR/dist"
APP_NAME="ZeroProxy"
APP_BUNDLE="$DIST_DIR/${APP_NAME}.app"

# 版本号: ZP_MAC_VERSION 显式给最好; 没给就从 Swift 源里读 appVersion (唯一事实来源),
# 读不到才报错 —— 以前缺省写死 1.0.0: 漏传参数就会产出一个 Info.plist 写 1.0.0、应用
# 自报 1.3.x 的包 (自更新/面板比对全部错位)。
APP_VERSION="${ZP_MAC_VERSION:-}"
if [[ -z "$APP_VERSION" ]]; then
  APP_VERSION="$(sed -n 's/^ *static let appVersion = "\(.*\)"/\1/p' "$MAC_DIR/Sources/ZeroProxyMac/Services/ConnectionController.swift" | head -n1)"
fi
if [[ -z "$APP_VERSION" ]]; then
  echo "ERROR: 读不到客户端版本号 —— 设 ZP_MAC_VERSION=<x.y.z> 或检查 ConnectionController.appVersion" >&2
  exit 1
fi
echo "==> [0/5] Client version: ${APP_VERSION}"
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
# swift build 永远按宿主架构编译 —— ZP_MAC_ARCH=amd64 在 Apple Silicon 上不会真的产出
# x86_64 二进制。核对 lipo 架构, 不匹配就拒绝打包 (否则会发出一个"名字是 amd64、
# 里面是 arm64"的包, Intel 用户拿到跑不起来)。
WANT_MACHO="arm64"
[[ "$TARGET_ARCH" == "amd64" ]] && WANT_MACHO="x86_64"
if ! lipo -archs "$BUILT_EXE" 2>/dev/null | tr ' ' '\n' | grep -x "$WANT_MACHO" >/dev/null; then
  echo "ERROR: 产物架构 ($(lipo -archs "$BUILT_EXE" 2>/dev/null)) 与 TARGET_ARCH=$TARGET_ARCH ($WANT_MACHO) 不一致 —— 本机只能在宿主架构上构建" >&2
  exit 1
fi
if ! lipo -archs "$SINGBOX_BIN" 2>/dev/null | tr ' ' '\n' | grep -x "$WANT_MACHO" >/dev/null; then
  echo "ERROR: 内嵌 sing-box 架构 ($(lipo -archs "$SINGBOX_BIN" 2>/dev/null)) 与 TARGET_ARCH=$TARGET_ARCH 不一致" >&2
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
  <string>${APP_VERSION}</string>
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

echo "==> [5/6] Code signing ${APP_BUNDLE}"
SIGN_ID="${ZP_CODESIGN_ID:-}"
if [[ -z "$SIGN_ID" ]]; then
  SIGN_ID="$(security find-identity -v -p codesigning 2>/dev/null | awk -F'"' '/Developer ID Application|Apple Development/{print $2; exit}' || true)"
fi
if [[ -z "$SIGN_ID" ]]; then
  SIGN_ID="-"
fi
echo "    Using signing identity: $SIGN_ID"

IS_DEV_ID=0
if [[ "$SIGN_ID" == Developer\ ID\ Application:* ]]; then
  IS_DEV_ID=1
fi

if [[ "$IS_DEV_ID" == "1" ]]; then
  codesign --force --options runtime --timestamp --sign "$SIGN_ID" "$APP_BUNDLE/Contents/Resources/bin/sing-box"
  codesign --force --deep --options runtime --timestamp --sign "$SIGN_ID" "$APP_BUNDLE"
else
  codesign --force --sign "$SIGN_ID" "$APP_BUNDLE/Contents/Resources/bin/sing-box"
  codesign --force --deep --sign "$SIGN_ID" "$APP_BUNDLE"
fi
codesign --verify --deep --strict "$APP_BUNDLE"

echo "==> [6/6] Packaging ${APP_NAME}-macOS-${TARGET_ARCH}.dmg"
DMG_STAGE="$CACHE_DIR/dmg-stage-${TARGET_ARCH}"
DMG_BG="$CACHE_DIR/dmg-bg.png"
DMG_RW="$CACHE_DIR/${APP_NAME}-rw.dmg"
DMG_OUT="$DIST_DIR/${APP_NAME}-macOS-${TARGET_ARCH}.dmg"

rm -rf "$DMG_STAGE" "$DMG_RW" "$DMG_OUT"
mkdir -p "$DMG_STAGE/.background"
swift "$MAC_DIR/scripts/gen_dmg_bg.swift" "$DMG_BG"
cp "$DMG_BG" "$DMG_STAGE/.background/bg.png"
cp -R "$APP_BUNDLE" "$DMG_STAGE/${APP_NAME}.app"
ln -s /Applications "$DMG_STAGE/Applications"
cp "$ICNS_FILE" "$DMG_STAGE/.VolumeIcon.icns"

# Create temporary read-write DMG sized with headroom for Finder metadata
hdiutil create -volname "$APP_NAME" -srcfolder "$DMG_STAGE" -ov -format UDRW -fs HFS+ "$DMG_RW" >/dev/null

MOUNT_DIR="/Volumes/${APP_NAME}"
if [[ -d "$MOUNT_DIR" ]]; then
  hdiutil detach "$MOUNT_DIR" -force >/dev/null 2>&1 || true
fi

ATTACH_OUT="$(hdiutil attach -readwrite -noverify -noautoopen "$DMG_RW")"
DEV_DISK="$(echo "$ATTACH_OUT" | awk '/\/Volumes\//{print $1; exit}')"
VOL_PATH="$(echo "$ATTACH_OUT" | awk '/\/Volumes\//{for(i=3;i<=NF;i++) printf "%s%s",$i,(i==NF?"":" "); exit}')"

if [[ -n "$VOL_PATH" && -d "$VOL_PATH" ]]; then
  # Mark custom volume icon attribute if SetFile is available
  if command -v SetFile >/dev/null 2>&1; then
    SetFile -a C "$VOL_PATH" || true
  elif [[ -x /usr/bin/SetFile ]]; then
    /usr/bin/SetFile -a C "$VOL_PATH" || true
  fi
  # Apply crisp drag-to-Applications Finder window geometry (best-effort in GUI sessions)
  osascript >/dev/null 2>&1 <<OSA || true
tell application "Finder"
  tell disk "${APP_NAME}"
    open
    set current view of container window to icon view
    set toolbar visible of container window to false
    set statusbar visible of container window to false
    set the bounds of container window to {260, 180, 860, 560}
    set viewOptions to the icon view options of container window
    set arrangement of viewOptions to not arranged
    set icon size of viewOptions to 112
    set background picture of viewOptions to file ".background:bg.png"
    set position of item "${APP_NAME}.app" of container window to {168, 195}
    set position of item "Applications" of container window to {432, 195}
    close
    open
    update without registering applications
    delay 1
    close
  end tell
end tell
OSA
  sync
  hdiutil detach "$DEV_DISK" >/dev/null 2>&1 || hdiutil detach "$VOL_PATH" -force >/dev/null 2>&1 || true
fi

hdiutil convert "$DMG_RW" -format UDZO -imagekey zlib-level=9 -o "$DMG_OUT" >/dev/null
rm -f "$DMG_RW"

if [[ "$IS_DEV_ID" == "1" ]]; then
  codesign --force --timestamp --sign "$SIGN_ID" "$DMG_OUT"
  if [[ -n "${ZP_NOTARY_PROFILE:-}" ]]; then
    echo "==> [Notary] Submitting ${DMG_OUT} to Apple Notarization (profile: ${ZP_NOTARY_PROFILE})"
    xcrun notarytool submit "$DMG_OUT" --keychain-profile "$ZP_NOTARY_PROFILE" --wait
    xcrun stapler staple "$DMG_OUT"
  fi
fi

ZIP_OUT="$DIST_DIR/${APP_NAME}-macOS-${TARGET_ARCH}.zip"
rm -f "$ZIP_OUT"
ditto -c -k --sequesterRsrc --keepParent "$APP_BUNDLE" "$ZIP_OUT"

echo ""
echo "Build succeeded:"
echo "  App: $APP_BUNDLE"
echo "  DMG: $DMG_OUT"
echo "  Zip: $ZIP_OUT"
