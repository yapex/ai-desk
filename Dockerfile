# syntax=docker/dockerfile:1.7

FROM node:22-bookworm-slim AS frontend-builder
RUN npm install -g pnpm@10.33.0
WORKDIR /src/frontend
COPY frontend/package.json frontend/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY frontend/ ./
RUN pnpm build

FROM node:22-bookworm-slim AS pi-builder
ARG PI_VERSION=1.11.0
RUN npm install --global --prefix /opt/pi "@earendil-works/pi-coding-agent@${PI_VERSION}" \
    && /opt/pi/bin/pi --version

FROM python:3.12-slim-bookworm AS vendor
RUN mkdir -p /invest-skills /ob-wiki

FROM python:3.12-slim-bookworm AS runtime
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        git \
        ripgrep \
        curl \
        ca-certificates \
        tini \
        libstdc++6 \
        tzdata \
    && rm -rf /var/lib/apt/lists/*

COPY --from=pi-builder /usr/local/bin/node /usr/local/bin/node
COPY --from=pi-builder /opt/pi /opt/pi
RUN ln -sf /opt/pi/bin/pi /usr/local/bin/pi \
    && node --version \
    && pi --version

WORKDIR /app
ARG PIP_INDEX_URL=""
COPY pyproject.toml README.md ./
COPY backend ./backend
RUN PIP_INDEX_URL="${PIP_INDEX_URL}" pip install --no-cache-dir -e /app

COPY --from=frontend-builder /src/frontend/dist /app/frontend/dist

COPY --from=vendor /invest-skills /opt/ai-desk/invest-skills
COPY --from=vendor /ob-wiki /opt/ai-desk/ob-wiki
RUN if [ -f /opt/ai-desk/invest-skills/data-pipeline/pyproject.toml ]; then \
        PIP_INDEX_URL="${PIP_INDEX_URL}" python3 -c 'import subprocess, sys, tomllib; deps = tomllib.load(open("/opt/ai-desk/invest-skills/data-pipeline/pyproject.toml", "rb"))["project"]["dependencies"]; subprocess.check_call([sys.executable, "-m", "pip", "install", "--no-cache-dir", *deps])'; \
    fi

COPY docker/uv-shim.sh /usr/local/bin/uv
COPY docker/entrypoint.sh /usr/local/bin/ai-desk-entrypoint.sh
RUN chmod +x /usr/local/bin/uv /usr/local/bin/ai-desk-entrypoint.sh

RUN mkdir -p \
    /data/state \
    /data/wikis \
    /data/ir-materials \
    /data/invest-db \
    /data/pi-auth \
    /data/vic-dig \
    /data/geminidock-archive \
    /data/config

ENV TZ=Asia/Shanghai \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/pi/bin:/usr/local/bin:/usr/bin:/bin" \
    AI_DESK_HOST=0.0.0.0 \
    AI_DESK_PORT=8785 \
    AI_DESK_DATA_DIR=/data/state \
    AI_DESK_WIKIS_ROOT=/data/wikis \
    AI_DESK_IR_MATERIALS_DIR=/data/ir-materials \
    AI_DESK_INVEST_DB_DIR=/data/invest-db \
    IR_MATERIALS=/data/ir-materials \
    INVEST_DB_ROOT=/data/invest-db \
    AI_DESK_VIC_DIG_DIR=/data/vic-dig \
    AI_DESK_GEMINI_DOCK_ARCHIVE_DIR=/data/geminidock-archive \
    AI_DESK_PORTFOLIO_TRACKING_PATH=/data/config/tracking.json \
    AI_DESK_INVEST_SKILLS_DIR=/opt/ai-desk/invest-skills \
    AI_DESK_DATA_PIPELINE_DIR=/opt/ai-desk/invest-skills/data-pipeline \
    AI_DESK_OB_WIKI_SCRIPTS_DIR=/opt/ai-desk/ob-wiki/scripts \
    AI_DESK_PI_BIN=/usr/local/bin/pi \
    AI_DESK_PI_AUTH_FILE=/data/pi-auth/auth.json \
    AI_DESK_UV_BIN=/usr/local/bin/uv \
    AI_DESK_ENABLE_GEMINIDOCK=0 \
    AI_DESK_ENABLE_MAGPIE=0 \
    MINERU_SERVICE_ENABLED=0 \
    AI_DESK_MINERU_URL= \
    AI_DESK_GEMINI_DOCK_URL=http://host.docker.internal:8790 \
    AI_DESK_MAGPIE_URL=http://host.docker.internal:3425/v1 \
    AI_DESK_OLLAMA_URL=http://host.docker.internal:11434/v1 \
    AI_DESK_CURATE_CRON_ENABLED=0 \
    AI_DESK_CURATE_TIME=23:30

EXPOSE 8785

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD curl -fsS "http://127.0.0.1:${AI_DESK_PORT:-8785}/api/health" >/dev/null || exit 1

ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/bin/ai-desk-entrypoint.sh"]
CMD ["serve"]
