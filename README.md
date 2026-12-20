# wiki-desk · AI 案头

> 与 `ai_reader`（AI 书房）成对的个人投研与知识库阅读工作台：以 Web View 替代 Obsidian + iCloud，一站式挂载多座本地 LLM Wiki（`yapex_ob`、`warren_buffett_wiki` 等），提供精读排版、双向链接与反链、`zg` 语义/全文混合检索、划词与全库 AI 伴读，以及兼容 `ask-ai-inline` 的临时报告收件箱。

## 核心能力（Phase 1 – Phase 3 已交付）

- **多 LLM Wiki 无缝切换**：预配置探测本机 `yapex_ob` 与 `warren_buffett_wiki`，并支持在设置中挂载任意本地 Markdown Wiki；所有读态与状态存于 `~/.local/state/wiki-desk/`，仅在显式触发 Phase 2 回写时按规范写回并独立提交 Git。
- **Obsidian 级互联与精读排版**：
  - 完整解析 `[[wikilinks]]`、`[[target|alias]]`、`related_to` 与相对 `.md` 链接；智能消歧（活页优先于 `raw/` 与 `_archive/`），点击即跳；页底聚合全库**反向链接（Backlinks）**。
  - 自动转写本地 `![[img.png]]` 与相对路径图片、识别 `[!NOTE]` / `[!WARNING]` 等 Callout 卡片、展示 Frontmatter 属性条与可折叠大纲 TOC。
  - 暖纸 / 纯白 / 深夜三套 Editorial 主题，表格等宽数字与横滚保护，轻量图片灯箱，适配 MacBook Air 与 iPad Mini。
- **`zg` 语义 + 全文混合检索（`⌘K`）**：优先调用本机 `zg`（`.zvec-grep`）获取带章节与行号的语义片段，无索引或离线时自动回退内存词项全文搜索。
- **多后端 AI 案头伴读**：
  - 支持 `T3 Code（本机免配）`、`GeminiDock（本机 Gemini.app 控制面 127.0.0.1:8790）`、`Magpie（127.0.0.1:3425）`、`OpenAI 兼容`、`Anthropic Claude`、`Google Gemini 原生`。
  - 桌面划词即出「✦ 问 AI」气泡；iPad / 触屏自动将右下角悬浮球变身为「✦ 引用选中提问」；支持「结合当前页 + 全库 Top-6 相关笔记」SSE 流式作答，AI 引用 `[[页面]]` 可直接点击跳转。
- **临时报告收件箱（接班 `ask-ai-inline`）**：完整兼容 `POST /api/docs`、`GET /api/docs`、`/d/{doc_id}`、`/d/{doc_id}/raw` 与 `/d/{doc_id}/assets/{rel_path}` 协议，支持直接导入 HTML / Markdown 报告精读与伴读。
- **Phase 2 · 合规沉淀写回 + Diff/Lint 报告 + Git 回滚**：
  - 在任意 AI 回答下点击「沉淀到 Wiki」，选择三种意图（`收件到 raw/`、`消化进相关活页`、`挖掘新专题`），由 `task_routes.writeback` 按目标库 `SCHEMA.md` / `AGENTS.md` 生成合规草稿并检查双链。
  - `yapex_ob` 经 `ob-wiki` CLI（`wiki.py` + `lint_extended.py`）落盘并自动对比写入前后红线；`warren_buffett_wiki` 落盘 `wiki/research/` / `raw/other/` + 追加 `wiki/log.md`；仅 `git add` 本次改动文件并提交带元数据 commit，支持一键 `git revert`（遇冲突自动 `--abort`）。
- **Phase 3 · `ir-materials` 原始财报 PDF 精读与渐进 AI 划线层**：
  - 从公司实体页一键直达或经左侧「财报」目录打开 `~/workspace/ir-materials/{代码}/` 下的原始财报 PDF、电话会纪要与拆解 HTML；内嵌 `pdfjs-dist` + 本地离线 worker（零 CDN 依赖）。
  - **Mode A（核心章节 + 滑动窗口预标）+ Mode B（当前页按需划重点）**：打开 PDF 自动探测 MD&A / 分部资料 / 现金流等核心章节并滑窗预标前方页码；高亮区按「印证 / 证伪 / 口径漂移 / 风险提示」分色，右侧原因卡可直接跳回关联 Wiki 活页或追问反哺。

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

> 注意：仓库提供安装脚本供验收后手工启用，脚本遵循 `bootout` + 等待 `:8785` / `:8786` 释放 + `bootstrap` 规范（严禁 `kickstart -k`）。

```bash
./scripts/install_launchd_and_tailscale.sh
```

- Tailnet HTTPS 访问地址示例：`https://mac-mini.taila8d46e.ts.net:8785/`（由 `tailscale serve` 反代至本机 `http://127.0.0.1:8785`）
- 同一 Wi-Fi / 局域网访问地址示例：`http://<Mac mini 局域网 IP>:8786/` 或 `http://YaPEX-Mac-mini.local:8786/`
- 说明：单进程通过 `--extra-listen 0.0.0.0:8786` 同时监听局域网 `:8786` 与本机 `127.0.0.1:8785`（参照 `ai_reader` 的 `+1` 局域网端口约定，避开 `tailscaled` 在 `:8785` 的监听冲突，同时保持 `gemini-dock` 等本地工具对 `http://127.0.0.1:8785` 的兼容）。

## 环境变量

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `WIKI_DESK_DATA_DIR` | `~/.local/state/wiki-desk` | SQLite、收件箱快照与隔离 T3 工作目录根 |
| `WIKI_DESK_HOST` | `127.0.0.1` | 监听地址 |
| `WIKI_DESK_PORT` | `8785` | 监听端口 |
| `WIKI_DESK_EXTRA_LISTEN` | _(空)_ | 额外监听地址列表，逗号分隔（如 `0.0.0.0:8786`、`[::1]:8787`） |
| `WIKI_DESK_T3_PROJECT` | `<data_dir>/t3-desk-room` | T3 Code 隔离伴读工作目录 |
| `WIKI_DESK_T3_BIN` | 自动探测 `t3` | 本机 T3 CLI 路径 |
| `WIKI_DESK_ZG_BIN` | 自动探测 `zg` | 本机 `zvec-grep` CLI 路径 |
| `WIKI_DESK_GEMINI_DOCK_URL` | `http://127.0.0.1:8790` | GeminiDock v2.0 控制面地址 |
| `WIKI_DESK_WIKIS_JSON` | _(空)_ | 可选 JSON 数组覆写默认挂载的 Wiki 列表 |
| `WIKI_DESK_IR_MATERIALS_DIR` | `~/workspace/ir-materials` | Phase 3 原始财报 PDF、电话会纪要与拆解材料根目录 |
| `WIKI_DESK_OB_WIKI_SCRIPTS_DIR` | `~/workspace/yapex-skills/ob-wiki/scripts` | Phase 2 `yapex_ob` 写入与扩展校验脚本目录 |
| `WIKI_DESK_WRITEBACK_TRIGGER_HOOKS` | `1` | Phase 2 写回后是否触发索引增量刷新钩子（`0` 关闭） |
| `WIKI_DESK_BIN` | `<repo>/.venv/bin/wiki-desk` | `WikiDeskServer.app` 启动目标可执行文件 |

## 运行测试

```bash
/opt/homebrew/bin/uv run pytest -v
cd frontend && /opt/homebrew/bin/pnpm build
```

## 演进路线

详见 [ROADMAP.md](ROADMAP.md)。
