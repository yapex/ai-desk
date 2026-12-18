#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
PUB_DIR="$ROOT_DIR/frontend/public"
SVG_SRC="$PUB_DIR/icon.svg"

if [[ ! -f "$SVG_SRC" ]]; then
  echo "Missing source SVG: $SVG_SRC" >&2
  exit 1
fi

TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/wiki-desk-icons.XXXXXX")"
trap 'rm -rf "$TMP_DIR"' EXIT

# 1. Rounded icons (for browser tabs, desktop PWA install, any-purpose manifest icons)
/opt/homebrew/bin/rsvg-convert -w 32 -h 32 "$SVG_SRC" -o "$PUB_DIR/favicon-32.png"
/opt/homebrew/bin/rsvg-convert -w 192 -h 192 "$SVG_SRC" -o "$PUB_DIR/icon-192.png"
/opt/homebrew/bin/rsvg-convert -w 512 -h 512 "$SVG_SRC" -o "$PUB_DIR/icon-512.png"

# 2. Full-bleed variant (no transparent rounded corners) for iOS apple-touch-icon & maskable safe zone
FULLBLEED_SVG="$TMP_DIR/icon-fullbleed.svg"
python3 - "$SVG_SRC" "$FULLBLEED_SVG" <<'PY'
import re, sys
src, dst = sys.argv[1], sys.argv[2]
txt = open(src, encoding="utf-8").read()
# Replace rounded outer rect with full-bleed background and drop inner border stroke
txt = re.sub(r'<rect width="128" height="128" rx="28" fill="url\(#wd-bg\)"/>',
             '<rect width="128" height="128" fill="url(#wd-bg)"/>', txt)
txt = re.sub(r'<rect x="1" y="1" width="126" height="126"[^>]*/>\n?', '', txt)
# Wrap foreground groups in a slightly inset scale (0.86 around center 64,64) for maskable safe-zone
fg_start = txt.find('<!-- Back dossier')
fg_end = txt.rfind('</svg>')
head = txt[:fg_start]
body = txt[fg_start:fg_end]
out = f'{head}<g transform="translate(64 64) scale(0.86) translate(-64 -64)">\n{body}</g>\n</svg>\n'
open(dst, "w", encoding="utf-8").write(out)
PY

/opt/homebrew/bin/rsvg-convert -w 180 -h 180 "$FULLBLEED_SVG" -o "$PUB_DIR/apple-touch-icon.png"
/opt/homebrew/bin/rsvg-convert -w 512 -h 512 "$FULLBLEED_SVG" -o "$PUB_DIR/icon-maskable-512.png"

ls -lh "$PUB_DIR"/icon* "$PUB_DIR"/apple-touch-icon.png "$PUB_DIR"/favicon-32.png
