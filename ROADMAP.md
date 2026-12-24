# `AI Desk`（AI 案头，原 `wiki-desk`）演进路线图

## Phase 1–3（底座能力 · 已交付）

- 多 LLM Wiki（`yapex_ob` / `warren_buffett_wiki`）精读、双链反链、`zg` 混合检索、多后端伴读与收件箱兼容（`/api/docs`、`/d/{doc_id}`）。
- Phase 2 合规回写引擎（`writeback_runs`、`wiki.py`、`lint_extended.py`、Diff/Lint 与一键 `git revert`）。
- Phase 3 `ir-materials` 原始财报 PDF 精读、MinerU 离线转写与渐进 AI 划线层。

---

## M0–M4：AI 投研桌面彻底升级（已交付）

- **M0 · 彻底更名 `AI Desk` + Google 7 天 OAuth 守卫**：`backend/ai_desk`、`ai-desk` CLI、`AI_DESK_*` / `WIKI_DESK_*` 双兼容、`AIDeskServer.app` 与 `com.yapex.ai-desk` 部署脚本、`migrate_wiki_desk_to_ai_desk.sh`、`pi_auth.py` 授权倒计时与 HTTP 409 前置熔断。
- **M1 · 搜索式极简首页 + 财报到期提醒 + VIC 挖宝雷达**：`desk_radar.py` 只读聚合 `runs_index.json`、`tracking.json`、`VIC_SCREEN__*` 与 `vic-dig`；`DeskHomeView`、`VicDigestView`、`ResearchReportView`、`AuthGuardModal`。
- **M2 · 自然语言意图分流 + 可配置流程确认卡 + 双引擎编排**：Schema v6（`research_runs` / `research_steps`）、`intent_router.py`、`gemini_dock_bridge.py` (`invest.workup`)、隔离 `pi_invest_agent.py`（Skill 白名单 + 心跳超时 + L0 门禁）、`research_orchestrator.py`、`ResearchFlowCard`。
- **M3 · 近全屏沉浸式弹窗 + 四源融合 + 「立刻回答」热切**：`build_research_qa_context`、`scope_type="research"`、`POST /api/qa/messages/{id}/answer-now` 中止慢任务并无缝快流式续答、`UnifiedDeskModal` 顶部微露底页近全屏 Sheet 与 `tool_trace` 展示。
- **M4 · 夜间定时自动萃取沉淀 + 正式报告验收归档**：Schema v7（`curation_runs` + 萃取水印）、`nightly_curator.py`、`ai-desk curate-sessions` CLI、`POST /api/research/runs/{run_id}/publish` L0 门禁发布、`SettingsModal`「Agent 与沉淀」面板。
