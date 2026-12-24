#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"

NON_INTERACTIVE=0
DRY_RUN=0
OUTPUT_DIR="$ROOT_DIR"
IMPORT_PATH=""
SKIP_BUILD=0
HOST_PORT="${AI_DESK_HOST_PORT:-8785}"
IMAGE_TAG="${AI_DESK_IMAGE:-ai-desk:local}"

usage() {
  cat <<'EOF'
Usage: deploy_mac.sh [options]

Options:
  --non-interactive       Use defaults and environment variables without prompting
  --dry-run               Generate .env and docker-compose.override.yml without launching Docker
  --output-dir <dir>      Directory to write .env and docker-compose.override.yml (default: repo root)
  --import <tar.gz>       Import prebuilt image archive via docker load before launching
  --skip-build            Skip building image if not found locally
  --port <port>           Host port to bind (default: 8785)
  --image <image:tag>     Docker image tag (default: ai-desk:local)
  -h, --help              Show this help
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --non-interactive)
      NON_INTERACTIVE=1
      shift
      ;;
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    --output-dir)
      OUTPUT_DIR="$2"
      shift 2
      ;;
    --import)
      IMPORT_PATH="$2"
      shift 2
      ;;
    --skip-build)
      SKIP_BUILD=1
      shift
      ;;
    --port)
      HOST_PORT="$2"
      shift 2
      ;;
    --image)
      IMAGE_TAG="$2"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "ERROR: Unknown option: $1" >&2
      usage >&2
      exit 1
      ;;
  esac
done

prompt_input() {
  local label="$1"
  local default_val="$2"
  if [[ "$NON_INTERACTIVE" -eq 1 ]]; then
    printf '%s' "$default_val"
    return 0
  fi
  local ans=""
  if [[ -n "$default_val" ]]; then
    read -r -p "$label [$default_val]: " ans || true
    printf '%s' "${ans:-$default_val}"
  else
    read -r -p "$label: " ans || true
    printf '%s' "$ans"
  fi
}

prompt_secret() {
  local label="$1"
  local default_val="$2"
  if [[ "$NON_INTERACTIVE" -eq 1 ]]; then
    printf '%s' "$default_val"
    return 0
  fi
  local ans=""
  if [[ -n "$default_val" ]]; then
    read -r -s -p "$label [press Enter to keep existing env]: " ans || true
    echo "" >&2
    printf '%s' "${ans:-$default_val}"
  else
    read -r -s -p "$label (leave blank if set in env later): " ans || true
    echo "" >&2
    printf '%s' "$ans"
  fi
}

prompt_yn() {
  local label="$1"
  local default_yn="$2"
  if [[ "$NON_INTERACTIVE" -eq 1 ]]; then
    [[ "$default_yn" == "1" || "$default_yn" == "y" || "$default_yn" == "Y" ]] && printf '1' || printf '0'
    return 0
  fi
  local hint="y/N"
  if [[ "$default_yn" == "1" || "$default_yn" == "y" || "$default_yn" == "Y" ]]; then
    hint="Y/n"
  fi
  local ans=""
  read -r -p "$label [$hint]: " ans || true
  if [[ -z "$ans" ]]; then
    [[ "$default_yn" == "1" || "$default_yn" == "y" || "$default_yn" == "Y" ]] && printf '1' || printf '0'
    return 0
  fi
  case "$(printf '%s' "$ans" | tr '[:upper:]' '[:lower:]')" in
    y|yes|1) printf '1' ;;
    *) printf '0' ;;
  esac
}

yaml_quote() {
  local s="$1"
  s="${s//\\/\\\\}"
  s="${s//\"/\\\"}"
  printf '"%s"' "$s"
}

add_path_map() {
  local host_p="$1"
  local cont_p="$2"
  [[ -z "$host_p" || -z "$cont_p" ]] && return 0
  local pair="${host_p}=${cont_p}"
  if [[ -z "$HOST_PATH_MAP" ]]; then
    HOST_PATH_MAP="$pair"
  else
    HOST_PATH_MAP="${HOST_PATH_MAP};${pair}"
  fi
}

# 1. Check Docker & Compose (skip in dry-run)
if [[ "$DRY_RUN" -eq 0 ]]; then
  if ! command -v docker >/dev/null 2>&1; then
    echo "ERROR: docker not found. Please install OrbStack or Docker Desktop first." >&2
    exit 1
  fi
  if ! docker compose version >/dev/null 2>&1; then
    echo "ERROR: 'docker compose' plugin not available." >&2
    exit 1
  fi
  if ! docker info >/dev/null 2>&1; then
    echo "ERROR: Docker daemon is not running. Start OrbStack / Docker Desktop and retry." >&2
    exit 1
  fi
fi

mkdir -p "$OUTPUT_DIR"
OUTPUT_DIR="$(cd "$OUTPUT_DIR" && pwd)"

echo "=== AI Desk Mac One-Click Deployment ==="
echo "Output dir: $OUTPUT_DIR"

# 2. Auto-detect host paths
DEF_STATE_DIR="${AI_DESK_HOST_STATE_DIR:-$HOME/.local/state/ai-desk}"
DEF_IR_DIR="${AI_DESK_HOST_IR_DIR:-$HOME/workspace/ir-materials}"
DEF_INVEST_DB_DIR="${AI_DESK_HOST_INVEST_DB_DIR:-$HOME/workspace/invest-db}"
DEF_PI_AUTH_DIR="${AI_DESK_HOST_PI_AUTH_DIR:-$HOME/.pi/agent}"
DEF_WIKIS_DIR="${AI_DESK_HOST_WIKIS_DIR:-$OUTPUT_DIR/.docker-data/wikis}"
DEF_YAPEX_OB="$HOME/workspace/yapex_ob"
DEF_BUFFETT_WIKI="$HOME/workspace/warren_buffett_wiki"
DEF_VIC_DIG="/Users/Shared/workspace/vic-dig"
DEF_TRACKING="$HOME/.gemini/config/skills/portfolio-tracker/config/tracking.json"
DEF_GD_ARCHIVE="$HOME/workspace/gemini-dock/sandbox/archive"
DEF_INVEST_SKILLS="$HOME/workspace/invest-skills/skills"
DEF_OB_WIKI="$HOME/workspace/yapex-skills/ob-wiki"

HOST_STATE_DIR="$(prompt_input 'State/SQLite directory' "$DEF_STATE_DIR")"
HOST_IR_DIR="$(prompt_input 'ir-materials directory' "$DEF_IR_DIR")"
HOST_INVEST_DB_DIR="$(prompt_input 'invest-db directory' "$DEF_INVEST_DB_DIR")"
HOST_PI_AUTH_DIR="$(prompt_input 'Pi auth dir (~/.pi/agent or empty isolated dir)' "$DEF_PI_AUTH_DIR")"

WIKI_MOUNTS=""
HOST_PATH_MAP=""
PROD_VAULT_CONTAINER="/data/wikis/yapex_ob"

if [[ -n "${AI_DESK_HOST_WIKIS_LIST:-}" ]]; then
  WIKI_MOUNTS="$AI_DESK_HOST_WIKIS_LIST"
else
  if [[ -d "$DEF_YAPEX_OB" ]]; then
    if [[ "$(prompt_yn "Mount yapex_ob ($DEF_YAPEX_OB)?" '1')" == "1" ]]; then
      WIKI_MOUNTS="${WIKI_MOUNTS:+$WIKI_MOUNTS;}${DEF_YAPEX_OB}"
    fi
  fi
  if [[ -d "$DEF_BUFFETT_WIKI" ]]; then
    if [[ "$(prompt_yn "Mount warren_buffett_wiki ($DEF_BUFFETT_WIKI)?" '1')" == "1" ]]; then
      WIKI_MOUNTS="${WIKI_MOUNTS:+$WIKI_MOUNTS;}${DEF_BUFFETT_WIKI}"
    fi
  fi
fi

# 3. Choose primary LLM for isolated Pi Agent
PI_PROVIDER="${AI_DESK_PI_PROVIDER:-google}"
PI_MODEL="${AI_DESK_PI_MODEL:-gemini-2.5-pro}"
PI_THINKING="${AI_DESK_PI_THINKING:-xhigh}"
PI_API_KEY="${AI_DESK_PI_API_KEY:-}"
PI_BASE_URL="${AI_DESK_PI_BASE_URL:-}"

GEMINI_KEY="${GEMINI_API_KEY:-}"
ANTHROPIC_KEY="${ANTHROPIC_API_KEY:-}"
OPENAI_KEY="${OPENAI_API_KEY:-}"
DEEPSEEK_KEY="${DEEPSEEK_API_KEY:-}"
OPENROUTER_KEY="${OPENROUTER_API_KEY:-}"

if [[ "$NON_INTERACTIVE" -eq 0 ]]; then
  echo ""
  echo "Select primary LLM provider for isolated Pi Agent:"
  echo "  1) google          (Gemini API Key / Ultra credits)"
  echo "  2) anthropic       (Claude API Key)"
  echo "  3) openai          (OpenAI API Key)"
  echo "  4) deepseek        (DeepSeek API Key)"
  echo "  5) openrouter      (OpenRouter API Key)"
  echo "  6) google-ai-ultra (OAuth 7-day grant via ~/.pi/agent/auth.json)"
  echo "  7) custom          (Custom OpenAI-compatible gateway / Ollama)"
  LLM_CHOICE="$(prompt_input 'Choice (1-7)' '1')"
  case "$LLM_CHOICE" in
    1)
      PI_PROVIDER="google"
      PI_MODEL="$(prompt_input 'Model ID' 'gemini-2.5-pro')"
      GEMINI_KEY="$(prompt_secret 'GEMINI_API_KEY' "$GEMINI_KEY")"
      PI_API_KEY="$GEMINI_KEY"
      ;;
    2)
      PI_PROVIDER="anthropic"
      PI_MODEL="$(prompt_input 'Model ID' 'claude-sonnet-4-20250514')"
      ANTHROPIC_KEY="$(prompt_secret 'ANTHROPIC_API_KEY' "$ANTHROPIC_KEY")"
      PI_API_KEY="$ANTHROPIC_KEY"
      ;;
    3)
      PI_PROVIDER="openai"
      PI_MODEL="$(prompt_input 'Model ID' 'gpt-4.1')"
      OPENAI_KEY="$(prompt_secret 'OPENAI_API_KEY' "$OPENAI_KEY")"
      PI_API_KEY="$OPENAI_KEY"
      ;;
    4)
      PI_PROVIDER="deepseek"
      PI_MODEL="$(prompt_input 'Model ID' 'deepseek-chat')"
      DEEPSEEK_KEY="$(prompt_secret 'DEEPSEEK_API_KEY' "$DEEPSEEK_KEY")"
      PI_API_KEY="$DEEPSEEK_KEY"
      ;;
    5)
      PI_PROVIDER="openrouter"
      PI_MODEL="$(prompt_input 'Model ID' 'google/gemini-2.5-pro')"
      OPENROUTER_KEY="$(prompt_secret 'OPENROUTER_API_KEY' "$OPENROUTER_KEY")"
      PI_API_KEY="$OPENROUTER_KEY"
      ;;
    6)
      PI_PROVIDER="google-ai-ultra"
      PI_MODEL="$(prompt_input 'Model ID' 'gemini-helium')"
      ;;
    7)
      PI_PROVIDER="$(prompt_input 'Custom provider ID' 'ollama')"
      PI_MODEL="$(prompt_input 'Model ID' 'qwen2.5:14b')"
      PI_BASE_URL="$(prompt_input 'Base URL' 'http://host.docker.internal:11434/v1')"
      PI_API_KEY="$(prompt_secret 'API Key (blank for local gateway)' "$PI_API_KEY")"
      ;;
    *)
      echo "Unrecognized choice '$LLM_CHOICE', defaulting to google/gemini-2.5-pro."
      PI_PROVIDER="google"
      PI_MODEL="gemini-2.5-pro"
      ;;
  esac
fi

# 4. Optional host bridges & features
ENABLE_GEMINIDOCK="${AI_DESK_ENABLE_GEMINIDOCK:-0}"
ENABLE_MAGPIE="${AI_DESK_ENABLE_MAGPIE:-0}"
MINERU_URL="${AI_DESK_MINERU_URL:-}"
CURATE_ENABLED="${AI_DESK_CURATE_CRON_ENABLED:-0}"
CURATE_TIME="${AI_DESK_CURATE_TIME:-23:30}"
LIVE_MOUNT_SKILLS="${AI_DESK_LIVE_MOUNT_SKILLS:-0}"
BIND_ADDR="${AI_DESK_BIND_ADDR:-127.0.0.1}"

FWD_HTTP_PROXY="${HTTP_PROXY:-${http_proxy:-${LOCAL_PROXY:-}}}"
FWD_HTTPS_PROXY="${HTTPS_PROXY:-${https_proxy:-${FWD_HTTP_PROXY:-}}}"
FWD_NO_PROXY="${NO_PROXY:-${no_proxy:-host.docker.internal,127.0.0.1,localhost,::1}}"

if [[ "$NON_INTERACTIVE" -eq 0 ]]; then
  echo ""
  echo "Optional macOS host bridges & features:"
  ENABLE_GEMINIDOCK="$(prompt_yn 'Enable host GeminiDock (:8790, Gemini coding plan quota)?' "$ENABLE_GEMINIDOCK")"
  if [[ "$(prompt_yn 'Enable host MinerU GPU PDF parser (:8792)? (No = PyMuPDF fallback)' '0')" == "1" ]]; then
    MINERU_URL="http://host.docker.internal:8792"
  else
    MINERU_URL=""
  fi
  ENABLE_MAGPIE="$(prompt_yn 'Enable host Magpie local gateway (:3425)?' "$ENABLE_MAGPIE")"
  CURATE_ENABLED="$(prompt_yn "Enable nightly session curation ($CURATE_TIME)?" "$CURATE_ENABLED")"
  if [[ -d "$DEF_INVEST_SKILLS" || -d "$DEF_OB_WIKI" ]]; then
    LIVE_MOUNT_SKILLS="$(prompt_yn 'Live-mount local invest-skills & ob-wiki (dev mode, overrides snapshot)?' "$LIVE_MOUNT_SKILLS")"
  fi
  if [[ "$(prompt_yn 'Expose on LAN (bind 0.0.0.0 instead of 127.0.0.1)?' '0')" == "1" ]]; then
    BIND_ADDR="0.0.0.0"
  else
    BIND_ADDR="127.0.0.1"
  fi
  if [[ -n "$FWD_HTTP_PROXY" ]]; then
    if [[ "$(prompt_yn "Forward host proxy ($FWD_HTTP_PROXY -> host.docker.internal)?" '1')" == "0" ]]; then
      FWD_HTTP_PROXY=""
      FWD_HTTPS_PROXY=""
    fi
  fi
fi

# Build host -> container path mappings for link resolution
add_path_map "$HOST_IR_DIR" "/data/ir-materials"
add_path_map "$HOST_INVEST_DB_DIR" "/data/invest-db"

# Build docker-compose.override.yml volumes
OVERRIDE_VOLUMES=""
append_vol() {
  local spec="$1"
  OVERRIDE_VOLUMES="${OVERRIDE_VOLUMES}      - $(yaml_quote "$spec")"$'\n'
}

if [[ -n "$WIKI_MOUNTS" ]]; then
  IFS=';' read -r -a _wiki_arr <<< "$WIKI_MOUNTS"
  for wp in "${_wiki_arr[@]}"; do
    wp="${wp#"${wp%%[![:space:]]*}"}"
    wp="${wp%"${wp##*[![:space:]]}"}"
    [[ -z "$wp" ]] && continue
    wname="$(basename "$wp")"
    append_vol "${wp}:/data/wikis/${wname}:rw"
    add_path_map "$wp" "/data/wikis/${wname}"
  done
fi

if [[ -d "$DEF_VIC_DIG" ]]; then
  append_vol "${DEF_VIC_DIG}:/data/vic-dig:ro"
fi
if [[ -f "$DEF_TRACKING" ]]; then
  append_vol "${DEF_TRACKING}:/data/config/tracking.json:ro"
fi
if [[ -d "$DEF_GD_ARCHIVE" ]]; then
  append_vol "${DEF_GD_ARCHIVE}:/data/geminidock-archive:ro"
  add_path_map "$DEF_GD_ARCHIVE" "/data/geminidock-archive"
fi
if [[ "$LIVE_MOUNT_SKILLS" == "1" ]]; then
  if [[ -d "$DEF_INVEST_SKILLS" ]]; then
    append_vol "${DEF_INVEST_SKILLS}:/opt/ai-desk/invest-skills:ro"
  fi
  if [[ -d "$DEF_OB_WIKI" ]]; then
    append_vol "${DEF_OB_WIKI}:/opt/ai-desk/ob-wiki:ro"
  fi
fi

if [[ -n "$MINERU_URL" ]]; then
  MINERU_ENABLED="1"
else
  MINERU_ENABLED="0"
fi

# 5. Write .env (chmod 600) and docker-compose.override.yml
ENV_FILE="$OUTPUT_DIR/.env"
OVERRIDE_FILE="$OUTPUT_DIR/docker-compose.override.yml"

cat > "$ENV_FILE" <<EOF
# Generated by scripts/deploy_mac.sh on $(date -u +%Y-%m-%dT%H:%M:%SZ)
AI_DESK_IMAGE=${IMAGE_TAG}
AI_DESK_CONTAINER_NAME=${AI_DESK_CONTAINER_NAME:-ai-desk}
AI_DESK_BIND_ADDR=${BIND_ADDR}
AI_DESK_HOST_PORT=${HOST_PORT}
TZ=${TZ:-Asia/Shanghai}

AI_DESK_PI_PROVIDER=${PI_PROVIDER}
AI_DESK_PI_MODEL=${PI_MODEL}
AI_DESK_PI_THINKING=${PI_THINKING}
AI_DESK_PI_API_KEY=${PI_API_KEY}
AI_DESK_PI_BASE_URL=${PI_BASE_URL}

GEMINI_API_KEY=${GEMINI_KEY}
ANTHROPIC_API_KEY=${ANTHROPIC_KEY}
OPENAI_API_KEY=${OPENAI_KEY}
DEEPSEEK_API_KEY=${DEEPSEEK_KEY}
OPENROUTER_API_KEY=${OPENROUTER_KEY}

AI_DESK_ENABLE_GEMINIDOCK=${ENABLE_GEMINIDOCK}
AI_DESK_GEMINI_DOCK_URL=${AI_DESK_GEMINI_DOCK_URL:-http://host.docker.internal:8790}
AI_DESK_ENABLE_MAGPIE=${ENABLE_MAGPIE}
AI_DESK_MAGPIE_URL=${AI_DESK_MAGPIE_URL:-http://host.docker.internal:3425/v1}
MINERU_SERVICE_ENABLED=${MINERU_ENABLED}
AI_DESK_MINERU_URL=${MINERU_URL}
AI_DESK_OLLAMA_URL=${AI_DESK_OLLAMA_URL:-http://host.docker.internal:11434/v1}

HTTP_PROXY=${FWD_HTTP_PROXY}
HTTPS_PROXY=${FWD_HTTPS_PROXY}
NO_PROXY=${FWD_NO_PROXY}
AI_DESK_REWRITE_LOOPBACK_PROXY=1

AI_DESK_HOST_PATH_MAP=${HOST_PATH_MAP}
AI_DESK_PROD_VAULT_PATH=${PROD_VAULT_CONTAINER}

AI_DESK_CURATE_CRON_ENABLED=${CURATE_ENABLED}
AI_DESK_CURATE_TIME=${CURATE_TIME}

AI_DESK_HOST_STATE_DIR=${HOST_STATE_DIR}
AI_DESK_HOST_WIKIS_DIR=${DEF_WIKIS_DIR}
AI_DESK_HOST_IR_DIR=${HOST_IR_DIR}
AI_DESK_HOST_INVEST_DB_DIR=${HOST_INVEST_DB_DIR}
AI_DESK_HOST_PI_AUTH_DIR=${HOST_PI_AUTH_DIR}
EOF
chmod 600 "$ENV_FILE"

if [[ -n "$OVERRIDE_VOLUMES" ]]; then
  cat > "$OVERRIDE_FILE" <<EOF
# Generated by scripts/deploy_mac.sh
services:
  ai-desk:
    volumes:
${OVERRIDE_VOLUMES}
EOF
else
  cat > "$OVERRIDE_FILE" <<'EOF'
# Generated by scripts/deploy_mac.sh (no extra host mounts)
services: {}
EOF
fi

echo "Wrote: $ENV_FILE (mode 600)"
echo "Wrote: $OVERRIDE_FILE"

if [[ "$DRY_RUN" -eq 1 ]]; then
  echo "[deploy] --dry-run complete; skipping image build and container start."
  exit 0
fi

# 6. Import or build image
if [[ -n "$IMPORT_PATH" ]]; then
  echo "[deploy] Importing image from $IMPORT_PATH..."
  docker load -i "$IMPORT_PATH"
fi

if ! docker image inspect "$IMAGE_TAG" >/dev/null 2>&1; then
  if [[ "$SKIP_BUILD" -eq 1 ]]; then
    echo "ERROR: Image '$IMAGE_TAG' not found locally and --skip-build was set." >&2
    exit 1
  fi
  echo "[deploy] Image '$IMAGE_TAG' not found locally; building..."
  "$SCRIPT_DIR/build_docker_image.sh" --tag "$IMAGE_TAG"
fi

# Ensure host mount directories exist before launch
mkdir -p "$HOST_STATE_DIR" "$DEF_WIKIS_DIR" "$HOST_IR_DIR" "$HOST_INVEST_DB_DIR" "$HOST_PI_AUTH_DIR"

# Safety guard: refuse to silently collide with an existing host process on target port
CONTAINER_NAME="${AI_DESK_CONTAINER_NAME:-ai-desk}"
if command -v lsof >/dev/null 2>&1 && lsof -nP -iTCP:"$HOST_PORT" -sTCP:LISTEN >/dev/null 2>&1; then
  running_cid="$(docker ps -q --filter "name=^/${CONTAINER_NAME}$" 2>/dev/null || true)"
  if [[ -z "$running_cid" ]]; then
    echo "ERROR: Port $HOST_PORT is already occupied by a host process:" >&2
    lsof -nP -iTCP:"$HOST_PORT" -sTCP:LISTEN >&2 || true
    echo "       Pass --port <other_port> or stop the host service first." >&2
    exit 1
  fi
fi

COMPOSE_ARGS=(-f "$ROOT_DIR/docker-compose.yml")
if [[ "$OUTPUT_DIR" != "$ROOT_DIR" ]]; then
  COMPOSE_ARGS+=(--project-directory "$OUTPUT_DIR")
fi
if [[ -f "$OVERRIDE_FILE" ]]; then
  COMPOSE_ARGS+=(-f "$OVERRIDE_FILE")
fi

echo "[deploy] Starting container via docker compose..."
docker compose "${COMPOSE_ARGS[@]}" up -d

echo "[deploy] Waiting for health check at http://127.0.0.1:${HOST_PORT}/api/health ..."
HEALTHY=0
for _ in $(seq 1 30); do
  if NO_PROXY='*' curl -fsS "http://127.0.0.1:${HOST_PORT}/api/health" >/dev/null 2>&1; then
    HEALTHY=1
    break
  fi
  sleep 1
done

if [[ "$HEALTHY" -ne 1 ]]; then
  echo "ERROR: Container did not become healthy within 30s. Recent logs:" >&2
  docker compose "${COMPOSE_ARGS[@]}" logs --tail=50 >&2 || true
  exit 1
fi

echo ""
echo "=== AI Desk is UP and HEALTHY ==="
echo "Local URL: http://127.0.0.1:${HOST_PORT}/"
if [[ "$BIND_ADDR" == "0.0.0.0" ]]; then
  LAN_IP="$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null || true)"
  if [[ -n "$LAN_IP" ]]; then
    echo "LAN URL:   http://${LAN_IP}:${HOST_PORT}/"
  fi
fi
echo ""
echo "Maintenance commands:"
echo "  Logs:    docker compose ${COMPOSE_ARGS[*]} logs -f"
echo "  Stop:    docker compose ${COMPOSE_ARGS[*]} down"
echo "  Curate:  docker exec ${CONTAINER_NAME} ai-desk curate-sessions --json"
