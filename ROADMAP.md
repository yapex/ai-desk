# `AI Desk`（AI 案头，原 `wiki-desk`）演进路线图

## Phase 1–3（底座能力 · 已交付）

- 多 LLM Wiki（`yapex_ob` / `warren_buffett_wiki`）精读、双链反链、`zg` 混合检索、多后端伴读与收件箱兼容（`/api/docs`、`/d/{doc_id}`）。
- Phase 2 合规回写引擎（`writeback_runs`、`wiki.py`、`lint_extended.py`、Diff/Lint 与一键 `git revert`）。
- Phase 3 `ir-materials` 原始财报 PDF 精读、MinerU 离线转写与渐进 AI 划线层。

---

## M0–M4：AI 投研桌面彻底升级（已交付）

- **M0 · 彻底更名 `AI Desk` + Google 7 天 OAuth 守卫**：`backend/ai_desk`、`ai-desk` CLI、`AI_DESK_*` / `WIKI_DESK_*` 双兼容、`AIDeskServer.app` 与 `com.yapex.ai-desk` 部署脚本、`migrate_wiki_desk_to_ai_desk.sh`、`pi_auth.py` 授权倒计时与 HTTP 409 前置熔断。
- **M1 · 搜索式极简首页 + 财报到期提醒 + VIC 挖宝雷达**：`desk_radar.py` 只读聚合 `runs_index.json`、`tracking.json`、`VIC_SCREEN__*` 与 `vic-dig`；`DeskHomeView`、`VicDigestView`、`ResearchReportView`、`AuthGuardModal`。
- **M2 · 自然语言意图分流 + 可配置流程确认卡 + 双引擎编排**：Schema v7（`research_runs` / `research_steps`）、`intent_router.py`、`gemini_dock_bridge.py` (`invest.workup`)、隔离 `pi_invest_agent.py`（Skill 白名单 + 心跳超时 + L0 门禁）、`research_orchestrator.py`、`ResearchFlowCard`。
- **M3 · 近全屏沉浸式弹窗 + 四源融合 + 「立刻回答」热切**：`build_research_qa_context`、`scope_type="research"`、`POST /api/qa/messages/{id}/answer-now` 中止慢任务并无缝快流式续答、`UnifiedDeskModal` 顶部微露底页近全屏 Sheet 与 `tool_trace` 展示。
- **M4 · 夜间定时自动萃取沉淀 + 正式报告验收归档**：Schema v8（`curation_runs` + 萃取水印）、`nightly_curator.py`、`ai-desk curate-sessions` CLI、`POST /api/research/runs/{run_id}/publish` L0 门禁发布、`SettingsModal`「Agent 与沉淀」面板。

---

## Phase F1/F2 与容器化演进（已交付 · Schema v6–v11）

- **Phase F1/F2 · 多 Wiki 联邦与跨库双链（Schema v6）**：`wiki_profiles.linked_wiki_ids_json` 联邦检索与 RAG 伴读；跨库双链解析、回写外链规范化（`normalize_markdown_external_refs`）及财报/收件箱联邦问答。
- **开源最小容器化内核（Schema v9）**：多阶段 `Dockerfile`（预装 `pi`、`westock-data-skillhub` 与 `docker/uv-shim.sh`）、零挂载 Playground（`/data/wikis/workspace`）、单根 `/data` 持久化与容器↔宿主机双向路径映射、外部放大器热开关（MinerU / GeminiDock / Magpie）、自维护跟踪公司与财报日历（`tracked_companies`）、统一服务 CLI 与代码即文档基线。
- **内置长期跟踪台账（`portfolio-tracker v3.0.0`，Schema v10）**：`tracking_items` / `tracking_assumptions` / `tracking_price_lines` 落库 SQLite、`portfolio_tracker.py`、`ai-desk track` CLI、`/api/desk/tracking/*`、价格线与财报哨兵、`skills/portfolio-tracker/SKILL.md` 内置打包。
- **知识闭环与进程内调度器（Schema v11）**：`knowledge_card_states` / `knowledge_card_notes` / `knowledge_questions` / `loop_job_runs`、收件箱自动分流阀（`inbox_triage.py`）、主题卡片网络（`knowledge_cards.py`、`WikiCardStreamView`）、问题池（`QuestionTankPanel`）、FastAPI 进程内串行 `LoopSchedulerManager`（`daily_sprout` / `nightly_curate` / `cluster_mature` / `conflict_scan`）与 `ai-desk loop` CLI。
- **OKF v0.3 渐进元数据与 Wiki 活跃度**：`wiki_metadata.py`（`trust_tier` / `stale_after` / `freshness`）、`ai-desk wiki verify` 闭环并打通 RAG/workup；`wiki_activity.py` 与 `/api/wikis/{id}/activity` 今日及去重 14 日活跃度仪表盘；弹窗内划词引用浮层。
- **统一可观测性 Phase 2**：`desk_logger.py`、`/data/state/logs/ai_desk.jsonl` 与 `runs_index.jsonl`、单步全量日志 `steps/<step>.log`、`/api/logs/recent`、`/api/research/runs/{id}/events`、`/api/research/runs/{id}/steps/{step}/log` 及 `ai-desk logs` CLI。
- **独立 PIT 多队列回测子包（`packages/pit-backtest`）**：零耦合 `stdlib + numpy` 独立包，覆盖 SEC XBRL PIT 索引、CSR `.npz` 面板、多股组合引擎 `portfolio.py`、S5/S3 卖出阶梯预设、因果 Gate 2 门控与 `TrialLedger` 跨代 holdout 棘轮。
