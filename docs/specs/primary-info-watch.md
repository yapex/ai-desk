# AI Desk 关注公司一手信息定时追踪方案（Spec）

> **状态**：待用户确认 Schema 变更（SQLite Migration v12）后交研发实施  
> **分级**：L3（跨后端/Schema/CLI/前端轻量适配）  
> **基线仓库**：`wiki-desk`（Branch `feat/primary-info-watch`，基于 `main@1b07ba9`）  
> **需求来源**：`g-dev-ai-desk#44`（用户原话）+ `g-dev-ai-desk#61`（5 项关键决策拍板）

---

## 0. 结论与已锁定决策

为 AI Desk 新增通用定时任务 `primary_watch`，每日 `08:00` 串行扫描关注公司的一手信息（**Layer A 确定性 L1 官方披露 + Layer B 受控联网搜索官方 IR**），对照该司历史三件套结论生成按公司拆分的 Markdown 快报，经 AI Desk 收件箱进入 `pending` 人工审阅队列。

**已拍板范围（g-dev-ai-desk#61，硬约束）**：

| 维度 | 已拍板决策 | 落地映射 |
|---|---|---|
| 1. 纳入公司池范围 | **仅持仓 6 家起步** | 三源自动发现同步全池（24 家）入 `tracked_companies`；`primary_watch` 默认 `scope="holdings"`（仅扫 `tier='持仓' AND tracking_enabled=1 AND watch_policy != 'muted'` 的 6 家），后续可切 `"all"` |
| 2. Phase 1 信源边界 | **L1 公告 + 联网搜官方 IR** | Layer A：`data-pipeline fetch --domain events`（CN 巨潮 / HK 披露易 / US SEC EDGAR）；Layer B：受控联网搜索官方 IR/新闻稿/业绩会线索（强校验 `WEB_RESEARCH_PROTOCOLS`，未配即显式报错） |
| 3. 调度载体与频率 | **内置调度 · 每日 08:00** | 复用 `LoopSchedulerManager`（`backend/ai_desk/loop_scheduler.py`），新增 `primary_watch` job，`time="08:00"`，每日触发（含周末）；**代码默认 `enabled=false`**，验收通过后由用户开启 |
| 4. 收件箱投稿粒度 | **按公司单篇投稿** | 每家有新增高价值事件生成 1 篇独立 `pending` 稿件（`loop_channel="primary_watch"`，`auto_format=False`，`source_key` 幂等） |
| 5. 通知方式 | **仅入 AI Desk 收件箱** | 不发飞书/Mira/邮件外部推送；仅在 AI Desk 收件箱 `primary_watch` 通道与 `loop_job_runs` 展示 |

---

## 1. 问题与目标

### 1.1 问题

1. 用户做过三件套（3R / 排雷 / 财报拆解）之一的公司散落在 `yapex_ob/raw/reports/`、`ai_desk.sqlite` 与 GeminiDock 归档中（实盘 24 家，但 `tracked_companies` 仅导入 17 家，漏掉谷歌/穆迪/标普全球/AppLovin/任天堂/唯品会/阿里巴巴 7 家）。
2. AI Desk 当前缺乏「主动、定期从外部检索关注公司一手信息并进入人工审核队列」的闭环能力；现有 `portfolio_tracker.py:run_earnings_sentinel()` 仅匹配公告标题中的财报关键词，既无增量水位线/去重，也无官方 IR 联网补充和历史三件套关系比对。

### 1.2 目标（可衡量）

- **G1 公司池零遗漏且零误入**：执行 `ai-desk track sync-pool` 自动识别全部 24 家三件套公司并入 `tracked_companies`（补齐 7 家），且排除 `估值排雷回溯体系`/`英伟达`/`Costco开市客` 等非三件套/非公司目录；首期扫描池精准锁定 6 家持仓标的。
- **G2 双层一手信源稳定采集**：单次 `primary_watch` 串行扫描 6 家持仓，完成 Layer A（L1 官方公告）+ Layer B（受控联网官方 IR），单轮总耗时 ≤ 10 分钟；相同窗口重复执行新增投稿数为 `0`（严格幂等）。
- **G3 显式防降级**：Layer B 联网后端未配置或协议不在 `WEB_RESEARCH_PROTOCOLS` 时，明确记错并阻断该层，0 静默降级至无联网模型编造新闻。
- **G4 严格入库闸门**：100% 产出进入 `inbox_documents`（`review_status='pending'`，`loop_channel='primary_watch'`），对 `yapex_ob` 零直接文件写入。

### 1.3 非目标（Explicit Non-Goals）

- **不做外部推送**：不接入飞书、Mira、邮件或系统弹窗（遵循决策 #5）。
- **不自动直写知识库**：严禁自动调用 `wiki.py`、`ai-desk wiki` 或直接修改 `yapex_ob` 下任何文件（遵循既有写入闸门规则）。
- **不自动启动重型投研**：命中新财报或潜在证伪信号时仅在收件箱稿件中标注建议动作，**绝不**自动发起 `POST /api/research/runs`。
- **不抓二手自媒体与社区舆论**：排除雪球/股吧/公众号二手点评与财经门户转载，只收官方披露、交易所公告、公司 IR 与官方电话会线索。
- **不新建系统级常驻进程**：不建 `launchd`、`crontab` 或独立容器；全部复用现有 `ai-desk` 进程内 `LoopSchedulerManager`。
- **不改历史报告文件**：白名单/黑名单/暂停状态全存 `ai_desk.sqlite`，不动 `yapex_ob/raw/reports/` 或 `entities/`。

---

## 2. 架构与数据流（确定性脚本与 LLM 推理分离）

```text
[LoopSchedulerManager 每日 08:00 触发 / ai-desk loop run primary_watch]
        │
        ▼ (1) 确定性公司池同步与过滤（纯 Python，零 LLM）
  primary_watch_pool.py
  ├─ 扫描 yapex_ob/raw/reports + research_runs + runs_index.json
  ├─ 双地上市别名归一 + watch_policy 过滤 + scope=holdings（持仓 6 家）
  └─ 输出目标清单：List[WatchCompany]
        │
        ▼ (2) 双层一手信息采集（按公司串行，单司超时与重试隔离）
  ┌────────────────────────────────────────────────────────────────┐
  │ Layer A（确定性，零 Token）：                                   │
  │   data-pipeline fetch --domain events <symbol>                 │
  │   -> CN(cninfo) / HK(hkex) / US(sec_edgar)                     │
  │   -> 水位线裁剪 -> 事务性杂讯规则过滤 -> 双指纹去重             │
  ├────────────────────────────────────────────────────────────────┤
  │ Layer B（受控联网，显式校验 WEB_RESEARCH_PROTOCOLS）：          │
  │   resolve_llm_profile("research")                              │
  │   -> 协议合法性门禁（不合法即显式报错，绝不降级）               │
  │   -> 按公司查官方 IR 新闻稿/业绩会/重大监管声明（JSON 契约）    │
  │   -> URL 合法性校验 + 去重（与 Layer A 及历史 seen 交叉去重）   │
  └────────────────────────────────────────────────────────────────┘
        │
        ▼ (3) 上下文比对与摘要生成（仅对「有新增条目」的公司调用轻量 LLM）
  读 yapex_ob/entities/<公司>.md 页首（≤60 行判定+证伪条件）
  + 读 tracking_assumptions（该司活跃假设）
  -> 调用 qa/overview 轻量模型生成结构化 Markdown 快报（无原文数字禁编造）
        │
        ▼ (4) 收件箱投稿（唯一写入口）
  inbox.submit_document(
      ...,
      source_key="primary-watch:{canonical_code}:{digest_hash}",
      source_hint="一手信息追踪",
      ingest_meta={"loop_channel": "primary_watch", ...},
  )  # review_status='pending', 不触发 auto_format
        │
        ▼ (5) 状态持久化与观测
  - 仅在公司级成功（含 0 新增）时前移 primary_watch_watermarks
  - 写入 primary_watch_seen 去重指纹
  - 记录 loop_job_runs + desk_logger.emit_service_event()
```

---

## 3. 核心模块设计

### 3.1 关注公司池识别与管控（新增 `backend/ai_desk/primary_watch_pool.py`）

#### 三源只读发现规则

1. **源 1：`yapex_ob/raw/reports/<dir>/`**（只读）
   - 忽略 `_archive/` 子目录与隐藏文件；
   - 目录内存在至少 1 个非归档 `.md` 文件满足三件套正则 `r"(3R分析|3r|排雷报告|排雷|财报拆解|拆解)"`（忽略大小写）；
   - **公司有效性双重门禁**（防 `估值排雷回溯体系` 误入）：必须满足以下之一：
     - 存在 `yapex_ob/entities/<dir>.md`；或
     - 可从该目录报告 frontmatter/H1 提取出有效股票代码并通过 `normalize_symbol_to_canonical()` 校验。
2. **源 2：`ai_desk.sqlite` `research_runs`** + **源 3：GeminiDock `runs_index.json`**
   - 复用 `desk_radar.load_recent_research(settings, store, limit=200, include_failed=False, include_isolated=False, dedupe=False)`；
   - 仅保留 `status in ("done", "archived", "published")` 且 `rings` 与 `{"3r", "risk", "teardown"}` 有交集的记录。
3. **`invest-db` 边界**：仅用于补充核验历史目录映射，**不得单独作为入池依据**。

#### 代码映射与双地上市归一

- 统一主键：`canonical_code`（复用 `ir_materials_qa.normalize_symbol_to_canonical()`）。
- 解析优先级：
  1. `tracked_companies` 既有记录（按 `name` 或 `canonical_code`）；
  2. `research_runs` / `runs_index.json` 的 `canonical_code` / `symbol`；
  3. `entities/<dir>.md` frontmatter `sources` 中的 `ir-materials/<code>` 与正文 H1 括号代码（如 `(NASDAQ: APP)`、`(IDXX)`、`(0700.HK)`）；
  4. `ir_materials_qa._CURATED_ALIASES`（本需求同步补齐 `("usAPP", "AppLovin (APP)", ("applovin", "app"))`）；
  5. 仍无法解析 → 写入结果 `unmapped` 列表并记 `WARN` 日志，不中断其他公司。
- **双地上市等价组（常量表 + `alias_codes_json` 字段）**：
  - `hk09961 <-> usTCOM`（携程集团，主码 `hk09961`）
  - `usYUMC <-> hk09987`（百胜中国，主码 `usYUMC`）
  - `hk09988 <-> usBABA`（阿里巴巴，主码 `hk09988`）
  - 发现副码时自动合并至主码记录，将副码写入 `alias_codes_json`，避免同一公司建两条记录或重复抓取。

#### 白名单 / 黑名单 / 暂停追踪（零修改历史文件）

- 在 `tracked_companies` 增加 `watch_policy TEXT NOT NULL DEFAULT 'auto'`（枚举：`auto` / `pinned` / `muted`）：
  - `auto`：自动发现纳入；若 `tracking_enabled=0` 表示临时暂停；
  - `pinned`：手工白名单（即使未做三件套也会被纳入追踪池）；
  - `muted`：永久忽略黑名单（`sync-pool` 再次扫描历史报告时绝不将其改回启用）。
- `primary_watch` 扫描对象筛选逻辑：
  - 过滤 `tracking_enabled == 1` 且 `watch_policy != 'muted'`；
  - 当 `job_cfg.scope == "holdings"`（Phase 1 默认）时，仅保留 `tier == '持仓'` 或 `watch_policy == 'pinned'`（实盘对应 6 家持仓：`hk09961` 携程集团、`hk00388` 港交所、`hk00700` 腾讯控股、`sh600519` 贵州茅台、`sz002027` 分众传媒、`hk09992` 泡泡玛特）；
  - 当 `job_cfg.scope == "all"` 时，覆盖全部已启用非 `muted` 公司。

---

### 3.2 一手信息抓取与核验（新增 `backend/ai_desk/primary_watch.py`）

#### Layer A：确定性 L1 官方公告（零 LLM 成本）

- **取数入口**：复用 `data-pipeline/scripts/data_pipeline.py fetch --domain events <cli_symbol>`（独立封装可注入 `events_fetcher` 便于单测离线 mock），超时 `60s`，单次瞬态失败重试 1 次（退避 `3s`）。
- **三市场覆盖**：
  - CN：`cninfo` 巨潮资讯网（`notices[]` 含 `id, title, time, url`）
  - HK：`hkex` 披露易（`notices[]` 含 `title, time, url`）
  - US：`sec_edgar` `CIK*.json`（`notices[]` 含 `id, form, title, time, items, url`）
- **水位线裁剪**：
  - 若 `primary_watch_watermarks` 存在该 `(canonical_code, "l1_events")` 记录，仅保留 `published_at >= watermark_date - 1天`（留 1 天缓冲防时区/补发漏抓，靠 `primary_watch_seen` 精确去重）；
  - 首次冷启动无水位线时，默认回看 `lookback_days = 7`（可配，上限 30 天），避免历史公告一次性灌爆收件箱。
- **确定性规则降噪（纯函数 `classify_and_filter_l1_notice`）**：
  - **高价值白名单事件类别**：
    - `earnings`：年报/中报/季报/业绩公告/业绩预告/业绩快报/盈喜/盈警/10-K/10-Q/20-F/6-K/季度业务更新
    - `capital`：回购/注销/分红/派息/翌日披露报表（按日聚合，不单条刷屏）/增发/可转债/发债
    - `governance`：高管变更/核心高管增减持/关联交易/股权激励/DEF 14A/监管函/问询函/诉讼仲裁
    - `material`：重大合同/并购/资产剥离/战略合作/8-K（非纯常规 9.01 附件）
  - **常规杂讯黑名单（直接过滤并计入 `filtered_noise_count`）**：
    - 港股：`证券变动月报表`、`海外监管公告`（仅壳文件且无实质标题时）、常规股东周年大会通函/委任代表表格、展示文件；
    - A 股：常规理财产品进展、常规担保进展、独立董事候选人声明、股东大会法律意见书/会议通知、摘要/英文版/取消公告；
    - 美股：纯重复 `Form 4/144` 小额常规行权（保留重大或集中披露）、常规 `S-8` 员工持股计划登记。
  - **港股高频回购聚合防刷屏**：如腾讯/港交所每日发「翌日披露报表」，同一公司在同一次扫描中多条翌日披露合并为 1 条 `capital` 摘要项。

#### Layer B：受控联网搜索官方 IR（显式防降级）

- **强门禁校验（Fail-Fast）**：
  - 通过 `store.resolve_llm_profile("research")` 获取联网配置；
  - 校验 `protocol in WEB_RESEARCH_PROTOCOLS`（`("gemini_dock", "pi", "gemini", "t3")`）：
    - 若 `protocol == "gemini"` 且未配置 `api_key` → 显式抛 `WebResearchUnavailableError("research 路由使用 Gemini 原生协议但未配置 API Key")`；
    - 若 `protocol not in WEB_RESEARCH_PROTOCOLS` → 显式抛 `WebResearchUnavailableError("当前 research 路由后端不支持联网搜索，禁止降级执行")`；
    - 若 `protocol == "gemini_dock"` 但 `check_gemini_dock_health()` 不可达 → 显式抛 `WebResearchUnavailableError("GeminiDock 服务不可达")`；
  - **关键底层补丁**：当前 `backend/ai_desk/llm.py:complete_llm_prompt()` 未接收和透传 `enable_web_search` 给 `stream_llm_reply()`（L929），必须在本次一并补齐 `enable_web_search: bool = False` 参数透传，否则 `gemini` 协议不会启用 `google_search` grounding。
- **检索范围与 Prompt 契约**：
  - 仅检索自 `since_date`（默认水位线日或近 7 天）至今的**官方一手信息**：公司官方 IR 新闻稿（Press Release / Investor Day / CEO 公开信）、官方业绩电话会/路演纪要线索、官方监管/反垄断/产品重大发布；
  - 严禁返回财经自媒体、雪球/股吧讨论、无 URL 传闻；
  - 要求模型严格输出 JSON 数组：
    ```json
    [
      {
        "title": "标题",
        "published_at": "YYYY-MM-DD",
        "event_type": "ir_press|transcript|regulatory|product_strategy|other",
        "source_tier": "L1-IR|L1.5-Transcript|L1-Regulatory",
        "source_name": "来源机构/官网名",
        "url": "https://...",
        "facts": ["原文事实1（含数字/时间）", "原文事实2"]
      }
    ]
    ```
  - **确定性核验后处理**：丢弃缺少有效 `http(s)://` URL 的条目、丢弃 `published_at` 早于窗口或格式非法的条目、丢弃黑名单社区域名（如 `xueqiu.com`/`guba.eastmoney.com`/`weibo.com`/`zhihu.com`），并与 Layer A 的 URL/标题指纹交叉去重。
- **单层故障隔离**：
  - Layer B 失败时（例如联网后端未配置或超时）：**不影响 Layer A 已采到的 L1 官方公告投稿**，但在本次 `loop_job_runs` 中记录 `status="partial_error"`（或 `error` 字段写明 `WEB_RESEARCH_UNAVAILABLE` 及原因），并在该司（或运行摘要）中显式标注「Layer B 联网搜索失败，未做无联网降级」，且**绝不前移 `ir_web` 水位线**。

#### 三级增量去重

1. **水位线表** `primary_watch_watermarks(canonical_code, source_layer)`：分别维护 `l1_events` 与 `ir_web` 水位线；只有该层成功返回时才推进。
2. **指纹去重表** `primary_watch_seen`：对每条事件计算双指纹：
   - `url_hash = sha256(f"{canonical_code}|{canonical_url}")`（复用 `inbox_url.validate_and_normalize_url` 剥离追踪参数）
   - `title_hash = sha256(f"{canonical_code}|{norm_title}|{published_at}")`
   - 任一命中即跳过。
3. **收件箱唯一键幂等**：`source_key = f"primary-watch:{canonical_code}:{run_date}:{batch_digest[:12]}"`，即使同一天异常重跑也不会产生重复稿件。

---

### 3.3 历史三件套关系比对与收件箱投稿格式

- **本地上下文读取（只读）**：
  - 读取 `yapex_ob/entities/<company_name>.md` 前 80 行（涵盖 `① 当前判定` 与 `证伪/降级条件`）；
  - 读取 `store.list_tracking_assumptions(canonical_code=code)` 活跃投资假设（`hypothesis` / `falsifier` / `status`）。
- **轻量 LLM 摘要与定级**（走 `overview` 路由，如实盘 `builtin-magpie-flash`；LLM 不可用时降级为确定性规则拼接摘要，绝不丢弃已抓到的 L1 公告）：
  - 输出与历史三件套结论的关系标签（三选一）：
    - `⚪ 常规更新`：正常经营披露，未触及历史判定或证伪阈值；
    - `🟡 需关注`：接近核心假设边界、资本配置变化或管理层新口径；
    - `🔴 潜在触发`：新财报落地或疑似命中证伪/降级条件（提示人工核查或手动发起拆解，**不自动跑重任务**）。
- **按公司单篇投稿 Markdown 模板**（标题：`[一手追踪] {公司名}（{symbol}）· {YYYY-MM-DD}（{N}条新动态）`）：
  ```markdown
  # [一手追踪] 腾讯控股（00700.HK）· 2026-12-31

  | 字段 | 值 |
  |---|---|
  | 公司 / 代码 | 腾讯控股 / `00700.HK`（`hk00700`） |
  | 扫描时间 | 2026-12-31 08:00（覆盖层：L1 官方公告 + 官方 IR 联网） |
  | 与历史三件套关系 | 🟡 需关注（对照 [[entities/腾讯控股]] 2026-12-09 判定） |
  | 建议动作 | 人工审阅后决定归档入库或核销对应跟踪项（未自动触发重跑） |

  ## 一、新增一手信息明细

  ### 1. [事件类型] 公告/新闻标题（YYYY-MM-DD）
  - **来源层级**：`L1 官方公告（hkex）` / `L1-IR（官方新闻稿）`
  - **原始出处**：[原文链接](https://...)
  - **核心事实**：
    - 事实要点 1（仅引用原文明确数字与时间）
    - 事实要点 2

  ## 二、与历史三件套结论对照提示

  - **关联历史判定 / 证伪条件**：引用 `entities/腾讯控股.md` 及活跃假设原文阈值
  - **关系评估**：说明新信息对既有判断的影响方向与待核验点
  ```
- **收件箱投稿元数据**：
  - `source_hint = "一手信息追踪"`
  - `ingest_meta`:
    ```json
    {
      "loop_channel": "primary_watch",
      "canonical_code": "hk00700",
      "symbol": "00700.HK",
      "company": "腾讯控股",
      "target_wiki_id": "yapex_ob",
      "intent": "raw",
      "relation_level": "watch",
      "event_count": 2,
      "source_layers": ["l1_events", "ir_web"],
      "events": [
        {"title": "...", "published_at": "2026-12-30", "event_type": "capital", "source_tier": "L1", "url": "https://..."}
      ]
    }
    ```
  - 进程内直接调 `inbox.submit_document(..., ingest_meta=...)`（天然 `review_status='pending'`，不经 `auto_format`）；投稿后调用 `_best_effort_triage(doc["doc_id"], main_wiki["id"])`。

---

## 4. 数据库 Schema 变更清单（SQLite Migration v12 — 人工卡点）

> 当前最新版本为 `v11`（`knowledge_loop_tables`，见 `backend/ai_desk/migrations.py:258`）。本次新增 **Migration v12 (`primary_watch_tables`)**，均为增量 DDL，零破坏性变更、零数据删除：

1. **`tracked_companies` 新增 2 列**（经 `_ensure_columns` 幂等追加）：
   - `watch_policy TEXT NOT NULL DEFAULT 'auto'`（`auto` | `pinned` | `muted`）
   - `alias_codes_json TEXT NOT NULL DEFAULT '[]'`（双地上市副代码列表，如 `["usTCOM"]`）
2. **新增表 `primary_watch_watermarks`**（记录每公司每层的增量水位线与连续失败计数）：
   ```sql
   CREATE TABLE IF NOT EXISTS primary_watch_watermarks (
       canonical_code TEXT NOT NULL,
       source_layer TEXT NOT NULL,           -- 'l1_events' | 'ir_web'
       last_event_date TEXT NOT NULL DEFAULT '',
       last_checked_at TEXT NOT NULL DEFAULT '',
       last_status TEXT NOT NULL DEFAULT 'ok', -- 'ok' | 'error'
       last_error TEXT NOT NULL DEFAULT '',
       consecutive_failures INTEGER NOT NULL DEFAULT 0,
       updated_at TEXT NOT NULL,
       PRIMARY KEY (canonical_code, source_layer)
   );
   ```
3. **新增表 `primary_watch_seen`**（记录已处理事件的双指纹，防止跨天/跨层重复投递）：
   ```sql
   CREATE TABLE IF NOT EXISTS primary_watch_seen (
       id TEXT PRIMARY KEY,
       canonical_code TEXT NOT NULL,
       source_layer TEXT NOT NULL,
       url_hash TEXT NOT NULL DEFAULT '',
       title_hash TEXT NOT NULL DEFAULT '',
       published_at TEXT NOT NULL DEFAULT '',
       title TEXT NOT NULL DEFAULT '',
       url TEXT NOT NULL DEFAULT '',
       event_type TEXT NOT NULL DEFAULT '',
       inbox_doc_id TEXT NOT NULL DEFAULT '',
       created_at TEXT NOT NULL
   );
   CREATE INDEX IF NOT EXISTS idx_pw_seen_url ON primary_watch_seen(canonical_code, url_hash);
   CREATE INDEX IF NOT EXISTS idx_pw_seen_title ON primary_watch_seen(canonical_code, title_hash);
   ```

---

## 5. 接口、CLI、调度与前端改动契约

### 5.1 调度配置（`loop_scheduler.py` & `db.py`）

- `VALID_JOB_KEYS` 扩展为 `("daily_sprout", "nightly_curate", "cluster_mature", "conflict_scan", "primary_watch")`。
- `loop_scheduler_prefs.jobs.primary_watch` 默认值：
  ```json
  {
    "enabled": false,
    "time": "08:00",
    "max_items": 6,
    "scope": "holdings",
    "enable_ir_web": true,
    "lookback_days": 7,
    "last_run_date": ""
  }
  ```
- **并发与超时保护**：
  - 复用 `LoopSchedulerManager._lock` 串行执行与 `_has_active_research_run()` 互斥；
  - 6 家持仓按顺序执行（单司 Layer A ≤ 60s + 失败重试 1 次，Layer B ≤ 90s，单轮总超时硬限 `600s`），超限提前终止并返回已完成部分；
  - 若所有目标公司 Layer A 全部失败，整个 job 记 `status="error"`，**不写入 `last_run_date`** 以便排障后可重触发。

### 5.2 HTTP API 与 CLI 扩展

| 接口 / 命令 | 改动内容 | 所在文件 |
|---|---|---|
| `POST /api/desk/tracked/sync-pool` | 执行三源公司池识别与同步（支持 `dry_run: bool = False`），返回 `discovered` / `added` / `updated` / `skipped_muted` / `unmapped` | `server.py` |
| `PATCH /api/desk/tracked/{code}` | 支持更新 `watch_policy`（`auto`/`pinned`/`muted`）与 `alias_codes` | `server.py`、`db.py` |
| `POST /api/loop/jobs/primary_watch/run` | 复用既有路由，支持手动立即触发（可选 `?dry_run=1` 干跑不落收件箱不推进水位线） | `server.py`、`loop_scheduler.py` |
| `ai-desk track sync-pool [--dry-run] [--json]` | 新增子命令，调用 `/api/desk/tracked/sync-pool` | `portfolio_tracker.py` |
| `ai-desk track policy <company> auto\|pinned\|muted` | 新增子命令，管理白名单/黑名单 | `portfolio_tracker.py` |
| `ai-desk loop run primary_watch [--json]` | `cli_client.py` choices 新增 `primary_watch` | `cli_client.py` |
| `ai-desk inbox submit` | 补齐 `--no-auto-format` 与 `--ingest-meta '<json>'` 透传参数 | `cli_client.py` |
| `InboxStore.classify_channel` & `inbox_triage.VALID_CHANNELS` | 通道枚举新增 `"primary_watch"`，收件箱 `channel_counts` 支持按该通道计数与筛选 | `inbox_store.py`、`inbox_triage.py` |

### 5.3 前端最小适配

- `frontend/src/types/index.ts`：`LoopJobKey` 新增 `'primary_watch'`；收件箱通道类型新增 `'primary_watch'`。
- `frontend/src/utils/knowledgeLoop.ts`：补充 `primary_watch` 通道标签（`一手追踪`）与样式映射。
- `frontend/src/components/LoopSchedulerSection.tsx`：`JOB_ORDER` 新增 `'primary_watch'`，展示时间（默认 `08:00`）、启用开关、范围徽标（持仓/全池）与手动触发按钮。

---

## 6. 研发交付清单（供 `@产品研发` 实施与 `@审查验证官` 核验）

1. **数据库层**：`migrations.py` 新增 Migration v12、`db.py` 新增 `primary_watch_watermarks` & `primary_watch_seen` CRUD 与 `watch_policy` 支持。
2. **LLM 层**：`llm.py:complete_llm_prompt()` 补齐 `enable_web_search: bool = False` 透传，并补充单测验证 `gemini` 协议携带 `tools: [{"google_search": {}}]`。
3. **业务核心**：新增 `primary_watch_pool.py`（三源发现/双地归一/误匹配拦截）与 `primary_watch.py`（Layer A L1 公告 + Layer B 联网 IR + 强防降级门禁 + 三级去重 + 关系比对 + 按司投稿）。
4. **调度与通道集成**：`loop_scheduler.py`、`inbox_store.py`、`inbox_triage.py`、`server.py`、`cli_client.py`、`portfolio_tracker.py`、`ir_materials_qa.py`（补 `usAPP` 别名）。
5. **前端最小适配**：`types/index.ts`、`utils/knowledgeLoop.ts`、`components/LoopSchedulerSection.tsx`，跑通 `pnpm test && pnpm build`。
6. **自动化测试**：新增 `backend/tests/test_primary_watch.py`（全离线 mock，覆盖全部边界条件与错误路径）。

---

## 7. 可机器执行的验收标准（Definition of Done）

研发交付与独立审查时，必须在 Worktree `/Users/Shared/workspace/wt-ai-desk-primary-watch`（分支 `feat/primary-info-watch`）执行以下全部命令并通过：

```bash
# 1. 后端新增专项单测（离线 mock，覆盖：24 家识别+7 家补齐+非公司/非三件套过滤+双地去重
#    +仅持仓 6 家范围过滤+Layer A 杂讯过滤+Layer B 未配联网后端显式报错防降级
#    +三次去重幂等+单司失败不前移水位线+按司独立 pending 投稿+yapex_ob 零写入）
cd /Users/Shared/workspace/wt-ai-desk-primary-watch
uv run pytest backend/tests/test_primary_watch.py -v

# 2. 后端全量回归测试（确保 Migration v12、收件箱通道、调度器与现有 CLI 无回归）
uv run pytest -q

# 3. 前端单测与生产构建
cd /Users/Shared/workspace/wt-ai-desk-primary-watch/frontend
pnpm test && pnpm build

# 4. 独立临时数据目录拉起真实服务进行端到端烟测（不污染生产 ~/invest_data）
#    验证：/api/health -> /api/desk/tracked/sync-pool --dry-run -> /api/loop/scheduler 含 primary_watch(enabled=false)
#    -> /api/docs?channel=primary_watch&status=pending -> 测试完毕清理临时进程与临时目录
cd /Users/Shared/workspace/wt-ai-desk-primary-watch
uv run python - <<'PY'
import os, socket, subprocess, tempfile, time, httpx, json

with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]

with tempfile.TemporaryDirectory(prefix="ai_desk_pw_smoke_") as tmp:
    env = os.environ.copy()
    env["AI_DESK_DATA_DIR"] = tmp
    env["AI_DESK_WIKIS_ROOT"] = "/Users/yapex/invest_data/wikis"
    proc = subprocess.Popen(
        ["uv", "run", "ai-desk", "--host", "127.0.0.1", "--port", str(port)],
        env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    try:
        base = f"http://127.0.0.1:{port}"
        with httpx.Client(base_url=base, trust_env=False, timeout=15.0) as c:
            for _ in range(40):
                try:
                    if c.get("/api/health").status_code == 200:
                        break
                except Exception:
                    time.sleep(0.25)
            else:
                raise RuntimeError("ai-desk failed to start")

            # A. 校验调度器默认含 primary_watch 且默认关闭、时间 08:00
            sched = c.get("/api/loop/scheduler").json()["prefs"]
            pw = sched["jobs"]["primary_watch"]
            assert pw["enabled"] is False, pw
            assert pw["time"] == "08:00", pw
            assert pw["scope"] == "holdings", pw

            # B. 校验三源公司池同步 dry-run（含 24 家、排除误匹配目录）
            sync = c.post("/api/desk/tracked/sync-pool", json={"dry_run": True}).json()
            names = {x["name"] for x in sync["discovered"]}
            assert len(sync["discovered"]) >= 24, f"expected >=24, got {len(sync['discovered'])}"
            for must_have in ("谷歌", "穆迪", "标普全球", "AppLovin", "任天堂", "唯品会", "阿里巴巴"):
                assert must_have in names, f"missing {must_have}"
            for must_exclude in ("估值排雷回溯体系", "英伟达", "Costco开市客", "段永平", "组合"):
                assert must_exclude not in names, f"unexpected {must_exclude}"

            # C. 校验收件箱 primary_watch 通道计数接口可用
            docs = c.get("/api/docs", params={"channel": "primary_watch", "status": "pending"}).json()
            assert "primary_watch" in (docs.get("channel_counts") or {}), docs
            print("SMOKE_OK:", json.dumps({"discovered": len(sync["discovered"]), "pw_cfg": pw}, ensure_ascii=False))
    finally:
        proc.terminate()
        proc.wait(timeout=10)
PY

# 5. 硬红线断言：生产知识库 yapex_ob 与主分支 main 零脏写
git -C /Users/yapex/workspace/yapex_ob status --porcelain   # 期望：无新增修改
git -C /Users/Shared/workspace/wiki-desk status --porcelain # 期望：空（main 干净）
```
