# AI Desk 投研架构深度审计与 10 倍提速重构方案

- **日期**：2027-01-02
- **作者**：@架构调研员
- **审计范围**：`wiki-desk`（AI Desk 主仓 `main@2f27479`）、`gemini-dock`（调度与沙箱执行层）、`invest-skills`（`invest-shared` 编译/水合/门禁层 `main@8e969eb`）
- **核心目标**：找齐当前投研全链路的结构性瓶颈，制定可落地的 **10x+ 提速重构方案**（单家三件套 `670s → ≤ 65s`；6 家持仓批量 `67 分钟 → ≤ 2.5 分钟`），同时**不降低 L0 门禁与报告研究深度**。

---

## 一、核心结论（先看账本）

1. **当前端到端速度实测（近两周 15 次全三环 `Neon` 实跑均值）**：
   - **单家公司完整三件套**：均值 **`669.6s`（11.2 分钟）**，区间 `503.3s–864.9s`（2027-01-02 携程 `09961.HK` 实跑 AI Desk 端到端 `676.9s` / GeminiDock `658.2s`）。
   - **6 家持仓全量重跑**：受 `GeminiDock` `batch_budget=1` 串行硬限，预计 **`66.7 分钟`（4,002s）**。
   - **一手信息追踪（`primary_watch` 6 家持仓）**：串行扫描 + Layer B 挤占 GeminiDock，实测 **`420s`（7 分钟）** 且触发 2 家超时并同步卡死 HTTP 请求。
2. **为什么上次 10x 重构（`Compile → Judge → Hydrate`）在生产上又慢回去了？**
   - CPU 确定性编译/水合/Lint 合计仅 **`3.83s`（0.6%）**，但实际运行却耗时 **`658.2s`**——**99.4% 的时间死在「GUI 自动化天花板 + 门禁误报重跑 + Brief 体积反膨胀 + 双轨架构割裂」四大病灶上**。
3. **硬核物理判断：仅靠修补 `GeminiDock`（macOS `Gemini.app` GUI 自动化）绝对达不到 10 倍提速**
   - 纯修补方案（修误报 + 瘦身 Brief + 热池预热）在 `Neon` 下单家上限仅 **`240–300s`（2.2x–2.8x）**，6 家仍需 **25–30 分钟**；即便降级 GUI 模型到 `Hydrogen`，单家约 `115s`（`5.8x`）、6 家仍需 **11.5 分钟**（被 `max_workers=2` 与 `batch_budget=1` 物理锁死）。
   - **真正实现 10x–30x 提速的唯一路径**：把 `compile_dossier → Zero-Tool-Loop Judge → hydrate_report` **下沉为 AI Desk 原生 API-First 并发执行引擎**（直连 `Magpie` / `Google AI Ultra` / `Gemini API`，可控 `reasoning_effort` + 公司级/环级双层并发），`GeminiDock` 退居可选「零配额本地兜底」。

---

## 二、全链路实证拆解：每一秒死在哪里？

### 2.1 25 次历史归档实测对比（`sandbox/archive/*/timing_report.json`）

| 组别 | 样本数 | 端到端均值 / 区间 | 单环生成耗时 | `autofix` 触发率 | 核心特征 |
|---|---:|---:|---:|---:|---|
| **`Hydrogen` 全三环**（2026-12-14 ~ 12-16） | 7 次 | `311.8s`（最优 `136.9s`） | `31–59s`（无重试时） | 4/7 次 | 最优态 `SPGI` 仅 `136.9s`（`W1 57.8s + W2 54.3s`） |
| **`Neon` 全三环**（2026-12-18 ~ 2027-01-02） | 15 次 | **`669.6s`**（`503.3–864.9s`） | 首轮 **`180–353s`** | **13/15 次（86.7%）** | 45 个环次中 **22 环（48.9%）** 触发 `af1`/`af2` 重试 |
| **AI Desk `pi` 引擎单环**（`run-c25ff7669c`） | 1 次 | 单环 `teardown` **`608s`** | — | — | 未接快路径，走旧式多轮工具循环 + 串行 |
| **AI Desk `hybrid` Stage 1 备料**（`run-bf6da3292b`） | 1 次 | 仅 `prep` **`92s`** | — | — | 用 `pi_helium_xhigh` 跑 1 条 `data_pipeline.py` 命令 |

### 2.2 典型单次剖面：`09961.HK 2026Q3`（`run-e5468a9d1b`，总耗时 `676.9s` / GD `658.2s`）

```mermaid
gantt
    title 09961.HK 2026Q3 真实墙钟拆解（总计 658.2s，其中有效首轮推理外浪费 > 45%）
    dateFormat ss
    axisFormat %M:%S
    section Host CPU (3.8s / 0.6%)
    建包/选材/编译W1/W2/水合/Lint :done, 00, 4s
    section GUI 槽位税 (39.9s / 6.1%)
    prepare_pool (AX点击建3槽) :crit, 04, 40s
    section Wave 1 (306.2s / 46.5%)
    3r 首轮 Neon (99KB Brief) :active, 44, 264s
    3r 误报 NUMERIC_GROUNDING 续修 :crit, 308, 42s
    risk-scan 首轮 Neon (73KB Brief) :active, 44, 229s
    section Wave 2 (309.3s / 47.0%)
    teardown 首轮 Neon (79KB Brief) :active, 350, 175s
    teardown 误报 + 2次exit17/18冷却失败 :crit, 525, 82s
    teardown 第3次续修成功 :crit, 607, 52s
```

---

## 三、架构级病灶清单（按影响度 P0 → P2 排序）

### P0-1：执行引擎被锁死在 macOS GUI 自动化（`GeminiDock`），物理天花板过低
- **现状代码**：`task_routes.research = builtin-gemini-dock`（`/api/settings`）；`geminidockd` 调度器硬编码 `total_slots=2, interactive_reserve=1, batch_budget=1`；`invest_fastpath.py` 硬限 `A2-Safe` 2 路并发（第 3 路在 `Gemini.app` 触发 `exit 16`）。
- **四重 GUI 税**：
  1. **无法多公司并发**：6 家持仓强制 1 家 1 家排队（`batch_budget=1`），总耗时线性叠加至 **67 分钟**。
  2. **每次 `prepare_pool` 空耗 `31–40s`**：每跑 1 家消耗 3 个 `turns==0` 洁净槽，下一家又要靠 AX 点击 UI 新建 3 个槽（`09961.HK` 实耗 `39.91s`）。
  3. **无法控制模型档位与 `reasoning_effort`**：`Gemini.app` 选中 `Neon` 后三环全用默认深度思考，连 `risk-scan`（主要是固化计算+硬伤核验）也要烧 `180–230s`，无法像 API 那样按环调 `medium` / `hydrogen`（对比 Dec 14 `Hydrogen` 单环仅 `31–51s`）。
  4. **UI 竞态引发 `exit 17/18` 冷却风暴**：`invest_fastpath.py:972-1098` 在同会话追问时频繁撞上 `in_progress`/`需要注意` 弹窗；今天 `teardown` 续修连续在 `09:14:07`、`09:14:36` 失败两次，直到 `09:14:59` 才发出去，纯空转 **52 秒**。

### P0-2：`NUMERIC_GROUNDING_MISMATCH` 存在致命误报，制造了 ~40% 无效重试且劣化报告质量
- **实证数据**：`sandbox/inbox/.gemini-task/` 现存 **158 次** `追问续修任务书`，最近 15 次中 **14 次（93.3%）** 都是 `NUMERIC_GROUNDING_MISMATCH`！15 次 `Neon` 全三环运行中有 **13 次（86.7%）** 被迫续修，单次续修增加 **`+80s ~ +200s`**。
- **代码根因**（`invest-shared/scripts/hydrate_core.py:1192-1255` `audit_numeric_grounding`）：
  - 用正则匹配句子中的 `营收` + 数字，然后拿去和 **公司合并总营收候选池**（如携程 `[183.38, 192.53, ...]`）做比对。
  - **致命缺陷**：把**分部营收**全部误判为幻觉！今天 `09961.HK` 的 `3r` 与 `teardown` 均在原文 100% 精准引用下被拦截：
    - `住宿预订第三季度营收 85.39 亿元` → 报错 `85.39 vs 183.38`
    - `交通票务第三季度营收 62.22 亿元` → 报错 `62.22 vs 183.38`
    - `旅游度假第三季度营收 18.34 亿元` → 报错 `18.34 vs 183.38`
    - `商旅管理第三季度营收 8.22 亿元` → 报错 `8.22 vs 183.38`
  - **双重恶果**：不仅白白烧掉 1–3 轮 LLM 续修时间，还**倒逼模型把真实的分部营收数字改掉或删掉以绕过正则**，直接损害报告质量！

### P0-3：`brief.md` 严重反膨胀至 `73–100 KB`（超 RFC 目标 15 倍），含大量重复与垃圾上下文
- **实测数据**：2027-01-02 携程 `09961.HK` 三环实际喂给模型的 `brief.md` 体积高达：
  - `3r`: **`99,324 B`**（`49,110 chars`，~55k tokens）
  - `risk-scan`: **`72,700 B`**
  - `teardown`: **`78,608 B`**
  - 远超 2026-12-13 RFC 设计的 `4–6 KB brief + < 25 KB dossier` 上限。
- **膨胀拆解（以 `99 KB` `brief_3r.md` 为例）**：
  1. **同一证据块重复注入两次**：`[1]`、`[12]`、`[13]`、`[31]`、`[41]` 在上半段完整插入（~2.6 KB/条）后，下半段又插入第二遍（~1.7 KB/条），凭空多出 **10+ KB** 重复文本。
  2. **通用免责条款塞满 35+ KB**：2023/2024/2025 连续三年年报的「風險因素」套话（“我們可能無法實現我們擬定的戰略…”、“網絡安全…”）被按 3 年重复抽取 12 段（每段 ~2.8 KB）。
  3. **年报 `.md` 与 `.txt` 双份选材**：`run_manifest.json` 显示 2025 年报同时选中了 `.md (742 KB)` + `.txt (685 KB)`，2024 年报同时选中了 `09961_2024_an.txt (651 KB)` + `TCOM_2024_an.md (878 KB)`，2023 年报也是 `.md + .txt` 双份，总选材 `4.58 MB`。
  - **性能影响**：输入体积翻 4 倍直接拉高 TTFT、KV Cache 压力与 `Neon` 内部推理耗时，同时稀释关键财务异动信号。

### P0-4：AI Desk 自身投研架构「双轨割裂 + 重型 LLM 干确定性杂活」
1. **`pi` 引擎停留在「前快路径」旧架构**（`backend/ai_desk/research_orchestrator.py:1340-1560`）：
   - `ai-desk` 自己的 `pi` 引擎完全没有接入 `compile_dossier.py` + `hydrate_report.py`，仍按 `3r → risk → teardown` 顺序串行拉起 Pi CLI 多轮工具循环（读全量 Skill、自写计算脚本、手打全量 Markdown），单环 `teardown` 即耗时 **`608s`（10.1 分钟）**，且 `thinking` 默认写死 `xhigh`。
2. **`hybrid` 引擎用顶级大模型执行 1 条确定性 Shell 命令**（`research_orchestrator.py:725-830, 993`）：
   - Stage 1 备料标明 `prep:pi_helium_xhigh`，拉起 `google-ai-ultra / gemini-helium (thinking=xhigh)` 去执行 `data_pipeline.py prepare`，仅备料就耗时 **`92s`**（`run-bf6da3292b`）；而直接子进程暖复用仅需 **`0.3–2s`**。
3. **无公司级批量调度与多环通用编排器**：
   - AI Desk 没有 `POST /api/research/batches` 接口，无法将 6 家持仓作为统一批次调度、限流并发、聚合进度与一键验收。
4. **`compile_dossier.py` 细节浪费与暗伤**（`events.jsonl` 实证）：
   - `risk-scan.run_bundle` 与 `earnings-teardown.calc_verify` 在单次编译内各被调用 **2 次**；
   - `3r` 环中 `roiic.py` 每次编译均报 `exit_code=1`（`SUBPROCESS_FAILED`）；
   - 同公司 `--dry-run` 编译后紧接着正式跑居然 `cache_hit: false` 重编一遍。

### P1：外围投研流程全线串行 + 同步阻塞 HTTP 事件循环
1. **`primary_watch` 7 分钟串行卡死 HTTP**（`backend/ai_desk/primary_watch.py:625-990`）：
   - `for co in targets:` 完全串行执行 Layer A（`data_pipeline.py fetch --domain events` 子进程）+ Layer B（走 `GeminiDock` 单槽联网搜索）。
   - 2026-12-31 实跑 6 家耗时 **`419,963 ms`（7 分钟）** 且 2 家超时，代码被迫将超时放宽到 `150s / 780s / 840s`；更糟的是 `POST /api/loop/jobs/primary_watch/run` 同步等待整轮扫完才返回，直接把 HTTP 请求挂死 7 分钟。
2. **`portfolio_tracker` 循环冷启 Python 子进程**（`backend/ai_desk/portfolio_tracker.py:674-760`）：
   - `run_price_watch` 与 `run_earnings_sentinel` 在 `for` 循环中逐公司调用 `subprocess.run(["uv", "run", "python", "data_pipeline.py", ...])`，24 家池子要冷启 24 次进程。
3. **基础 API 频繁 `http.slow` 2–4.7 秒阻塞事件循环**（`ai_desk.*.jsonl` 实证）：
   - `GET /api/agent/auth/status` (`4.68s`)、`GET /api/config` (`3.31–3.43s`)、`GET /api/wikis` (`3.28–3.39s`)、`GET /api/desk/radar` (`2.29s`)：在 `async def` 路由中直接同步执行磁盘扫描（`index_mgr.get_snapshot`、`load_pi_model_catalog`、`load_recent_research`）或子进程检查，缺少 TTL 缓存与 `asyncio.to_thread` 卸载。

---

## 四、架构方案对比与选型推荐

> 宿主机现状核查（`~/invest_data/auth/models.json` & `http://127.0.0.1:3425/v1/models`）：本机已运行 **Magpie 免 Key OpenAI-compatible 网关**，暴露 `google/models/gemini-4-neon`、`gemini-4-helium`、`gemini-4-hydrogen`、`gemini-4-carbon`、`zhipu/glm-5.4`、`deepseek/deepseek-flash`、`tokenhub/hy4-flash` 等 15 个模型；同时具备 `google-ai-ultra` OAuth（Pi）与 `GeminiDock`（本机 `Gemini.app`）。

### 三套候选方案对比

| 维度 | 方案 A（纯 API-First 全替换） | 方案 B（保守：继续坚守 GeminiDock 只做修补） | **方案 C（推荐：两阶段「止血 + 原生 API 并发快路径 + GD 兜底」）** |
|---|---|---|---|
| **核心机制** | AI Desk 内置 `api_fastpath`，全量切换至 HTTP API（Magpie / Gemini API / Pi `--no-tools`），彻底废弃 GeminiDock | 保留 GeminiDock GUI，仅修 `NUMERIC_GROUNDING`、瘦身 `brief`、热池预热、可选切 `Hydrogen` | **Phase 0** 修编译器/门禁/备料（全引擎立享 2.5x–3x）→ **Phase 1** 在 AI Desk 内置原生 `api_fastpath` 并发引擎 + 批量调度（破 10x–30x）→ **保留 GeminiDock 作零配额兜底与高敏感手动联网备路** |
| **单家三件套耗时** | **`45–65s`**（**`10x–15x`**） | `Neon`: `240–300s`（`2.2x–2.8x`）<br>`Hydrogen`: `115s`（`5.8x`） | **`45–65s`**（API 引擎，**`10x–15x`**）<br>兜底 GD 同步提速至 `115–260s` |
| **6 家持仓批量耗时** | **`1.5–2.5 分钟`**（**`27x–45x`**） | `Neon`: `25–30 分钟`<br>`Hydrogen`: `11.5 分钟` | **`1.5–2.5 分钟`**（`Semaphore(4~6)` 并发，**`27x–45x`**） |
| **`primary_watch` 6 家** | **`15–25s`**（**`17x–28x`**） | 仍卡在 `200–420s` | **`15–25s`**（异步作业 + 并发 API，**`17x–28x`**） |
| **配额/成本风险** | 强依赖 API 网关 RPM/TPM 额度，无免费本地退路 | 零 API 费，但**物理上达不到 10x** | 平时走高并发 API 享受 10x–30x；配额吃紧或离线时一键回切 GeminiDock |
| **联网核验能力** | 需独立接 Web Search Provider | 复用 `Gemini.app` 内置联网 | 独立「轻量联网取证」插件（Gemini Grounding / 联网检索）编译入 `dossier`，深度三环保持纯 Zero-Tool-Loop |
| **结论** | 缺兜底退路，迁移风险偏高 | **不达标**（无法实现 10x 目标） | **强烈推荐**：最小风险、最快见效、唯一能稳达 10x–30x 且保留退路 |

---

## 五、推荐架构设计（方案 C 蓝图）

### 5.1 目标架构数据流（解耦「编译 / 取证 / 并发推理 / 水合验收」）

```mermaid
flowchart LR
    U["用户 / 持仓批量触发<br/>POST /api/research/batches"] --> D["Phase A: 确定性备料与编译 (CPU ~2s)<br/>1. data-pipeline prepare (直调, 异常才唤LLM)<br/>2. compile_dossier.py (Brief ≤ 25KB, 零重复)<br/>3. 可选轻量联网补证 → 写入 dossier.json"]
    D --> E{"执行引擎路由<br/>(Semaphore 限流)"}
    E -- "默认主路径: native_api_fastpath<br/>(Magpie / Gemini API / Pi --no-tools)" --> W1["并发推理层 (单家 2~3 路 × 多公司 3~6 路)<br/>• 3r: neon/helium (effort=medium/high) ~30s<br/>• risk-scan: hydrogen/helium (effort=medium) ~18s<br/>• teardown: Wave2 注入摘要 ~28s (或3路全并发+10s综合)"]
    E -- "零配额兜底: geminidock<br/>(后台常驻热池)" --> GD["Gemini.app A2-Safe<br/>(享同样 Brief瘦身 + 零误报)"]
    W1 --> H["Phase C: 确定性水合与门禁 (CPU ~0.5s)<br/>hydrate_report.py (修复分部口径 Grounding)<br/>+ 原版 lint_report.py (0 FAIL) + 跨环冲突校验"]
    GD --> H
    H --> I["归档 + 收件箱待审 (Inbox)<br/>+ 统一可观测 runs_index / timing_report"]
```

### 5.2 10x 提速的定量算账（为什么一定能做到）

| 瓶颈环节 | 现状耗时（单家 / 6 家） | 优化措施 | 目标耗时（单家 / 6 家） | 贡献提速 |
|---|---:|---|---:|---|
| 1. `prepare_pool` UI 建槽 | `39.9s` / `240s` | Native API 引擎无需 GUI 槽（GD 兜底改后台异步热池） | **`0s`** / **`0s`** | 彻底归零 |
| 2. `NUMERIC_GROUNDING` 误报续修 + `exit 17/18` | `~180–250s` / `1,300s` | 修复分部营收/子公司/同比口径豁免，将 L1 原文表格数字纳入 Grounding 候选池，误报率 `86.7% → <5%` | **`0s`**（95%+ 首轮一次过） | 砍掉 ~40% |
| 3. `brief.md` 冗余膨胀（`99 KB`） | 拉长 TTFT & 思考 ~30% | 消除证据块双份注入、剔除 3 年重复免责套话、年报 `.md/.txt` 严格二选一（`99 KB → ≤ 25 KB`） | 输入 token **-70%** | 推理加速 ~1.5x |
| 4. GUI `Neon` 无控深思 → API 分级控档 | `W1 264s + W2 175s`（无重试仍 `440s`） | API 传 `reasoning_effort` + 分环选模（`risk-scan` 用 `hydrogen/medium` ~18s；`3r`/`teardown` 用 `neon/helium + medium/high` ~28–35s） | Wave 1 `~35s` + Wave 2 `~28s` = **`~63s`**（全并发+综合可压至 **`~45s`**） | 单家 **`10x–15x`** |
| 5. `batch_budget=1` 串行 → 多公司并发 | 6 家串行 `67 分钟` | 新增 `POST /api/research/batches` + `Semaphore(company=4~6, llm=12)` 异步并发调度 | 6 家总墙钟 **`90–150s`（1.5–2.5 分钟）** | 批量 **`27x–45x`** |
| 6. `hybrid` 备料空烧 `pi_helium_xhigh` | `92s` / 次 | 默认直调 `data_pipeline.py` 子进程，仅缺口/报错时降级唤起 LLM 修复 | **`0.5–3s`** | 备料 **`30x+`** |
| 7. `primary_watch` 串行 + 阻塞 HTTP | `420s`（7 分钟）+ 阻塞接口 | 改为异步后台 Job；Layer A 并发拉取（`asyncio.gather`）；Layer B 改走并发联网 API（脱离 GD 单槽） | **`15–25s`**（HTTP 响应 `< 50ms`） | **`17x–28x`** |
| 8. `portfolio_tracker` + `server.py` 慢接口 | 串行 N 次 `uv run`；UI 读接口 `2.3–4.7s` | `data_pipeline` 单进程批量 quote/events；`/api/config`、`/api/wikis`、`/api/desk/radar`、`/api/agent/auth/status` 加 TTL 缓存 + `to_thread` | 接口 **`< 150ms`** | **`15x–30x`** |

---

## 六、分阶段实施任务清单（待确认后移交 @产品研发 & @审查验证官）

### Phase 0：全链路止血（跨 `invest-skills` + `wiki-desk`，预计 1–2 天，零架构风险，立享 2.5x–3x 提速）
1. **[`invest-skills`] 修复 `NUMERIC_GROUNDING_MISMATCH` 误报**（`skills/invest-shared/scripts/hydrate_core.py`）：
   - 在 `audit_numeric_grounding` 中增加**分部/产品线/区域/子公司/可比同行**前文修饰词豁免（如 `住宿预订|交通票务|旅游度假|商旅管理|云业务|游戏|海外|国内|单店|子公司|分部|板块` 等 + 结构化分部名列表）；
   - 将 `dossier.json` 的 L1 原文摘录中出现的高置信财务数字（含分部收入、单季拆分数）同步并入对应指标候选池；
   - 增加单测覆盖 `09961.HK` 携程分部营收真实用例（确认 0 误报且真正造假数字仍 100% 拦截）。
2. **[`invest-skills`] `brief.md` 瘦身去重 & 编译器修复**（`skills/invest-shared/scripts/dossier_core.py`、`compile_dossier.py`）：
   - 修复证据块 `[1]/[12]/[13]/[31]/[41]` 在 `brief` 中重复渲染两次的 Bug；
   - 限制多年年报通用风险段落重复抽取，确保单环 `brief_<ring>.md` 严格控制在 **`≤ 30 KB`**（目标 `18–25 KB`）；
   - 年报选材严格按 `(company, year, doc_type)` 二选一去重（优先干净 `.md` 或无长行 `.txt`，杜绝双份入选）；
   - 消除 `compile_dossier.py` 中 `risk-scan.run_bundle` 与 `calc_verify` 各执行两次的冗余调用，并修复 `3r` 环 `roiic.py` 的 `exit_code=1` 报错；确保 `--dry-run` 后正式跑稳定命中编译缓存。
3. **[`wiki-desk`] 修复 `hybrid` 备料空烧大模型**（`backend/ai_desk/research_orchestrator.py`）：
   - `_execute_hybrid_pipeline` 的 `prep` 步骤默认改为确定性直调 `_run_prep_step`（`0.5–3s`）；仅当 `bundle.json` 校验存在可补齐缺口或执行失败时，才触发 Pi Agent 补救。

### Phase 1：AI Desk 原生 API-First 并发快路径引擎（`wiki-desk`，预计 3–5 天，核心突破 10x–30x）
1. **新增 `backend/ai_desk/api_fastpath.py`**：
   - 在 AI Desk 容器内直接编排 `compile_dossier.py` → `llm.py`（流式并发请求，支持 `Magpie` / `OpenAI-compatible` / `Gemini API` / `Pi --no-tools`）→ `hydrate_report.py` → 原版 `lint_report.py` → `check_cross_ring_conflicts` → 归档（保持与 GeminiDock 完全一致的 `run_manifest.json` + `timing_report.json` + `reports/` 产物契约，零改动下游精读/收件箱/写回）。
   - 支持**分环模型与思考深度配置**（`ring_profiles`: 如 `3r` / `teardown` 与 `risk-scan` 独立指定 `profile_id` + `reasoning_effort`）。
   - 支持两种环拓扑可配置：`A2-Safe`（`[3r // risk] → teardown`，默认）与 `A3-Parallel`（三环全并发 + 轻量跨环对齐，追求极限单家 `< 50s`）。
   - **联网补证插件化**：在 `compile_dossier` 前可选执行 1 轮极简联网检索（支持 Gemini `google_search` grounding / 独立搜索源），把外部竞品/最新公告摘要写入 `dossier.json` 作为 `W1/W2...` 证据，三环保持纯 Zero-Tool-Loop 推理。
2. **新增批量研究队列 API 与 CLI**（`server.py`、`research_orchestrator.py`、`cli_client.py`）：
   - `POST /api/research/batches` & `GET /api/research/batches/{batch_id}` & `ai-desk research batch --scope holdings --rings 3r,risk,teardown --concurrency 4`；
   - 双层并发限流：`company_semaphore`（默认 `4`）× `llm_semaphore`（默认 `8~12`，自动处理 429 指数退避）。
3. **升级旧 `pi` 引擎**：让 `engine=pi` 默认也走 `compile_dossier → Pi (--no-tools) → hydrate_report` 快路径（仅在用户显式开启深度工具探索模式时走旧多轮循环）。

### Phase 2：外围投研流程全异步化 & 消阻塞（`wiki-desk` + `gemini-dock`，预计 2–3 天）
1. **`primary_watch` 异步并发改造**：
   - `POST /api/loop/jobs/{key}/run` 改为立即返回 `job_run_id`（`202 Accepted`）后台执行，不再挂死 HTTP 7 分钟；
   - Layer A 使用 `asyncio.gather` + `Semaphore(6)` 并发拉取（6 家 `< 5s`）；
   - Layer B 支持非 GeminiDock 联网后端（或并行批处理），6 家总耗时压至 **`< 25s`**。
2. **`portfolio_tracker` 单进程批量化**：
   - 在 `data-pipeline` 提供批量 `fetch --domain quote/events --symbols ...` 或并发子进程池，消除 `for` 循环 N 次冷启 `uv run`。
3. **`server.py` 慢接口消除**：
   - `/api/agent/auth/status`、`/api/config`、`/api/wikis`、`/api/desk/radar` 引入短 TTL 内存缓存（5–30s，写操作主动失效）+ `asyncio.to_thread`，消除 `2.3–4.7s` 主线程阻塞。
4. **`gemini-dock` 兜底体验优化**：
   - 作业结束后后台异步预热补充 `turns==0` 洁净槽，消除下次运行的 `35–40s` `prepare_pool` 等待。

---

## 七、需要用户拍板的 3 个关键架构权衡（Decision Gates）

在进入正式 Spec 与编码前，以下 3 项直接影响配额、质量与并发上限，请拍板：

1. **主投研默认执行后端选择**：
   - **选项 1（推荐）**：默认投研引擎切换为 AI Desk 原生 **API-First 并发快路径（走本机 Magpie 网关 `google/models/gemini-4-neon` / `helium` / `hydrogen`）**，`GeminiDock` 保留为可一键切换的零配额兜底。*(前置动作：开发前先用 1 次压测探针实测 Magpie 并发 RPM 上限与单轮耗时)*
   - **选项 2**：改走 `Google AI Ultra`（Pi `--no-tools` OAuth 直连）或自带 `Gemini API Key`。
   - **选项 3**：坚持绝对不碰 Magpie / API 配额，只优化 `GeminiDock`（须接受物理上限停留在 `2.5x–5.8x`，无法达 10x）。
2. **模型档位与深度/速度取舍**：
   - **选项 1（推荐）**：分级控档——`3r` & `teardown` 用 `gemini-4-neon`（`reasoning_effort=medium` 或 `high`），`risk-scan` 用 `gemini-4-hydrogen` / `helium`（`medium`），并做 **1 家持仓（`09961.HK`）盲测对账**验证核心结论、估值区间与 L0 门禁 0 降级后全面切换。
   - **选项 2**：三环全用 `neon` + `high`，靠多公司并发把 6 家批量提速 10x+（单家约 4x–6x，批量约 15x–20x）。
3. **三环拓扑模式**：
   - **选项 1（推荐）**：保留 **`A2-Safe`**（Wave 1 `[3r // risk-scan]` → Wave 2 `teardown` 消费前两环摘要，单家 `~55–65s`），完整保留跨环递进洞察。
   - **选项 2**：改为 **`A3-Parallel`**（三环同时发 + 10s 轻量跨环综合，单家 `~40–50s`，牺牲 `teardown` 写作时实时看到 `3r`/`risk` 的耦合）。

---

## 八、完成验收标准（Definition of Done & 机器可执行验收命令）

### 8.1 量化红线（全部通过方可视为完成）
1. **单家 10x 速度门禁**：`09961.HK 2026Q3` 完整三件套在默认引擎端到端实跑墙钟 **`≤ 70s`**（相对基线 `669.6s` 提速 **`≥ 9.5x`**，目标 `≤ 65s`）。
2. **6 家持仓批量 10x+ 门禁**：`ai-desk research batch --scope holdings --rings 3r,risk,teardown` 端到端实跑墙钟 **`≤ 180s`（3 分钟）**（相对串行基线 `66.7 分钟` 提速 **`≥ 22x`**）。
3. **零降级质量门禁**：
   - 三套报告不放宽任何既有门禁，100% 通过原版 `lint_report.py --mode local`（**`0 FAIL`**）与 `check_cross_ring_conflicts`（**`0 blocking conflict`**）；
   - `NUMERIC_GROUNDING_MISMATCH` 在 6 家持仓实跑中的误报触发次数 **`= 0`**（同时对人工注入错误数字的回归单测保持 **100% 拦截**）；
   - `brief_<ring>.md` 体积全部 **`≤ 30 KB`**，零重复证据块 ID；
   - 与 2027-01-02 `09961.HK` `Neon` 基线报告人工/盲测对账：核心财务数字误差 `0.00%`，核心护城河定级、风险定级、3 大拆解议题无实质遗漏。
4. **外围投研提速门禁**：
   - `primary_watch` 6 家干跑总耗时 **`≤ 30s`**，HTTP 触发接口响应 **`< 200ms`**；
   - `/api/config`、`/api/wikis`、`/api/desk/radar`、`/api/agent/auth/status` 暖命中 P95 **`< 200ms`**。

### 8.2 机器可执行验收命令

```bash
# 1. invest-skills 编译器 & Grounding 门禁单测（含分部营收零误报 + 幻觉数字必拦截回归）
cd /Users/yapex/workspace/invest-skills
python3 -m pytest -q skills/invest-shared/tests/

# 2. 校验 brief 体积 ≤ 30KB、零重复证据块、零 roiic 报错、二次编译命中缓存
python3 skills/invest-shared/scripts/compile_dossier.py \
  --bundle /Users/yapex/invest_data/invest-db/hk09961/bundle.json \
  --manifest /Users/yapex/invest_data/invest-db/hk09961/manifest.json \
  --materials-dir /Users/yapex/invest_data/ir-materials/hk09961 \
  --period 2026Q3 --out-dir /tmp/audit_compile_check --rings 3r,risk-scan,teardown --json \
  | python3 -c "import sys,json,os; d=json.load(sys.stdin); assert d['ok']; \
    sizes={k:os.path.getsize(v) for k,v in d['briefs'].items()}; print(sizes); \
    assert all(s<=30720 for s in sizes.values()), f'brief too large: {sizes}'"

# 3. wiki-desk 后端与前端回归测试
cd /Users/Shared/workspace/wiki-desk
uv run pytest -q
cd frontend && pnpm test && pnpm build

# 4. 单家三件套 10x 端到端实测（墙钟 ≤ 70s & L0 全绿）
python3 -c "import subprocess,time,json; t0=time.monotonic(); \
  out=subprocess.check_output(['docker','exec','ai-desk','ai-desk','research','run','09961.HK','--period','2026Q3','--rings','3r,risk,teardown','--wait','--json'], text=True); \
  dt=time.monotonic()-t0; res=json.loads(out); print(f'wall={dt:.1f}s status={res.get(\"status\")} l0={res.get(\"l0_passed\")}'); \
  assert res.get('status')=='done' and res.get('l0_passed') is True and dt<=70"

# 5. 6 家持仓批量端到端实测（墙钟 ≤ 180s）
python3 -c "import subprocess,time,json; t0=time.monotonic(); \
  out=subprocess.check_output(['docker','exec','ai-desk','ai-desk','research','batch','--scope','holdings','--rings','3r,risk,teardown','--wait','--json'], text=True); \
  dt=time.monotonic()-t0; res=json.loads(out); print(f'batch_wall={dt:.1f}s done={res.get(\"done_count\")}/{res.get(\"total_count\")}'); \
  assert res.get('failed_count',1)==0 and dt<=180"

# 6. 慢接口 P95 验收（全部 < 200ms）
for ep in /api/config /api/wikis /api/desk/radar /api/agent/auth/status; do
  env -u http_proxy -u https_proxy -u HTTP_PROXY -u HTTPS_PROXY \
    curl -fsS -o /dev/null -w "$ep -> %{time_total}s\n" "http://127.0.0.1:8785$ep"
done
```
