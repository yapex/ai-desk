# syntax=docker/dockerfile:1.7

ARG BASE_IMAGE_REGISTRY=
ARG APT_MIRROR=mirrors.tuna.tsinghua.edu.cn
ARG NPM_REGISTRY=https://registry.npmmirror.com
ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
ARG INVEST_SKILLS_REPO=https://github.com/yapex/invest-skills
ARG INVEST_SKILLS_REF=main
ARG GITHUB_MIRROR=

FROM ${BASE_IMAGE_REGISTRY}node:22-bookworm-slim AS frontend-builder
ARG NPM_REGISTRY
RUN npm config set registry "${NPM_REGISTRY}" \
    && npm install -g pnpm@10.33.0 \
    && pnpm config set registry "${NPM_REGISTRY}"
WORKDIR /src/frontend
COPY frontend/package.json frontend/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY frontend/ ./
RUN pnpm build

FROM ${BASE_IMAGE_REGISTRY}node:22-bookworm-slim AS pi-builder
ARG PI_VERSION=1.11.0
ARG NPM_REGISTRY
RUN npm install --global --prefix /opt/pi --registry="${NPM_REGISTRY}" "@earendil-works/pi-coding-agent@${PI_VERSION}" \
    && /opt/pi/bin/pi --version
ARG WESTOCK_VERSION=1.0.5
RUN npm install --global --prefix /opt/westock --registry="${NPM_REGISTRY}" "westock-data-skillhub@${WESTOCK_VERSION}" \
    && /opt/westock/bin/westock-data-skillhub --help >/dev/null

FROM ${BASE_IMAGE_REGISTRY}python:3.12-slim-bookworm AS vendor
ARG APT_MIRROR
ARG INVEST_SKILLS_REPO
ARG INVEST_SKILLS_REF
ARG GITHUB_MIRROR
RUN if [ -n "${APT_MIRROR}" ]; then \
        for f in /etc/apt/sources.list.d/debian.sources /etc/apt/sources.list; do \
            if [ -f "$f" ]; then \
                sed -i "s|deb.debian.org|${APT_MIRROR}|g" "$f"; \
            fi; \
        done; \
    fi \
    && apt-get update \
    && apt-get install -y --no-install-recommends curl ca-certificates tar git \
    && rm -rf /var/lib/apt/lists/*
RUN set -eux; \
    mkdir -p /invest-skills /ob-wiki /tmp/src; \
    repo_clean="${INVEST_SKILLS_REPO%.git}"; \
    case "$repo_clean" in \
      https://github.com/*) \
        owner_repo="${repo_clean#https://github.com/}"; \
        tar_url="${GITHUB_MIRROR}https://codeload.github.com/${owner_repo}/tar.gz/${INVEST_SKILLS_REF}"; \
        echo "Fetching invest-skills from ${tar_url}"; \
        curl -fsSL --retry 3 --retry-delay 2 "$tar_url" -o /tmp/invest-skills.tar.gz; \
        tar -xzf /tmp/invest-skills.tar.gz --strip-components=1 -C /tmp/src; \
        rm -f /tmp/invest-skills.tar.gz; \
        ;; \
      *) \
        git clone --depth 1 --branch "${INVEST_SKILLS_REF}" "${INVEST_SKILLS_REPO}" /tmp/src; \
        ;; \
    esac; \
    cp -a /tmp/src/skills/. /invest-skills/; \
    find /invest-skills -type d \( -name tests -o -name .venv -o -name __pycache__ \) -prune -exec rm -rf {} +; \
    find /invest-skills -type f \( -name '*.pyc' -o -name '.DS_Store' \) -delete; \
    rm -rf /tmp/src

FROM ${BASE_IMAGE_REGISTRY}python:3.12-slim-bookworm AS runtime
ARG APT_MIRROR
ARG PIP_INDEX_URL
RUN if [ -n "${APT_MIRROR}" ]; then \
        for f in /etc/apt/sources.list.d/debian.sources /etc/apt/sources.list; do \
            if [ -f "$f" ]; then \
                sed -i "s|deb.debian.org|${APT_MIRROR}|g" "$f"; \
            fi; \
        done; \
    fi \
    && apt-get update \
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
COPY --from=pi-builder /opt/westock /opt/westock
RUN ln -sf /opt/pi/bin/pi /usr/local/bin/pi \
    && ln -sf /opt/westock/bin/westock-data-skillhub /usr/local/bin/westock-data-skillhub \
    && node --version \
    && pi --version \
    && westock-data-skillhub --help >/dev/null

WORKDIR /app
COPY pyproject.toml README.md ./
COPY backend ./backend
RUN PIP_INDEX_URL="${PIP_INDEX_URL}" pip install --no-cache-dir -e /app

COPY --from=frontend-builder /src/frontend/dist /app/frontend/dist

COPY --from=vendor /invest-skills /opt/ai-desk/invest-skills
COPY --from=vendor /ob-wiki /opt/ai-desk/ob-wiki
COPY skills/llm-wiki /opt/ai-desk/builtin-skills/llm-wiki
COPY skills/portfolio-tracker /opt/ai-desk/builtin-skills/portfolio-tracker
RUN if [ -f /opt/ai-desk/invest-skills/data-pipeline/pyproject.toml ]; then \
        PIP_INDEX_URL="${PIP_INDEX_URL}" python3 -c 'import subprocess, sys, tomllib; deps = tomllib.load(open("/opt/ai-desk/invest-skills/data-pipeline/pyproject.toml", "rb"))["project"]["dependencies"]; subprocess.check_call([sys.executable, "-m", "pip", "install", "--no-cache-dir", *deps])'; \
    fi

COPY docker/uv-shim.sh /usr/local/bin/uv
COPY docker/entrypoint.sh /usr/local/bin/ai-desk-entrypoint.sh
RUN chmod +x /usr/local/bin/uv /usr/local/bin/ai-desk-entrypoint.sh

RUN mkdir -p \
    /data/state/cache/invest_data \
    /data/wikis \
    /data/ir-materials \
    /data/invest-db \
    /data/auth \
    /data/addons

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
    DATA_PIPELINE_CACHE_DIR=/data/state/cache/invest_data \
    AI_DESK_SEC_TICKERS_PATH=/data/state/cache/invest_data/sec_company_tickers.json \
    AI_DESK_PI_AUTH_FILE=/data/auth/auth.json \
    PI_CODING_AGENT_DIR=/data/auth \
    AI_DESK_VIC_DIG_DIR=/data/addons/vic-dig \
    AI_DESK_GEMINI_DOCK_ARCHIVE_DIR=/data/addons/geminidock-archive \
    AI_DESK_PORTFOLIO_TRACKING_PATH=/data/addons/tracking.json \
    AI_DESK_INVEST_SKILLS_DIR=/opt/ai-desk/invest-skills \
    AI_DESK_BUILTIN_SKILLS_DIR=/opt/ai-desk/builtin-skills \
    AI_DESK_DATA_PIPELINE_DIR=/opt/ai-desk/invest-skills/data-pipeline \
    AI_DESK_OB_WIKI_SCRIPTS_DIR=/opt/ai-desk/ob-wiki/scripts \
    AI_DESK_PI_BIN=/usr/local/bin/pi \
    AI_DESK_UV_BIN=/usr/local/bin/uv \
    WESTOCK_CMD=/usr/local/bin/westock-data-skillhub \
    AI_DESK_AUTO_INIT_PLAYGROUND=1 \
    AI_DESK_LEGACY_OB_WIKI=0 \
    AI_DESK_ENABLE_GEMINIDOCK=0 \
    AI_DESK_ENABLE_MAGPIE=0 \
    MINERU_SERVICE_ENABLED=0 \
    AI_DESK_MINERU_URL= \
    AI_DESK_MINERU_DEFAULT_URL=http://host.docker.internal:8792 \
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
