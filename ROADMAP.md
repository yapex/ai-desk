# `wiki-desk`（AI 案头）三期演进路线图

## Phase 1：多 Wiki 精读 + 双链/反链 + `zg` 检索 + 多后端问答 + 收件箱（当前交付）

- 挂载切换多座本地 LLM Wiki（`yapex_ob`、`warren_buffett_wiki` 及自定义库），原库目录 **100% 只读**。
- Obsidian 双链（`[[page]]` / `[[target|alias]]` / `related_to` / 相对 `.md`）、智能消歧、全库反向链接、Callout 卡片、本地图片代理、Frontmatter 属性条与灯箱。
- `zg`（`.zvec-grep`）语义检索 + 内存词项全文回退。
- 多后端路由（T3 Code / GeminiDock / Magpie / OpenAI 兼容 / Anthropic / Gemini），支持划词追问与全库联动问答、对话绑定与引用跳转。
- 兼容 `ask-ai-inline` 的审稿收件箱入口（`POST /api/docs`、`/d/{doc_id}`、`/d/{doc_id}/raw`）：无侧边栏沉浸式提问（支持联动 Wiki 检索对照） + 待审/已入库/暂不入库状态筛选 + 一键「同意入库」直通 Phase 2 合规落盘、Diff/Lint 与 Git 回滚。

---

## Phase 2：合规自动回写 Wiki + Diff/Lint 报告 + Git 一键回滚（已交付）

- **SQLite 表**：`writeback_runs`（记录 `wiki_id`、`thread_id`、`message_id`、`intent`、`title`、`commit_before`、`commit_after`、`revert_commit`、`target_paths_json`、`draft_json`、`diff_summary`、`lint_report_json`、`status`）。
- **场景槽位**：`task_routes.writeback`。
- **已实现能力**：
  1. 在某条 AI 回答下点击「沉淀到 Wiki」，选择意图（收件到 `raw/` / 消化进相关活页 / 挖掘新专题）。
  2. 写入前自动记录目标 Wiki `git rev-parse HEAD`；按该库 `AGENTS.md` / `SCHEMA.md`（如 `yapex_ob` 走 `wiki.py` 与 `lint_extended.py`；`warren_buffett_wiki` 写 `wiki/research/` + `wiki/log.md` + 存在 `.rag` 时重建、否则触发 `zg --index`）执行合规落盘并仅针对本次改动文件提交带元数据的 Git commit。
  3. 前端展示清晰执行报告：改了哪些文件（可直跳页面）、逐行 Diff 摘要、Lint 前后红线对比；提供「一键 `git revert` 回滚」按钮（冲突自动 `--abort`）。

---

## Phase 3：`ir-materials` 原始财报 PDF 滑动窗口渐进预标 AI 划线层 + 沉浸式伴读（A+B+全篇验收）

- **SQLite 表**：`filing_annotations` 与 `filing_page_scans`（含逐页扫描状态 `ok|empty|error` 与 `error_msg` 错误追踪）及 `settings_kv.filing_prefs`。
- **场景槽位**：`task_routes.annotate`（未配置时默认路由至 `builtin-magpie-flash`，`tokenhub/hy4-flash` 极速免 Key）。
- **已实现能力**：
  1. 从公司活页或左侧「财报」目录一键打开 `~/workspace/ir-materials/{代码}/` 下的原始财报 PDF、电话会纪要或拆解 HTML；阅读 PDF/纪要时自动隐藏右侧边栏，采用 `ask-ai-inline` 沉浸式悬浮球、紧凑提问弹窗与单页流式回答详情。
  2. **A（滑窗提前 5 页预标 + 核心章节）+ B（按需补标）+ 全篇扫描（覆盖率热力图 & 失败页重试 & 停止）结合**：支持在「设置 → 财报划线」配置预标策略、向后提前页数（1–15，默认 5）、并发数、跳过阈值、划线维度与专用模型路由。
  3. 彩色高亮支持就近浮动卡片详情（印证 / 证伪 / 口径漂移 / 风险提示）、点击直接回跳 `entities/` 或 `research/` 对应判断，以及「沉浸追问此重点 → 一键沉淀到 Wiki（Phase 2 回写引擎）」。
