#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC_C="$SCRIPT_DIR/ai_desk_launcher.c"
APP_DIR="${AI_DESK_APP_DIR:-${WIKI_DESK_APP_DIR:-$HOME/Applications/AIDeskServer.app}}"
BIN_OUT="$APP_DIR/Contents/MacOS/AIDeskServer"
PLIST_OUT="$APP_DIR/Contents/Info.plist"
BUNDLE_ID="com.yapex.ai-desk.server"
FORCE=0

if [[ "${1:-}" == "--force" ]]; then
  FORCE=1
elif [[ $# -gt 0 ]]; then
  echo "Usage: $0 [--force]" >&2
  exit 2
fi

if [[ "$FORCE" -eq 0 && -x "$BIN_OUT" && -f "$PLIST_OUT" && "$BIN_OUT" -nt "$SRC_C" ]]; then
  echo "Preserving existing signed bundle at $APP_DIR (pass --force to rebuild)."
  exit 0
fi

if [[ ! -f "$SRC_C" ]]; then
  echo "Missing launcher source: $SRC_C" >&2
  exit 1
fi

mkdir -p "$APP_DIR/Contents/MacOS"

TMP_BIN="$APP_DIR/Contents/MacOS/.AIDeskServer.tmp.$$"
trap 'rm -f "$TMP_BIN"' EXIT

/usr/bin/clang -std=c99 -O2 -Wall -Wextra -o "$TMP_BIN" "$SRC_C"
chmod 0755 "$TMP_BIN"
mv -f "$TMP_BIN" "$BIN_OUT"

cat > "$PLIST_OUT" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key>
  <string>AIDeskServer</string>
  <key>CFBundleDisplayName</key>
  <string>AIDeskServer</string>
  <key>CFBundleExecutable</key>
  <string>AIDeskServer</string>
  <key>CFBundleIdentifier</key>
  <string>com.yapex.ai-desk.server</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>CFBundleShortVersionString</key>
  <string>2.0</string>
  <key>CFBundleVersion</key>
  <string>2</string>
  <key>LSUIElement</key>
  <true/>
</dict>
</plist>
EOF

/usr/bin/plutil -lint "$PLIST_OUT"
/usr/bin/codesign --force --sign - --identifier "$BUNDLE_ID" "$APP_DIR"
/usr/bin/codesign -dv --verbose=2 "$APP_DIR" 2>&1
