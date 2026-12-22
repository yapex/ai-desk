"""On-demand async parallel batch AI quick-screener for VIC candidates (stores results in SQLite only)."""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable

from .config import Settings
from .db import DeskStore
from .llm import complete_llm_prompt, extract_json_from_llm
from .vic_catalog import build_vic_catalog

_MAX_JOBS_KEPT = 30
_MAX_BATCH_SIZE = 60
_MAX_CONCURRENCY = 4
_MAX_TEXT_CHARS = 24_000

_SCREEN_SYSTEM_PROMPT = (
    "你是严谨的巴菲特/芒格风格投研初筛编辑。请基于给定的 VIC 文章（作者口径）完成快筛，"
    "所有引用自作者的数字必须标注 🟡，严禁使用裸 `¥` 符号（一律用 USD/HKD/CNY/GBP/JPY 等币种代码）。\n"
    "只输出严格合法的 JSON 对象，包含以下字段：\n"
    "{\n"
    '  "company_cn": "标准中文简称（无通行译名时用 中文描述（英文原名），严禁只抄纯英文）",\n'
    '  "market": "US" | "HK" | "CN" | "OTHER",\n'
    '  "exchange": "NYSE/NASDAQ/HKEX/SSE/SZSE/其他交易所",\n'
    '  "workup_symbol": "如 usMCO / hk00700 / sh600519，非三市场留空",\n'
    '  "one_liner": "一句话生意模式（谁付钱、为什么付）",\n'
    '  "why_author": "作者核心投资论点与预期差",\n'
    '  "verdict": "Yes" | "No" | "Too Hard",\n'
    '  "suggested_priority": "P1" | "P2" | "P3",\n'
    '  "reason": "具体且有数字/证据支撑的推荐或淘汰理由（芒格两门：第一门复杂/事件驱动直接 Too Hard；第二门无硬伤且回报/现金流正面给 Yes，硬伤/假钱/被驳倒给 No；禁止空话）",\n'
    '  "top_l1_to_verify": "最优先去一手财报核验的 1–2 个证据点",\n'
    '  "five_q": {\n'
    '    "q1": "挣不挣钱与回报率（ROE/ROIC/净利率）",\n'
    '    "q2": "生意稳定性与竞争格局（护城河或周期）",\n'
    '    "q3": "赚的钱是不是真钱（OCF/FCF 转化）",\n'
    '    "q4": "每年维持投入（CapEx/研发负担）",\n'
    '    "q5": "对股东好不好（回购/分红/资本配置）"\n'
    '  }\n'
    "}\n"
    "判档为 No 或 Too Hard 时 suggested_priority 设为 P3；高确定性优质 Yes 设为 P1，其余 Yes 设为 P2。"
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _normalize_screen_result(item: dict[str, Any], raw: dict[str, Any]) -> dict[str, Any]:
    verdict = str(raw.get("verdict") or "").strip()
    if verdict not in ("Yes", "No", "Too Hard"):
        low = verdict.lower()
        if "yes" in low:
            verdict = "Yes"
        elif "hard" in low:
            verdict = "Too Hard"
        elif "no" in low:
            verdict = "No"
        else:
            raise ValueError(f"模型返回的 verdict 非法：{verdict!r}")

    prio = str(raw.get("suggested_priority") or "").strip().upper()
    if verdict in ("No", "Too Hard"):
        prio = "P3"
    elif prio not in ("P1", "P2", "P3"):
        prio = "P1" if verdict == "Yes" else "P2"

    market = str(raw.get("market") or item.get("market") or "").strip().upper()
    if market not in ("US", "HK", "CN", "OTHER"):
        market = str(item.get("market") or "")

    five_q = raw.get("five_q") if isinstance(raw.get("five_q"), dict) else {}
    return {
        "company_cn": str(raw.get("company_cn") or item.get("company_cn") or item.get("name") or "").strip(),
        "market": market,
        "exchange": str(raw.get("exchange") or item.get("exchange") or "").strip(),
        "workup_symbol": str(raw.get("workup_symbol") or item.get("workup_symbol") or "").strip(),
        "one_liner": str(raw.get("one_liner") or "").strip().replace("¥", ""),
        "why_author": str(raw.get("why_author") or "").strip().replace("¥", ""),
        "verdict": verdict,
        "suggested_priority": prio,
        "reason": str(raw.get("reason") or "").strip().replace("¥", ""),
        "top_l1_to_verify": str(raw.get("top_l1_to_verify") or "").strip().replace("¥", ""),
        "five_q": {str(k): str(v).replace("¥", "") for k, v in five_q.items()},
    }


def _read_idea_text(settings: Settings, item: dict[str, Any]) -> str:
    iid = str(item.get("id") or "")
    lib_dir = (settings.vic_dig_dir / "library").resolve()
    if iid.isdigit() and lib_dir.is_dir():
        for fp in sorted(lib_dir.glob(f"{iid}_*.md")):
            resolved = fp.resolve()
            if resolved.is_relative_to(lib_dir) and resolved.is_file():
                try:
                    return resolved.read_text(encoding="utf-8", errors="replace")[:_MAX_TEXT_CHARS]
                except OSError:
                    break
    return "\n".join(
        [
            f"标题：{item.get('name') or item.get('ticker')}",
            f"代码：{item.get('ticker')}",
            f"市场：{item.get('market')}",
            f"摘要：{item.get('one_liner') or item.get('excerpt') or ''}",
            f"作者理由：{item.get('why_author') or ''}",
        ]
    )


VicScreenLlmFn = Callable[[dict[str, Any], str], Awaitable[dict[str, Any]]]


class VicScreenManager:
    """In-memory async parallel job coordinator for on-demand VIC quick-screening."""

    def __init__(
        self,
        settings: Settings,
        store: DeskStore,
        *,
        llm_fn: VicScreenLlmFn | None = None,
    ) -> None:
        self.settings = settings
        self.store = store
        self.llm_fn = llm_fn
        self._jobs: dict[str, dict[str, Any]] = {}
        self._active_ids: set[str] = set()
        self._tasks: set[asyncio.Task[Any]] = set()

    def _trim_jobs(self) -> None:
        if len(self._jobs) <= _MAX_JOBS_KEPT:
            return
        done_ids = [
            jid
            for jid, j in self._jobs.items()
            if j.get("status") in ("done", "error")
        ]
        for jid in done_ids[: max(0, len(self._jobs) - _MAX_JOBS_KEPT)]:
            self._jobs.pop(jid, None)

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        job = self._jobs.get(job_id)
        if not job:
            return None
        return {
            **job,
            "idea_ids": list(job.get("idea_ids") or []),
            "results": list(job.get("results") or []),
            "errors": list(job.get("errors") or []),
        }

    def get_active_job(self) -> dict[str, Any] | None:
        for job in reversed(list(self._jobs.values())):
            if job.get("status") == "running":
                return self.get_job(str(job["job_id"]))
        return None

    def start_job(
        self,
        idea_ids: list[str] | None = None,
        *,
        limit: int = 3,
        all_pending: bool = False,
        yapex_snapshot: Any | None = None,
    ) -> dict[str, Any]:
        eff_limit = _MAX_BATCH_SIZE if all_pending else max(1, min(int(limit or 3), _MAX_BATCH_SIZE))
        catalog = build_vic_catalog(self.settings, self.store, yapex_snapshot=yapex_snapshot, tab="all")
        by_id = {x["id"]: x for x in catalog["items"]}

        targets: list[dict[str, Any]] = []
        if idea_ids:
            for raw_id in idea_ids:
                iid = str(raw_id or "").strip()
                if iid in by_id and iid not in self._active_ids and iid not in {t["id"] for t in targets}:
                    targets.append(by_id[iid])
                if len(targets) >= _MAX_BATCH_SIZE:
                    break
        else:
            for item in catalog["items"]:
                if item["bucket"] == "actionable" and not item["verdict"] and item["id"] not in self._active_ids:
                    targets.append(item)
                if len(targets) >= eff_limit:
                    break

        job_id = f"vicscr-{uuid.uuid4().hex[:10]}"
        now = _now_iso()
        if not targets:
            job = {
                "job_id": job_id,
                "status": "done",
                "total": 0,
                "completed": 0,
                "failed": 0,
                "current_id": "",
                "current_ticker": "",
                "idea_ids": [],
                "results": [],
                "errors": [],
                "message": "当前没有待筛的三市场标的",
                "created_at": now,
                "finished_at": now,
            }
            self._jobs[job_id] = job
            self._trim_jobs()
            return self.get_job(job_id) or dict(job)

        target_ids = [t["id"] for t in targets]
        self._active_ids.update(target_ids)
        job = {
            "job_id": job_id,
            "status": "running",
            "total": len(targets),
            "completed": 0,
            "failed": 0,
            "current_id": targets[0]["id"],
            "current_ticker": targets[0]["ticker"],
            "idea_ids": target_ids,
            "results": [],
            "errors": [],
            "message": f"正在并行快筛 {len(targets)} 篇候选标的…",
            "created_at": now,
            "finished_at": "",
        }
        self._jobs[job_id] = job
        self._trim_jobs()

        task = asyncio.create_task(self._run_job(job_id, targets))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return self.get_job(job_id) or dict(job)

    async def _call_llm_for_item(self, item: dict[str, Any], raw_text: str) -> tuple[dict[str, Any], str]:
        if self.llm_fn is not None:
            return await self.llm_fn(item, raw_text), "mock"

        ticker = str(item.get("ticker") or "")
        user_prompt = (
            f"待筛标的：${ticker}（{item.get('name') or ''}）\n"
            f"初步市场识别：{item.get('market') or '未知'}（{item.get('exchange') or ''}）\n"
            f"方向：{item.get('side') or 'long'}\n"
            f"idea 日期：{item.get('idea_date') or '未知'}\n\n"
            f"--- VIC 原文 ---\n{raw_text}"
        )

        # Prefer fast local Magpie HTTP route first; fall back to writeback profile once on error
        candidates: list[dict[str, Any]] = []
        magpie_prof = self.store.get_profile_by_id("builtin-magpie")
        if magpie_prof is not None:
            candidates.append(magpie_prof)
        wb_prof = self.store.resolve_llm_profile("writeback")
        if not candidates or wb_prof.get("id") != candidates[0].get("id"):
            candidates.append(wb_prof)

        last_exc: Exception | None = None
        for prof in candidates:
            model_label = f"{prof.get('name') or prof.get('protocol')}:{prof.get('model') or ''}"
            try:
                raw_reply = await complete_llm_prompt(
                    self.settings,
                    prof,
                    system_instruction=_SCREEN_SYSTEM_PROMPT,
                    prompt=user_prompt,
                    title=f"VIC 快筛 · {ticker}",
                    temperature=0.2,
                    max_tokens=2048,
                )
                parsed = extract_json_from_llm(raw_reply)
                if not isinstance(parsed, dict):
                    raise ValueError("模型未返回 JSON 对象")
                return parsed, model_label
            except Exception as exc:
                last_exc = exc
                continue
        assert last_exc is not None
        raise last_exc

    async def _run_job(self, job_id: str, targets: list[dict[str, Any]]) -> None:
        job = self._jobs[job_id]
        sem = asyncio.Semaphore(_MAX_CONCURRENCY)

        async def _worker(item: dict[str, Any]) -> None:
            iid = item["id"]
            ticker = item["ticker"]
            async with sem:
                job["current_id"] = iid
                job["current_ticker"] = ticker
                try:
                    raw_text = _read_idea_text(self.settings, item)
                    parsed_raw, model_label = await self._call_llm_for_item(item, raw_text)
                    clean = _normalize_screen_result(item, parsed_raw)
                    self.store.save_vic_ai_screen(iid, clean, model_label=model_label)
                    job["completed"] += 1
                    job["results"].append(
                        {
                            "idea_id": iid,
                            "ticker": ticker,
                            "verdict": clean["verdict"],
                            "suggested_priority": clean["suggested_priority"],
                            "company_cn": clean["company_cn"],
                        }
                    )
                except Exception as exc:
                    job["failed"] += 1
                    job["errors"].append(
                        {
                            "idea_id": iid,
                            "ticker": ticker,
                            "error": str(exc)[:240],
                        }
                    )
                finally:
                    self._active_ids.discard(iid)

        try:
            await asyncio.gather(*(_worker(it) for it in targets))
            job["current_id"] = ""
            job["current_ticker"] = ""
            job["status"] = "done" if (job["completed"] > 0 or job["failed"] == 0) else "error"
            job["message"] = f"完成 {job['completed']}/{job['total']} 篇" + (
                f"（失败 {job['failed']} 篇）" if job["failed"] else ""
            )
            job["finished_at"] = _now_iso()
        finally:
            for t in targets:
                self._active_ids.discard(t["id"])
