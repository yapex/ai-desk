# ADR-0001：关注公司一手信息定时追踪架构决策

- **日期**：2026-12-31
- **状态**：Proposed（待用户确认 Schema v12 后转为 Accepted）
- **关联 Spec**：[docs/specs/primary-info-watch.md](../specs/primary-info-watch.md)

## 决策 1：定时调度复用 AI Desk 进程内 `LoopSchedulerManager`

- **决定**：在 `backend/ai_desk/loop_scheduler.py` 新增单一通用 job `primary_watch`（每日 `08:00`，默认 `enabled=false`），按公司池串行执行。
- **否决方案**：
  - macOS `launchd`/`crontab`：违反「不擅自建常驻服务」规范，且脱离 AI Desk 配置与日志视图；
  - 按公司拆分多个 cron job：违反既有教训（多 job 管理失控）；
  - 挂接外部 Hermes 定时台账：造成跨容器耦合，AI Desk 无法独立闭环。
- **后果**：复用现有串行锁、`research_runs` 互斥与 `loop_job_runs` 审计表，零新增常驻进程；前提是 `ai-desk` 容器保持运行。

## 决策 2：增量状态与白/黑名单落 `ai_desk.sqlite`（Migration v12）

- **决定**：在 `tracked_companies` 增量追加 `watch_policy` 与 `alias_codes_json` 两列，并新增 `primary_watch_watermarks` 与 `primary_watch_seen` 两张观测表。
- **否决方案**：将水位线或屏蔽标记写进 `yapex_ob` frontmatter 或外部 JSON 文件（污染历史报告或破坏 SQLite 单一事实源）。
- **后果**：所有追踪状态与去重指纹留在 `ai_desk.sqlite`，历史报告零改动；需经用户明确确认 Schema 变更后再合入代码。

## 决策 3：双层一手信源（L1 公告 + 受控联网官方 IR）与显式防降级

- **决定**：Layer A 走确定性 `data-pipeline fetch --domain events`（CN 巨潮 / HK 披露易 / US SEC EDGAR）；Layer B 仅允许 `WEB_RESEARCH_PROTOCOLS` 后端检索官方 IR/新闻稿，未配置或不可达时显式记错并阻断该层，绝不降级至无联网模型。
- **后果**：Layer A 保证法定披露零遗漏、零幻觉；Layer B 补足交易所公告之外的官方 IR 动态；首期锁定 6 家持仓标的，每日串行总耗时可控在 ≤10 分钟。

## 决策 4：唯一输出出口为 AI Desk 收件箱 `pending` 队列

- **决定**：所有发现按公司聚合成单篇 Markdown 稿件，以 `loop_channel="primary_watch"`、`auto_format=False`、`source_key` 唯一键投递进 `inbox_documents`（`review_status='pending'`），仅入收件箱不做外部推送。
- **后果**：完全遵守「人工审阅后入库、禁止直写知识库」闸门，同时避免对已有结构化稿件重复做格式化 LLM 调用。
