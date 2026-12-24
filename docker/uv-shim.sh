#!/usr/bin/env bash
set -euo pipefail

if [[ $# -eq 0 ]]; then
  echo "uv-shim: missing subcommand" >&2
  exit 2
fi

case "$1" in
  --version|-V)
    echo "uv-shim (container system python)"
    exit 0
    ;;
  run)
    shift
    while [[ $# -gt 0 ]]; do
      case "$1" in
        --)
          shift
          break
          ;;
        --project|--directory|-C|--python|-p|--with|--from|--env-file|--extra|--group|--only-group|--python-preference|--cache-dir)
          if [[ $# -lt 2 ]]; then
            echo "uv-shim: option '$1' requires an argument" >&2
            exit 2
          fi
          shift 2
          ;;
        --project=*|--directory=*|-C=*|--python=*|-p=*|--with=*|--from=*|--env-file=*|--extra=*|--group=*|--only-group=*|--python-preference=*|--cache-dir=*)
          shift
          ;;
        --frozen|--locked|--offline|--no-dev|--no-sync|--no-project|--isolated|--quiet|-q|--verbose|-v|--all-extras|--no-cache|--refresh)
          shift
          ;;
        -*)
          echo "uv-shim: unsupported option '$1' for 'uv run'" >&2
          exit 2
          ;;
        *)
          break
          ;;
      esac
    done

    if [[ $# -eq 0 ]]; then
      echo "uv-shim: missing command after 'uv run'" >&2
      exit 2
    fi

    cmd="$1"
    shift
    if [[ "$cmd" == "python" || "$cmd" == "python3" ]]; then
      if [[ -x /usr/local/bin/python3 ]]; then
        exec /usr/local/bin/python3 "$@"
      fi
      exec "$(command -v python3)" "$@"
    fi
    exec "$cmd" "$@"
    ;;
  *)
    echo "uv-shim: unsupported subcommand '$1' in single-python container" >&2
    exit 2
    ;;
esac
