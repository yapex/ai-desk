# AI Desk

> 自包含、开源、可扩展的个人投研与 LLM Wiki 桌面。本文件只描述**系统不变量、唯一事实源索引与最小启动命令**；具体 API 字段、CLI 参数和环境变量一律以源码与运行时自省为准（代码即文档）。
>
> 部署、容器挂载、机器自检与运维避坑见 [AGENTS.md](AGENTS.md)；演进记录见 [ROADMAP.md](ROADMAP.md)。

## 定位与不变量

- **1 容器 + 1 大模型最小内核**：零挂载冷启动自动初始化 `/data/wikis/workspace` 标准 LLM Wiki（Playground 模式），在首启引导中配置任意 1 个可用大模型即可跑通问答与隔离 Pi Agent。
- **单根数据持久化**：状态库、收件箱、研究工作区、知识库、财报原件、沉淀库、认证凭据与插件数据统一收口到宿主机 `${AI_DESK_DATA_ROOT:-~/invest_data}` → 容器 `/data`。
- **外部放大器热开关**：**MinerU**（PDF 深度解析）、**GeminiDock**（本机 Gemini.app 浏览器执行）、**Magpie**（本机免 Key 代理）默认全关，可在 Web 设置或 API 中热切换，无需重启容器。
- **内置 Skill 与外部投研库物理隔离**：内置原生 `ai-desk wiki`、`skills/llm-wiki/SKILL.md` 与 `skills/portfolio-tracker/SKILL.md`（容器内位于 `/opt/ai-desk/builtin-skills`），独立于远端拉取或宿主机 live-mount 的 [`yapex/invest-skills`](https://github.com/yapex/invest-skills)（含 `invest-rehearsal`）。
- **容器 ↔ 宿主机双向路径映射**：跨边界调用宿主机服务时统一依据配置自动完成路径前缀互转，避免容器内存储或读取到不可访问的宿主机绝对路径。

## 给 Agent：代码即文档（唯一事实源导航）

> **铁律：调用任何 HTTP API、CLI 子命令或环境变量前，优先读下列源码入口或执行运行时自省命令，切勿凭文档记忆猜字段名或参数名。**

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

### 运行时零假设自省（3 条最短命令）

```bash
BASE="http://127.0.0.1:8785"   # Playground 默认 18785

# 1. 服务健康与运行状态（剥离宿主机代理防回环误转发）
env -u http_proxy -u https_proxy -u HTTP_PROXY -u HTTPS_PROXY curl -fsS "$BASE/api/health"

# 2. 实时全量 HTTP 路由表（与 FastAPI 代码严格同步）
env -u http_proxy -u https_proxy -u HTTP_PROXY -u HTTPS_PROXY curl -fsS "$BASE/openapi.json" \
  | python3 -c "import json,sys; print('\n'.join(sorted(json.load(sys.stdin)['paths'])))"

# 3. 实时 CLI 参数契约（与 argparse 定义严格同步）
for d in research inbox data track loop logs wiki; do docker exec ai-desk ai-desk "$d" --help; done
```

## 快速开始

### 1. 独立构建镜像

```bash
docker build --platform linux/arm64 -t ai-desk:local .
# 可选：官方源 / 导出离线包等参数见 ./scripts/build_docker_image.sh --help
```

### 2. 零挂载 Playground 试跑

```bash
docker run --rm -p 127.0.0.1:18785:8785 \
  --add-host host.docker.internal:host-gateway \
  ai-desk:local
```

打开 `http://127.0.0.1:18785`，在首启引导中填入任意 1 个 LLM Key（或指向宿主机 Ollama）即可开始使用。

### 3. 单根持久化运行与旧目录迁移

```bash
# 可选：从旧散落目录非破坏性迁移（先 dry-run，确认后加 --apply，永不删源）
bash scripts/migrate_to_invest_data.sh
bash scripts/migrate_to_invest_data.sh --apply

cp .env.example .env
AI_DESK_DATA_ROOT="$HOME/invest_data" docker compose up -d
# 或交互式向导（支持 --non-interactive --dry-run 预览）
./scripts/deploy_mac.sh
```

### 4. 源码开发与测试

```bash
cd frontend && pnpm install --frozen-lockfile && pnpm test && pnpm build
cd ..
uv sync
uv run pytest -q
uv run --directory packages/pit-backtest --frozen pytest -q
uv run ai-desk --host 127.0.0.1 --port 8785
```
