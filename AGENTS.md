# AGENTS.md — AI Desk Agent 安装与使用指南

> 本文档面向自动化 Agent（Coding Agent / Research Agent / 运维 Agent），聚焦**部署路径、容器挂载、机器自检与运维硬红线**等无法仅靠接口代码推断的运行时知识。**HTTP API、CLI 参数与环境变量的唯一事实源是仓库源码与运行时自省（`/openapi.json`、`--help`）**，执行调用前请直接核对，不要背诵静态文档字段。

## 1. 定位与容器内路径布局

AI Desk 是一个 **1 容器 + 1 个大模型** 即可运行的最小内核：

- 零挂载冷启动自动初始化 `/data/wikis/workspace` 标准 LLM Wiki（Playground 模式）；
- 挂载单一宿主机根目录 `${AI_DESK_DATA_ROOT}` → `/data` 后平滑扩容为完整多知识库投研工作台；
- 外部能力放大器（`mineru` / `gemini_dock` / `magpie`）默认全关，可通过 API/UI 热开关启用，无需重启容器；
- 内置原生 `ai-desk wiki` 引擎与 `builtin-skills`（`llm-wiki`、`portfolio-tracker`），即使外挂宿主机 `invest-skills` 仓库覆盖 `/opt/ai-desk/invest-skills` 也不会遮挡内置 Skill；镜像同时预装 `westock-data-skillhub`（`WESTOCK_CMD=/usr/local/bin/westock-data-skillhub`）。

| 容器内路径 | 环境变量 | 用途 |
| --- | --- | --- |
| `/app` | — | 源码（`pip install -e /app`）与构建后的 `frontend/dist` |
| `/opt/ai-desk/invest-skills` | `AI_DESK_INVEST_SKILLS_DIR` | 投研 Skill 快照（远端拉取 `yapex/invest-skills`）或宿主机 Live-Mount |
| `/opt/ai-desk/builtin-skills` | `AI_DESK_BUILTIN_SKILLS_DIR` | 内置开源 Skill（`llm-wiki`、`portfolio-tracker`），与外部 `invest-skills` 物理隔离 |
| `/usr/local/bin/westock-data-skillhub` | `WESTOCK_CMD` | 镜像预装行情/财务数据 CLI（`westock-data-skillhub@1.0.5`） |
| `/data/state` | `AI_DESK_DATA_DIR` | `ai_desk.sqlite`、收件箱稿件、研究工作区、缓存 `cache/invest_data` 与统一日志 `logs/`（`ai_desk.jsonl`、`runs_index.jsonl`） |
| `/data/wikis` | `AI_DESK_WIKIS_ROOT` | 多座本地 LLM Wiki 根目录（空目录且 `AI_DESK_AUTO_INIT_PLAYGROUND=1` 时自动建 `workspace`） |
| `/data/ir-materials` | `AI_DESK_IR_MATERIALS_DIR` / `IR_MATERIALS` | 财报与电话会原件库 |
| `/data/invest-db` | `AI_DESK_INVEST_DB_DIR` / `INVEST_DB_ROOT` | 财报结构化沉淀库（`bundle.json` / `manifest.json`） |
| `/data/auth` | `PI_CODING_AGENT_DIR` / `AI_DESK_PI_AUTH_FILE` | Pi Agent 凭据（`auth.json`、`models.json`、`models-store.json`、`extensions/magpie.ts`） |
| `/data/addons` | `AI_DESK_VIC_DIG_DIR` / `AI_DESK_GEMINI_DOCK_ARCHIVE_DIR` / `AI_DESK_PORTFOLIO_TRACKING_PATH` | 可选插件数据（`vic-dig`、`geminidock-archive`、旧 `tracking.json`） |

## 2. 安装与部署（4 条确定路径）

### 路径 A：零挂载 Playground（快速验证）

`Dockerfile` 默认内置国内加速源（清华 APT/PyPI、`registry.npmmirror.com`），不依赖宿主机 `pip.conf` 或本地仓库。

```bash
# 独立构建（默认国内镜像；如需官方源请用 ./scripts/build_docker_image.sh --official-mirrors）
docker build --platform linux/arm64 -t ai-desk:local .

# 零挂载启动（不传 Key 时会自动进入首启 LLM 引导向导）
docker run --rm -p 127.0.0.1:18785:8785 \
  --add-host host.docker.internal:host-gateway \
  ai-desk:local
```

### 路径 B：单根持久化生产部署（`~/invest_data`）

推荐将运行时编排放在仓库外的 `~/.config/ai-desk/`，避免私有 `.env` 或覆盖文件误入 Git：

```bash
# 1. 可选：从旧散落目录非破坏性迁移（先 dry-run，确认后加 --apply，永不删源）
bash scripts/migrate_to_invest_data.sh
bash scripts/migrate_to_invest_data.sh --apply

# 2. 准备部署目录
mkdir -p ~/.config/ai-desk
cp docker-compose.yml ~/.config/ai-desk/docker-compose.yml
cp .env.example ~/.config/ai-desk/.env
# 编辑 ~/.config/ai-desk/.env：设 AI_DESK_DATA_ROOT="$HOME/invest_data" 与 AI_DESK_HOST_PORT=8785（chmod 600）

# 3. 启动
docker compose -f ~/.config/ai-desk/docker-compose.yml \
  --env-file ~/.config/ai-desk/.env up -d
```

也可直接调用交互向导：`./scripts/deploy_mac.sh`（支持 `--non-interactive --dry-run --output-dir "$TMPDIR/preview"` 预检）。

### 路径 C：Live-Mount 宿主机 `invest-skills`（双向编辑与 `git push` 回传）

镜像默认打入静态 `invest-skills` 快照（无 `.git`）。如果希望宿主机与容器实时双向编辑并能 `git commit / push` 回传到 `yapex/invest-skills`，在 `~/.config/ai-desk/docker-compose.override.yml` 添加挂载：

```yaml
services:
  ai-desk:
    volumes:
      - "/path/to/invest-skills/skills:/opt/ai-desk/invest-skills"
      # 可选：实时只读挂接宿主机归档目录
      # - "/path/to/gemini-dock/sandbox/archive:/data/addons/geminidock-archive:ro"
      # - "/path/to/vic-dig:/data/addons/vic-dig:ro"
```

说明：
- 容器内 `/usr/local/bin/uv` 是轻量转发脚本（`docker/uv-shim.sh`），会直接调用容器系统 `/usr/local/bin/python3`，**不会碰宿主机 `data-pipeline/.venv`**（macOS 虚拟环境无冲突）；
- 内置 `llm-wiki` 与 `portfolio-tracker` 位于 `/opt/ai-desk/builtin-skills`，不会被 `/opt/ai-desk/invest-skills` 挂载遮挡；
- 修改后执行 `docker compose up -d --force-recreate` 生效（之后改 SKILL 文件本身无需重启）。

### 路径 D：源码本地开发

```bash
cd frontend && pnpm install --frozen-lockfile && pnpm test && pnpm build
cd ..
uv sync
uv run ai-desk --host 127.0.0.1 --port 8785
```

## 3. 安装后机器自检协议（必跑）

> 提示：若宿主机配置了 `http_proxy` / `https_proxy`，请求本机回环地址时务必加上 `env -u http_proxy -u https_proxy -u HTTP_PROXY -u HTTPS_PROXY` 或 `no_proxy='*' NO_PROXY='*'`。

```bash
BASE="http://127.0.0.1:8785"   # Playground 用 18785

# 1. 服务健康与知识库数量
env -u http_proxy -u https_proxy -u HTTP_PROXY -u HTTPS_PROXY \
  curl -fsS "$BASE/api/health"
# 期望: {"status":"ok","service":"ai-desk","wiki_count":>=1,...}

# 2. 引导状态、放大器能力标志与可用 Skill（含 builtin llm-wiki / portfolio-tracker）
env -u http_proxy -u https_proxy -u HTTP_PROXY -u HTTPS_PROXY \
  curl -fsS "$BASE/api/settings"
# 检查字段: needs_onboarding, default_profile_id, capabilities, extensions, pi_available_skills

# 3. 放大器连通探活（开启前/后均可测活）
for svc in mineru gemini_dock magpie; do
  env -u http_proxy -u https_proxy -u HTTP_PROXY -u HTTPS_PROXY \
    curl -fsS -X POST "$BASE/api/extensions/probe" \
    -H 'Content-Type: application/json' -d "{\"service\":\"$svc\"}"
done

# 4. Pi OAuth / 凭据健康检查
env -u http_proxy -u https_proxy -u HTTP_PROXY -u HTTPS_PROXY \
  curl -fsS "$BASE/api/agent/auth/status"

# 5. 容器内内置 Skill、数据工具、日志与 LLM Wiki 校验
docker exec ai-desk ls -la /opt/ai-desk/builtin-skills/llm-wiki/SKILL.md /opt/ai-desk/builtin-skills/portfolio-tracker/SKILL.md
docker exec ai-desk westock-data-skillhub --help >/dev/null
docker exec ai-desk ai-desk data doctor
docker exec ai-desk ai-desk logs recent --limit 5
docker exec ai-desk ai-desk wiki lint /data/wikis/workspace --json  # 若存在 workspace
```

## 4. 实时自省与源码入口（Code-as-Docs）

> 不要在文档里维护第二份接口拷贝。发起调用前用以下自省命令或直接读对应源码获取最新契约。

### 4.1 运行时查询 HTTP API 与 Pydantic Schema

```bash
# 按前缀筛选当前运行实例暴露的全部路由与方法
env -u http_proxy -u https_proxy -u HTTP_PROXY -u HTTPS_PROXY curl -fsS "$BASE/openapi.json" \
  | python3 -c "import json,sys; p=json.load(sys.stdin)['paths']; print('\n'.join(f'{k}: {sorted(v)}' for k,v in sorted(p.items()) if k.startswith('/api/')))"

# 查看某请求模型完整字段（例：StartResearchRunRequest）
env -u http_proxy -u https_proxy -u HTTP_PROXY -u HTTPS_PROXY curl -fsS "$BASE/openapi.json" \
  | python3 -c "import json,sys; s=json.load(sys.stdin)['components']['schemas']; print(json.dumps(s['StartResearchRunRequest'], ensure_ascii=False, indent=2))"
```

浏览器可直达 `$BASE/docs` 查看交互式 OpenAPI 文档。

### 4.2 运行时查询 CLI 参数契约

```bash
# 统一服务 CLI（支持宿主机薄调用 --server ${AI_DESK_URL:-http://127.0.0.1:8785} 或 docker exec ai-desk ai-desk ...）
ai-desk research --help && ai-desk research run --help
ai-desk inbox --help && ai-desk inbox submit --help
ai-desk data --help
ai-desk track --help
ai-desk loop --help
ai-desk logs --help

# 内置 LLM Wiki 引擎（参数以 argparse 为准，勿凭记忆猜 flag 名）
ai-desk wiki --help && ai-desk wiki page --help && ai-desk wiki report --help && ai-desk wiki verify --help

# 夜间会话自动萃取
ai-desk curate-sessions --help
```

### 4.3 源码唯一事实源索引

| 接口 / 能力域 | 唯一事实源（源码入口 & 关键符号） | 运行时自省方式 |
| --- | --- | --- |
| **HTTP API 全量路由与请求/响应 Schema** | `backend/ai_desk/server.py`（`*Request` Pydantic 模型、`create_app`） | `GET /openapi.json` 或 `/docs` |
| **统一服务 CLI（`research` / `inbox` / `data` / `track` / `loop` / `logs`）** | `backend/ai_desk/cli_client.py`（`run_service_cli`）、`backend/ai_desk/server.py`（`main`） | `ai-desk {research,inbox,data,track,loop,logs} --help` 及各子命令 `--help` |
| **原生 LLM Wiki CLI（`ai-desk wiki`）** | `backend/ai_desk/wiki_engine.py`（`run_wiki_cli`）、`skills/llm-wiki/SKILL.md` | `ai-desk wiki --help` 及各子命令 `--help` |
| **全部环境变量、默认值与容器↔宿主机路径映射** | `backend/ai_desk/config.py`（`Settings`、`parse_host_path_map`、`map_container_to_host_path`、`resolve_geminidock_archive_dir`）、`.env.example` | `GET /api/settings` |
| **投研编排与隔离透传（Pi / GeminiDock / Hybrid / `as_of`）** | `backend/ai_desk/research_orchestrator.py`（`ResearchOrchestrator`）、`backend/ai_desk/gemini_dock_bridge.py`（`enqueue_invest_workup_job`） | `POST /api/desk/intent`、`GET /api/research/runs/{id}` |
| **意图分流、雷达与自维护财报日历** | `backend/ai_desk/intent_router.py`（`classify_desk_intent`）、`backend/ai_desk/desk_radar.py`、`backend/ai_desk/db.py` | `GET /api/desk/radar`、`GET /api/desk/tracked` |
| **收件箱投递、入库规划与原子回滚** | `backend/ai_desk/inbox_store.py`、`backend/ai_desk/inbox_ingest.py`、`backend/ai_desk/writeback.py` | `GET /api/docs`、`GET /api/writeback/runs` |
| **长期跟踪台账（`portfolio-tracker`）** | `backend/ai_desk/portfolio_tracker.py`（`run_track_cli`、`build_tracking_radar_summary`、`run_price_watch`、`run_earnings_sentinel`）、`skills/portfolio-tracker/SKILL.md` | `ai-desk track --help`、`GET /api/desk/tracking/summary` |
| **知识闭环与调度器** | `backend/ai_desk/knowledge_cards.py`（`build_wiki_cards`）、`backend/ai_desk/inbox_triage.py`（`triage_inbox_document`）、`backend/ai_desk/loop_scheduler.py`（`LoopSchedulerManager`） | `ai-desk loop --help`、`GET /api/loop/scheduler`、`GET /api/wiki/{id}/cards` |
| **统一可观测日志** | `backend/ai_desk/desk_logger.py`（`emit_service_event`、`emit_run_event`、`read_step_log`、`append_runs_index`） | `ai-desk logs --help`、`GET /api/logs/recent`、`GET /api/research/runs/{id}/events` |
| **OKF 元数据与 Wiki 活跃度** | `backend/ai_desk/wiki_metadata.py`（`compute_trust_tier`、`compute_freshness`）、`backend/ai_desk/wiki_activity.py`（`collect_wiki_activity`） | `ai-desk wiki verify --help`、`GET /api/wikis/{id}/activity` |
| **独立 PIT 回测子包（`packages/pit-backtest`）** | `packages/pit-backtest/README.md`、`packages/pit-backtest/src/pit_backtest/__init__.py` | `uv run --directory packages/pit-backtest --frozen pit-backtest --help` |
| **容器镜像、代理改写与部署脚本** | `Dockerfile`、`docker-compose.yml`、`docker/entrypoint.sh`、`docker/uv-shim.sh`、`scripts/deploy_mac.sh`、`scripts/build_docker_image.sh`、`scripts/migrate_to_invest_data.sh` | 各脚本 `--help`、`docker compose config` |
| **可执行契约与回归用例（权威行为示例）** | `backend/tests/`（重点：`test_cli_service_interface.py`、`test_intent_and_research_runs.py`、`test_extensions_and_tracked_calendar.py`、`test_wiki_engine_and_playground.py`、`test_docker_packaging_scripts.py`） | `uv run pytest -q` |

> 提示：`/api/desk/intent` 仅做意图分流、不会启动重任务；实际执行投研请显式调用 `POST /api/research/runs` 或 `ai-desk research run`。配置 1 个主 LLM、热开关放大器、多知识库管理、收件箱入库/回滚、自维护跟踪公司与财报日历的精确 JSON 字段均以 `GET /openapi.json` 及 `backend/tests/` 中对应回归用例为准。

## 5. 硬红线与常见避坑

1. **回环请求禁用代理**：宿主机设置 `HTTP_PROXY`/`HTTPS_PROXY` 时，调用 `127.0.0.1` 或 Tailscale 地址前必须清除小写 `http_proxy`/`https_proxy`（仅设大写 `NO_PROXY` 对部分 `curl` 无效）。
2. **OrbStack 出网策略**：若 OrbStack 宿主机 TUN 已透明出网（实测容器直连外网 `200`/`204`），不要在容器 `.env` 里硬写不可达的 `http://host.docker.internal:7890`；访问宿主机放大器服务则**必须**使用 `http://host.docker.internal:<port>`（不可用 `127.0.0.1`），且复制到 `/data/auth/` 的 `models.json` 与 `extensions/magpie.ts` 中同样需要替换为 `host.docker.internal`。
3. **环境变量优先级**：`Dockerfile` 默认设 `MINERU_SERVICE_ENABLED=0`；如在 `.env` 显式提供 `AI_DESK_MINERU_URL`，`config.py` 会优先生效。使用非默认 auth 目录时确保 `PI_CODING_AGENT_DIR` 与 `AI_DESK_PI_AUTH_FILE` 父目录一致（容器已默认设为 `/data/auth`）。
4. **OrbStack 局域网暴露**：若 `0.0.0.0:8786->8785/tcp` 在局域网无法访问，先检查 `orb config show` 中 `docker.expose_ports_to_lan` 是否为 `false`。
5. **敏感资产与确认边界**：严禁提交 `.env`、`docker-compose.override.yml`、`invest_data/`、`auth.json` 或 API Key；修改生产配置、停启宿主机服务或运行 `migrate_to_invest_data.sh --apply` 前必须确认。
6. **源码修改验证**：后端统一用 `uv run pytest -q`，前端用 `pnpm test && pnpm build`，独立回测子包用 `uv run --directory packages/pit-backtest --frozen pytest -q`；容器化变更需实跑 `docker compose config -q` 与零挂载 `docker run` 冒烟。
7. **夜间调度器防双开**：启用进程内 `LoopScheduler` 的 `nightly_curate` 任务时，保持 `AI_DESK_CURATE_CRON_ENABLED=0`，避免与 `docker/entrypoint.sh` 定时循环重复触发夜间萃取。
