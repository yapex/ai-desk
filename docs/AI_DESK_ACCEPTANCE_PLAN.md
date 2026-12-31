> **历史归档声明**：本文档为 2026-12-22 阶段性验收记录（覆盖至 M0–M4 及 F1/F2 阶段），仅作历史证据保留，不代表当前容器化架构与最新测试基线。当前自检与回归入口见 [AGENTS.md](../AGENTS.md) 与 [README.md](../README.md)。

# AI Desk 全量测试与真机验收计划

> 创建日期：2026-12-22 ｜ 范围：M0–M4 + 代码审核修复（P0–P2 共 14 项）  
> 核心原则：**零 Mock 假绿，真实环境跑通一次才算**；Tier 1–4 在隔离端口与 `$TMPDIR` 影子库执行，**零污染**生产 `~/workspace/yapex_ob`、`~/.local/state/wiki-desk`、`~/Library/LaunchAgents/` 与 `Gemini.app` GUI。

---

## 一、分层验收体系（Tier 1–5）

| 层级 | 目标 | 环境隔离方式 | 是否写入生产 |
| --- | --- | --- | --- |
| **Tier 1** | 后端全量单测、前端构建与 Vitest、脚本/C 启动器语法检查 | pytest `tmp_path` + 前端本地构建 | 否 |
| **Tier 2** | 真实外部 CLI 契约直通（隔离 Pi Agent + 真实 L0 门禁脚本） | `$TMPDIR` 隔离 `--agent-dir` / `--session-dir` | 否 |
| **Tier 3** | 真实 Live 服务端到端（双库只读 + 真实雷达 + 真实 `magpie` / `geminidockd` / Pi OAuth + 真实 SSE & `answer-now`） | `127.0.0.1:8795` + `$TMPDIR` 数据目录 | 否 |
| **Tier 4** | 影子 Vault 真实写入/归档/夜间沉淀/Git 回滚 | `$TMPDIR` git 初始化的 `yapex_ob` 影子库 + `AI_DESK_WRITEBACK_TRIGGER_HOOKS=0` | 否 |
| **Tier 5** | 人工桌面端 / iPad / iPhone Tailscale UI 验收、GeminiDock 三件套 GUI 冒烟与生产切换 | 人工确认后执行 | 是（切换前备份） |

---

## 二、测试用例明细

### Tier 1：单元与构建回归

| ID | 验收项 | 执行命令 | 通过标准 |
| --- | --- | --- | --- |
| T1-01 | 后端全量 pytest（含 P0–P2 回归用例） | `/opt/homebrew/bin/uv run pytest -q` | 0 failed，全部 passed（基准 111 + 新增回归） |
| T1-02 | 前端生产构建 | `cd frontend && /opt/homebrew/bin/pnpm build` | 零 TS/Vite 错误，产出 `frontend/dist` |
| T1-03 | 前端单元测试 | `cd frontend && /opt/homebrew/bin/pnpm test` | 30/30 以上全部通过 |
| T1-04 | launchd 安装脚本与 C 启动器校验 | `bash -n scripts/install_launchd_and_tailscale.sh && /usr/bin/clang -std=c99 -O2 -Wall -Wextra -fsyntax-only scripts/ai_desk_launcher.c` | 退出码 0，无警告 |

### Tier 2：真实 CLI 契约直通

| ID | 验收项 | 执行方式 | 通过标准 |
| --- | --- | --- | --- |
| T2-01 | 隔离 Pi Agent 凭证/模型软链与扩展白名单 | 调 `build_pi_command`，实跑 `pi --agent-dir <iso> --no-extensions --list-models google-ai-ultra` 与 `-e magpie.ts --list-models magpie` | 两组均返回真实模型列表；`settings.json` / `sessions/` / `hippocamp.ts` 未链接 |
| T2-02 | 真实单轮 `run_pi_json_turn` | `provider="google-ai-ultra"`, `model="gemini-3.5-flash-lite"`, `read_only_tools=True`，要求返回 `AI_DESK_REAL_PI_OK` 并列目录 | `ok=True`，回复含 `AI_DESK_REAL_PI_OK`；`~/.pi/agent/sessions/` 零新增文件 |
| T2-03 | 真实 L0 门禁脚本传参校验 | 对真实历史归档报告分别调 `run_l0_report_gate`（`3r` / `risk` / `teardown`） | 三脚本均真实执行且 `exit_code != 2`（无 `argparse` 报错） |

### Tier 3：真实环境 Live Server 端到端

前置：启动 `AI_DESK_DATA_DIR=$TMPDIR/live-e2e AI_DESK_WRITEBACK_TRIGGER_HOOKS=0 /opt/homebrew/bin/uv run ai-desk --host 127.0.0.1 --port 8795`（挂接真实只读 `yapex_ob`、`warren_buffett_wiki`、`ir-materials`、`invest-db`、`tracking.json`、`runs_index.json`、`VIC_SCREEN`、真实 `geminidockd :8790` 与 `magpie :3425`）。

| ID | 验收项 | 请求 / 操作 | 通过标准 |
| --- | --- | --- | --- |
| T3-01 | 首页静态资源与健康检查 | `GET /`、`GET /api/health` | `200`，`service="ai-desk"`，HTML 正常返回 |
| T3-02 | Google OAuth 真实状态检测（防泄露） | `GET /api/agent/auth/status` | `200`，返回真实健康状态（`ok`/`expiring_soon`），响应体无 token/secret |
| T3-03 | Tailscale 反代远程检测 | `POST /api/agent/auth/reauth` 携带 `X-Forwarded-For` 与非本机 `Host` | （由 T1 回归覆盖，避免在无人值守环境误起浏览器登录进程） |
| T3-04 | 真实首页雷达聚合 | `GET /api/desk/radar` | `recent_research` > 0、`earnings.calendar_items` > 0、`vic.batches` 正常、`geminidock_health.online == true` |
| T3-05 | 真实历史归档报告与 VIC 日报读取 | `GET /api/desk/archive/{run_id}`、`GET /api/desk/vic/{vic_run_id}` | `200`，返回真实 Markdown 正文 |
| T3-06 | 自然语言意图三路分流 | `POST /api/desk/intent`（通用问答 / 拆解腾讯最新一期 / 分析标普全球） | 正确分为 `general_qa` / `research_precise (pi)` / `research_broad (geminidock)`，且 `GET /api/research/runs` 为空（确认前零执行） |
| T3-07 | 真实 `magpie` 双库 SSE 问答 | `POST /api/qa/ask` (`scope_type="wiki"`) | SSE 收到 `meta`（含真实 citations）→ `delta` → `done`，正文非空 |
| T3-08 | 真实 4 源投研报告问答 | `POST /api/qa/ask` (`scope_type="research"`) | SSE 正常 `done`，`citations` 中报告自引为 `kind="research_report"`，无 `[[warren_buffett_wiki:` 旧前缀 |
| T3-09 | 真实 **「立刻回答」热切** | 深度模型提问后立刻调 `POST /api/qa/messages/{id}/answer-now` | 返回 `switching=true`，SSE 收尾且落库消息 `meta.answered_fast_override == true`，正文非空 |

### Tier 4：影子 Vault 真实写入 / 沉淀 / 回滚

| ID | 验收项 | 操作 | 通过标准 |
| --- | --- | --- | --- |
| T4-01 | 真实 `wiki.py report` 验收归档与防覆盖 | 向影子 `yapex_ob` 连续 publish 两家真实归档公司 | 均落盘至 `raw/reports/<公司>/<公司>-...md`，两家文件共存，无 `research/3R分析.md` 错写 |
| T4-02 | Git 一键回滚 | `POST /api/writeback/runs/{run_id}/revert` | 返回 `status="reverted"`，影子库文件恢复 |
| T4-03 | 真实 `curate-sessions` `inbox_review` 与幂等 | `AI_DESK_DATA_DIR=... /opt/homebrew/bin/uv run ai-desk curate-sessions --mode inbox_review --json` 连跑两次 | 第 1 次真实调用 `magpie` 提炼入收件箱；第 2 次 `scanned_threads=0, extracted_count=0` |
| T4-04 | 真实 `curate-sessions` `auto_apply` + 回滚 | `--mode auto_apply --json` 后对返回 `writeback_run_id` 执行 `revert` | 影子库成功提交并完整回滚 |

### Tier 5：人工 UI / 移动端 / 生产切换清单（待老板确认后执行）

- [ ] **桌面浏览器**：打开首页确认默认无左侧栏、搜索框居中、顶栏无过期红点（若有则一键重授权）。
- [ ] **通用问答自动发送**：首页输入「巴菲特怎么看苹果回购？」点发送 → 全屏弹窗自动清空旧会话并立即开答，副栏默认折叠为单状态标签 + 「切换模式」。
- [ ] **立刻回答按钮**：发送复杂问题，在思考阶段点「⚡ 立刻回答」，确认立即切换快答。
- [ ] **报告精读与无双弹窗**：打开任意历史投研包 → 精读报告无右侧常驻问答栏 → 打开财报 PDF 页点授权弹窗，确认仅弹出 1 层弹窗。
- [ ] **iPad / iPhone Tailscale**：访问 `https://<machine>.ts.net:8785/`，验证移动端近全屏弹窗（顶部留缝）、软键盘遮挡正常、授权弹窗默认「生成远程授权链接」。
- [ ] **GeminiDock 三件套 GUI 冒烟**：确认空闲时选一家公司跑一次完整三件套，核对 `geminidock` 队列泳道命中 `wiki_desk` 交互优先且归档报告正常可读。
- [ ] **生产切换与回滚准备**：
  1. 备份 `~/.local/state/wiki-desk`（保留原件不删）。
  2. 运行 `scripts/migrate_wiki_desk_to_ai_desk.sh`（先 dry-run，再 `--apply`）。
  3. 确保 `ROOT_DIR/.venv/bin/ai-desk` 存在并可执行（或仓库已迁至 `~/workspace/ai-desk`）。
  4. 执行 `scripts/install_launchd_and_tailscale.sh` 切换至 `com.yapex.ai-desk`（确认 8785/8786 监听正常）。
  5. **回滚预案**：`launchctl bootout gui/$(id -u)/com.yapex.ai-desk`，恢复原 `com.yapex.wiki-desk.plist` 与 `~/.local/state/wiki-desk`。

---

## 三、实测记录表（2026-12-22 真实环境实测回填）

| 用例 | 状态 | 实测摘要 / 证据 | 执行时间 |
| --- | --- | --- | --- |
| T1-01 后端全量 pytest | ✅ PASS | `120 passed, 6 warnings in 19.66s` | 2026-12-22 |
| T1-02 前端生产构建 | ✅ PASS | `tsc --noEmit && vite build` 零错误，`built in 1.47s` | 2026-12-22 |
| T1-03 前端单元测试 | ✅ PASS | `30/30 pass (73.3ms)` | 2026-12-22 |
| T1-04 脚本与 C 启动器语法 | ✅ PASS | `bash -n` 与 `clang -Wall -Wextra -fsyntax-only` 退出码 `0` | 2026-12-22 |
| T2-01 隔离 Pi 模型与软链 | ✅ PASS | 仅软链 `auth.json`、`models-store.json`、`models.json`；识别 `google-ai-ultra` 5 模型、`magpie` 15 模型 | 2026-12-22 |
| T2-02 真实 `run_pi_json_turn` | ✅ PASS | `ok=true`，返回 `AI_DESK_REAL_PI_OK /Users/Shared/workspace/ir-materials/hk01179`；隔离 session 1 个，默认 `~/.pi/agent/sessions` 零污染 | 2026-12-22 |
| T2-03 真实 L0 门禁脚本 | ✅ PASS | `SPGI_2026Q3`：`lint_report.py` `PASS=12 FAIL=0 exit=0`；`check_report.py` `23 条 FAIL 0 WARN 0 exit=0`；`accept_report.py` `exit=0`（含 `--transcripts-dir` H8 PASS） | 2026-12-22 |
| T3-01 健康检查与首页 | ✅ PASS | `service="ai-desk"`, `wiki_count=2`, `frontend_build="20261222071407-g26f"`, `GET /` 200 HTML | 2026-12-22 |
| T3-02 Google OAuth 真实检测 | ✅ PASS | `status="ok"`, `rem_h=168.0`（T2-02 刷新后 `auth.json` mtime 更新），无 token/secret 泄露 | 2026-12-22 |
| T3-03 Tailscale 反代检测 | ✅ PASS | 由 T1 回归 `test_reauth_auto_detects_remote_behind_tailscale_proxy` 覆盖（`X-Forwarded-For` / 非本机 `Host` → `remote_url`） | 2026-12-22 |
| T3-04 真实首页雷达 | ✅ PASS | `recent=8`, `calendar=11`, `vic_batches=1`, `gd_online=True` | 2026-12-22 |
| T3-05 真实归档与 VIC 日报 | ✅ PASS | `09992.HK_2026H1__20261218-115440` (`reports=4`)；`VIC_SCREEN__20261214-205422` (`digest_len=4759`) | 2026-12-22 |
| T3-06 意图三路分流 | ✅ PASS | `general_qa` / `research_precise (pi)` / `research_broad (geminidock)` 准确分流，确认前 `research/runs=[]` | 2026-12-22 |
| T3-07 真实 `magpie` 双库 SSE 问答 | ✅ PASS | `warren_buffett_wiki` 收到 `citations` + `done` | 2026-12-22 |
| T3-08 真实 4 源投研问答 | ✅ PASS | `kind="research_report"` 生效，无 `[[warren_buffett_wiki:` 旧前缀 | 2026-12-22 |
| T3-09 真实「立刻回答」热切 | ✅ PASS | `magpie-deep` 思考中被 `/answer-now` 中断并切 `magpie-fast`：`switching=True`, `answered_fast_override=True` | 2026-12-22 |
| T4-01 真实 `wiki.py report` 双公司防覆盖 | ✅ PASS | 影子库归档「标普全球」「穆迪」共 6 份文件至 `raw/reports/<公司>/...`，无 `research/` 错写 | 2026-12-22 |
| T4-02 Git 回滚 | ✅ PASS | 非 LIFO 旧提交因 `log.md` 后续追加安全返回 `409`（工作区零破坏）；LIFO 最新提交 `35db1c00802e472f` 成功 `reverted`（剩余 5 份） | 2026-12-22 |
| T4-03 `curate-sessions` `inbox_review` 幂等 | ✅ PASS | 第 1 次真实调用 `magpie`：`scanned=1, extracted=1, queued_inbox`；第 2 次：`scanned=0, extracted=0` | 2026-12-22 |
| T4-04 `curate-sessions` `auto_apply` + 回滚 | ✅ PASS | 写入影子库 `concepts/...` + `index.md` + `log.md`（`7922f0bc361445a3`）并完整 `reverted` | 2026-12-22 |
| T5 人工 UI / 移动端 / 生产切换 | ⏳ 待人工确认 | 端口 `8795` 已释放，真实 `yapex_ob` 改动行数 `0 -> 0` | - |

### 追加：合入 `main`（`0df9754` Phase F1 + F2）与生产库副本迁移冒烟（2026-12-22）

| 验证项 | 状态 | 实测摘要 / 证据 |
| --- | --- | --- |
| 冲突合并与迁移重排 | ✅ PASS | 仅 4 处文件冲突全部无损解决；保留 `v6=wiki_profiles_linked_wikis_col`，顺延 `v7=research_runs_and_steps_tables`、`v8=nightly_curator_tables_and_watermarks` |
| 合并后全量单测与构建 | ✅ PASS | 后端 `131 passed, 6 warnings in 21.35s`（含 `test_federated_wikis.py`、`test_federated_phase_f2.py` 与 `v6→v8` 升级回归）；前端 `tsc --noEmit && vite build` 零错（`1.43s`）、`31/31 pass` |
| 生产库副本兼容升级（`wiki_desk.sqlite` 直读） | ✅ PASS | 自动升级 `[1..6] → [1..8]` |
| 生产库副本迁移与 4 库全链路（`127.0.0.1:8795`） | ✅ PASS | `service="ai-desk"`, `wiki_count=4`（`yapex_ob`, `warren_buffett_wiki`, `sam_wiki`, `sara_wiki`），`yapex_ob.linked_wiki_ids=['warren_buffett_wiki']`；联邦检索 `primary=27, warren_buffett_wiki=12`；`cross_wiki_links` 字段正常；雷达 `recent=8, calendar=11, gd_online=True`；`auth=ok (167.8h)`；`intent=research_precise/pi`；`curator pending=3`；真实联邦问答 + `/answer-now` 热切（`cfb8731915654b16`）全通 |
| 生产资产零污染校验 | ✅ PASS | 原库 SHA-256 前后一致（`b3cc2c466e04d71ce1e12ca044883046ebce805d1644824e604125cfc03abe7f`），`yapex_ob` 改动行数 `0 -> 0`，端口 `8795` 已释放 |
