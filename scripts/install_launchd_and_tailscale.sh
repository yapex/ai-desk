#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
PLIST_SRC="$SCRIPT_DIR/com.yapex.wiki-desk.plist"
PLIST_DST="$HOME/Library/LaunchAgents/com.yapex.wiki-desk.plist"
DOMAIN="gui/$(id -u)"
LABEL="com.yapex.wiki-desk"

"$SCRIPT_DIR/build_macos_app_launcher.sh"

(cd "$ROOT_DIR/frontend" && /opt/homebrew/bin/pnpm build)

mkdir -p "$HOME/Library/LaunchAgents" "$HOME/Library/Logs"
cp "$PLIST_SRC" "$PLIST_DST"
plutil -lint "$PLIST_DST"

# Always use bootout + bootstrap rather than `launchctl kickstart -k` so WikiDeskServer forwards SIGTERM cleanly.
launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
for _ in 1 2 3 4 5 6 7 8; do
  if ! lsof -nP -iTCP:8785,8786 -sTCP:LISTEN >/dev/null 2>&1; then
    break
  fi
  sleep 1
done
if lsof -nP -iTCP:8785,8786 -sTCP:LISTEN >/dev/null 2>&1; then
  echo "ERROR: Port 8785 or 8786 is still occupied after launchctl bootout:" >&2
  lsof -nP -iTCP:8785,8786 -sTCP:LISTEN >&2
  exit 1
fi
launchctl bootstrap "$DOMAIN" "$PLIST_DST"
sleep 2

/opt/homebrew/bin/tailscale serve --bg --https=8785 --yes http://127.0.0.1:8785

echo "--- launchctl state ---"
launchctl print "$DOMAIN/$LABEL" | grep -E 'state =|pid =' || true
echo "--- listening ports ---"
lsof -nP -iTCP:8785,8786 -sTCP:LISTEN || true
echo "--- tailscale serve status ---"
/opt/homebrew/bin/tailscale serve status
LAN_IP="$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null || true)"
LOCAL_HOST="$(scutil --get LocalHostName 2>/dev/null || true)"
echo "--- LAN access hints ---"
if [[ -n "$LAN_IP" ]]; then
  echo "Wi-Fi/LAN IP URL: http://${LAN_IP}:8786/"
fi
if [[ -n "$LOCAL_HOST" ]]; then
  echo "mDNS URL:         http://${LOCAL_HOST}.local:8786/"
fi
