# Spec：数据完整性防线（Wave 0 数据体检闸门）与确定性显式缺口报告

- **状态**：Draft（待用户确认闸门阈值与实施清单后派发 @产品研发）
- **作者**：@架构调研员
- **基线**：`wiki-desk` `main@88de548`、`invest-skills` `main@2357316`
- **触发依据**：`g-dev-ai-desk#331`（腾讯缺季度 TTM 同比/环比、泡泡玛特表 1 缺核心利润）、`#333`（6 家持仓全景体检：分众 `002027.SZ` 错数致毛利率 `-51.6%` 与 `FY2025<Q3`；茅台 `600519.SH` 编译报错被截断；6 家包内 `8–55` 条 `issues` 被下游静默吞掉）、`#336`（YaPEX 拍板启动 Spec + P0 止血）
- **涉及仓库**：
  1. `invest-skills`（`/Users/yapex/workspace/invest-skills`）：单一真源校验引擎 `invest-shared/scripts/data_quality.py`、`validate_bundle.py` 扩展、`compile_dossier.py` 与 `hydrate_report.py` / `hydrate_core.py` / 三环 `hydrate_ring.py` 确定性渲染、`data-pipeline` 入库前断言复用
  2. `wiki-desk`（`/Users/Shared/workspace/wiki-desk`）：Wave 0 闸门接入 `research_fastpath.py` / `research_orchestrator.py`、编译报错防截断、UI `🟢/🟡/🔴` 数据健康角标与缺口展开面板

---

## 一、现有能力盘点与根因定位（绝不重复造轮子）

在新增代码前，先盘点两仓既有资产与精确缺口：

| 既有模块（源码位置） | 已有能力（直接复用） | 真实缺口（本次补齐） |
|---|---|---|
| `invest-shared/scripts/validate_bundle.py`（1,299 行） | Schema v1.0、`standard-fields.json`（87 字段）、币种/单位、`period_end`、`fiscal_year_end`、`single_quarter`、`sga` 互斥、`requirements.md` 缺口与 `severity`（`blocking`/`degraded`/`optional`） | ① **橡皮图章漏洞（`L1218–1231`）**：只要 `data-pipeline` 把缺失写进 `issues`，`blocking` 缺口即以 `0 ERROR` 放行；② 仅按 `market`（`cn/hk/us`）分单，无**行业豁免**（金融/交易所）与**披露节奏**（半年报 `min_periods=8`）适配；③ **零跨字段/跨期合理性断言**（漏过分众 `-51.6%` 毛利率与 `FY2025<Q3`）；④ 仅有纯文本 `issues: list[str]`，无结构化归因与下游表列影响映射 |
| `data-pipeline/scripts/builders/`（`bundle_builder.py`、`filings_fallback.py`、`core/validator.py`） | 取数、L1 原件回填、写 `bundle.issues`、调用 `validate_bundle` | 入库前未执行硬性合理性断言与日期新鲜度校验；写入 `issues` 时未区分「漏抓」「原件未披露」「口径异常」「行业不适用」四类原因 |
| `invest-shared/scripts/compile_dossier.py` + `dossier_core.py` | `_run_validate_all`、`dossier.json`、`precalc/` | 未产出单一机器清单 `data_quality_report.json`；未向三环骨架透传缺口归因与受影响列 |
| `invest-shared/scripts/hydrate_report.py` + `hydrate_core.py` + 三环 `hydrate_ring.py` | `earnings-teardown/scripts/hydrate_ring.py:92` 已有 `核心利润缺项回退营业利润` 示范；`risk-scan/scripts/hydrate_ring.py:195` 有 `## 数据口径` 段落 | ① 报告顶部无统一数据完整度徽章；② 表格 `—` 无原因角标（读者无法区分「缺基期」还是「行业不适用」）；③ 拆解与 3R 文末无固定《数据缺失与口径异常清单》，三件套汇总页无去重总表 |
| `wiki-desk/backend/ai_desk/research_fastpath.py` + `research_orchestrator.py` + `migrations.py`（v13） | 已有 `Risk-First Gate`、`waiting_human` 状态机、`POST /api/research/runs/{id}/gate-decision`、`l0_summary_json`、`timing_json`、`desk_radar.py` 首页横幅 | ① 缺 0 Token 的 **Wave 0 数据体检闸门**；② `research_orchestrator.py:433,679,685,1159,1165` 对异常执行 `[:400]`/`[:300]` 截断，叠加 `research_fastpath.py:1022` 直接把大 dict 拼进错误串，导致茅台 `600519.SH` 编译报错根因被截断；③ 前端无 `🟢/🟡/🔴` 数据健康角标与缺口明细抽屉 |

> **单一真源原则**：所有「按市场/行业必填契约 + 合理性断言 + 原因归类 + `data_quality_report.json` 生成」统一收敛于纯标准库模块 **`invest-shared/scripts/data_quality.py`**（零三方依赖），`data-pipeline` 入库前、`validate_bundle.py`、`compile_dossier.py` 与 `wiki-desk` Wave 0 **四处调用同一套代码**，严禁维护双套规则。

---

## 二、核心设计规格

### 2.1 按市场 / 行业 / 披露节奏的必填契约与四类归因

#### 1) 维度扩展（复用既有 `markets/{cn,hk,us}/requirements.md`，新增声明式叠加规则）

在 `invest-shared/data-quality-profiles.json`（由 `data_quality.py` 加载，配置驱动、严禁硬编码在业务函数里）声明三维覆盖：

| 维度 | 识别来源（`bundle.meta`） | 必填 / 豁免契约规则 |
|---|---|---|
| **A 股（`cn` · CAS）** | `market == "cn"` | 完整季报（`Q1/H1/Q3/FY`）三表；`total_revenue` 与 `operating_revenue` 均必填且互验；`tax_surcharge` / `deduct_profit` 适用；同比基期与近 4 季连续期次（`min_periods=12`）必填 |
| **港股（`hk` · HKFRS / IFRS）** | `market == "hk"` | 收入优先 `total_revenue`；无 `tax_surcharge`（自动标 `industry_na`/市场不适用，不计缺口）；`rd_expense` 若原件并入 `admin_expense` 则登记后不阻断核心利润；**年报/中报（`FY/H1`）** 完整三表必填，**自愿季报（`Q1/Q3`）** 仅要求利润表核心 5 项（`total_revenue`/`operating_cost`/`parent_net_profit`/股本/`period_end`）及同比基期，`OCF`/`capex`/`资产负债表` 原件未披露时归类 `undisclosed` 而非 `missed_extract` |
| **美股（`us` · USGAAP）** | `market == "us"` | 完整季报（`10-Q/10-K/20-F`）三表；`sga_expense` 与 `sell_expense+admin_expense` 互斥（沿用 `_check_sga_exclusive`）；无 `tax_surcharge` |
| **金融 / 交易所行业豁免** | `meta.industry` 匹配 `金融业\|交易所\|银行\|保险\|证券`（或 `meta.industry_profile == "exchange_financial"`，如 `00388.HK` 港交所） | `operating_cost`、`gross_profit`、`inventory`、`accounts_receivable`、`rd_expense` 自动归类为 **`industry_na`（行业不适用）**，豁免 `blocking` 阻断；`core_profit` 自动按规则回退 `operating_profit` 并标注回退口径 |
| **半年报披露节奏（`semiannual`）** | `meta.reporting_cadence == "semiannual"` 或 `data_through` 含 `H1/H2` 且 `ir-materials` 无 `Q1/Q3` 季报（如 `09992.HK` 泡泡玛特） | `min_periods` 自动折算为 **`8`**（近 4 年 × 2 期，消除 `8<12` 46 条假告警）；`Q1/Q3` 环比列自动标 **`undisclosed` / 半年报不披露季报**；TTM 按 `H1 + 上年 FY - 上年 H1` 计算，要求 `H1` + `上年 H1` + `上年 FY` 齐备 |

#### 2) 严格四类原因枚举（`reason_code`，杜绝含糊的“数据源未覆盖”）

| `reason_code` | 中文展示 | 判定依据（确定性规则） | 下游默认处置 |
|---|---|---|---|
| `missed_extract` | **漏抓 / 取数缺口** | 必填字段缺失，且 `ir-materials` 存在对应期次财报原件（或同行/同期其他核心科目有值，如腾讯有 `FY2026Q3` 却缺同公告里的比较期 `FY2025Q3`） | 计入核心缺口；若影响主表/同比/TTM 则触发 `🔴` 或触发 1 次回源重抽 |
| `undisclosed` | **原件未披露** | 法定/自愿披露边界内未披露（如港股 Q3 自愿公告未附现金流量表/资产负债表、半年报公司无 Q1/Q3、或 `manifest` 明确核验原件无此行） | 不判错、不阻断；表内标角标并在文末注明「原件未披露」 |
| `basis_anomaly` | **口径异常 / 错数** | 命中 §2.2 任一硬性合理性断言（如分众 `operating_revenue` 与 `total_revenue` 偏离 `78%`、毛利率 `-51.6%`、`FY2025 < Q3`） | **直接阻断（`🔴 DEGRADED_OR_CORRUPT`）**，严禁溜进 LLM 推理 |
| `industry_na` | **行业不适用** | 命中行业/市场豁免表（如港交所无营业成本/毛利、港股无税金及附加） | 不扣健康分、不阻断；表内标角标注明「行业不适用」 |

---

### 2.2 硬性合理性断言（专杀分众 `002027.SZ` 类 P0 错数）

以下 6 组确定性断言全部置于 `invest-shared/scripts/data_quality.py`（阈值默认内置并允许在 `data-quality-profiles.json` 覆盖，遵循配置驱动原则）：

| 编号 | 规则名 | 数学断言条件（触发即报警） | 严重级 | 捕获的真实案例 / 防线价值 |
|---|---|---|---|---|
| **S1** | **双收入口径偏离** | 非金融公司同期 `operating_revenue` 与 `total_revenue` 均非空时：`abs(operating_revenue / total_revenue - 1.0) > 0.05`（5%） | **`HARD_FAIL`（`🔴`）** | **专杀分众 `002027.SZ`**：`FY2024` `27.30` vs `122.62`（偏离 `77.7%`）、`FY2025` `28.58` vs `127.59`（偏离 `77.6%`）直接拦截；同时规定下游计算遇到 S1 异常时禁止默默优先取错字段 |
| **S2** | **TTM ≥ 最新单季下界** | 当最新单季营收 `sq_rev > 0` 且 `ttm_rev` 非空时：`ttm_rev < sq_rev * 0.99`（容 1% 舍入） | **`HARD_FAIL`（`🔴`）** | **专杀分众 `002027.SZ`**：TTM 营收 `24.36 亿 < Q3 单季 31.93 亿` 100% 拦截 |
| **S3** | **利润率物理边界** | 非金融/非极端初创期：① `gross_margin < -50%` 或 `gross_margin > 99.5%` → **`HARD_FAIL`**；② `core_margin < -100%` 或 `core_margin > 95%` → **`HARD_FAIL`**；③ `net_margin > 100%`（或 `< -200%`）→ 若 `issues`/`other_income`/`investment_income` 未能解释一次性大额非经常损益（`|投资收益+公允价值变动+营业外| / 营收 < 30%`）则 **`HARD_FAIL`**，否则 **`WARN`** | **`HARD_FAIL` / `WARN`** | **专杀分众 `002027.SZ`**：年报毛利率 `-51.6%`、核心利润率 `-168.8%`、归母净利率 `188.9%` 全部当场拦截 |
| **S4** | **年内累计单调性** | 同一财年累计值（非单季）：① 营收 `FY < Q3 * 0.99` 或 `Q3 < H1 * 0.99` 或 `H1 < Q1 * 0.99` → **`HARD_FAIL`**；② 归母净利润 `FY < Q3 * 0.95` 且 `Q3 > 0` 且 `FY > 0`（单季 Q4 隐含巨亏 > 前三季累计 `5%` 以上，排除正常全季亏损公司）→ 若无 `Q4` 大额减值/一次性损失字段佐证（如资产/商誉减值）则 **`HARD_FAIL`**，有佐证则 **`WARN`** | **`HARD_FAIL` / `WARN`** | **专杀分众 `002027.SZ`**：`FY2025` 归母净利 `29.46 亿 < FY2025Q3 42.40 亿` 当场拦截 |
| **S5** | **核心派生链自洽** | ① 存在 `gross_profit`（或 `total_revenue - operating_cost`）且 `sell/admin/finance` 全齐但 `core_profit` 算得 `None` → **`WARN`（漏算告警，提示公式回退缺陷）**；② `gross_profit` 与 `total_revenue - operating_cost` 相对偏差 `> 3%` → **`HARD_FAIL`** | **`HARD_FAIL` / `WARN`** | **捕获泡泡玛特 `09992.HK` 类公式漏算**：`FY2026H1` 费用全齐却 `core_profit` 全空时立即暴露 |
| **S6** | **日期新鲜度哨兵** | 对比 `bundle.meta.data_through` 与：① 目标请求 `period`（不一致且未显式允许回退 → **`HARD_FAIL`**）；② `ir-materials/<company>` 内已落盘最新财报文件名期次（若原件已有更新期次如 `2026Q3` 而 bundle 仍停留在 `2026Q1/H1` → **`HARD_FAIL`**）；③ `meta.as_of` 距当前日 `> stale_days`（默认 `14` 天，隔离回测 `as_of` 豁免）→ **`WARN`** | **`HARD_FAIL` / `WARN`** | **禁止静默复用过期旧包**（防用旧季报悄悄跑出“最新财报拆解”） |

---

### 2.3 Wave 0 数据体检闸门（0 Token，置于 `Risk-First Gate` 之前）

#### 1) 执行位置与流程

```mermaid
flowchart LR
    P["Stage 0: 确定性备料<br/>find_existing_bundle / prepare"] --> W0["Wave 0: 数据体检闸门 (0 Token, <0.3s)<br/>data_quality.py → data_quality_report.json"]
    W0 -- "🟢 COMPLETE" --> W1["Wave 1: risk-scan"]
    W0 -- "🟡 PARTIAL<br/>(强制携带缺口清单)" --> W1
    W0 -- "🔴 DEGRADED_OR_CORRUPT" --> R{"自动自愈开关?<br/>(最多1次确定性重抽)"}
    R -- "重抽后变 🟢/🟡" --> W1
    R -- "仍 🔴 或命中 S1-S4 错数" --> WH["status = waiting_human<br/>current_step = waiting_human:data_quality_gate<br/>(释放并发槽，零 Token 浪费)"]
    WH -- "人工: retry_prepare" --> P
    WH -- "人工: continue_with_gaps" --> W1
    WH -- "人工: stop_and_archive" --> DG["status = done_gated<br/>归档 data_quality_report.json"]
    W1 --> RG["Risk-First Gate"]
    RG --> W2["Wave 2: [3r // teardown]"]
```

#### 2) 三档分级阈值表（`grade`）

| 档位 (`grade`) | 徽章 | 精确判定条件 | Wave 0 默认动作 |
|---|---|---|---|
| **`COMPLETE`** | `🟢` | `hard_fail_count == 0` **AND** `core_missed_count == 0` **AND** `warn_count == 0`（允许 `industry_na` 与港股季报法定 `undisclosed`） | 直接放行 Wave 1；报告顶部显示 `🟢 完整` |
| **`PARTIAL`** | `🟡` | `hard_fail_count == 0` **AND** 仅存在次要字段缺失、已安全回退项（如港交所核心利润回退营业利润）、`undisclosed`（如港股 Q3 无 OCF/FCF）、或 `S6 stale_days` 提醒，**且**核心主表 4 项（当期营收/归母净利/同比基期/TTM 营收）均非空 | 自动放行 Wave 1，但**强制携带 `data_quality_report.json` 透传到全部三环报告与 UI** |
| **`DEGRADED_OR_CORRUPT`** | `🔴` | 触发以下**任一**条件：<br>① 任一合理性断言 **`HARD_FAIL`**（S1/S2/S3/S4/S5-②/S6-期次过期）；<br>② 核心主表出现 `missed_extract`（原件有但未抓到）：`total_revenue`（当期或同比基期）、`parent_net_profit`（当期或同比基期）、导致表 1 同比/TTM 整列为空的缺失；<br>③ `validate_bundle.py` 存在未解决 `ERROR`（`blocking` 项不得再因 `issues` 自动登记而被静默降级为 0 ERROR，须改为结构化核验：`missed_extract` 的 `blocking` 项仍判 `🔴`，仅 `undisclosed`/`industry_na` 允许豁免） | **硬阻断（0 LLM Token 消耗）**：若配置允许 `auto_reprepare_once=true` 且属 `missed_extract`/`S6 过期`，先自动触发 1 次 `data-pipeline prepare --refresh` 并复检；若仍为 `🔴`（或属 S1–S4 错数），立即挂起至 **`waiting_human`（`current_step = 'waiting_human:data_quality_gate'`）**，释放批量并发槽，等待人工介入 |

> **典型 6 家持仓按新规则的精准归类验证**：
> - `002027.SZ` 分众（修复前）→ 命中 S1/S2/S3/S4 → **`🔴 DEGRADED_OR_CORRUPT`**（直接拦住，绝不产出 `-51.6%` 毛利率报告）；
> - `00700.HK` 腾讯（修复前）→ `total_revenue@FY2025Q3` 属 `missed_extract`（原件已有 `1928.69 亿`）致同比/TTM 整列空白 → **`🔴 DEGRADED_OR_CORRUPT`**（拦住提示补抓比较期）；
> - `09992.HK` 泡泡玛特（修复前）→ 半年报 `min_periods=8` 不再假报 46 条，但 `FY2026H1` 命中 S5-① 核心利润漏算 → **`🟡 PARTIAL`**（修复公式后升 **`🟢 COMPLETE`**）；
> - `00388.HK` 港交所 → `operating_cost/gross_profit` 标 `industry_na`，`Q3 OCF/capex` 标 `undisclosed`，核心利润已回退营业利润 → **`🟡 PARTIAL`**（放行并在表内带角标 + 文末清单）；
> - `09961.HK` 携程 → 港股 Q3 `OCF/capex` 原件未披露标 `undisclosed`，若 `Q1/Q2` 缺致环比空标 `undisclosed`（港股不强制季报），当期+同比+TTM 齐备 → **`🟡 PARTIAL`**；
> - `600519.SH` 茅台 → 仅 8 条次要缺口，修复编译后 → **`🟢 COMPLETE` / `🟡 PARTIAL`**。

#### 3) 状态机与数据库零迁移复用（**无需 Migration v14**）

核查 `wiki-desk` `main@88de548` 的 `migrations.py`（v13），`research_runs` 已具备全部所需载体：
- **状态复用**：沿用 `research_runs.status = 'waiting_human'`，用 `current_step` 区分两道人工闸门：
  - `waiting_human:data_quality_gate`（Wave 0 拦截）
  - `waiting_human:risk_gate`（Wave 1 拦截）
- **JSON 字段复用**：
  - `l0_summary_json.data_quality`：存储轻量摘要对象 `{grade, badge, gate_passed, hard_fail_count, missed_count, undisclosed_count, industry_na_count, warn_count, headline, triggered_rules, report_path}`（供 `desk_radar.py`、首页、FlowCard、批量页零 JOIN 直出）；
  - `human_decision_json`：扩展记录 `gate_type`（`data_quality_gate` | `risk_gate`）或维护 `decisions: [...]` 历史数组（兼容既有单对象读取，确保同一 run 即使先后经过 Wave 0 与 Wave 1 人工决策也不会互相覆盖！）；
  - `POST /api/research/runs/{run_id}/gate-decision` 扩展兼容 Wave 0 动作：
    - `retry_prepare`：强制刷新重跑一次 `data-pipeline prepare` 并重新执行 Wave 0（若通过自动进 Wave 1）；
    - `continue_with_gaps`（或复用 `continue`）：带人工确认备注放行进入 Wave 1（报告顶部徽章附注「人工确认带缺口放行」）；
    - `stop_and_archive`：置 `status = 'done_gated'`，归档 `data_quality_report.json` 并标记所有分析环为 `skipped`。
- **重启恢复**：`reconcile_interrupted_runs` 已保留 `status == 'waiting_human'`，天然兼容 `waiting_human:data_quality_gate`。
- **结论：本次 Spec 零数据库 Schema 变更，无需 Migration v14。**

---

### 2.4 单一机器清单 `data_quality_report.json` 与确定性报告透传

#### 1) `data_quality_report.json` 字段契约（落盘 `compiled/data_quality_report.json` 及 `archive/data/data_quality_report.json`）

```json
{
  "schema_version": "1.0",
  "generated_at": "2027-01-02T15:50:00+08:00",
  "symbol": "00700.HK",
  "market": "hk",
  "industry": "资讯科技业",
  "industry_profile": "standard",
  "reporting_cadence": "quarter",
  "data_through": "FY2026Q3",
  "as_of": "2026-12-31",
  "grade": "DEGRADED_OR_CORRUPT",
  "badge": "🔴",
  "gate_passed": false,
  "headline": "发现 1 项核心同比基期漏抓（total_revenue@FY2025Q3），致拆解表 1 同比与 TTM 整列无法计算",
  "summary_counts": {
    "hard_fail": 0,
    "missed_extract": 12,
    "undisclosed": 18,
    "basis_anomaly": 0,
    "industry_na": 4,
    "warn": 2
  },
  "sanity_checks": [
    {
      "rule_id": "S1",
      "name": "双收入口径偏离",
      "status": "pass",
      "severity": "HARD_FAIL",
      "period": "FY2025",
      "detail": "",
      "values": {}
    }
  ],
  "items": [
    {
      "id": "DQ1",
      "footnote_no": 1,
      "field": "total_revenue",
      "field_label": "营业总收入",
      "period": "FY2025Q3",
      "reason_code": "missed_extract",
      "reason_label": "漏抓（原件已披露）",
      "severity": "blocking",
      "affected_rings": ["teardown", "3r"],
      "affected_tables": ["拆解·表1·同比/TTM列", "拆解·表A·同比列"],
      "action": "回源补抽 2026Q3 业绩公告去年同期比较列",
      "raw_issue": "缺 total_revenue@FY2025Q3：同比基期无值（数据源未覆盖）"
    }
  ]
}
```

#### 2) 三件套报告确定性渲染规范（100% 由 `hydrate_core.py` + 三环 `hydrate_ring.py` 确定性注入，绝不交由 LLM 生成）

1. **报告顶部「数据完整度徽章」**（固定插入每份报告 H1 标题与研究基准头之后）：
   - `🟢` 示例：`> **数据完整度**：🟢 完整（核心字段、比较期与合理性断言 100% 通过；含 4 项行业不适用已豁免）`
   - `🟡` 示例：`> **数据完整度**：🟡 部分缺失（0 项错数；共 2 项原件未披露、1 项回退口径，详见文末《数据缺失与口径异常清单》）`
   - `🔴`（人工强制带缺口放行时）：`> **数据完整度**：🔴 存在核心缺口/异常（人工确认放行；共 1 项漏抓基期、0 项口径异常，阅读结论前请先核对文末清单）`
2. **表格中每一个 `—` 必带原因角标 `—⁽ⁿ⁾`**（确定性映射，不靠正则猜）：
   - 渲染函数（`earnings-teardown/scripts/hydrate_ring.py` 的表 1 / 表 A / 表 B / 表 C、`3r-framework/scripts/hydrate_ring.py` 的十年表 / 资本配置表、`risk-scan/scripts/hydrate_ring.py` 的十年速览表）在填充 `None` 单元格时，通过 `(field, period_slot)` 查询 `data_quality_report.json` 对应的 `footnote_no`，渲染为 **`—⁽¹⁾`**（使用 Unicode 上标 `⁽¹⁾`–`⁽⁹⁾`，手机/网页/Markdown 均零破坏且不触发 `Q2` 括号引用告警）；
   - 紧跟每张含角标表格的下方追加 1 行紧凑注脚（例如：`角标说明：⁽¹⁾ 漏抓 FY2025Q3 同比基期（原件已披露）；⁽²⁾ 行业不适用（交易所无营业成本与毛利）；⁽³⁾ 港股季报原件未披露现金流量表。`）。
3. **每份报告文末固定《数据缺失与口径异常清单》区块**（位置：位于资料/计算留痕节之后、免责声明之前）：
   - 若 0 缺口且 0 异常：固定输出 1 行 `本期数据完整度 🟢：核心科目、比较期及 S1–S6 合理性断言全部通过，无缺失或口径异常。`
   - 否则固定渲染 5 列表格：`| 编号 | 字段与期次 | 原因分类 | 影响表格/指标 | 处置/回退说明 |`（按 `basis_anomaly → missed_extract → undisclosed → industry_na` 排序；同字段跨多期缺口按期次区间折叠如 `FY2021–FY2025` 防止刷屏）。
4. **三件套汇总页（`00_summary`）合并去重总表**：
   - `invest-shared/scripts/hydrate_core.py` 新增 `render_dq_workup_rollup(dq_report)`，在 AI Desk 与 GeminiDock 汇总页中固定插入《三件套数据缺失与口径异常总表》（按 `(field, period, reason_code)` 去重，标注波及环次 `3R / 排雷 / 拆解`）。
5. **与既有 `lint_report.py` 兼容保证**：
   - `report_lint.py` 显式放行《数据缺失与口径异常清单》区块（不触发 `W1` 缩写告警、`Q2` 裸引用告警或 `NUMERIC_GROUNDING_MISMATCH`）。

---

### 2.5 AI Desk UI 透出与编译报错防截断

#### 1) 编译报错防截断（解决茅台 `600519.SH` `run-9ae5414012` 报错被截断）
- **根因代码**：
  - `backend/ai_desk/research_fastpath.py:1022, 1157`：`raise RuntimeError(f"Wave 1 编译失败: {comp_w1.get('error') or comp_w1}")`（直接 `str(dict)` 把前缀元数据放最前面）；
  - `backend/ai_desk/research_orchestrator.py:433, 679, 685, 1159, 1165`：`err_msg = str(exc)[:400]` 硬截断。
- **改动规格**：
  1. 在 `research_fastpath.py` 新增 `_extract_compile_error_summary(comp_res: dict, stderr_text: str) -> str`：
     - 按优先级提取真正根因：`comp_res["error"]` → `validation` 中首个 `errors` 列表 → `rings` 中 `ok == False` 的子环 `error`/`stderr` → `stderr_text` 末 20 行；
     - 完整原始 JSON 与 `stdout/stderr` 落盘至 `work_dir/steps/compile_error.log`，并在 `step.log_tail` 保留末 2,000 字；
  2. `research_orchestrator.py` 将 `research_runs.error` 截断上限由 `400` 放宽至 **`2000`** 字符，确保结构化根因（含失败脚本名、退出码、具体缺失/报错字段）完整可见；
  3. 前端 `ResearchFlowCard.tsx` 在 `status === 'error'` 时展示完整根因摘要 + 「查看完整编译日志」折叠按钮（调用既有 `GET /api/research/runs/{id}/steps/{step}/log`）。

#### 2) AI Desk 界面 `🟢 / 🟡 / 🔴` 数据健康角标
- **后端透传**：
  - `desk_radar.py`（`load_recent_research`、`load_waiting_human_runs`）与 `GET /api/research/runs/{id}`、`GET /api/research/batches/{id}` 直接附带 `data_quality` 摘要字段（来自 `l0_summary_json.data_quality`，旧历史记录返回 `null` 向后兼容）；
  - 新增只读明细接口 **`GET /api/research/runs/{run_id}/data-quality`**，直接读取 `work_dir/compiled/data_quality_report.json`（或归档 `data/data_quality_report.json`）返回完整清单。
- **前端展示（3 处）**：
  1. **首页「近期投研」& 待人工决策横幅**（`DeskHomeView.tsx`）：每条记录展示 `🟢 / 🟡 / 🔴` 数据健康徽章；若 `current_step === 'waiting_human:data_quality_gate'`，横幅明确标示 **「数据体检拦截（0 Token）」** 而非「排雷拦截」；
  2. **`ResearchFlowCard.tsx`**：展示 Wave 0 步骤状态与数据健康角标，点击可展开 `data_quality_report.json` 明细表；命中 `waiting_human:data_quality_gate` 时提供 **「回源重抽 1 次」**、**「带缺口继续跑」**、**「中止并归档」** 三个动作按钮；
  3. **批量进度条 & 报告精读页**（`ResearchReportView.tsx`）：逐家显示数据健康角标，报告顶部同步显示完整度摘要条。

---

## 三、分阶段实施与交接清单

| 阶段 | 负责角色 | 目标仓库 | 核心交付 |
|---|---|---|---|
| **P0 止血（已并行启动）** | @产品研发 | `invest-skills`（`fix/p0-002027-and-600519`） | 修分众 `002027.SZ` 错数与茅台 `600519.SH` 编译报错，定位腾讯/泡泡玛特根因 |
| **Phase A（单一真源校验 + 确定性报告渲染）** | @产品研发 | `invest-skills` | 新增 `invest-shared/scripts/data_quality.py` + `data-quality-profiles.json`（市场/行业/节奏契约 + S1–S6 断言 + 4 类归因 + `data_quality_report.json`）；修复 `validate_bundle.py` `issues` 橡皮图章漏洞；`data-pipeline` 入库前接入断言；`compile_dossier.py` 产出清单；`hydrate_core.py` + 三环 `hydrate_ring.py` 渲染顶部徽章、表内 `—⁽ⁿ⁾` 角标、文末清单与汇总总表 + 全套单测 |
| **Phase B（Wave 0 闸门 + 报错防截断 + UI 角标）** | @产品研发 | `wiki-desk`（独立 Worktree，**无 Schema 迁移**） | `research_fastpath.py` 插入 Wave 0 闸门（复用 `waiting_human` + `l0_summary_json.data_quality`）；`submit_gate_decision` 支持 `data_quality_gate`；修复报错 400 字截断；新增 `GET /api/research/runs/{id}/data-quality`；前端 `DeskHomeView` / `ResearchFlowCard` / `ResearchReportView` 接入 `🟢/🟡/🔴` 角标与 Wave 0 决策卡 + 单测与真实烟测 |
| **独立验收收口** | @审查验证官 | 两仓独立只读核验 | 逐仓验 Diff、跑齐 §四 全部验收命令并核对 6 家真实包验收输出，确认 PASS 后提请用户合并 `main` |

---

## 四、完成验收标准（Definition of Done & 机器可执行验收命令）

### 4.1 必过红线
1. **P0 错数 100% 拦截**：对未修复的分众错数样本（`operating_revenue=2857.74` vs `total_revenue=12758.70`、`FY2025<Q3`），`data_quality.py` 必须命中 `S1`/`S2`/`S3`/`S4` 并输出 `grade == "DEGRADED_OR_CORRUPT"`、`gate_passed == False`；
2. **行业与节奏零误伤**：`00388.HK` 港交所的 `operating_cost`/`gross_profit` 归类为 `industry_na`（不触发 `🔴`）；`09992.HK` 泡泡玛特半年报 `8` 期不触发 `8<12` 缺口；
3. **四类归因与确定性报告透传**：`compile_dossier.py` 在 `/tmp` 编译真实持仓包后必须产出合规 `data_quality_report.json`；三环 `hydrate_report.py` 产出的报告必须包含顶部完整度徽章、表内 `—⁽ⁿ⁾` 角标（当存在空值时）及文末 `## 数据缺失与口径异常清单`，且原版 `lint_report.py --mode local` 保持 **`0 FAIL`**；
4. **Wave 0 闸门与 0 Token 止损**：单测验证 `DEGRADED_OR_CORRUPT` 包在 Wave 0 即挂起 `waiting_human:data_quality_gate`，LLM 调用次数 **`== 0`**；调用 `gate-decision`（`retry_prepare` / `continue_with_gaps` / `stop_and_archive`）流转正确，服务重启后 `waiting_human` 不丢失；
5. **编译报错防截断**：模拟 `compile_dossier` 返回含 `validation_errors` 的大 JSON 失败响应时，`research_runs.error` 必须完整包含根因摘要而非被截断在 400 字前缀；
6. **零 Schema 变更**：确认 `wiki-desk` 数据库迁移版本仍为 `v13`（无新增表或列破坏）。

### 4.2 机器可执行验收命令（均经核验为本机真实路径）

```bash
# [1] invest-skills 单元测试（含 S1-S6 合理性断言、行业/半年报契约、issues 防橡皮图章、确定性角标与文末清单渲染）
cd /Users/yapex/workspace/invest-skills
python3 -m pytest -q \
  skills/invest-shared/tests/ \
  skills/3r-framework/tests/ \
  skills/risk-scan/tests/ \
  skills/earnings-teardown/tests/
uv run --project skills/data-pipeline --frozen --with pytest pytest -q skills/data-pipeline/tests/

# [2] 6 家真实持仓包 Wave 0 数据体检脚本实跑核验（只读，输出至 /tmp，绝不写生产 invest-db）
python3 - <<'PY'
import json, subprocess, sys
cases = [
    ("09961.HK", "/Users/yapex/invest_data/invest-db/09961/bundles/FY2026Q3.json", "/Users/yapex/invest_data/ir-materials/hk09961", "FY2026Q3"),
    ("00388.HK", "/Users/yapex/invest_data/invest-db/00388/bundles/FY2026Q3.json", "/Users/yapex/invest_data/ir-materials/hk00388", "FY2026Q3"),
    ("00700.HK", "/Users/yapex/invest_data/invest-db/00700/bundles/FY2026Q3.json", "/Users/yapex/invest_data/ir-materials/hk00700", "FY2026Q3"),
    ("09992.HK", "/Users/yapex/invest_data/invest-db/09992/bundles/FY2026H1.json", "/Users/yapex/invest_data/ir-materials/hk09992", "FY2026H1"),
    ("002027.SZ", "/Users/yapex/invest_data/invest-db/002027/bundles/FY2026Q3.json", "/Users/yapex/invest_data/ir-materials/sz002027", "FY2026Q3"),
    ("600519.SH", "/Users/yapex/invest_data/invest-db/600519/bundles/FY2026Q3.json", "/Users/yapex/invest_data/ir-materials/sh600519", "FY2026Q3"),
]
script = "/Users/yapex/workspace/invest-skills/skills/invest-shared/scripts/data_quality.py"
for sym, bpath, mdir, per in cases:
    out = subprocess.check_output(
        [sys.executable, script, "--bundle", bpath, "--materials-dir", mdir, "--period", per, "--json"],
        text=True,
    )
    rep = json.loads(out)
    assert rep["grade"] in ("COMPLETE", "PARTIAL", "DEGRADED_OR_CORRUPT"), rep
    for k in ("schema_version", "badge", "gate_passed", "summary_counts", "sanity_checks", "items"):
        assert k in rep, f"{sym} missing {k}"
    print(f"{sym:<10} grade={rep['grade']:<20} badge={rep['badge']} counts={rep['summary_counts']}")
PY

# [3] 真实包编译产出 data_quality_report.json 核验（以携程 09961.HK 为例，写 /tmp）
python3 /Users/yapex/workspace/invest-skills/skills/invest-shared/scripts/compile_dossier.py \
  --bundle /Users/yapex/invest_data/invest-db/09961/bundles/FY2026Q3.json \
  --manifest /Users/yapex/invest_data/invest-db/09961/bundles/FY2026Q3_manifest.json \
  --materials-dir /Users/yapex/invest_data/ir-materials/hk09961 \
  --period FY2026Q3 \
  --out-dir /tmp/dq_spec_verify_09961 \
  --rings risk-scan,3r,teardown --json \
  | python3 -c "import sys,json,pathlib; d=json.load(sys.stdin); assert d['ok']; \
    dq=pathlib.Path('/tmp/dq_spec_verify_09961/data_quality_report.json'); \
    assert dq.is_file(), 'missing data_quality_report.json'; \
    rep=json.loads(dq.read_text(encoding='utf-8')); print('09961 DQ:', rep['grade'], rep['summary_counts'])"

# [4] wiki-desk 后端全量单测（含 Wave 0 闸门、0 Token 挂起、报错防截断、/data-quality 接口）+ 前端单测与构建
cd /Users/Shared/workspace/wiki-desk
uv run --frozen pytest -q
uv run --frozen pytest -q -k "data_quality_gate or compile_error_not_truncated or data_quality_endpoint"
cd frontend && pnpm test && pnpm build
```

---

## 五、待确认项（供 lead 汇总确认）

1. **Wave 0 对「核心同比基期漏抓」的默认处置**：本 Spec 建议归入 **`🔴 DEGRADED_OR_CORRUPT`**（先自动触发 1 次确定性 `prepare --refresh` 自愈，仍缺则挂起 `waiting_human:data_quality_gate` 不白烧 LLM），而非仅标 `🟡` 放行；若用户更倾向“仅错数 S1–S4 硬阻断，漏抓一律 `🟡` 放行”，只需调低 `data-quality-profiles.json` 中 `missed_core_blocks` 布尔开关即可。
2. **Wave 0 自动回源重抽开关**：默认 `auto_reprepare_once = true`（仅对 `missed_extract` / `S6 过期` 生效，单次超时受配置限制，避免无限重试），请确认是否保留自动重抽 1 次或直接挂起人工确认。
