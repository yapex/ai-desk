#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

echo "Starting wiki-desk backend (:8785) + frontend dev server (:5173)..."
/opt/homebrew/bin/uv run wiki-desk --host 127.0.0.1 --port 8785 &
BACK_PID=$!

trap 'kill "$BACK_PID" 2>/dev/null || true' EXIT INT TERM

cd "$ROOT_DIR/frontend"
/opt/homebrew/bin/pnpm dev
