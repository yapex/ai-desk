#!/usr/bin/env bash
set -euo pipefail

rewrite_loopback_proxy_url() {
  local raw="${1:-}"
  if [[ -z "$raw" ]]; then
    printf '%s' ""
    return 0
  fi

  local scheme="" rest="$raw" auth="" hostport="" path=""
  if [[ "$rest" == *"://"* ]]; then
    scheme="${rest%%://*}://"
    rest="${rest#*://}"
  fi

  if [[ "$rest" == *"/"* ]]; then
    hostport="${rest%%/*}"
    path="/${rest#*/}"
  else
    hostport="$rest"
    path=""
  fi

  if [[ "$hostport" == *"@"* ]]; then
    auth="${hostport%@*}@"
    hostport="${hostport##*@}"
  fi

  local host="$hostport" port=""
  if [[ "$hostport" == "["*"]"* ]]; then
    host="${hostport%%]*}]"
    port="${hostport#*]}"
  elif [[ "$hostport" == *":"* ]]; then
    host="${hostport%:*}"
    port=":${hostport##*:}"
  fi

  local host_lc
  host_lc="$(printf '%s' "$host" | tr '[:upper:]' '[:lower:]')"
  case "$host_lc" in
    127.0.0.1|localhost|"[::1]"|::1)
      host="host.docker.internal"
      ;;
  esac

  printf '%s%s%s%s%s' "$scheme" "$auth" "$host" "$port" "$path"
}

merge_no_proxy() {
  local existing="${1:-}"
  local required="host.docker.internal,127.0.0.1,localhost,::1"
  local combined="${existing:+$existing,}$required"
  local result="" item trimmed
  local IFS=','
  for item in $combined; do
    trimmed="${item#"${item%%[![:space:]]*}"}"
    trimmed="${trimmed%"${trimmed##*[![:space:]]}"}"
    [[ -z "$trimmed" ]] && continue
    case ",$result," in
      *",$trimmed,"*) ;;
      *)
        result="${result:+$result,}$trimmed"
        ;;
    esac
  done
  printf '%s' "$result"
}

apply_proxy_rewrite() {
  if [[ "${AI_DESK_REWRITE_LOOPBACK_PROXY:-1}" == "0" ]]; then
    return 0
  fi

  local var val rewritten
  for var in HTTP_PROXY HTTPS_PROXY http_proxy https_proxy ALL_PROXY all_proxy LOCAL_PROXY; do
    val="${!var:-}"
    if [[ -n "$val" ]]; then
      rewritten="$(rewrite_loopback_proxy_url "$val")"
      export "$var=$rewritten"
    fi
  done

  local merged_np
  merged_np="$(merge_no_proxy "${NO_PROXY:-${no_proxy:-}}")"
  export NO_PROXY="$merged_np"
  export no_proxy="$merged_np"
}

print_rewritten_env() {
  local var
  for var in HTTP_PROXY HTTPS_PROXY http_proxy https_proxy ALL_PROXY all_proxy LOCAL_PROXY NO_PROXY no_proxy; do
    if [[ -n "${!var:-}" ]]; then
      printf '%s=%s\n' "$var" "${!var}"
    fi
  done
}

apply_proxy_rewrite

if [[ "${1:-}" == "--print-rewritten-env" ]]; then
  print_rewritten_env
  exit 0
fi

# Bootstrap persistent directories under unified /data tree
DATA_DIR="${AI_DESK_DATA_DIR:-/data/state}"
WIKIS_ROOT="${AI_DESK_WIKIS_ROOT:-/data/wikis}"
IR_DIR="${AI_DESK_IR_MATERIALS_DIR:-/data/ir-materials}"
INVEST_DB_DIR="${AI_DESK_INVEST_DB_DIR:-/data/invest-db}"
CACHE_DIR="${DATA_PIPELINE_CACHE_DIR:-$DATA_DIR/cache/invest_data}"
PI_AUTH_FILE="${AI_DESK_PI_AUTH_FILE:-/data/auth/auth.json}"
if [[ ! -f "$PI_AUTH_FILE" && -f "/data/pi-auth/auth.json" ]]; then
  echo "[ai-desk-entrypoint] Detected legacy /data/pi-auth/auth.json; using it for backward compatibility."
  export AI_DESK_PI_AUTH_FILE="/data/pi-auth/auth.json"
  PI_AUTH_FILE="/data/pi-auth/auth.json"
fi
mkdir -p "$DATA_DIR" "$CACHE_DIR" "$WIKIS_ROOT" "$IR_DIR" "$INVEST_DB_DIR" /data/addons "$(dirname "$PI_AUTH_FILE")"

# Ensure git operations inside bind-mounted Wiki repos succeed in container
if command -v git >/dev/null 2>&1; then
  if ! git config --global --get-all safe.directory 2>/dev/null | grep -Fxq '*'; then
    git config --global --add safe.directory '*'
  fi
  if ! git config --global --get user.name >/dev/null 2>&1; then
    git config --global user.name "${AI_DESK_GIT_USER_NAME:-AI Desk}"
  fi
  if ! git config --global --get user.email >/dev/null 2>&1; then
    git config --global user.email "${AI_DESK_GIT_USER_EMAIL:-ai-desk@local}"
  fi
fi

CMD="${1:-serve}"
if [[ "$CMD" != "serve" ]]; then
  exec "$@"
fi

AI_DESK_BIN="${AI_DESK_BIN:-$(command -v ai-desk || echo /usr/local/bin/ai-desk)}"
SERVER_HOST="${AI_DESK_HOST:-0.0.0.0}"
SERVER_PORT="${AI_DESK_PORT:-8785}"

if [[ "${AI_DESK_CURATE_CRON_ENABLED:-0}" != "1" ]]; then
  exec "$AI_DESK_BIN" --host "$SERVER_HOST" --port "$SERVER_PORT"
fi

# Lightweight nightly session curator scheduler alongside the main server
CURATE_TIME="${AI_DESK_CURATE_TIME:-23:30}"
CURATOR_PID=""
SERVER_PID=""

cleanup() {
  if [[ -n "$SERVER_PID" ]] && kill -0 "$SERVER_PID" 2>/dev/null; then
    kill -TERM "$SERVER_PID" 2>/dev/null || true
  fi
  if [[ -n "$CURATOR_PID" ]] && kill -0 "$CURATOR_PID" 2>/dev/null; then
    kill -TERM "$CURATOR_PID" 2>/dev/null || true
  fi
  wait || true
}
trap cleanup TERM INT

(
  last_run_day=""
  while true; do
    now_hm="$(date +%H:%M)"
    now_day="$(date +%F)"
    if [[ "$now_hm" == "$CURATE_TIME" && "$last_run_day" != "$now_day" ]]; then
      last_run_day="$now_day"
      echo "[ai-desk-curator] Starting nightly curation at ${now_day} ${now_hm}"
      "$AI_DESK_BIN" curate-sessions --json || echo "[ai-desk-curator] Curation exited with error $?"
    fi
    sleep 30
  done
) &
CURATOR_PID=$!

"$AI_DESK_BIN" --host "$SERVER_HOST" --port "$SERVER_PORT" &
SERVER_PID=$!
wait "$SERVER_PID"
exit_code=$?
cleanup
exit "$exit_code"
