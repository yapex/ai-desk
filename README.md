# wiki-desk · AI 案头

> 与 `ai_reader`（AI 书房）成对的个人投研与知识库阅读工作台：以 Web View 替代 Obsidian + iCloud，一站式挂载多座本地 LLM Wiki（`yapex_ob`、`warren_buffett_wiki` 等），提供精读排版、双向链接与反链、`zg` 语义/全文混合检索、划词与全库 AI 伴读，以及兼容 `ask-ai-inline` 的临时报告收件箱。

## 核心能力（Phase 1）

- **多 LLM Wiki 无缝切换**：预配置探测本机 `yapex_ob` 与 `warren_buffett_wiki`，并支持在设置中挂载任意本地 Markdown Wiki；所有状态存于 `~/.local/state/wiki-desk/`，原 Wiki 目录 **100% 只读**。
- **Obsidian 级互联与精读排版**：
  - 完整解析 `[[wikilinks]]`、`[[target|alias]]`、`related_to` 与相对 `.md` 链接；智能消歧（活页优先于 `raw/` 与 `_archive/`），点击即跳；页底聚合全库**反向链接（Backlinks）**。
  - 自动转写本地 `![[img.png]]` 与相对路径图片、识别 `[!NOTE]` / `[!WARNING]` 等 Callout 卡片、展示 Frontmatter 属性条与可折叠大纲 TOC。
  - 暖纸 / 纯白 / 深夜三套 Editorial 主题，表格等宽数字与横滚保护，轻量图片灯箱，适配 MacBook Air 与 iPad Mini。
- **`zg` 语义 + 全文混合检索（`⌘K`）**：优先调用本机 `zg`（`.zvec-grep`）获取带章节与行号的语义片段，无索引或离线时自动回退内存词项全文搜索。
- **多后端 AI 案头伴读**：
  - 支持 `T3 Code（本机免配）`、`GeminiDock（本机 Gemini.app 控制面 127.0.0.1:8790）`、`Magpie（127.0.0.1:3425）`、`OpenAI 兼容`、`Anthropic Claude`、`Google Gemini 原生`。
  - 桌面划词即出「✦ 问 AI」气泡；iPad / 触屏自动将右下角悬浮球变身为「✦ 引用选中提问」；支持「结合当前页 + 全库 Top-6 相关笔记」SSE 流式作答，AI 引用 `[[页面]]` 可直接点击跳转。
- **临时报告收件箱（接班 `ask-ai-inline`）**：完整兼容 `POST /api/docs`、`GET /api/docs`、`/d/{doc_id}`、`/d/{doc_id}/raw` 与 `/d/{doc_id}/assets/{rel_path}` 协议，支持直接导入 HTML / Markdown 报告精读与伴读。

## 快速启动

### 1. 构建前端并启动单进程服务

```bash
cd frontend && /opt/homebrew/bin/pnpm install && /opt/homebrew/bin/pnpm build
cd ..
/opt/homebrew/bin/uv sync
/opt/homebrew/bin/uv run wiki-desk --host 127.0.0.1 --port 8785
```

访问：`http://127.0.0.1:8785/`

### 2. 开发联调模式（热更新）

```bash
./scripts/dev.sh
```

- 前端 Vite Dev Server：`http://127.0.0.1:5173`（已代理 `/api` 与 `/d` 至 `:8785`）
- 后端 FastAPI：`http://127.0.0.1:8785`

### 3. Mac mini `launchd` 常驻与 Tailscale（需确认后再安装）

> 注意：仓库提供安装脚本供验收后手工启用，脚本遵循 `bootout` + 等待 `:8785` 释放 + `bootstrap` 规范（严禁 `kickstart -k`）。

```bash
./scripts/install_launchd_and_tailscale.sh
```

Tailnet HTTPS 访问地址示例：`https://mac-mini.taila8d46e.ts.net:8785/`

## 环境变量

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `WIKI_DESK_DATA_DIR` | `~/.local/state/wiki-desk` | SQLite、收件箱快照与隔离 T3 工作目录根 |
| `WIKI_DESK_HOST` | `127.0.0.1` | 监听地址 |
| `WIKI_DESK_PORT` | `8785` | 监听端口 |
| `WIKI_DESK_T3_PROJECT` | `<data_dir>/t3-desk-room` | T3 Code 隔离伴读工作目录 |
| `WIKI_DESK_T3_BIN` | 自动探测 `t3` | 本机 T3 CLI 路径 |
| `WIKI_DESK_ZG_BIN` | 自动探测 `zg` | 本机 `zvec-grep` CLI 路径 |
| `WIKI_DESK_GEMINI_DOCK_URL` | `http://127.0.0.1:8790` | GeminiDock v2.0 控制面地址 |
| `WIKI_DESK_WIKIS_JSON` | _(空)_ | 可选 JSON 数组覆写默认挂载的 Wiki 列表 |
| `WIKI_DESK_BIN` | `<repo>/.venv/bin/wiki-desk` | `WikiDeskServer.app` 启动目标可执行文件 |

## 运行测试

```bash
/opt/homebrew/bin/uv run pytest -v
cd frontend && /opt/homebrew/bin/pnpm build
```

## 演进路线

详见 [ROADMAP.md](ROADMAP.md)。
