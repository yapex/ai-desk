# ADR-0002：投研默认引擎迁至 Pi (Google AI Ultra) 原生快路径 + 排雷先行人工闸门拓扑

- **状态**：已拍板（2027-01-02，YaPEX 确认）
- **关联文档**：
  - 实证审计：[research/ai-desk-10x-architecture-audit.md](../../research/ai-desk-10x-architecture-audit.md)
  - 工程规格：[docs/specs/research-10x-pi-fastpath-and-risk-gate.md](../specs/research-10x-pi-fastpath-and-risk-gate.md)

## 一、背景

实测 15 次 `GeminiDock + Neon` 全三环平均耗时 **`669.6s`（11.2 分钟）**，6 家持仓串行约 **66.7 分钟**。CPU 编译/水合仅占 `0.6%`（`3.83s`），瓶瓶颈集中在：
1. `GeminiDock` 依赖 macOS GUI 辅助功能自动化，硬限 `total_slots=2`、`batch_budget=1`、`prepare_pool` 空耗 `31–40s`，且无法按环调节 `thinking` 深度；
2. `NUMERIC_GROUNDING_MISMATCH` 将分部营收误判为幻觉（触发 `86.7%` 场次无效续修），`brief.md` 膨胀至 `73–100 KB`；
3. AI Desk 自带 `pi` 引擎停留在旧式多轮工具循环（单环 `608s`），未复用 `compile_dossier + hydrate_report`。

## 二、架构决策

1. **主执行引擎切换为 `pi_fastpath`（默认 `google-ai-ultra` OAuth 直连）**：
   - 在 AI Desk 内部直接编排 `compile_dossier.py` → `pi --no-tools --no-session --thinking <level> --provider google-ai-ultra --model <id> --mode json -p` → `hydrate_report.py` → 原版 `lint_report.py`。
   - 严禁写死模型名、并发上限与超时，全部通过配置（`settings_kv` / `Settings`）驱动；撞 429 自动降并发指数退避；保留 `Magpie` 与 `GeminiDock` 为可热切换备路。
2. **分环模型与思考深度控档**：
   - `risk-scan`（确定性 8 段计算 + 硬伤清单核验）：轻量快档（默认 `google-ai-ultra / gemini-4-hydrogen`，`thinking=medium`）；
   - `3r` 与 `teardown`（深度护城河/估值/议题拆解）：高阶档（默认 `google-ai-ultra / gemini-4-neon`，`thinking=medium`，可配 `high`）；
   - 切换默认路由前须通过 `09961.HK 2026Q3` 实测探针与基线盲测对账（确认 L0 0 FAIL、核心判断零降级）。
3. **三环拓扑重构为「排雷先行 + 人工闸门 + 双环并发」（`Risk-First Gate`）**：
   - **Wave 1**：先独立运行 `risk-scan`（~15–25s）；
   - **确定性 Gate 判定**：
     - 命中自动放行档位（默认 `🟢 低风险` / `🟡 中风险`）且 `l0_passed=true` → 自动将 `risk-scan` 结论注入 Wave 2，**并发执行 `[3r // teardown]`**；
     - 命中高危/排除档位（`🟠 中高风险` / `🔴 高风险` / `⛔ 直接排除`）或 `l0_passed=false` 或档位无法解析 → **自动挂起至 `waiting_human` 状态**，推送报告与红灯摘要，等待人工拍板「继续执行（全量或单环）」或「确认剔除并归档」。
   - **批量模式**：多公司并发运行时，通过排雷的公司立即进入 Wave 2 完成闭环，仅未通过排雷的公司独立挂起等待人工处理，不阻塞整批其他标的计算。

## 三、后果与权衡

- **收益**：单家三件套墙钟压至 **`≤ 70s`（~10x）**；踩雷标的在 ~20s 即 Fail-Fast 止损，省去 100% 后续 `3r`/`teardown` 算力；6 家持仓并发压至 **`≤ 180s`（>22x）**。
- **代价与缓解**：
  - `teardown` 与 `3r` 在 Wave 2 并发执行，写作时 `teardown` 不再读取 `3r` 初稿（改为两者共享 `risk-scan` 结论）；缓解：Wave 2 完成后由确定性 `check_cross_ring_conflicts(3r, risk, teardown)` 统一校验跨环一致性并在 `00_summary` 输出张力提示。
  - 涉及新增 SQLite Migration `v13` 与前后端状态机（`waiting_human` / `done_gated`），需人工确认 Spec 后由 @产品研发 按独立 Worktree 落地并由 @审查验证官 独立验收。
