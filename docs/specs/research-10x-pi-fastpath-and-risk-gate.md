# Spec：AI Desk 投研 10 倍提速重构 —— Pi (Google AI Ultra) 原生快路径 + 排雷先行人工闸门（Risk-First Gate）

- **状态**：Draft（v1.1，已按 `#199/#203` 补齐双额度综合调度、有序降级链与渠道观测；待用户确认 Schema 变更与实施清单后派发 @产品研发）
- **作者**：@架构调研员
- **依据**：[research/ai-desk-10x-architecture-audit.md](../../research/ai-desk-10x-architecture-audit.md)、[docs/adr/0002-pi-ultra-risk-first-fastpath.md](../adr/0002-pi-ultra-risk-first-fastpath.md)
- **涉及仓库**：
  1. `invest-skills`（`/Users/yapex/workspace/invest-skills`）：Phase 0 编译器/水合门禁止血与 `Risk-First` 摘要透传
  2. `wiki-desk`（`/Users/Shared/workspace/wiki-desk`）：Phase 1 原生 `Pi Fast-Path` 引擎 + `Risk-First Gate` 人工介入工作流 + 批量研究队列；Phase 2 外围流程并发异步化

---

## 一、目标、非目标与硬约束

### 1.1 量化目标
1. **单家完整三件套（`risk-scan → [3r // teardown]`）**：端到端墙钟 **`≤ 70s`**（基线 `669.6s`，提速 **`≥ 9.5x`**，目标 `50–65s`）。
2. **踩雷标的 Fail-Fast 止损**：`risk-scan` 命中未通过阈值后 **`≤ 25s`** 自动挂起进入 `waiting_human`，零浪费 `3r`/`teardown` 算力。
3. **6 家持仓批量执行**：端到端墙钟 **`≤ 180s`（3 分钟）**（基线 `66.7 分钟`，提速 **`≥ 22x`**），单家命中排雷闸门不阻塞同批其余公司完成。
4. **外围投研提速**：`primary_watch` 6 家耗时 **`≤ 30s`**（HTTP 触发响应 `< 200ms`）；`/api/config`、`/api/wikis`、`/api/desk/radar`、`/api/agent/auth/status` 暖命中 P95 **`< 200ms`**。
5. **零质量降级**：原版三套 `lint_report.py --mode local` 全部 **`0 FAIL`**，`NUMERIC_GROUNDING_MISMATCH` 分部营收误报归零（同时人工注入错误总营收仍 100% 拦截）。

### 1.2 非目标
- 不放宽或删除任何既有 `H1–H8` / `Q1–Q3` / `F3` 门禁规则；
- 不废弃 `GeminiDock`（作为零外接额度的例行通道与末级保底通道长期保留，且与上层编译/闸门/水合契约彻底解耦）；
- 不修改 `yapex_ob` 直写禁令（所有报告仍归档至 `archive_dir` / 待审收件箱，不直写知识库）。

### 1.3 工程硬红线（对齐工作室既有决策）
- **配置驱动，严禁写死**（`decisions/concurrency-cap-read-from-config.md`）：模型名、thinking 档位、公司并发度、LLM 并发度、超时时间、排雷自动放行档位、`quota_policy` 与 `fallback_chain` 熔断参数 **全部从 `settings_kv` / `Settings` 读取**，仅设合理默认值。
- **限流自适应退避与有序降级**（`decisions/scheduler-ledger-serial-execution.md`）：`pi_fastpath` / `google-ai-ultra` 或中间通道遇到 HTTP 429、配额耗尽或连续失败时，先降并发指数退避重试，达熔断阈值后按 `fallback_chain` 顺次降级至下一可用通道（末级保底 `geminidock`）。
- **GeminiDock 串行并发收敛硬约束**（`decisions/gemini-dock-serial-deep-research.md`）：任何任务一旦路由或降级至 `geminidock`，公司级并发必须自动收敛至 **`batch_budget=1`**，严禁将 `pi_fastpath` 的高并发度透传冲击本机 `Gemini.app`。
- **额度池显式隔离**（`lessons/ultra-credits-claim-before-api-key.md`）：显式区分 `pi_oauth`（Google AI Ultra 外接 Agent OAuth）、`developer_credits_api`（须手动认领 credits 的 API Key 通道）、`geminidock_web`（本机 `Gemini.app` 网页端原生额度）与 `magpie` 四类额度池，严禁混算或误将 API Key 当作 Ultra 免费外接额度。

---

## 二、领域术语与状态机（Risk-First Gate 工作流）

### 2.1 风险等级标准枚举（对齐 `risk-scan/references/rules-methodology.md`）

| 规范化枚举 (`tier_code`) | 报告原文标签 | 触发条件摘要 | 默认 Gate 行为 |
|---|---|---|---|
| `low` | `🟢 低风险` | 0 不合格 / 0 组合预警 / ≤1 关注 | **自动放行**（进 Wave 2） |
| `medium` | `🟡 中风险` | 1 项待验不合格或 2–4 关注 | **自动放行**（进 Wave 2） |
| `medium_high` | `🟠 中高风险` | 2 项不合格或 1 不合格 + ≥3 关注 / C3 / C5 / C6 | **挂起 `waiting_human`** |
| `high` | `🔴 高风险` | 命中 C1/C2/C4/C7 或 ≥3 项实质不合格 | **挂起 `waiting_human`** |
| `exclude` | `⛔ 直接排除` | 触发 Layer 0 硬伤或 M5 红灯 | **挂起 `waiting_human`** |
| `unknown` | 无法解析 / L0 失败 | `risk_tier` 缺失或 `l0_passed=false` | **挂起 `waiting_human`**（安全默认 Fail-Closed） |

> 注：自动放行集合由配置 `research_fastpath.risk_gate_auto_pass_tiers` 控制，默认 `["low", "medium"]`（用户也可收紧为仅 `["low"]`）。

### 2.2 研究任务状态机（`research_runs.status`）

```mermaid
stateDiagram-v2
    [*] --> running : POST /api/research/runs
    running --> waiting_human : Wave 1 risk-scan 未过 Gate\n(tier 不在 auto_pass 或 L0 失败)
    running --> running : Wave 1 通过 → 并发 Wave 2 [3r // teardown]
    waiting_human --> running : POST /gate-decision\n(action=continue / continue_partial)
    waiting_human --> done_gated : POST /gate-decision\n(action=stop_and_archive)
    waiting_human --> cancelled : POST /cancel
    running --> done : Wave 2 + 跨环校验完成
    running --> error : 不可恢复异常
    running --> cancelled : POST /cancel
```

**服务重启恢复规则（`reconcile_interrupted_runs`）**：
- `status == 'running'` 的中断任务 → 标记为 `error`（同现有行为）；
- **`status == 'waiting_human'` 的任务在容器重启后保持 `waiting_human` 不被收口为 `error`**！因为其 Wave 1 产物（`work_dir/compiled`、`reports/02_risk_scan_*.md`）已完整落盘，重启后用户依然可以点击「继续执行」或「终止归档」。

---

## 三、数据模型与配置契约

### 3.1 SQLite Migration `v13`（`backend/ai_desk/migrations.py` & `db.py`）

> **Schema 稳定性说明**：本次补充的双额度调度策略与渠道消耗观测 **不改动 Migration `v13` 表结构**（仍维持 `research_runs` 增量 5 列 + 新增 `research_batches` 表），渠道观测字段统一落盘在 `v13` 既有的 `research_runs.timing_json`（与产物 `run_manifest.json` / `timing_report.json` 同构双写），`GET /api/research/quota-stats` 按时间窗聚合查询，避免无谓的 Schema 膨胀。

1. **扩展 `research_runs` 表**（全部 `ALTER TABLE ... ADD COLUMN` 向后兼容，零破坏已有数据）：
   - `batch_id TEXT NOT NULL DEFAULT ''`（关联批量任务，建索引 `idx_research_runs_batch_id`）
   - `topology TEXT NOT NULL DEFAULT 'risk_first_gate'`（取值：`risk_first_gate` | `a2_safe` | `legacy_serial`）
   - `risk_gate_json TEXT NOT NULL DEFAULT '{}'`（Wave 1 排雷闸门结构化快照：`{evaluated_at, passed, tier_code, tier_label, headline, l0_passed, red_flags, top_doubt, report_path, auto_pass_tiers}`）
   - `human_decision_json TEXT NOT NULL DEFAULT '{}'`（人工介入决策留痕：`{decided_at, action, selected_rings, human_note, actor}`）
   - `timing_json TEXT NOT NULL DEFAULT '{}'`（各阶段精确毫秒计时 + 渠道消耗观测：`{wall_ms, quota_policy, effective_engine, effective_provider, quota_pool, effective_model, fallback_events, rate_limit_hits, rings: {...}}`，与 `timing_report.json` / `run_manifest.json` 同构）
2. **新增 `research_batches` 表**（批量公司研究编排表）：
   ```sql
   CREATE TABLE IF NOT EXISTS research_batches (
       id TEXT PRIMARY KEY,
       title TEXT NOT NULL DEFAULT '',
       scope TEXT NOT NULL DEFAULT 'custom',
       rings_json TEXT NOT NULL DEFAULT '[]',
       engine TEXT NOT NULL DEFAULT 'pi_fastpath',
       topology TEXT NOT NULL DEFAULT 'risk_first_gate',
       concurrency INTEGER NOT NULL DEFAULT 3,
       status TEXT NOT NULL DEFAULT 'running', -- running | waiting_human | done | partial_error | cancelled
       total_count INTEGER NOT NULL DEFAULT 0,
       done_count INTEGER NOT NULL DEFAULT 0,
       waiting_count INTEGER NOT NULL DEFAULT 0,
       error_count INTEGER NOT NULL DEFAULT 0,
       run_ids_json TEXT NOT NULL DEFAULT '[]',
       created_at TEXT NOT NULL,
       updated_at TEXT NOT NULL,
       finished_at TEXT
   );
   ```

### 3.2 新增统一快路径与双额度调度配置（存于 `settings_kv` key `research_fastpath_config`，由 `/api/settings` 读写）

```json
{
  "default_engine": "pi_fastpath",
  "topology": "risk_first_gate",
  "quota_policy": "balanced",
  "provider": "google-ai-ultra",
  "fallback_chain": [
    {
      "id": "pi-ultra",
      "engine": "pi_fastpath",
      "provider": "google-ai-ultra",
      "quota_pool": "pi_oauth",
      "enabled": true,
      "max_company_concurrency": 3,
      "max_llm_concurrency": 6,
      "circuit_breaker": { "fail_threshold": 3, "cooldown_sec": 900 }
    },
    {
      "id": "magpie-backup",
      "engine": "pi_fastpath",
      "provider": "magpie",
      "quota_pool": "magpie",
      "enabled": true,
      "max_company_concurrency": 3,
      "max_llm_concurrency": 6,
      "circuit_breaker": { "fail_threshold": 3, "cooldown_sec": 600 }
    },
    {
      "id": "geminidock-floor",
      "engine": "geminidock",
      "provider": "gemini_dock",
      "quota_pool": "geminidock_web",
      "enabled": true,
      "max_company_concurrency": 1,
      "max_llm_concurrency": 2,
      "circuit_breaker": { "fail_threshold": 2, "cooldown_sec": 300 }
    }
  ],
  "ring_models": {
    "risk-scan": { "model": "gemini-4-hydrogen", "thinking": "medium", "timeout_sec": 120 },
    "3r":        { "model": "gemini-4-neon",     "thinking": "medium", "timeout_sec": 180 },
    "teardown":  { "model": "gemini-4-neon",     "thinking": "medium", "timeout_sec": 180 }
  },
  "risk_gate_auto_pass_tiers": ["low", "medium"],
  "require_l0_for_gate_pass": true,
  "company_concurrency": 3,
  "llm_concurrency": 6,
  "rate_limit_max_retries": 2,
  "max_autofix_retries": 1,
  "brief_max_bytes": 30720
}
```

#### 三档 `quota_policy` 路由规则（热切换生效，无需重启容器）

| `quota_policy` | 任务分类路由 | 有序降级链顺序 | 适用场景 |
|---|---|---|---|
| **`speed_first`** | 全任务优先 `pi_fastpath(google-ai-ultra)` | `pi_oauth` → `magpie` → `geminidock_web`（保底不停摆） | 财报季冲刺、全速批量重跑 |
| **`balanced`（默认）** | • 交互点跑 / 高时效任务 / 持仓批量 → `pi_fastpath(google-ai-ultra)`<br>• 后台例行巡检 / 非紧急观察池（如 `primary_watch`、`watchlist_routine`）→ 优先 `geminidock` 吃网页端原生额度 | 高时效：`pi_oauth` →（可选 `magpie`）→ `geminidock_web`<br>例行：`geminidock_web` →（不可达时仅报告警或按配置回退） | 日常主力：保住核心投研 10x 速度，例行巡检省外接额度 |
| **`quota_save`** | 全任务一键切回 `geminidock` 主跑（零外接额度） | 仅 `geminidock_web`（可手动显式传 `--engine pi_fastpath` 单次覆盖） | Google AI Ultra 停赠或外接额度吃紧时零停摆退路 |

#### 四类 `quota_pool` 标准枚举与渠道观测契约

| `quota_pool` | 对应底层通道 | 计费/额度属性 |
|---|---|---|
| `pi_oauth` | `pi_fastpath` + `provider=google-ai-ultra` | Google AI Ultra 附赠外接 Agent 额度（存在政策变动风险） |
| `developer_credits_api` | 原生 Gemini API（`protocol=gemini` + API Key） | 需人工在开发者后台认领的 Developer Credits / 付费 API 额度 |
| `geminidock_web` | `geminidock`（本机 `Gemini.app`） | 网页/客户端原生订阅额度，零外接额度，强制 `batch_budget=1` |
| `magpie` | `pi_fastpath` / `openai_compatible` + `provider=magpie` | 本机免 Key 聚合网关额度 |

> 所有字段均有运行时校验与热更新支持；若某环省略模型，回退读取 `pi_agent_config` 默认模型；若旧配置仅含 `fallback_provider`，加载时自动兼容映射为单节点 `fallback_chain`。

---

## 四、分阶段详细技术规格

### Phase 0：`invest-skills` 编译器与水合门禁止血（前置必做，所有引擎通用受益）

#### 0.1 修复 `NUMERIC_GROUNDING_MISMATCH` 分部营收误报（`skills/invest-shared/scripts/hydrate_core.py`）
- **根因定位**：`L90-L123` `_has_excluded_prefix` 仅取紧贴指标词前的最后一个片段且 `_SEGMENT_PREFIX_RE` 带行尾 `$` 锚点，导致：
  - `住宿预订第三季度营收 85.39 亿元`（词尾是 `第三季度`）→ 漏豁免；
  - `商旅管理营收 8.22 亿元`（词尾是 `管理`）→ 漏豁免；
  - `其他业务（广告与金融等）营收 64 亿元`（按 `（` 切分后丢掉 `其他业务`）→ 漏豁免。
- **改动规格**：
  1. 在 `_has_excluded_prefix(clause, match_start)` 中：
     - 取 `seg = clause[max(0, match_start - 24):match_start]`；
     - 先剥离成对括号内容 `re.sub(r"[（(][^）)]{0,24}[）)]", "", seg)`；
     - 再循环剥离尾部期次修饰语（`(?:20\d{2}年?)?(?:第?[一二三四1-4]季度|Q[1-4]|H[12]|上半年|下半年|全年|单季|当期|同期|前三季度|TTM)`）；
     - 扩展 `_SEGMENT_PREFIX_RE` 增补 `商旅管理|旅游度假|交通票务|住宿预订|其他业务|核心业务|国际平台|海外平台|国内平台|分部|子分部|产品线|业务板块` 等；
     - 对剥离后的 `tail`（不含合并口径关键词如 `总营收|公司营收|集团营收|合并营收|整体营收`）执行前缀/子串命中检查；
  2. 同步保护：**不得误放行合并口径幻觉数字**——例如 `2026Q3 公司营收 999 亿元`、`本期总营收 500 亿元` 必须继续 100% 触发 `NUMERIC_GROUNDING_MISMATCH`。

#### 0.2 `brief.md` 瘦身至 `≤ 30 KB` 与消除双重重复注入
- **`skills/3r-framework/scripts/compile_ring.py`**（`L285-L580`）：
  - 在 `_build_brief_3r` 追加共享 `dossier.md` 或证据摘录时，按已渲染 `evidence_id` 集合（`rendered_eids`）严格去重，彻底消除 `[1]/[12]/[13]/[31]/[41]` 双份渲染；
  - 对 2023/2024/2025 多年年报的 `ma_divestiture` / `strategy_candor` / `capital_allocation` 摘录设置字符预算上限与风险套话过滤（跳过以通用免责开头如「我們可能無法實現」「風險因素」且无数字/具体交易标的的段落），确保 `brief_3r.md` 严格 **`≤ 30 KB`**（目标 `18–25 KB`）。
- **`skills/invest-shared/scripts/dossier_core.py` & `compile_dossier.py`**：
  1. 选材去重：同年同类型年报（如 `09961_2025_an.md` 与 `09961_2025_an.txt`、`09961_2024_an.txt` 与 `TCOM_2024_an.md`）按 `(year, doc_type)` 只保留 1 份最干净文本（优先无超长单行垃圾的 `.md` / `.txt`）；
  2. 消除双重调用：排查并移除 `risk-scan/scripts/compile_ring.py` 与 `earnings-teardown/scripts/compile_ring.py` 中重复触发 `run_bundle` / `calc_verify` 第 2 次的冗余路径；
  3. 修复 `3r-framework/scripts/roiic.py` 在港股/缺历史期次场景返回 `exit_code=1` 的边界错误（输出结构化 `N/A` + 缺口原因并返回 `0`）；
  4. **支持 `Risk-First` 摘要注入**：`compile_dossier.py` 的 `--wave1-inputs` 支持传入 `02_risk_scan_*.md`（或结构化 `risk_summary.json`），当编译 `rings=['3r', 'teardown']` 时，将 `risk-scan` 的综合判定、命中红灯与最大未排除疑点同时注入 `brief_3r.md` 与 `brief_teardown.md`（若某次是经人工介入后放行，还需注入 `human_note` 人工关注指令）；
  5. **`hydrate_report.py` 输出结构化 `risk_tier`**：当 `ring == 'risk-scan'` 时，JSON 输出新增 `risk_gate` 字段：`{"tier_code": "low|medium|medium_high|high|exclude|unknown", "tier_label": "...", "headline": "...", "red_flags": [...], "top_doubt": "..."}`，供 AI Desk 确定性读取。

---

### Phase 1：AI Desk 原生 `Pi Fast-Path` 引擎 + `Risk-First Gate` + 批量队列（`wiki-desk`）

#### 1.1 前置实测校准探针（开发 Day 0 必跑，决定最终默认参数）
在修改任何主路由前，先在容器内用 1 条验证脚本对 `09961.HK 2026Q3` 实测 `pi --no-tools --no-session --provider google-ai-ultra`：
- 探针 A：`risk-scan` 跑 `gemini-4-hydrogen:medium`（对比 `gemini-helium:medium`）→ 记录实测墙钟、L0 结果、`risk_tier`；
- 探针 B：`[3r // teardown]` 2 路并发跑 `gemini-4-neon:medium`（对比 `gemini-4-neon:high`）→ 记录并发墙钟、是否 429、L0 结果，并与 `2027-01-02` `GeminiDock Neon` 基线报告做核心指标与判断盲测对账；
- 探针 C：3 家持仓（6 路并发 `pi` 进程）压测 → 标定 `google-ai-ultra` 的安全 `llm_concurrency` 上限（无 429 的最大并发值写入默认配置）。

#### 1.2 新增 `backend/ai_desk/research_fastpath.py`（核心原生执行引擎）
纯异步模块，直接运行于 AI Desk 进程内：
1. **Stage 0 确定性备料（零 LLM 浪费）**：
   - 检查 `/data/invest-db/<canonical_code>/bundle.json` 与 `/data/ir-materials/<canonical_code>` 是否满足目标期次且通过校验；暖命中 `< 0.3s` 直接复用；
   - 否则直调确定性 `data_pipeline.py prepare` 子进程（**彻底取消 `hybrid` 默认用 `pi_helium_xhigh` 跑 shell 命令**；仅在 `prepare` 报可修复缺口且用户允许时才触发单次 Pi 修复）。
2. **Stage 1 编译（Wave 1：`risk-scan`）**：
   - 异步调用 `compile_dossier.py --rings risk-scan`（`asyncio.create_subprocess_exec`，`< 0.5s`）。
3. **Stage 2 通道路由、熔断降级与单环执行器 (`_run_fastpath_ring` / `ChannelRouter`)**：
   - **上层契约与底层通道解耦**：无论是 `pi_fastpath`、`magpie` 还是降级/分流到 `geminidock`，全部共享同一套上层编排（`compile_dossier` → `hydrate_report` → `Risk-First Gate` → `waiting_human` → `lint_report`）。即使 Google AI Ultra 停赠、全量切回 `geminidock`，仍完整享有 Phase 0 止血（`~2.5–3x`）与排雷先行止损。
   - **策略分流（`resolve_route`）**：根据 `quota_policy`（`speed_first` / `balanced` / `quota_save`）+ 任务标签（`task_class`: `interactive` | `holdings_batch` | `watchlist_routine` | `primary_watch`）选定首选通道与有序 `fallback_chain`；跳过 `enabled=false` 或处于熔断冷却期（`open`）的通道。
   - **Pi 执行模式**（`engine == 'pi_fastpath'`）：从配置读取该环 `{provider, model, thinking, timeout_sec}`，构造隔离命令：
     ```bash
     pi --agent-dir <isolated_dir> --no-session --no-mcp --no-extensions --no-context-files --no-skills --no-tools \
        --provider <provider> --model <model> --thinking <thinking> --mode json -p -- <brief_content>
     ```
     流式收集文本写入 `work_dir/judgments/<ring>_judgment.md`（**关键细节：`brief.md` 达 25 KB 时优先走 stdin 管道而非命令行参数，避免 OS `ARG_MAX` 限制与 `ps` 暴露**）。
   - **退避、熔断与有序降级**：
     - 并发受通道级 `llm_semaphore` 控制；遇 `429` / `rate limit` / `quota exhausted` / OAuth 失效时累加 `rate_limit_hits`，先按指数退避重试（`2s → 6s`，最多 `rate_limit_max_retries` 次）；
     - 单通道连续失败达到 `circuit_breaker.fail_threshold`（或遇到明确额度耗尽信号）即开启熔断（进入 `cooldown_sec` 冷却期，冷却后半开探活 1 次），并将当前任务顺次切换至 `fallback_chain` 下一可用通道，同时向 `fallback_events` 追加一条结构化记录 `{ts, from_pool, to_pool, reason, ring, circuit_opened}`；
     - **GeminiDock 并发收敛硬闸门**：一旦选定或降级落到 `geminidock`（`quota_pool=geminidock_web`），调度器**强制**获取全局单槽锁 `gd_serial_semaphore = asyncio.Semaphore(1)`（对应 `batch_budget=1`），将公司级并发自动收敛为 `1`，严格遵守 `decisions/gemini-dock-serial-deep-research.md`，绝不拿 Pi 高并发轰炸本机 `Gemini.app`；且以单环方式调用 `geminidock` 执行当前 Wave（`risk-scan` 先行，通过后再跑 Wave 2），保持与 `Risk-First Gate` 状态机 100% 同构！
   - 完成后调用 `hydrate_report.py --ring <ring> --run-lint --json` 水合并运行原版 `lint_report.py`；若出现真 `FAIL`（非误报）且 `autofix_retries < max_autofix_retries`，用单轮精简修复 Prompt 重跑 1 次。
   - **全链路渠道观测落盘**：运行结束（含 `waiting_human` / `done_gated` / `done` / `error`）时，统一将 `effective_engine`、`effective_provider`、`quota_pool`、`effective_model`、`fallback_events`、`rate_limit_hits`、`wall_ms` 写入 `research_runs.timing_json`、归档 `run_manifest.json` 与 `timing_report.json`。
4. **Stage 3 确定性排雷闸门 (`evaluate_risk_gate`)**：
   - 读取 `hydrate_report.py` 返回的 `risk_gate` + `l0_passed`；
   - 判断逻辑（Fail-Closed）：
     ```python
     passed = (
         bool(gate_info.get("tier_code") in auto_pass_tiers)
         and (l0_passed if require_l0_for_gate_pass else True)
     )
     ```
   - **若 `not passed`（且用户勾选了 `3r` 或 `teardown`）**：
     - 持久化 `research_runs.risk_gate_json`；
     - 更新 `status = 'waiting_human'`, `current_step = 'waiting_human:risk_gate'`；
     - 更新 `risk` 步骤为 `done`，`3r` / `teardown` 步骤状态保持 `paused`（或 `pending`）；
     - 触发桌面/事件日志通知（`event = 'gate.waiting_human'`），**直接 return 释放全部并发槽位**！
   - **若 `passed`（或仅勾选了 `risk` 单环）**：
     - 自动进入 Stage 4！
5. **Stage 4 并发执行 Wave 2（`[3r // teardown]`）**：
   - 将 `02_risk_scan_*.md`（及若有人工决策则附带 `human_note`）通过 `--wave1-inputs` 传给 `compile_dossier.py --rings 3r,teardown`；
   - 使用 `asyncio.gather` **同时并发执行 `3r` 与 `teardown`**；
   - 均完成并水合验收后，调用 `hydrate_core.py --check-conflicts --r3 ... --risk ... --teardown ...` 完成三环跨环冲突校验；
   - 生成与 GeminiDock 兼容的归档目录结构（`reports/01_3r_*.md`, `02_risk_scan_*.md`, `03_teardown_*.md`, `run_manifest.json`, `timing_report.json`, `logs/events.jsonl`），无缝对接 AI Desk 现有报告精读页、收件箱投稿与写回流。

#### 1.3 人工介入与批量接口契约（`server.py`、`research_orchestrator.py`、`cli_client.py`）

1. **新增 HTTP API**：
   - **`POST /api/research/runs/{run_id}/gate-decision`**
     - Request:
       ```json
       {
         "action": "continue | continue_partial | stop_and_archive",
         "rings": ["3r", "teardown"],
         "human_note": "已核实反垄断罚款为一次性冲击，请重点评估整改后国内酒店抽佣率下限"
       }
       ```
     - Behavior:
       - 仅允许 `status == 'waiting_human'` 时调用（否则 `409 Conflict`）；
       - `stop_and_archive`：将剩余步骤标为 `skipped`，打包归档 `02_risk_scan_*.md`，置 `status = 'done_gated'`，同步刷新所属 `batch` 计数；
       - `continue` / `continue_partial`：记录 `human_decision_json`，置 `status = 'running'`，重新拉起后台 `asyncio.Task` 从 Stage 4 恢复并发执行指定环次（绝不重跑 `risk-scan`！）。
   - **`POST /api/research/batches`**
     - Request:
       ```json
       {
         "scope": "holdings | custom",
         "symbols": ["09961.HK", "..."],
         "period": "",
         "rings": ["risk", "3r", "teardown"],
         "engine": "pi_fastpath",
         "topology": "risk_first_gate",
         "concurrency": 3
       }
       ```
     - Behavior：展开持仓/自定义标的列表，创建 `research_batches` 记录；按 `quota_policy` 与 `scope`（`holdings` → `holdings_batch`，非持仓观察池 → `watchlist_routine`）解析实际通道：走 `pi_fastpath` 时按 `asyncio.Semaphore(concurrency)` 并发，若策略分流或熔断降级至 `geminidock` 则自动收敛为 `batch_budget=1` 串行；任意单家进入 `waiting_human` 立即释放并发槽让下一家开跑，汇总状态实时更新。
   - **`GET /api/research/batches`** & **`GET /api/research/batches/{batch_id}`**：查询批次进度与逐家状态（`done` / `waiting_human` / `running` / `error`）。
   - **`GET /api/research/quota-stats?days=14&group_by=day`**：轻量渠道与额度消耗观测接口，扫描时间窗内 `research_runs.timing_json`，按天 × `quota_pool`（`pi_oauth` / `developer_credits_api` / `geminidock_web` / `magpie`）汇总返回 `{run_count, ring_count, total_wall_ms, avg_wall_ms, rate_limit_hits, fallback_count}` 及当前 `quota_policy` 与各通道熔断器实时状态（`closed | open | half_open`、剩余冷却秒数）。
2. **新增统一服务 CLI（`cli_client.py`）**：
   - `ai-desk research gate <run_id> --action continue|stop [--rings 3r,teardown] [--note "..."]`
   - `ai-desk research batch --scope holdings [--rings risk,3r,teardown] [--engine pi_fastpath] [--concurrency 3] [--wait] [--json]`
   - `ai-desk research quota-stats [--days 14] [--json]`
3. **前端最小闭环 UI（`frontend/src/components/`）**：
   - `ResearchFlowCard.tsx` & `ResearchReportView.tsx`：
     - 识别 `status === 'waiting_human'` 状态，顶部高亮展示 **「排雷闸门已拦截 · 等待人工决策」** 卡片（显示风险等级徽章、一句话总判、命中红灯、`risk-scan` 报告直达阅读按钮）；
     - 提供输入备注框 + 三个明确动作按钮：**「继续并发跑 3R + 拆解」**、**「仅跑 3R / 拆解」**、**「确认剔除并归档」**；
   - `DeskHomeView.tsx` / `TrackedCompaniesModal.tsx`：增加「一键重跑全部持仓三件套」入口与批次进度条；
   - `SettingsModal.tsx`：暴露 `research_fastpath` 配置面板（`quota_policy` 三档热切换、`fallback_chain` 开关与熔断参数、各环模型/thinking 档位、自动放行风险档位、并发上限与 `quota-stats` 实时观测摘要）。

---

### Phase 2：外围投研流程并发与消除慢接口（`wiki-desk`）

1. **`primary_watch.py` + `loop_scheduler.py` + `server.py`**：
   - `POST /api/loop/jobs/{job_key}/run` 默认异步派发（立即返回 `202` + `run_id`，兼容 `?sync=1` 仅用于测试）；
   - Layer A 使用 `asyncio.gather` + `Semaphore(config.primary_watch_l1_concurrency)` 并发抓取公告（6 家从 `30s → <5s`）；
   - Layer B 按 `quota_policy` 分流：`balanced` / `quota_save` 下例行巡检默认走 `geminidock`（吃本机网页端原生额度、自动收敛为串行排队不阻塞 HTTP）；`speed_first` 或显式配置并发联网后端时并发执行（6 家总耗时 **`< 25s`**）。
2. **`portfolio_tracker.py`**：
   - `run_price_watch` / `run_earnings_sentinel` 改用并发子进程池（或 `data-pipeline` 批量参数）取代串行 `for` 循环冷启 `uv run`。
3. **`server.py` 消除 2–4.7s 同步慢接口**：
   - 为 `/api/agent/auth/status`（30s TTL）、`/api/config`（模型目录 30s TTL）、`/api/wikis`（快照计数 `to_thread` + mtime 缓存）、`/api/desk/radar`（10s TTL + 写操作主动失效）加入非阻塞缓存，将 P95 压至 **`< 200ms`**。

---

## 五、任务拆解与交接边界

| 阶段 | 负责角色 | 目标仓库 & 分支建议 | 核心交付物 |
|---|---|---|---|
| **Step 0（校准探针）** | @产品研发 | 容器内无侵入探针脚本 | `09961.HK` Pi (`google-ai-ultra`) 单环/并发实测数据 + 盲测对账结论（确认最优模型/thinking/并发度） |
| **Phase 0（止血）** | @产品研发 | `invest-skills` (`fix/fastpath-grounding-and-brief-slim`) | `hydrate_core.py` 零误报修复、`brief ≤ 30KB` 去重、`roiic.py` 修复、`--wave1-inputs` 支援 `risk-scan → [3r, teardown]`、`risk_gate` JSON 输出 + 全套单测 |
| **Phase 1（核心引擎+闸门+批量）** | @产品研发 | `wiki-desk` (`../wt-wiki-desk-pi-fastpath`, `feat/pi-fastpath-risk-gate`) | Migration `v13`、`research_fastpath.py`、`waiting_human` 暂停/恢复 API+UI、`POST /api/research/batches` + CLI + 端到端烟测 |
| **Phase 2（外围提速）** | @产品研发 | `wiki-desk` (`../wt-wiki-desk-pipeline-speedup`, `feat/async-watch-and-cache`) | `primary_watch` 异步并发、`portfolio_tracker` 批量化、`server.py` 慢接口 TTL 缓存 |
| **独立验收收口** | @审查验证官 | 逐阶段验 Diff + 实跑验收命令 | 确认 `0 FAIL`、无硬编码并发/模型、实测速度与质量达标后方可提请用户合并 `main` |

---

## 六、完成验收标准（Definition of Done & 机器可执行验收命令）

### 6.1 必过红线
1. **Phase 0 门禁**：`09961.HK` 携程分部营收（`85.39 / 62.22 / 18.34 / 8.22`）`NUMERIC_GROUNDING_MISMATCH = 0`，人工篡改总营收（`183.38 → 299.0`）100% 拦截；三环 `brief_*.md` 全部 `≤ 30 KB` 且零重复证据 ID；`roiic.py` 零 `exit_code=1`。
2. **Phase 1 速度与状态机门禁**：
   - 正常通过排雷标的（`09961.HK 2026Q3`，`🟡 中风险`）：`pi_fastpath` 自动放行并并发完成 `[3r // teardown]`，端到端墙钟 **`≤ 70s`**，三套原版 `lint_report.py --mode local` **`0 FAIL`**；
   - 排雷未通过标的（单测模拟 `🔴 高风险` / `⛔ 直接排除` / `🟠 中高风险`）：自动停在 `waiting_human`，不触发 `3r`/`teardown`；调用 `POST /gate-decision` (`stop_and_archive`) 后变 `done_gated`，调用 `continue` + `human_note` 后仅并发补跑 Wave 2 且不重跑 `risk-scan`；重启服务后 `waiting_human` 状态不丢失；
   - 6 家持仓批量（`ai-desk research batch --scope holdings`）：墙钟 **`≤ 180s`**，且单家挂起 `waiting_human` 不阻塞其他标的完成；
   - **双额度调度、有序降级与观测门禁**（离线单测 + 接口验证 100% 必过）：
     - 429 / 配额耗尽 / 连续失败触发 `fallback_chain` 有序降级（`pi_oauth → magpie → geminidock_web`）与熔断器开启/冷却恢复；
     - 路由或降级切至 `geminidock` 时，并发度自动收敛至 `batch_budget=1`（严禁并发冲击 `Gemini.app`）；
     - `quota_policy=balanced` 下高时效/持仓批量走 `pi_oauth`、例行/`primary_watch`/非紧急观察池走 `geminidock_web`；`quota_policy=quota_save` 下全量切回 `geminidock_web` 主跑且仍走通 `Risk-First Gate`；
     - `run_manifest.json`、`timing_report.json`、`research_runs.timing_json` 均完整包含 `effective_engine`、`effective_provider`、`quota_pool`、`effective_model`、`fallback_events`、`rate_limit_hits`、`wall_ms`，且 `GET /api/research/quota-stats` 与 `ai-desk research quota-stats --json` 聚合统计准确。
3. **Phase 2 外围门禁**：`primary_watch` 6 家干跑 `≤ 30s` 且 HTTP 响应 `< 200ms`；4 个慢接口暖命中 P95 `< 200ms`。

### 6.2 机器可执行验收命令

```bash
# [1] invest-skills Phase 0 单测 + brief 体积 & 缓存命中验证
cd /Users/yapex/workspace/invest-skills
python3 -m pytest -q skills/invest-shared/tests/ skills/3r-framework/tests/ skills/risk-scan/tests/ skills/earnings-teardown/tests/

python3 skills/invest-shared/scripts/compile_dossier.py \
  --bundle /Users/yapex/invest_data/invest-db/hk09961/bundle.json \
  --manifest /Users/yapex/invest_data/invest-db/hk09961/manifest.json \
  --materials-dir /Users/yapex/invest_data/ir-materials/hk09961 \
  --period 2026Q3 --out-dir /tmp/spec_verify_compile --rings risk-scan,3r,teardown --json \
  | python3 -c "import sys,json,os; d=json.load(sys.stdin); assert d['ok']; \
    sizes={k:os.path.getsize(v) for k,v in d['briefs'].items()}; print('brief_sizes:', sizes); \
    assert all(s<=30720 for s in sizes.values()), f'brief exceeds 30KB: {sizes}'"

# [2] wiki-desk 全量后端测试（含 Migration v13、waiting_human 状态机、双额度策略分流、429 有序降级与熔断、GD 并发收敛=1、批量并发单测）+ 前端构建
cd /Users/Shared/workspace/wiki-desk
uv run pytest -q
uv run pytest -q -k "quota_policy or fallback_chain or circuit_breaker or geminidock_serial_cap or quota_stats"
cd frontend && pnpm test && pnpm build

# [3] 单家 10x 端到端实测（09961.HK 2026Q3, pi_fastpath + risk_first_gate, 目标 ≤ 70s）并校验证书级渠道观测字段
python3 -c "import subprocess,time,json,pathlib; t0=time.monotonic(); \
  out=subprocess.check_output(['docker','exec','ai-desk','ai-desk','research','run','09961.HK','--period','2026Q3','--rings','risk,3r,teardown','--engine','pi_fastpath','--wait','--json'], text=True); \
  dt=time.monotonic()-t0; res=json.loads(out); print(f'wall={dt:.1f}s status={res.get(\"status\")} l0={res.get(\"l0_passed\")}'); \
  assert res.get('status')=='done' and res.get('l0_passed') is True and dt<=70; \
  tm=res.get('timing') or {}; \
  for k in ('effective_engine','effective_provider','quota_pool','effective_model','fallback_events','rate_limit_hits','wall_ms'): \
    assert k in tm, f'missing telemetry key: {k}'"

# [4] 6 家持仓批量并发实测（目标 ≤ 180s；允许部分标的进入 waiting_human）
python3 -c "import subprocess,time,json; t0=time.monotonic(); \
  out=subprocess.check_output(['docker','exec','ai-desk','ai-desk','research','batch','--scope','holdings','--rings','risk,3r,teardown','--engine','pi_fastpath','--wait','--json'], text=True); \
  dt=time.monotonic()-t0; res=json.loads(out); print(f'batch_wall={dt:.1f}s status={res.get(\"status\")} done={res.get(\"done_count\")} waiting={res.get(\"waiting_count\")} err={res.get(\"error_count\")}'); \
  assert res.get('error_count',1)==0 and dt<=180"

# [5] 渠道消耗观测接口与 CLI 验收
env -u http_proxy -u https_proxy -u HTTP_PROXY -u HTTPS_PROXY \
  curl -fsS "http://127.0.0.1:8785/api/research/quota-stats?days=14" \
  | python3 -c "import sys,json; d=json.load(sys.stdin); assert 'quota_policy' in d and 'pools' in d and 'circuit_breakers' in d; print('quota_stats_ok:', d['quota_policy'])"
docker exec ai-desk ai-desk research quota-stats --days 14 --json \
  | python3 -c "import sys,json; d=json.load(sys.stdin); assert 'pools' in d and 'daily' in d"

# [6] 慢接口 P95 实测（全部 < 0.2s）
for ep in /api/config /api/wikis /api/desk/radar /api/agent/auth/status; do
  env -u http_proxy -u https_proxy -u HTTP_PROXY -u HTTPS_PROXY \
    curl -fsS -o /dev/null -w "$ep -> %{time_total}s\n" "http://127.0.0.1:8785$ep"
done
```
