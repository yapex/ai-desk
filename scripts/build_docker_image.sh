#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"

IMAGE_TAG="ai-desk:local"
PLATFORM="linux/arm64"
PI_VERSION="1.11.0"
INVEST_SKILLS_DIR=""
OB_WIKI_DIR=""
NO_VENDOR=0
PUSH_IMAGE=0
EXPORT_PATH=""
APT_MIRROR=""
NPM_REGISTRY=""
PIP_INDEX_URL=""
BASE_IMAGE_REGISTRY=""
OFFICIAL_MIRRORS=0

usage() {
  cat <<'EOF'
Usage: build_docker_image.sh [options]

Options:
  --tag <image:tag>       Docker image tag (default: ai-desk:local)
  --platform <platform>   Target platform (default: linux/arm64)
  --pi-version <ver>      @earendil-works/pi-coding-agent version (default: 1.11.0)
  --invest-skills <dir>   Path to invest-skills/skills (auto-detected if omitted)
  --ob-wiki <dir>         Path to yapex-skills/ob-wiki (auto-detected if omitted)
  --no-vendor             Skip bundling local invest-skills and ob-wiki
  --apt-mirror <host>     Override Debian APT mirror (Dockerfile default: mirrors.tuna.tsinghua.edu.cn)
  --npm-registry <url>    Override npm/pnpm registry (Dockerfile default: https://registry.npmmirror.com)
  --pip-index <url>       Override PyPI index URL (Dockerfile default: https://pypi.tuna.tsinghua.edu.cn/simple)
  --base-registry <pref>  Optional base image registry prefix (e.g., docker.m.daocloud.io/)
  --official-mirrors      Use official upstream APT/npm/PyPI sources instead of China mirrors
  --push                  Push image tag after build
  --export <tar.gz>       Export image via docker save | gzip for offline Mac transfer
  -h, --help              Show this help
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --tag)
      IMAGE_TAG="$2"
      shift 2
      ;;
    --platform)
      PLATFORM="$2"
      shift 2
      ;;
    --pi-version)
      PI_VERSION="$2"
      shift 2
      ;;
    --invest-skills)
      INVEST_SKILLS_DIR="$2"
      shift 2
      ;;
    --ob-wiki)
      OB_WIKI_DIR="$2"
      shift 2
      ;;
    --no-vendor)
      NO_VENDOR=1
      shift
      ;;
    --apt-mirror)
      APT_MIRROR="$2"
      shift 2
      ;;
    --npm-registry)
      NPM_REGISTRY="$2"
      shift 2
      ;;
    --pip-index)
      PIP_INDEX_URL="$2"
      shift 2
      ;;
    --base-registry)
      BASE_IMAGE_REGISTRY="$2"
      shift 2
      ;;
    --official-mirrors)
      OFFICIAL_MIRRORS=1
      shift
      ;;
    --push)
      PUSH_IMAGE=1
      shift
      ;;
    --export)
      EXPORT_PATH="$2"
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

if [[ "$NO_VENDOR" -eq 0 ]]; then
  if [[ -z "$INVEST_SKILLS_DIR" ]]; then
    for cand in "$HOME/workspace/invest-skills/skills" "/Users/Shared/workspace/invest-skills/skills"; do
      if [[ -d "$cand" ]]; then
        INVEST_SKILLS_DIR="$cand"
        break
      fi
    done
  fi
  if [[ -z "$OB_WIKI_DIR" ]]; then
    for cand in "$HOME/workspace/yapex-skills/ob-wiki" "/Users/Shared/workspace/yapex-skills/ob-wiki"; do
      if [[ -d "$cand" ]]; then
        OB_WIKI_DIR="$cand"
        break
      fi
    done
  fi
fi

STAGE_DIR="$(mktemp -d "${TMPDIR:-/tmp}/ai-desk-vendor.XXXXXX")"
trap 'rm -rf "$STAGE_DIR"' EXIT
mkdir -p "$STAGE_DIR/invest-skills" "$STAGE_DIR/ob-wiki"

RSYNC_EXCLUDES=(
  --exclude='.venv'
  --exclude='.git'
  --exclude='.pytest_cache'
  --exclude='__pycache__'
  --exclude='*.pyc'
  --exclude='tests'
  --exclude='node_modules'
  --exclude='.DS_Store'
)

if [[ "$NO_VENDOR" -eq 0 ]]; then
  if [[ -n "$INVEST_SKILLS_DIR" && -d "$INVEST_SKILLS_DIR" ]]; then
    echo "[build] Staging invest-skills from: $INVEST_SKILLS_DIR"
    rsync -a "${RSYNC_EXCLUDES[@]}" "$INVEST_SKILLS_DIR/" "$STAGE_DIR/invest-skills/"
  else
    echo "[build] WARN: invest-skills not found; building without vendored skills."
  fi

  if [[ -n "$OB_WIKI_DIR" && -d "$OB_WIKI_DIR" ]]; then
    echo "[build] Staging ob-wiki from: $OB_WIKI_DIR"
    rsync -a "${RSYNC_EXCLUDES[@]}" "$OB_WIKI_DIR/" "$STAGE_DIR/ob-wiki/"
  else
    echo "[build] WARN: ob-wiki not found; building without vendored ob-wiki scripts."
  fi
else
  echo "[build] --no-vendor specified; skipping local skills/ob-wiki staging."
fi

echo "[build] Staged vendor size: $(du -sh "$STAGE_DIR" | awk '{print $1}')"
echo "[build] Building $IMAGE_TAG ($PLATFORM, pi=$PI_VERSION)..."

if [[ "$OFFICIAL_MIRRORS" -eq 1 ]]; then
  [[ -z "$APT_MIRROR" ]] && APT_MIRROR="deb.debian.org"
  [[ -z "$NPM_REGISTRY" ]] && NPM_REGISTRY="https://registry.npmjs.org"
  [[ -z "$PIP_INDEX_URL" ]] && PIP_INDEX_URL="https://pypi.org/simple"
fi

BUILD_ARGS=(--build-arg "PI_VERSION=$PI_VERSION")
if [[ -n "$BASE_IMAGE_REGISTRY" ]]; then
  [[ "$BASE_IMAGE_REGISTRY" != */ ]] && BASE_IMAGE_REGISTRY="${BASE_IMAGE_REGISTRY}/"
  BUILD_ARGS+=(--build-arg "BASE_IMAGE_REGISTRY=$BASE_IMAGE_REGISTRY")
fi
if [[ -n "$APT_MIRROR" ]]; then
  BUILD_ARGS+=(--build-arg "APT_MIRROR=$APT_MIRROR")
fi
if [[ -n "$NPM_REGISTRY" ]]; then
  BUILD_ARGS+=(--build-arg "NPM_REGISTRY=$NPM_REGISTRY")
fi
if [[ -n "$PIP_INDEX_URL" ]]; then
  BUILD_ARGS+=(--build-arg "PIP_INDEX_URL=$PIP_INDEX_URL")
fi

# Do not forward loopback HTTP_PROXY=127.0.0.1 into BuildKit containers.
docker build \
  --platform "$PLATFORM" \
  "${BUILD_ARGS[@]}" \
  --build-context "vendor=$STAGE_DIR" \
  -t "$IMAGE_TAG" \
  "$ROOT_DIR"

echo "[build] Image built: $IMAGE_TAG"
docker image inspect "$IMAGE_TAG" --format 'Image ID: {{.Id}} | Size: {{.Size}} bytes | Arch: {{.Architecture}}'

if [[ "$PUSH_IMAGE" -eq 1 ]]; then
  echo "[build] Pushing $IMAGE_TAG..."
  docker push "$IMAGE_TAG"
fi

if [[ -n "$EXPORT_PATH" ]]; then
  mkdir -p "$(dirname "$EXPORT_PATH")"
  echo "[build] Exporting $IMAGE_TAG to $EXPORT_PATH..."
  docker save "$IMAGE_TAG" | gzip > "$EXPORT_PATH"
  echo "[build] Export complete: $(ls -lh "$EXPORT_PATH")"
fi
