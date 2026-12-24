#!/usr/bin/env bash
set -euo pipefail

APPLY=0
TARGET_ROOT="${TARGET_ROOT:-$HOME/invest_data}"

usage() {
  cat <<'EOF'
Usage: migrate_to_invest_data.sh [--target <dir>] [--apply]

Non-destructively consolidates legacy AI Desk host directories into a single
unified root directory (default: ~/invest_data). Never deletes source files.
Default mode is dry-run; pass --apply to copy files.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --target) TARGET_ROOT="$2"; shift 2 ;;
    --apply) APPLY=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *)
      echo "ERROR: Unknown option: $1" >&2
      usage >&2
      exit 1
      ;;
  esac
done

echo "=== AI Desk Unified Data Root Migration ==="
echo "Target root: $TARGET_ROOT"
if [[ "$APPLY" -eq 1 ]]; then
  echo "Mode: APPLY (non-destructive copy; source directories untouched)"
else
  echo "Mode: DRY-RUN (pass --apply to execute)"
fi
echo ""

copy_dir() {
  local label="$1"
  local src="$2"
  local dst="$3"
  if [[ ! -d "$src" ]]; then
    echo "[SKIP] $label (missing: $src)"
    return 0
  fi
  local sz
  sz="$(du -sh "$src" 2>/dev/null | awk '{print $1}' || echo '?')"
  if [[ "$APPLY" -eq 1 ]]; then
    mkdir -p "$dst"
    echo "[COPY] $label ($sz): $src -> $dst"
    rsync -a --exclude='.DS_Store' "$src/" "$dst/"
  else
    echo "[PLAN] $label ($sz): $src -> $dst"
  fi
}

copy_file() {
  local label="$1"
  local src="$2"
  local dst="$3"
  if [[ ! -f "$src" ]]; then
    echo "[SKIP] $label (missing: $src)"
    return 0
  fi
  if [[ "$APPLY" -eq 1 ]]; then
    mkdir -p "$(dirname "$dst")"
    echo "[COPY] $label: $src -> $dst"
    cp -p "$src" "$dst"
  else
    echo "[PLAN] $label: $src -> $dst"
  fi
}

copy_dir "state" "$HOME/.local/state/ai-desk" "$TARGET_ROOT/state"
copy_dir "wiki:yapex_ob" "$HOME/workspace/yapex_ob" "$TARGET_ROOT/wikis/yapex_ob"
copy_dir "wiki:warren_buffett_wiki" "$HOME/workspace/warren_buffett_wiki" "$TARGET_ROOT/wikis/warren_buffett_wiki"
copy_dir "ir-materials" "$HOME/workspace/ir-materials" "$TARGET_ROOT/ir-materials"
copy_dir "invest-db" "$HOME/workspace/invest-db" "$TARGET_ROOT/invest-db"
copy_dir "cache:invest_data" "$HOME/.cache/invest_data" "$TARGET_ROOT/state/cache/invest_data"
copy_file "pi:auth.json" "$HOME/.pi/agent/auth.json" "$TARGET_ROOT/auth/auth.json"
copy_file "pi:models.json" "$HOME/.pi/agent/models.json" "$TARGET_ROOT/auth/models.json"
copy_file "pi:models-store.json" "$HOME/.pi/agent/models-store.json" "$TARGET_ROOT/auth/models-store.json"
copy_dir "addon:vic-dig" "/Users/Shared/workspace/vic-dig" "$TARGET_ROOT/addons/vic-dig"
copy_dir "addon:geminidock-archive" "$HOME/workspace/gemini-dock/sandbox/archive" "$TARGET_ROOT/addons/geminidock-archive"
copy_file "addon:tracking.json" "$HOME/.gemini/config/skills/portfolio-tracker/config/tracking.json" "$TARGET_ROOT/addons/tracking.json"

echo ""
if [[ "$APPLY" -eq 1 ]]; then
  echo "Done. Source directories were NOT modified or deleted."
  echo "You can now launch with: AI_DESK_DATA_ROOT=$TARGET_ROOT docker compose up -d"
else
  echo "Dry-run complete. Re-run with --apply to copy into $TARGET_ROOT."
fi
