#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
PLIST_SRC="$SCRIPT_DIR/com.yapex.ai-desk.plist"
PLIST_DST="$HOME/Library/LaunchAgents/com.yapex.ai-desk.plist"
DOMAIN="gui/$(id -u)"
LABEL="com.yapex.ai-desk"
LEGACY_LABEL="com.yapex.wiki-desk"

"$SCRIPT_DIR/build_macos_app_launcher.sh"

(cd "$ROOT_DIR/frontend" && /opt/homebrew/bin/pnpm build)

if [[ -d "$HOME/.local/state/wiki-desk" && ! -d "$HOME/.local/state/ai-desk" ]]; then
  echo "HINT: Legacy state dir detected at ~/.local/state/wiki-desk."
  echo "      Run: $SCRIPT_DIR/migrate_wiki_desk_to_ai_desk.sh --apply"
fi

AI_DESK_BIN_PATH="$ROOT_DIR/.venv/bin/ai-desk"
if [[ ! -x "$AI_DESK_BIN_PATH" ]]; then
  echo "ERROR: Expected executable not found at $AI_DESK_BIN_PATH" >&2
  echo "       Run '/opt/homebrew/bin/uv sync' in $ROOT_DIR first." >&2
  exit 1
fi

mkdir -p "$HOME/Library/LaunchAgents" "$HOME/Library/Logs"
ROOT_DIR_VAL="$ROOT_DIR" AI_DESK_BIN_VAL="$AI_DESK_BIN_PATH" PLIST_SRC_VAL="$PLIST_SRC" PLIST_DST_VAL="$PLIST_DST" \
  python3 - <<'PY'
import os, pathlib, plistlib

src = pathlib.Path(os.environ["PLIST_SRC_VAL"])
dst = pathlib.Path(os.environ["PLIST_DST_VAL"])
home = os.environ["HOME"]

def expand_home(val):
    if isinstance(val, str):
        return val.replace("__HOME__", home)
    if isinstance(val, list):
        return [expand_home(x) for x in val]
    if isinstance(val, dict):
        return {k: expand_home(v) for k, v in val.items()}
    return val

with src.open("rb") as fh:
    data = expand_home(plistlib.load(fh))
data["WorkingDirectory"] = os.environ["ROOT_DIR_VAL"]
env = dict(data.get("EnvironmentVariables") or {})
env["AI_DESK_BIN"] = os.environ["AI_DESK_BIN_VAL"]
data["EnvironmentVariables"] = env
with dst.open("wb") as fh:
    plistlib.dump(data, fh)
PY
plutil -lint "$PLIST_DST"

# Always use bootout + bootstrap rather than `launchctl kickstart -k` so AIDeskServer forwards SIGTERM cleanly.
launchctl bootout "$DOMAIN/$LEGACY_LABEL" 2>/dev/null || true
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
