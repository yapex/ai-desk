# AI Desk · AI 案头（原 wiki-desk）

> 面向个人投研与多知识库思考的统一 AI 桌面：默认以极简搜索式首页切入，保留 `yapex_ob` 与 `warren_buffett_wiki` 双主力库精读、双链反链、`zg` 语义检索与原始财报 PDF 划线底座，并全面打通「自然语言意图分流 → 可配置流程确认卡 → GeminiDock 三件套 / 隔离 Pi 投研 Agent → 全宽报告精读与四源近全屏弹窗问答（含立刻回答热切）→ 夜间定时自动沉淀与合规验收归档」完整闭环。

## 核心能力（M0–M4 已交付）

- **统一品牌 `AI Desk` 与平滑兼容（M0）**：Python 包 `backend/ai_desk`、CLI `ai-desk`（保留 `wiki-desk` 别名）、环境变量优先读 `AI_DESK_*`（自动回退 `WIKI_DESK_*`）、状态目录与 SQLite 自动兼容旧 `~/.local/state/wiki-desk/wiki_desk.sqlite`；端口 `:8785/:8786` 与 `/api/docs` 协议完全兼容。
- **Pi 投研 Agent · Google 7 天 OAuth 守卫（M0）**：前置 `pi auth check --provider google-ai-ultra --json --no-refresh` + 7 天窗口剩余时长估算（零 token 泄露）；临期（≤24h）顶栏琥珀色预警，支持本机浏览器 / Tailscale 远程链接一键续签，过期前置拦截（HTTP 409，避免白等 ~55s）并支持单次显式切换 `magpie/group/senior`。
- **现代搜索式极简首页与轻雷达（M1）**：无常驻侧栏（双库树按需展开），居中自然语言主输入框；内置只读 `tracking.json` 持仓财报到期微提醒 + 财报日历，以及 `VIC_SCREEN__*` / `vic-dig` 挖宝精选池（仅展示芒格门 `Yes`，支持全宽精读与一键转入投研流程）。
- **自然语言分流 + 可配置流程确认卡 + 双引擎编排（M2）**：
  - 通用问答零中转直达弹窗；
  - 精准单件（如「拆一下腾讯最新一期财报」）默认仅勾「备料 + 拆解」走隔离 `Pi Agent`；
  - 模糊分析（「分析某公司」或 VIC 转入）展开全部可配置项并默认全选三件套，路由至 `GeminiDock`（零 API 费）；
  - **点击「一键确认」前不启动下载或消耗算力**；Pi Agent 强制 `--no-mcp --no-extensions --no-context-files --no-skills --skill <白名单>` 隔离 + 心跳超时看门狗 + 后端程序化 L0 门禁。
- **近全屏沉浸式弹窗 + 四源融合 + 「立刻回答」热切（M3）**：全宽报告精读页（无右侧固定问答栏）；弹窗顶部微露底页保留强烈弹窗感；围绕 `research` 自动融合本次报告、`ir-materials`/`invest-db`、`yapex_ob`、`warren_buffett_wiki` 四源；运行中随时点击「⚡ 立刻回答」干净中止慢任务并无缝切入快流式输出。
- **夜间定时自动萃取沉淀 + 正式报告验收归档（M4）**：CLI `ai-desk curate-sessions [--mode inbox_review|auto_apply] [--json]` 扫描未萃取实质多轮会话、过滤寒暄，默认安全送入收件箱待次日 5 秒放行（可选高置信自动落盘 + `git revert`）；正式三件套发布走 L0 门禁与规范命名（`3R分析` / `排雷报告` 固定名、`{period}财报拆解` 期间名）。

## 快速启动

```bash
cd frontend && /opt/homebrew/bin/pnpm install && /opt/homebrew/bin/pnpm build
cd ..
/opt/homebrew/bin/uv sync
/opt/homebrew/bin/uv run ai-desk --host 127.0.0.1 --port 8785
```

夜间定时萃取任务：

```bash
/opt/homebrew/bin/uv run ai-desk curate-sessions --json
```

## 宿主机切换与安装（仅在验收后手工执行）

```bash
# 1. 非破坏性数据目录迁移（先干跑，确认后加 --apply，原 ~/.local/state/wiki-desk 完整保留）
./scripts/migrate_wiki_desk_to_ai_desk.sh
./scripts/migrate_wiki_desk_to_ai_desk.sh --apply

# 2. 安装 com.yapex.ai-desk launchd 服务（自动 bootout 旧 com.yapex.wiki-desk）
./scripts/install_launchd_and_tailscale.sh
```

> 跨仓提示：`gemini-dock` 的 `delivery/companion.py` 默认仍投递 `http://127.0.0.1:8785/api/docs`，端口与协议 100% 兼容，后续可按需同步其注释文案与 `com.yapex.ai-desk` 提示。

## Docker 容器化与 Mac 一键部署

将前后端、Node 22、隔离 Pi CLI（`@earendil-works/pi-coding-agent`）、`invest-skills`（~4 MB 开箱快照）、`ob-wiki` 与 `git`/`ripgrep` 打入单个 `linux/arm64` 精简镜像（容器内统一使用 `pip --no-cache-dir` 单 Python 环境 + 轻量 `uv` 兼容转发脚本，不再携带 `uv` 或双 `.venv`）；个人知识库与数据全部从外围挂载，LLM 与宿主机桥接（GeminiDock / MinerU / Magpie / 夜间萃取）全部按需开关，最简只需配置 **1 个可运行的 LLM** 即可跑通全流程。

```bash
# 1. 一键交互式部署向导（生成 .env 与 docker-compose.override.yml，自动构建并启动）
./scripts/deploy_mac.sh

# 非交互 / 干跑预览配置（不启动容器）
./scripts/deploy_mac.sh --non-interactive --dry-run --output-dir "$TMPDIR/ai-desk-preview"

# 2. 单独构建镜像（可选导出离线 tar.gz 供另一台 Mac 导入）
./scripts/build_docker_image.sh --tag ai-desk:local
./scripts/build_docker_image.sh --tag ai-desk:local --export ~/ai-desk-arm64.tar.gz

# 3. 另一台 Mac 离线导入并启动
./scripts/deploy_mac.sh --import ~/ai-desk-arm64.tar.gz --skip-build
```

常用变量见 [.env.example](.env.example)。`Dockerfile` 默认内置国内镜像源（清华 APT / PyPI 与 `registry.npmmirror.com`），不依赖宿主机 `pip.conf` 或 npm 配置；如需切回官方源可传 `./scripts/build_docker_image.sh --official-mirrors`，也可通过 `--base-registry` 指定基础镜像加速前缀。宿主机桥接通过 `host.docker.internal` 连通，容器启动时会自动将 `HTTP_PROXY`/`HTTPS_PROXY` 中的 `127.0.0.1`/`localhost` 改写为 `host.docker.internal`；若开发期需要热改本机 `invest-skills` 或 `ob-wiki`，可在向导中开启 live-mount 覆盖镜像快照。

## 关键环境变量（均支持 `AI_DESK_*` 优先、回退 `WIKI_DESK_*`）

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `AI_DESK_DATA_DIR` | 兼容探测 `~/.local/state/ai-desk` 或 `wiki-desk` | SQLite、收件箱、研究工作区与隔离 Pi Agent 目录 |
| `AI_DESK_PORT` / `AI_DESK_EXTRA_LISTEN` | `8785` / _(空)_ | 主监听与局域网额外监听端口（如 `0.0.0.0:8786`） |
| `AI_DESK_GEMINI_DOCK_URL` | `http://127.0.0.1:8790` | GeminiDock v2.0 控制面地址 |
| `AI_DESK_GEMINI_DOCK_ARCHIVE_DIR` | `~/workspace/gemini-dock/sandbox/archive` | 三件套与 `VIC_SCREEN` 归档根目录（只读） |
| `AI_DESK_PORTFOLIO_TRACKING_PATH` | `~/.gemini/config/skills/portfolio-tracker/config/tracking.json` | 持仓/观察财报日历只读来源 |
| `AI_DESK_VIC_DIG_DIR` | `/Users/Shared/workspace/vic-dig` | VIC 挖宝快筛只读根目录 |
| `AI_DESK_PI_BIN` / `AI_DESK_PI_PROVIDER` / `AI_DESK_PI_MODEL` | 自动探测 / `google-ai-ultra` / `gemini-4-neon` | 隔离 Pi 投研 Agent CLI 与主模型 |
| `AI_DESK_PI_FALLBACK_PROVIDER` / `AI_DESK_PI_FALLBACK_MODEL` | `magpie` / `group/senior` | Google OAuth 过期时的显式备用路由 |

## 测试与构建

```bash
/opt/homebrew/bin/uv run pytest -v
cd frontend && /opt/homebrew/bin/pnpm build && /opt/homebrew/bin/pnpm test
```

演进记录见 [ROADMAP.md](ROADMAP.md)。
