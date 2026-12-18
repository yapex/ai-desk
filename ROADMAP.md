# `wiki-desk`（AI 案头）三期演进路线图

## Phase 1：多 Wiki 精读 + 双链/反链 + `zg` 检索 + 多后端问答 + 收件箱（当前交付）

- 挂载切换多座本地 LLM Wiki（`yapex_ob`、`warren_buffett_wiki` 及自定义库），原库目录 **100% 只读**。
- Obsidian 双链（`[[page]]` / `[[target|alias]]` / `related_to` / 相对 `.md`）、智能消歧、全库反向链接、Callout 卡片、本地图片代理、Frontmatter 属性条与灯箱。
- `zg`（`.zvec-grep`）语义检索 + 内存词项全文回退。
- 多后端路由（T3 Code / GeminiDock / Magpie / OpenAI 兼容 / Anthropic / Gemini），支持划词追问与全库联动问答、对话绑定与引用跳转。
- 兼容 `ask-ai-inline` 的临时报告收件箱（`POST /api/docs`、`/d/{doc_id}`、`/d/{doc_id}/raw`）。

---

## Phase 2：合规自动回写 Wiki + Diff/Lint 报告 + Git 一键回滚

- **SQLite 预留表**：`writeback_runs`（已建表：记录 `wiki_id`、`thread_id`、`commit_before`、`commit_after`、`target_paths_json`、`diff_summary`、`lint_report_json`、`status`）。
- **场景槽位**：`task_routes.writeback`（已在设置层预置）。
- **拟实现能力**：
  1. 在某条 AI 回答下点击「沉淀到 Wiki」，选择意图（收件到 `raw/` / 消化进相关活页 / 挖掘新专题）。
  2. 写入前自动记录目标 Wiki `git rev-parse HEAD`；按该库 `AGENTS.md` / `SCHEMA.md`（如 `yapex_ob` 走 `wiki.py` 与 `lint_extended.py`；`warren_buffett_wiki` 写 `wiki/research/` + `wiki/log.md` + 重建 `.rag`）执行合规落盘并自动提交一条带元数据的 Git commit。
  3. 前端展示清晰执行报告：改了哪些文件、逐行 Diff 摘要、Lint 前后红线对比；提供「一键 `git revert` / 回滚此次改动」按钮。

---

## Phase 3：`ir-materials` 原始财报 PDF 滑动窗口渐进预标 AI 划线层（A+B 联动）

- **SQLite 预留表**：`filing_annotations`（已建表：记录 `wiki_id`、`entity_path`、`filing_path`、`page_number`、`quote`、`locator_json`、`reason`、`echoes_wiki_paths_json`、`source_mode` `pre_pass|on_demand`）。
- **场景槽位**：`task_routes.annotate`（已在设置层预置）。
- **拟实现能力**：
  1. 从公司活页（如 `entities/腾讯控股.md`）一键打开 `~/workspace/ir-materials/{代码}/` 下的原始财报 PDF、拆解标注或电话会纪要。
  2. **A（核心章节预标 + 滑动窗口）+ B（按需补标）结合**：打开即异步预标前几页与核心章节（MD&A、分部附注），翻页时自动滑窗预标前方 3–5 页；在任意页可点「结合 Wiki 划本页重点」。
  3. 高亮附带「印证 / 证伪 / 口径漂移 / 风险提示」原因卡片，点击直接跳回 `entities/` 或 `research/` 对应判断，追问沉淀后反哺 Wiki（接入 Phase 2 回写引擎）。
