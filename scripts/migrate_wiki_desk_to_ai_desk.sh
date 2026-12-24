#!/usr/bin/env bash
set -euo pipefail

# Non-destructive migration from ~/.local/state/wiki-desk to ~/.local/state/ai-desk.
# Dry-run by default; pass --apply to copy state without deleting the legacy directory.

SRC_DIR="${LEGACY_DATA_DIR:-$HOME/.local/state/wiki-desk}"
DST_DIR="${NEW_DATA_DIR:-$HOME/.local/state/ai-desk}"
APPLY=0

if [[ "${1:-}" == "--apply" ]]; then
  APPLY=1
elif [[ $# -gt 0 ]]; then
  echo "Usage: $0 [--apply]" >&2
  exit 2
fi

if [[ ! -d "$SRC_DIR" ]]; then
  echo "No legacy directory found at: $SRC_DIR"
  exit 0
fi

echo "Source: $SRC_DIR"
echo "Target: $DST_DIR"

if [[ -e "$DST_DIR" ]]; then
  echo "Target already exists: $DST_DIR (skipping overwrite for safety)."
  exit 0
fi

if [[ "$APPLY" -eq 0 ]]; then
  echo "[DRY-RUN] Would copy $SRC_DIR -> $DST_DIR (keeping legacy dir intact)"
  if [[ -f "$SRC_DIR/wiki_desk.sqlite" ]]; then
    echo "[DRY-RUN] Would duplicate wiki_desk.sqlite -> ai_desk.sqlite"
  fi
  echo "Run with --apply to execute."
  exit 0
fi

cp -a "$SRC_DIR" "$DST_DIR"
if [[ -f "$DST_DIR/wiki_desk.sqlite" && ! -f "$DST_DIR/ai_desk.sqlite" ]]; then
  cp -p "$DST_DIR/wiki_desk.sqlite" "$DST_DIR/ai_desk.sqlite"
fi

echo "Migration complete. Legacy directory preserved at $SRC_DIR"
