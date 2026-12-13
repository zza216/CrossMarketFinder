#!/usr/bin/env bash
# Build & bundle CrossMarketFinder.app (the notch / menu-bar controller) with swiftc.
set -euo pipefail
cd "$(dirname "$0")"

APP_NAME="CrossMarketFinder"
DISPLAY_NAME="Cross Market Finder"
BUILD_CONFIG="${1:-release}"
BIN_DIR=".build"
BIN_PATH="${BIN_DIR}/${APP_NAME}"
APP_DIR="${APP_NAME}.app"

mkdir -p "${BIN_DIR}"
OPT="-O"
[[ "${BUILD_CONFIG}" == "debug" ]] && OPT="-Onone -g"

# Pin the deployment target; the toolchain default is newer than the OS and
# Launch Services would reject the app with error -10825.
TARGET="$(uname -m)-apple-macosx14.0"

echo "==> Compiling (${BUILD_CONFIG}, ${TARGET})…"
# shellcheck disable=SC2086
swiftc ${OPT} -swift-version 5 \
  -target "${TARGET}" \
  -framework AppKit \
  -parse-as-library \
  Sources/CrossMarketNotch/*.swift \
  -o "${BIN_PATH}"

echo "==> Assembling ${APP_DIR}…"
rm -rf "${APP_DIR}"
mkdir -p "${APP_DIR}/Contents/MacOS" "${APP_DIR}/Contents/Resources"
cp "${BIN_PATH}" "${APP_DIR}/Contents/MacOS/${APP_NAME}"

# App icon (Finder/Dock), prebuilt as Assets/AppIcon.icns
if [[ -f Assets/AppIcon.icns ]]; then
  cp Assets/AppIcon.icns "${APP_DIR}/Contents/Resources/AppIcon.icns"
else
  echo "note: Assets/AppIcon.icns missing — app will use the generic icon"
fi

cat > "${APP_DIR}/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleName</key><string>${APP_NAME}</string>
    <key>CFBundleDisplayName</key><string>${DISPLAY_NAME}</string>
    <key>CFBundleExecutable</key><string>${APP_NAME}</string>
    <key>CFBundleIdentifier</key><string>local.crossmarket.notch</string>
    <key>CFBundleIconFile</key><string>AppIcon</string>
    <key>CFBundlePackageType</key><string>APPL</string>
    <key>CFBundleShortVersionString</key><string>0.2.0</string>
    <key>CFBundleVersion</key><string>1</string>
    <key>LSMinimumSystemVersion</key><string>14.0</string>
    <key>LSUIElement</key><true/>
    <key>NSHighResolutionCapable</key><true/>
</dict>
</plist>
PLIST

codesign --force --deep --sign - "${APP_DIR}" 2>/dev/null || \
  echo "note: codesign skipped (fine for local use)"

echo "==> Done: ${APP_DIR}"
echo "    open ${APP_DIR}"
