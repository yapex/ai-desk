# AGENTS.md — AI Desk Agent 安装与使用指南

> 本文档面向自动化 Agent（Coding Agent / Research Agent / 运维 Agent）。所有路径、环境变量、CLI 子命令与 HTTP API 均来自仓库当前实现；执行安装、联调或运维操作时直接按本手册执行与验收，不要凭记忆猜参数。

## 1. 定位与容器内路径布局

AI Desk 是一个 **1 容器 + 1 个大模型** 即可运行的最小内核：

- 零挂载冷启动自动初始化 `/data/wikis/workspace` 标准 LLM Wiki（Playground 模式）；
- 挂载单一宿主机根目录 `${AI_DESK_DATA_ROOT}` → `/data` 后平滑扩容为完整多知识库投研工作台；
- 外部能力放大器（`mineru` / `gemini_dock` / `magpie`）默认全关，可通过 API/UI 热开关启用，无需重启容器；
- 内置原生 `ai-desk wiki` 引擎与 `builtin-skills/llm-wiki`，即使外挂宿主机 `invest-skills` 仓库覆盖 `/opt/ai-desk/invest-skills` 也不会遮挡 `llm-wiki`。

| 容器内路径 | 环境变量 | 用途 |
| --- | --- | --- |
| `/app` | — | 源码（`pip install -e /app`）与构建后的 `frontend/dist` |
| `/opt/ai-desk/invest-skills` | `AI_DESK_INVEST_SKILLS_DIR` | 投研 Skill 快照（远端拉取 `yapex/invest-skills`）或宿主机 Live-Mount |
| `/opt/ai-desk/builtin-skills/llm-wiki` | `AI_DESK_BUILTIN_SKILLS_DIR` | 内置开源 `llm-wiki` Skill，与外部 `invest-skills` 物理隔离 |
| `/data/state` | `AI_DESK_DATA_DIR` | `ai_desk.sqlite`、收件箱稿件、研究工作区与缓存 `cache/invest_data` |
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
- 内置 `llm-wiki` 位于 `/opt/ai-desk/builtin-skills/llm-wiki`，不会被 `/opt/ai-desk/invest-skills` 挂载遮挡；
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

# 2. 引导状态、放大器能力标志与可用 Skill（含 builtin llm-wiki）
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

# 5. 容器内数据管线与内置 LLM Wiki 校验
docker exec ai-desk ls -la /opt/ai-desk/builtin-skills/llm-wiki/SKILL.md
docker exec ai-desk uv run --project /opt/ai-desk/invest-skills/data-pipeline \
  python /opt/ai-desk/invest-skills/data-pipeline/scripts/data_pipeline.py doctor
docker exec ai-desk ai-desk wiki lint /data/wikis/workspace --json  # 若存在 workspace
```

## 4. Agent 使用接口速查（仅列已核验路由与 CLI）

### 4.1 编程式配置 1 个主 LLM（解除 Playground 引导）

```bash
curl -fsS -X PUT "$BASE/api/settings" -H 'Content-Type: application/json' -d '{
  "llm_profiles": [
    {
      "id": "onboarding-primary",
      "name": "DeepSeek",
      "protocol": "openai_compatible",
      "template_id": "deepseek",
      "provider": "deepseek",
      "model": "deepseek-chat",
      "base_url": "https://api.deepseek.com/v1",
      "api_key": "<YOUR_KEY>",
      "requires_api_key": true
    }
  ],
  "default_profile_id": "onboarding-primary",
  "task_routes": {"overview": null, "qa": null, "research": null, "writeback": null, "annotate": null},
  "pi_agent_config": {
    "provider": "deepseek",
    "model": "deepseek-chat",
    "api_style": "openai-completions",
    "base_url": "https://api.deepseek.com/v1",
    "api_key": "<YOUR_KEY>"
  }
}'
# 实测 LLM 连通性（返回 ok / latency_ms / reply_preview / error）
curl -fsS -X POST "$BASE/api/llm/test" -H 'Content-Type: application/json' \
  -d '{"profile_id":"onboarding-primary"}'
```

### 4.2 外部放大器热开关（无需重启容器）

- `GET /api/extensions` — 查询三放大器配置与 `capabilities`
- `PUT /api/extensions` — 切换或改地址，例：`{"mineru":{"enabled":true,"url":"http://host.docker.internal:8792"}}`
- `POST /api/extensions/probe` — 在线探活，例：`{"service":"gemini_dock"}`（可选传 `url`）

### 4.3 多知识库与联邦检索

- `GET /api/wikis` / `POST /api/wikis` / `PATCH /api/wikis/{wiki_id}` / `DELETE /api/wikis/{wiki_id}`
- `GET /api/wikis/{wiki_id}/tree?refresh=false`
- `GET /api/wikis/{wiki_id}/page?path=index.md`
- `GET /api/wikis/{wiki_id}/search?q=自由现金流&federated=true`
- `POST /api/qa/ask`（SSE 流式问答）；`POST /api/qa/messages/{message_id}/answer-now`（热切快答）

### 4.4 收件箱投递、原子入库与回滚

- 投递：`POST /api/docs`（Markdown/HTML）、`POST /api/docs/url`（网页/公众号/PDF URL）、`POST /api/docs/upload`（Multipart 文件）
- 列表与管理：`GET /api/docs`、`GET/PATCH/DELETE /api/docs/{doc_id}`、`POST /api/docs/batch`
- 规划与执行：`POST /api/docs/{doc_id}/ingest/plan` → `POST /api/docs/{doc_id}/ingest/execute`
- 审计与回滚：`GET /api/writeback/runs`、`GET /api/writeback/runs/{run_id}`、`POST /api/writeback/runs/{run_id}/revert`

### 4.5 投研流程编排

- 意图分流（**不会启动重任务**）：`POST /api/desk/intent`，体 `{"text":"拆一下腾讯最新一期财报"}`
- 显式启动：`POST /api/research/runs`
- 查询/取消/读报告/正式发布：`GET /api/research/runs`、`GET /api/research/runs/{run_id}`、`POST /api/research/runs/{run_id}/cancel`、`GET /api/research/runs/{run_id}/reports`、`POST /api/research/runs/{run_id}/publish`

### 4.6 自维护跟踪公司与财报日历

- `GET /api/desk/tracked?include_disabled=true`
- `POST /api/desk/tracked` — 例：`{"symbol":"00700.HK","name":"腾讯控股","tier":"持仓"}`（`next_report_date` 留空则按市场自动估算）
- `PATCH /api/desk/tracked/{code}` / `DELETE /api/desk/tracked/{code}`
- `GET /api/desk/radar` — 返回 `recent_research`、`earnings.calendar_items`、`vic`、`geminidock_health`

### 4.7 原生 CLI 子命令

```bash
# 服务启动
ai-desk --host 127.0.0.1 --port 8785 [--extra-listen 0.0.0.0:8786]

# 内置 LLM Wiki 引擎
ai-desk wiki init <vault_dir> --title "Workspace"
ai-desk wiki page <vault_dir> --type entity --name "公司名" --body-file note.md
ai-desk wiki report <vault_dir> --company "公司名" --title "3R分析" --fixed-name "3R分析" --body-file 3r.md
ai-desk wiki idea <vault_dir> --title "主题" --category "对话产出" --body-file idea.md
ai-desk wiki mp <vault_dir> --title "文章标题" --body-file mp.md
ai-desk wiki lint <vault_dir> --json

# 夜间会话自动萃取
ai-desk curate-sessions --mode inbox_review --json

# 通用服务 CLI（支持宿主机薄调用 --server ${AI_DESK_URL:-http://127.0.0.1:8785} 或 docker exec ai-desk ai-desk ...）
ai-desk research run 00700.HK --period 2026Q3 --rings teardown --engine hybrid --wait --out-dir ./out --json
ai-desk research run AAPL --period 2017Q2 --rings 3r --engine geminidock --as-of 2017-05-03 --export-audit-dir /data/rehearsal/runs/s0 --wait --json
ai-desk research status <run_id> --json
ai-desk research cancel <run_id> --json
ai-desk research reports <run_id> --out-dir ./out --json
ai-desk inbox submit --file ./note.md --title "标题" --json
ai-desk inbox url "https://example.com/article" --json
ai-desk inbox list --limit 10 --json
ai-desk data doctor
ai-desk data validate /path/to/bundle.json --target teardown
```

## 5. 硬红线与常见避坑

1. **回环请求禁用代理**：宿主机设置 `HTTP_PROXY`/`HTTPS_PROXY` 时，调用 `127.0.0.1` 或 Tailscale 地址前必须清除小写 `http_proxy`/`https_proxy`（仅设大写 `NO_PROXY` 对部分 `curl` 无效）。
2. **OrbStack 出网策略**：若 OrbStack 宿主机 TUN 已透明出网（实测容器直连外网 `200`/`204`），不要在容器 `.env` 里硬写不可达的 `http://host.docker.internal:7890`；访问宿主机放大器服务则**必须**使用 `http://host.docker.internal:<port>`（不可用 `127.0.0.1`），且复制到 `/data/auth/` 的 `models.json` 与 `extensions/magpie.ts` 中同样需要替换为 `host.docker.internal`。
3. **环境变量优先级**：`Dockerfile` 默认设 `MINERU_SERVICE_ENABLED=0`；如在 `.env` 显式提供 `AI_DESK_MINERU_URL`，`config.py` 会优先生效。使用非默认 auth 目录时确保 `PI_CODING_AGENT_DIR` 与 `AI_DESK_PI_AUTH_FILE` 父目录一致（容器已默认设为 `/data/auth`）。
4. **OrbStack 局域网暴露**：若 `0.0.0.0:8786->8785/tcp` 在局域网无法访问，先检查 `orb config show` 中 `docker.expose_ports_to_lan` 是否为 `false`。
5. **敏感资产与确认边界**：严禁提交 `.env`、`docker-compose.override.yml`、`invest_data/`、`auth.json` 或 API Key；修改生产配置、停启宿主机服务或运行 `migrate_to_invest_data.sh --apply` 前必须确认。
6. **源码修改验证**：后端统一用 `uv run pytest -q`，前端用 `pnpm test && pnpm build`；容器化变更需实跑 `docker compose config -q` 与零挂载 `docker run` 冒烟。
