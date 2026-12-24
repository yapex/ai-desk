# AI Desk

> 自包含、开源、可扩展的个人投研与 LLM Wiki 桌面：**1 个容器 + 1 个大模型**即可零挂载开跑作为 Playground；挂载单一数据根目录 `~/invest_data` 并按需热开启外部放大器（MinerU / GeminiDock / Magpie）后，平滑扩展为完整多知识库投研工作台。
>
> **Agent 安装与使用指南**：面向 Coding / Research Agent 的确定性部署、验收与 API 速查见 [AGENTS.md](AGENTS.md)（含宿主机 `invest-skills` 仓库 Live-Mount 双向编辑方案）。

## 核心设计

- **零挂载 Playground 冷启动**：不挂载任何宿主机目录、不填环境变量即可启动；容器自动初始化 `/data/wikis/workspace` 标准 LLM Wiki，并在首次打开 Web 页面时弹出 **LLM 首启引导向导**（DeepSeek / OpenAI / Anthropic / Gemini / OpenRouter / Ollama / 自定义 OpenAI 兼容）。只需配置 1 个可用大模型，即可同时驱动知识库问答与隔离 Pi 投研 Agent。
- **内置原生 LLM Wiki 引擎（`ai-desk wiki`）**：开源镜像不依赖私有 `ob-wiki`；内置 `ai_desk.wiki_engine` 与 `skills/llm-wiki/SKILL.md`，支持 `init` / `page` / `report`（固定名 `_archive/` 自动轮转）/ `idea` / `mp`（`raw/mp/{YYYYMMDD}_{title}.md`）/ `asset` / `lint` 全流程与 Git 版本回滚。
- **单根数据目录 `~/invest_data`**：所有持久化状态、缓存、知识库、财报原件、沉淀库、认证凭据与可选插件数据统一归拢至宿主机 `${AI_DESK_DATA_ROOT:-~/invest_data}`，挂载到容器 `/data`。
- **外部放大器热开关（无需重启容器）**：`设置 → 放大器` 面板内置 **MinerU**（PDF 深度解析）、**GeminiDock**（本机 Gemini.app 浏览器三件套）、**Magpie**（本机免 Key 代理）三项独立热开关、地址编辑与 `/health` / `/v1/health` / `/v1/models` 在线测活。最小内核默认全部关闭。
- **自维护跟踪公司与自动财报日历**：内建 SQLite `tracked_companies` 表。发起任何公司研究时自动收录，并按市场规律（A/港/美）自动估算下一财报披露窗口；点击首页「财报日历 → 管理跟踪公司」即可增删改、切换 `持仓`/`观察` 与暂停提醒，不再强依赖外部 `tracking.json`。
- **无本机耦合镜像构建**：`Dockerfile` 内置清华 APT / PyPI 与 `registry.npmmirror.com` 加速源，直接远端拉取公开仓库 [`yapex/invest-skills`](https://github.com/yapex/invest-skills)，容器内使用单 Python `pip --no-cache-dir -e /app` 环境 + 轻量 `uv` 兼容转发脚本（arm64 镜像约 `1.2GB`）。

## 快速开始

### 1. 独立构建镜像（无需本机任何预置仓库）

```bash
docker build --platform linux/arm64 -t ai-desk:local .
```

如需切回官方源或指定加速前缀，可用 `scripts/build_docker_image.sh`：

```bash
./scripts/build_docker_image.sh --tag ai-desk:local
./scripts/build_docker_image.sh --tag ai-desk:local --official-mirrors
./scripts/build_docker_image.sh --tag ai-desk:local --export ~/ai-desk-arm64.tar.gz
```

### 2. 零挂载 Playground 试跑

```bash
docker run --rm -p 127.0.0.1:18785:8785 \
  --add-host host.docker.internal:host-gateway \
  ai-desk:local
```

打开 `http://127.0.0.1:18785`，在首启引导弹窗填入任意 1 个 LLM Key（或选择宿主机 Ollama）即可开始提问、上传文档并体验自动建库与收件箱入库；也可点击「稍后配置，先逛 Playground」。

### 3. 持久化运行（推荐单根 `~/invest_data`）

```bash
cp .env.example .env
# 默认挂载 ${AI_DESK_DATA_ROOT:-./invest_data} 到 /data，也可设为 ~/invest_data
AI_DESK_DATA_ROOT="$HOME/invest_data" docker compose up -d
```

交互式 Mac 一键部署向导：

```bash
./scripts/deploy_mac.sh
# 或干跑预览生成的 .env 与 compose override（不启动容器）
./scripts/deploy_mac.sh --non-interactive --dry-run --output-dir "$TMPDIR/ai-desk-preview"
```

### 4. 从旧散落目录迁移至 `~/invest_data`（非破坏性）

```bash
# 默认 dry-run 预览，不会复制或删除任何文件
bash scripts/migrate_to_invest_data.sh
# 确认映射无误后加 --apply（仅复制，永不删除源目录）
bash scripts/migrate_to_invest_data.sh --apply
```

## 原生 `ai-desk wiki` CLI

```bash
ai-desk wiki init /data/wikis/my-notes --title "My Research Wiki"
ai-desk wiki page /data/wikis/my-notes --type entity --name "腾讯控股" --body-file note.md
ai-desk wiki report /data/wikis/my-notes --company "腾讯控股" --title "3R分析" --fixed-name "3R分析" --body-file 3r.md
ai-desk wiki idea /data/wikis/my-notes --title "定价权思考" --category "对话产出" --body-file idea.md
ai-desk wiki mp /data/wikis/my-notes --title "好生意十问" --body-file mp.md
ai-desk wiki lint /data/wikis/my-notes --json
```

完整规范见 [skills/llm-wiki/SKILL.md](skills/llm-wiki/SKILL.md)。

## 关键环境变量（支持 `AI_DESK_*` 优先、兼容 `WIKI_DESK_*`）

| 变量 | 容器默认值 | 说明 |
| --- | --- | --- |
| `AI_DESK_DATA_ROOT` | `./invest_data`（`deploy_mac.sh` 默认 `~/invest_data`） | 宿主机单根挂载目录，映射至容器 `/data` |
| `AI_DESK_DATA_DIR` | `/data/state` | SQLite、收件箱、研究工作区与隔离 Pi Agent 目录 |
| `AI_DESK_WIKIS_ROOT` | `/data/wikis` | 自动发现与托管本地 Wiki 根目录 |
| `AI_DESK_AUTO_INIT_PLAYGROUND` | `1`（容器） / `0`（源码直跑） | `wikis` 目录为空时自动初始化 `workspace` |
| `AI_DESK_LEGACY_OB_WIKI` | `0`（容器） / `1`（源码直跑） | 是否允许回退调用外部私有 `ob-wiki/scripts/wiki.py` |
| `AI_DESK_ENABLE_GEMINIDOCK` | `0` | 初始是否启用 GeminiDock（可在 Web 设置热开关） |
| `AI_DESK_GEMINI_DOCK_URL` | `http://host.docker.internal:8790` | GeminiDock 控制面地址 |
| `MINERU_SERVICE_ENABLED` / `AI_DESK_MINERU_URL` | `0` / 空（提示 `http://host.docker.internal:8792`） | MinerU PDF 深度解析（可在 Web 设置热开关） |
| `AI_DESK_ENABLE_MAGPIE` / `AI_DESK_MAGPIE_URL` | `0` / `http://host.docker.internal:3425/v1` | Magpie 免 Key 网关（可在 Web 设置热开关） |
| `AI_DESK_PORT` / `AI_DESK_EXTRA_LISTEN` | `8785` / 空 | 主监听端口与额外局域网监听（如 `0.0.0.0:8786`） |

更多选项见 [.env.example](.env.example)。

## 源码开发与测试

```bash
cd frontend && /opt/homebrew/bin/pnpm install && /opt/homebrew/bin/pnpm test && /opt/homebrew/bin/pnpm build
cd ..
/opt/homebrew/bin/uv sync
/opt/homebrew/bin/uv run pytest -q
```

演进记录见 [ROADMAP.md](ROADMAP.md)。
