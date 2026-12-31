#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"

IMAGE_TAG="ai-desk:local"
PLATFORM="linux/arm64"
PI_VERSION="1.11.0"
FROM_LOCAL=0
INVEST_SKILLS_DIR=""
OB_WIKI_DIR=""
SKILLS_REPO=""
SKILLS_REF=""
GITHUB_MIRROR=""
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

Default mode builds a 100% host-independent image directly from Dockerfile
(fetches public https://github.com/yapex/invest-skills with built-in China mirrors).

Options:
  --tag <image:tag>       Docker image tag (default: ai-desk:local)
  --platform <platform>   Target platform (default: linux/arm64)
  --pi-version <ver>      @earendil-works/pi-coding-agent version (default: 1.11.0)
  --skills-repo <url>     Override remote invest-skills Git repo URL
  --skills-ref <ref>      Override remote invest-skills branch/tag/SHA (default: main)
  --github-mirror <pref>  Optional GitHub acceleration prefix for codeload tarball
  --from-local            Dev mode: override remote fetch with local ~/workspace/invest-skills/skills
  --invest-skills <dir>   Local invest-skills/skills path (implies --from-local)
  --ob-wiki <dir>         Optional local ob-wiki path (implies --from-local)
  --apt-mirror <host>     Override Debian APT mirror (default: mirrors.tuna.tsinghua.edu.cn)
  --npm-registry <url>    Override npm/pnpm registry (default: https://registry.npmmirror.com)
  --pip-index <url>       Override PyPI index URL (default: https://pypi.tuna.tsinghua.edu.cn/simple)
  --base-registry <pref>  Optional base image registry prefix (e.g., docker.m.daocloud.io/)
  --official-mirrors      Use official upstream APT/npm/PyPI sources instead of China mirrors
  --push                  Push image tag after build
  --export <tar.gz>       Export image via docker save | gzip for offline transfer
  -h, --help              Show this help
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --tag) IMAGE_TAG="$2"; shift 2 ;;
    --platform) PLATFORM="$2"; shift 2 ;;
    --pi-version) PI_VERSION="$2"; shift 2 ;;
    --skills-repo) SKILLS_REPO="$2"; shift 2 ;;
    --skills-ref) SKILLS_REF="$2"; shift 2 ;;
    --github-mirror) GITHUB_MIRROR="$2"; shift 2 ;;
    --from-local) FROM_LOCAL=1; shift ;;
    --invest-skills) INVEST_SKILLS_DIR="$2"; FROM_LOCAL=1; shift 2 ;;
    --ob-wiki) OB_WIKI_DIR="$2"; FROM_LOCAL=1; shift 2 ;;
    --apt-mirror) APT_MIRROR="$2"; shift 2 ;;
    --npm-registry) NPM_REGISTRY="$2"; shift 2 ;;
    --pip-index) PIP_INDEX_URL="$2"; shift 2 ;;
    --base-registry) BASE_IMAGE_REGISTRY="$2"; shift 2 ;;
    --official-mirrors) OFFICIAL_MIRRORS=1; shift ;;
    --push) PUSH_IMAGE=1; shift ;;
    --export) EXPORT_PATH="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *)
      echo "ERROR: Unknown option: $1" >&2
      usage >&2
      exit 1
      ;;
  esac
done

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
[[ -n "$APT_MIRROR" ]] && BUILD_ARGS+=(--build-arg "APT_MIRROR=$APT_MIRROR")
[[ -n "$NPM_REGISTRY" ]] && BUILD_ARGS+=(--build-arg "NPM_REGISTRY=$NPM_REGISTRY")
[[ -n "$PIP_INDEX_URL" ]] && BUILD_ARGS+=(--build-arg "PIP_INDEX_URL=$PIP_INDEX_URL")
[[ -n "$SKILLS_REPO" ]] && BUILD_ARGS+=(--build-arg "INVEST_SKILLS_REPO=$SKILLS_REPO")
[[ -n "$SKILLS_REF" ]] && BUILD_ARGS+=(--build-arg "INVEST_SKILLS_REF=$SKILLS_REF")
[[ -n "$GITHUB_MIRROR" ]] && BUILD_ARGS+=(--build-arg "GITHUB_MIRROR=$GITHUB_MIRROR")

CONTEXT_ARGS=()
STAGE_DIR=""
cleanup() {
  if [[ -n "$STAGE_DIR" && -d "$STAGE_DIR" ]]; then
    rm -rf "$STAGE_DIR"
  fi
}
trap cleanup EXIT

if [[ "$FROM_LOCAL" -eq 1 ]]; then
  if [[ -z "$INVEST_SKILLS_DIR" ]]; then
    for cand in "$HOME/workspace/invest-skills/skills" "/Users/Shared/workspace/invest-skills/skills"; do
      if [[ -d "$cand" ]]; then
        INVEST_SKILLS_DIR="$cand"
        break
      fi
    done
  fi
  STAGE_DIR="$(mktemp -d "${TMPDIR:-/tmp}/ai-desk-vendor.XXXXXX")"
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
  if [[ -n "$INVEST_SKILLS_DIR" && -d "$INVEST_SKILLS_DIR" ]]; then
    echo "[build] --from-local: staging invest-skills from $INVEST_SKILLS_DIR"
    rsync -a "${RSYNC_EXCLUDES[@]}" "$INVEST_SKILLS_DIR/" "$STAGE_DIR/invest-skills/"
  else
    echo "ERROR: --from-local requested but invest-skills directory not found." >&2
    exit 1
  fi
  if [[ -n "$OB_WIKI_DIR" && -d "$OB_WIKI_DIR" ]]; then
    echo "[build] --from-local: staging ob-wiki from $OB_WIKI_DIR"
    rsync -a "${RSYNC_EXCLUDES[@]}" "$OB_WIKI_DIR/" "$STAGE_DIR/ob-wiki/"
  fi
  CONTEXT_ARGS=(--build-context "vendor=$STAGE_DIR")
else
  echo "[build] Host-independent mode: Dockerfile fetches invest-skills from remote repo."
fi

echo "[build] Building $IMAGE_TAG ($PLATFORM, pi=$PI_VERSION)..."
docker build \
  --platform "$PLATFORM" \
  ${BUILD_ARGS[@]+"${BUILD_ARGS[@]}"} \
  ${CONTEXT_ARGS[@]+"${CONTEXT_ARGS[@]}"} \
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
