---
name: portfolio-tracker
version: "3.0.0"
description: >-
  AI Desk 内置长期跟踪清单（公司清单 / 跟踪项核销台账 / 投资假设五态状态机 / 价格线哨兵 / 财报哨兵 / 周报模板）。
  单一事实源为 AI Desk SQLite（ai_desk.sqlite），统一经 `ai-desk track` CLI 与 `/api/desk/tracking/*` HTTP API 读写，零外部仓库依赖。
---

# 长期跟踪清单（portfolio-tracker v3.0.0 · AI Desk 内置版）

> 单一事实源：AI Desk SQLite（`tracked_companies` / `tracking_items` / `tracking_assumptions` / `tracking_price_lines`）。
> 数据取数：`$AI_DESK_DATA_PIPELINE_DIR/scripts/data_pipeline.py fetch --domain quote|kline|events`。
> 归档入口：`ai-desk wiki report`（内置 `llm-wiki` 引擎）。

## 一、统一 CLI（`ai-desk track`）

默认通过 HTTP 调用运行中的 AI Desk（`--server` 或环境变量 `AI_DESK_URL`，默认 `http://127.0.0.1:8785`）；离线或容器内直写 SQLite 可加 `--local [--data-dir <dir>]`。

```bash
# 1. 公司清单、开关与财报日历
ai-desk track add-company --ticker 00700.HK --company 腾讯控股 --market HK --currency HKD --tier 持仓
ai-desk track on|off <公司名或代码>
ai-desk track tier <公司名或代码> 持仓|观察
ai-desk track calendar <公司名或代码> --next 2027-03-20 --period FY2026 --source "年报规律"

# 2. 跟踪项核销台账（到期 / 条件 / 事件）
ai-desk track add --company 腾讯控股 --content "回购进度核销" --trigger 到期 --due 2027-03-31 --source "2026Q3拆解"
ai-desk track list [--company X] [--status open] [--due-within 30d] [--all]
ai-desk track resolve --id TX-001 --status done|expired|escalated --note "验证✓ + 一句话证据"

# 3. 投资假设五态账本（healthy / leading / triggered / invalid / confirmed；旧值 watch 自动归一为 leading）
ai-desk track assumption-add --company 腾讯控股 --id TX-01 --hypothesis "..." --verify "..." --falsifier "..." --type 比率型 --status healthy
ai-desk track assumption-list [--company X] [--status all]

# 4. 价格线哨兵（单向升级，永不自动降级；无变化静默零噪音）
ai-desk track price-line-set --company 腾讯控股 --source "3R分析" --line "康姆斯12x击球线:375" --line "巴菲特15x公平上限:415" [--preserve-status]
ai-desk track price-watch [--company X] [--dry-run] [--watchdog]

# 5. 财报公告哨兵与旧 tracking.json 无损迁移
ai-desk track earnings-sentinel [--company X]
ai-desk track import-json --file /path/to/tracking.json [--overwrite]
ai-desk track export-json [--out tracking.json]
```

## 二、核心规则

1. **假设五态状态机**：只允许 `healthy` / `leading` / `triggered` / `invalid` / `confirmed`；缺失观测标 `no_data`，禁止凭印象判正常。
2. **价格线哨兵单向升级**：
   - 收盘价 `< threshold` → `triggered`
   - `threshold <= 收盘价 < threshold × 1.02` → `leading`
   - 警戒带外维持原状态，脚本永不自动降级；重置必须人工改配置。
   - 触发 ≠ 卖出指令，决策权始终在用户。
3. **冻结隔离（`tracking_enabled = false`）**：冻结公司拒绝写入新跟踪项/假设/财报日历；默认 `list` 与雷达统计自动排除冻结公司，保留历史数据，`on` 即恢复。
4. **周度复盘八步流程**：行情快照 → 企业层扫描 → 行业层扫描 → 跟踪项核销（回写实体页） → 假设体检 → 预警排序 → 填 `templates/weekly-report-template.html` → 走 `ai-desk wiki report` 归档。
5. **前科公司终身降档监听**：有财务造假或信披前科的标的，即使核销也保留监听且档次终身下调。
