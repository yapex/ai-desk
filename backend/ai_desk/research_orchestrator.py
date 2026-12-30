"""Orchestrator for user-confirmed investment research runs (GeminiDock 3-ring & isolated Pi Agent)."""

from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Awaitable, Callable

import httpx

from .config import Settings, resolve_geminidock_archive_dir
from .db import DeskStore, utc_now_iso
from .desk_logger import (
    MonotonicTimer,
    append_runs_index,
    append_step_log,
    child_trace_env,
    emit_run_event,
    list_step_logs,
    read_run_events as _read_run_events_file,
    read_step_log as _read_step_log_file,
    run_events_path,
    runs_index_path,
    step_log_path,
)
from .desk_radar import read_archive_reports, read_current_skill_versions
from .gemini_dock_bridge import (
    cancel_gemini_dock_job,
    enqueue_invest_workup_job,
    get_gemini_dock_job,
)
from .intent_router import recommend_engine_for_steps
from .ir_materials_qa import normalize_symbol_to_canonical
from .pi_auth import ensure_pi_route_ready
from .pi_invest_agent import (
    STEP_REPORT_FILENAME,
    STEP_SKILL_MAP,
    _read_stdout_line,
    _terminate_proc,
    run_l0_report_gate,
    run_pi_json_turn,
)

STEP_LABELS: dict[str, str] = {
    "prep": "数据备料与原件",
    "3r": "3R 框架与估值",
    "risk": "财报排雷（v2.0）",
    "teardown": "财报拆解（v4.0）",
    "l2_blind": "L2 独立盲审",
    "auto_notify": "完成后通知与待审入库",
}

EXEC_ORDER = ("prep", "3r", "risk", "teardown", "l2_blind", "auto_notify")


def _build_prep_cli_args(
    symbol: str,
    bundle_out: Path,
    *,
    steps: list[str],
    period: str,
) -> list[str]:
    analysis_steps = [s for s in steps if s in ("3r", "risk", "teardown")]
    if analysis_steps == ["teardown"]:
        target = "teardown"
        latest_only = True
    elif analysis_steps == ["risk"]:
        target = "risk-scan"
        latest_only = False
    elif analysis_steps == ["3r"]:
        target = "3r"
        latest_only = False
    else:
        target = "all"
        latest_only = False

    args = ["prepare", symbol, "--target", target, "--out", str(bundle_out)]
    if latest_only:
        args.append("--latest-only")
    clean_period = (period or "").strip()
    if clean_period and clean_period not in ("最新一期", "latest"):
        args.extend(["--period", clean_period])
    return args


class ResearchOrchestrator:
    """Starts, polls, cancels, and inspects confirmed research runs without losing state."""

    def __init__(
        self,
        settings: Settings,
        store: DeskStore,
        *,
        gd_transport: httpx.AsyncBaseTransport | None = None,
        gd_poll_interval_sec: float = 2.0,
        prep_timeout_sec: float = 600.0,
        prep_runner_fn: Callable[[dict[str, Any]], Awaitable[dict[str, Any]]] | None = None,
        pi_runner_fn: Callable[..., Awaitable[dict[str, Any]]] | None = None,
        l0_gate_fn: Callable[[Settings, str, Path], Awaitable[dict[str, Any]]] | None = None,
        pi_auth_check_runner: Callable[[str, str], Awaitable[tuple[int, str, str]]] | None = None,
    ) -> None:
        self._settings = settings
        self._store = store
        self._gd_transport = gd_transport
        self._gd_poll_interval_sec = gd_poll_interval_sec
        self._prep_timeout_sec = float(prep_timeout_sec)
        self._prep_runner_fn = prep_runner_fn
        self._pi_runner_fn = pi_runner_fn
        self._l0_gate_fn = l0_gate_fn
        self._pi_auth_check_runner = pi_auth_check_runner
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._cancel_events: dict[str, asyncio.Event] = {}

    def _trace_env(self, run_id: str, work_dir: Path, base_env: dict[str, str] | None = None) -> dict[str, str]:
        return child_trace_env(
            run_id,
            run_events_path(work_dir),
            runs_index_path(self._settings.data_dir),
            base_env=base_env,
        )

    def _emit_ev(
        self,
        work_dir: Path,
        run_id: str,
        event: str,
        *,
        level: str = "INFO",
        status: str = "ok",
        reason_code: str = "",
        duration_ms: float | None = None,
        symbol: str = "",
        period: str = "",
        metrics: dict[str, Any] | None = None,
        detail: dict[str, Any] | None = None,
        component: str = "research_orchestrator",
    ) -> None:
        emit_run_event(
            run_events_path(work_dir),
            run_id=run_id,
            layer="orchestrator",
            component=component,
            event=event,
            level=level,
            status=status,
            reason_code=reason_code,
            duration_ms=duration_ms,
            symbol=symbol,
            period=period,
            metrics=metrics,
            detail=detail,
        )

    def reconcile_interrupted_runs(self) -> int:
        """Mark stale `running` runs/steps left by a crash or restart as `error`."""
        now = utc_now_iso()
        reconciled = 0
        for run in self._store.list_research_runs(limit=100):
            if str(run.get("status") or "") != "running":
                continue
            rid = str(run["id"])
            for st in run.get("step_records") or []:
                if st.get("status") == "running":
                    prev_tail = str(st.get("log_tail") or "").strip()
                    note = "服务重启中断，任务已自动收口"
                    merged = (prev_tail + "\n" + note if prev_tail else note)[-2000:]
                    self._store.upsert_research_step(
                        run_id=rid,
                        step_key=str(st["step_key"]),
                        label=str(st.get("label") or STEP_LABELS.get(str(st["step_key"]), st["step_key"])),
                        status="error",
                        log_tail=merged,
                        finished_at=now,
                    )
            self._store.update_research_run(
                rid,
                status="error",
                current_step="interrupted",
                error="服务重启中断，可重新发起或查看已有报告",
                finished_at=now,
            )
            raw_wd = str(run.get("work_dir") or "").strip()
            if raw_wd:
                wd = Path(raw_wd)
                if wd.is_dir():
                    ep = run_events_path(wd)
                    emit_run_event(
                        ep,
                        run_id=rid,
                        layer="orchestrator",
                        component="research_orchestrator",
                        event="run.interrupted",
                        level="WARN",
                        status="interrupted",
                        reason_code="RUN_INTERRUPTED",
                        symbol=str(run.get("symbol") or ""),
                        period=str(run.get("period") or ""),
                        detail={"message": "服务重启中断，任务已自动收口"},
                    )
                    append_runs_index(
                        self._settings.data_dir,
                        run_id=rid,
                        symbol=str(run.get("symbol") or ""),
                        period=str(run.get("period") or ""),
                        engine=str(run.get("engine") or ""),
                        status="interrupted",
                        duration_ms=None,
                        events_path=ep,
                        archive_dir=str(run.get("archive_dir") or ""),
                    )
            reconciled += 1
        return reconciled

    async def start_run(
        self,
        *,
        symbol: str,
        company_name: str = "",
        period: str = "",
        user_prompt: str = "",
        intent_kind: str = "broad",
        steps: list[str],
        engine_override: str | None = None,
        allow_fallback: bool = False,
        workup_options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        norm = normalize_symbol_to_canonical(symbol)
        canonical_code = norm[0] if norm else ""
        cli_sym = norm[1] if norm else symbol.strip()
        market = norm[2] if norm else ""
        clean_steps = [s for s in steps if s in STEP_LABELS]
        if not clean_steps:
            raise ValueError("至少需要勾选一个流程步骤。")

        opts = dict(workup_options or {})
        clean_as_of = str(opts.get("as_of") or "").strip()
        if clean_as_of and not re.match(r"^20\d{2}-\d{2}-\d{2}$", clean_as_of):
            raise ValueError(f"非法 as_of 日期格式 {clean_as_of!r}，须为 YYYY-MM-DD")
        opts["as_of"] = clean_as_of
        isolated = bool(clean_as_of) or bool(opts.get("no_prior_context"))
        opts["no_prior_context"] = isolated
        is_dry_run = bool(opts.get("dry_run"))
        opts["dry_run"] = is_dry_run
        skip_tracking = isolated or is_dry_run

        rec_engine, _ = recommend_engine_for_steps(clean_steps, settings=self._settings, store=self._store)
        eff_engine = engine_override if engine_override in ("hybrid", "geminidock", "pi") else rec_engine
        if not self._settings.gemini_dock_enabled and eff_engine in ("hybrid", "geminidock"):
            eff_engine = "pi"
        if is_dry_run and eff_engine == "pi":
            raise ValueError("Pi 引擎暂不支持 dry_run 模式，请指定 engine='geminidock' 或 'hybrid'（并启用 GeminiDock）。")

        # Pre-flight Google OAuth check when Pi runs (standalone pi, or hybrid prep/l2_blind)
        if eff_engine == "pi" or (eff_engine == "hybrid" and ("prep" in clean_steps or "l2_blind" in clean_steps)):
            await ensure_pi_route_ready(
                self._settings,
                self._store,
                allow_fallback=allow_fallback,
                check_runner_fn=self._pi_auth_check_runner,
            )

        run_id = f"run-{uuid.uuid4().hex[:10]}"
        work_dir = self._settings.research_runs_dir / run_id
        work_dir.mkdir(parents=True, exist_ok=True)
        run = self._store.create_research_run(
            run_id=run_id,
            symbol=cli_sym,
            canonical_code=canonical_code,
            company_name=(company_name or cli_sym).strip(),
            period=(period or "").strip(),
            user_prompt=(user_prompt or "").strip(),
            intent_kind=intent_kind,
            steps=clean_steps,
            engine=eff_engine,
            status="running",
            work_dir=str(work_dir),
        )
        for sk in EXEC_ORDER:
            if sk in clean_steps:
                self._store.upsert_research_step(
                    run_id=run_id,
                    step_key=sk,
                    label=STEP_LABELS[sk],
                    status="pending",
                )

        if isolated or is_dry_run:
            init_l0: dict[str, Any] = {}
            if isolated:
                init_l0["isolated"] = True
            if clean_as_of:
                init_l0["as_of"] = clean_as_of
            if is_dry_run:
                init_l0["dry_run"] = True
            self._store.update_research_run(run_id, l0_summary=init_l0)

        if canonical_code and not skip_tracking and hasattr(self._store, "upsert_tracked_company"):
            try:
                self._store.upsert_tracked_company(
                    canonical_code=canonical_code,
                    symbol=cli_sym,
                    name=(company_name or cli_sym).strip(),
                    market=market,
                    source="auto_research",
                )
            except Exception:
                pass

        ev = asyncio.Event()
        self._cancel_events[run_id] = ev
        task = asyncio.create_task(
            self._execute_run(
                run_id,
                cli_sym,
                canonical_code,
                run["company_name"],
                run["period"],
                user_prompt,
                clean_steps,
                eff_engine,
                work_dir,
                allow_fallback,
                ev,
                opts,
            )
        )
        self._tasks[run_id] = task
        return self._store.get_research_run(run_id) or run

    async def _execute_run(
        self,
        run_id: str,
        symbol: str,
        canonical_code: str,
        company_name: str,
        period: str,
        user_prompt: str,
        steps: list[str],
        engine: str,
        work_dir: Path,
        allow_fallback: bool,
        cancel_ev: asyncio.Event,
        workup_options: dict[str, Any] | None = None,
    ) -> None:
        opts = dict(workup_options or {})
        timer = MonotonicTimer()
        terminal_emitted = False
        self._emit_ev(
            work_dir,
            run_id,
            "run.start",
            symbol=symbol,
            period=period,
            detail={"engine": engine, "steps": list(steps), "company_name": company_name},
        )
        try:
            if engine == "hybrid":
                await self._execute_hybrid_pipeline(
                    run_id, symbol, canonical_code, company_name, period, user_prompt, steps, work_dir, allow_fallback, cancel_ev, opts
                )
            elif engine == "geminidock":
                await self._execute_geminidock(run_id, symbol, company_name, period, user_prompt, steps, work_dir, cancel_ev, opts)
            else:
                await self._execute_pi_pipeline(
                    run_id, symbol, canonical_code, company_name, period, user_prompt, steps, work_dir, allow_fallback, cancel_ev, opts
                )
        except asyncio.CancelledError:
            now = utc_now_iso()
            cur = self._store.get_research_run(run_id)
            if cur is not None:
                for st in cur.get("step_records") or []:
                    if st.get("status") == "running":
                        self._store.upsert_research_step(
                            run_id=run_id,
                            step_key=str(st["step_key"]),
                            label=str(st.get("label") or STEP_LABELS.get(str(st["step_key"]), st["step_key"])),
                            status="cancelled",
                            log_tail=str(st.get("log_tail") or "已取消")[-2000:],
                            finished_at=now,
                        )
            self._store.update_research_run(run_id, status="cancelled", finished_at=now, error="已取消")
            self._emit_ev(
                work_dir,
                run_id,
                "run.cancelled",
                level="WARN",
                status="cancelled",
                reason_code="RUN_CANCELLED",
                duration_ms=timer.elapsed_ms(),
                symbol=symbol,
                period=period,
            )
            terminal_emitted = True
            raise
        except Exception as exc:
            now = utc_now_iso()
            err_msg = str(exc)[:400]
            cur = self._store.get_research_run(run_id)
            if cur is not None:
                for st in cur.get("step_records") or []:
                    if st.get("status") == "running":
                        prev_tail = str(st.get("log_tail") or "").strip()
                        merged = (prev_tail + "\n" + str(exc) if prev_tail else str(exc))[-2000:]
                        self._store.upsert_research_step(
                            run_id=run_id,
                            step_key=str(st["step_key"]),
                            label=str(st.get("label") or STEP_LABELS.get(str(st["step_key"]), st["step_key"])),
                            status="error",
                            log_tail=merged,
                            finished_at=now,
                        )
            self._store.update_research_run(
                run_id,
                status="error",
                finished_at=now,
                error=err_msg,
            )
            self._emit_ev(
                work_dir,
                run_id,
                "run.error",
                level="ERROR",
                status="error",
                reason_code="UNHANDLED_EXCEPTION",
                duration_ms=timer.elapsed_ms(),
                symbol=symbol,
                period=period,
                detail={"exc_type": type(exc).__name__, "exc": err_msg},
            )
            terminal_emitted = True
        finally:
            cur_fin = self._store.get_research_run(run_id) or {}
            fin_status = str(cur_fin.get("status") or "unknown")
            if not terminal_emitted:
                ev_lvl = "ERROR" if fin_status == "error" else ("WARN" if fin_status == "cancelled" else "INFO")
                ev_rc = "RUN_CANCELLED" if fin_status == "cancelled" else ""
                self._emit_ev(
                    work_dir,
                    run_id,
                    "run.end",
                    level=ev_lvl,
                    status=fin_status,
                    reason_code=ev_rc,
                    duration_ms=timer.elapsed_ms(),
                    symbol=symbol,
                    period=period,
                    detail={"error": str(cur_fin.get("error") or "")} if cur_fin.get("error") else {},
                )
            append_runs_index(
                self._settings.data_dir,
                run_id=run_id,
                symbol=symbol,
                period=period,
                engine=engine,
                status=fin_status,
                duration_ms=timer.elapsed_ms(),
                events_path=run_events_path(work_dir),
                archive_dir=str(cur_fin.get("archive_dir") or ""),
            )
            self._tasks.pop(run_id, None)
            self._cancel_events.pop(run_id, None)

    async def _execute_geminidock(
        self,
        run_id: str,
        symbol: str,
        company_name: str,
        period: str,
        focus: str,
        steps: list[str],
        work_dir: Path,
        cancel_ev: asyncio.Event,
        workup_options: dict[str, Any] | None = None,
    ) -> None:
        opts = dict(workup_options or {})
        clean_as_of = str(opts.get("as_of") or "").strip()
        isolated = bool(clean_as_of) or bool(opts.get("no_prior_context"))
        is_dry_run = bool(opts.get("dry_run"))
        ring_map = {"3r": "3r", "risk": "risk-scan", "teardown": "teardown"}
        gd_rings = [ring_map[sk] for sk in ("3r", "risk", "teardown") if sk in steps]
        self._store.update_research_run(run_id, current_step="geminidock_queued")
        supplied_bundle = str(opts.get("bundle_path") or "").strip()
        enq = await enqueue_invest_workup_job(
            self._settings,
            symbol=symbol,
            company_name=company_name,
            period="" if period == "最新一期" else period,
            focus=focus,
            rings=gd_rings or None,
            bundle_path=supplied_bundle,
            manifest_path=str(opts.get("manifest_path") or "").strip(),
            ir_root=str(opts.get("ir_root") or "").strip(),
            db_root=str(opts.get("db_root") or "").strip(),
            peers=list(opts.get("peers") or []),
            case_id=str(opts.get("case_id") or "").strip(),
            as_of=clean_as_of,
            no_prior_context=bool(opts.get("no_prior_context")),
            rehearsal_prior=str(opts.get("rehearsal_prior") or "").strip(),
            work_data_root=str(opts.get("work_data_root") or "").strip(),
            archive_root=str(opts.get("archive_root") or "").strip(),
            export_audit_dir=str(opts.get("export_audit_dir") or "").strip(),
            prepare_materials=(not bool(supplied_bundle)),
            fast=True,
            dry_run=is_dry_run,
            submit_companion=False,
            transport=self._gd_transport,
        )
        gd_job_id = enq["job_id"]
        self._store.update_research_run(run_id, gd_job_id=gd_job_id, current_step="geminidock_running")
        for sk in EXEC_ORDER:
            if sk in steps:
                self._store.upsert_research_step(
                    run_id=run_id,
                    step_key=sk,
                    label=STEP_LABELS[sk],
                    status="running",
                    started_at=utc_now_iso(),
                )

        gd_timer = MonotonicTimer()
        self._emit_ev(
            work_dir,
            run_id,
            "step.start",
            symbol=symbol,
            period=period,
            detail={"step_key": "geminidock", "gd_job_id": gd_job_id, "rings": gd_rings},
        )
        last_poll_key: tuple[str, str] | None = None
        while True:
            if cancel_ev.is_set():
                try:
                    await cancel_gemini_dock_job(self._settings, gd_job_id, transport=self._gd_transport)
                except Exception:
                    pass
                self._emit_ev(
                    work_dir,
                    run_id,
                    "step.end",
                    level="WARN",
                    status="cancelled",
                    reason_code="RUN_CANCELLED",
                    duration_ms=gd_timer.elapsed_ms(),
                    symbol=symbol,
                    period=period,
                    detail={"step_key": "geminidock", "gd_job_id": gd_job_id},
                )
                self._store.update_research_run(run_id, status="cancelled", finished_at=utc_now_iso(), error="已取消")
                return

            info = await get_gemini_dock_job(self._settings, gd_job_id, transport=self._gd_transport)
            st = info["status"]
            stage = info.get("stage") or st
            poll_key = (str(st), str(stage))
            if poll_key != last_poll_key:
                last_poll_key = poll_key
                append_step_log(work_dir, "gd", f"[{utc_now_iso()}] status={st} stage={stage}")
                self._emit_ev(
                    work_dir,
                    run_id,
                    "gd.poll",
                    symbol=symbol,
                    period=period,
                    detail={"gd_job_id": gd_job_id, "status": st, "stage": stage},
                )
            self._store.update_research_run(run_id, current_step=f"geminidock:{stage}")
            if st == "done":
                res = info.get("result") or {}
                raw_arch = str(res.get("archive_dir") or "").strip()
                raw_export = str(opts.get("export_audit_dir") or "").strip()
                arch_dir = resolve_geminidock_archive_dir(self._settings, raw_export or raw_arch)
                l0_ok = bool(res.get("l0_passed", True))
                self._emit_ev(
                    work_dir,
                    run_id,
                    "step.end",
                    level="INFO" if l0_ok else "WARN",
                    status="ok",
                    reason_code="" if l0_ok else "GATE_FAIL",
                    duration_ms=gd_timer.elapsed_ms(),
                    symbol=symbol,
                    period=period,
                    detail={"step_key": "geminidock", "gd_job_id": gd_job_id, "l0_passed": l0_ok, "archive_dir": arch_dir},
                )
                now = utc_now_iso()
                for sk in EXEC_ORDER:
                    if sk in steps and sk != "auto_notify":
                        self._store.upsert_research_step(
                            run_id=run_id,
                            step_key=sk,
                            label=STEP_LABELS[sk],
                            status="done",
                            l0_passed=l0_ok,
                            finished_at=now,
                        )
                notify_res = (
                    self._run_auto_notify_step(run_id, company_name, period, l0_ok, arch_dir)
                    if "auto_notify" in steps
                    else None
                )
                skill_versions = read_current_skill_versions(self._settings)
                l0_sum: dict[str, Any] = {
                    "all_passed": l0_ok,
                    "engine": "geminidock",
                    "skill_versions": skill_versions,
                }
                if isolated:
                    l0_sum["isolated"] = True
                if clean_as_of:
                    l0_sum["as_of"] = clean_as_of
                if is_dry_run:
                    l0_sum["dry_run"] = True
                if res.get("audit_meta_path"):
                    l0_sum["audit_meta_path"] = resolve_geminidock_archive_dir(
                        self._settings, str(res.get("audit_meta_path"))
                    )
                if notify_res is not None:
                    l0_sum["notification"] = notify_res
                self._store.update_research_run(
                    run_id,
                    status="done",
                    current_step="done",
                    archive_dir=arch_dir,
                    l0_summary=l0_sum,
                    finished_at=now,
                )
                if not (isolated or is_dry_run):
                    self._auto_track_done_run(symbol, company_name, period, now)
                return
            if st in ("failed", "cancelled"):
                now = utc_now_iso()
                err = str(info.get("error") or ("任务已取消" if st == "cancelled" else "GeminiDock 执行失败"))
                self._emit_ev(
                    work_dir,
                    run_id,
                    "step.end",
                    level="WARN" if st == "cancelled" else "ERROR",
                    status=st,
                    reason_code="RUN_CANCELLED" if st == "cancelled" else "SUBPROCESS_FAILED",
                    duration_ms=gd_timer.elapsed_ms(),
                    symbol=symbol,
                    period=period,
                    detail={"step_key": "geminidock", "gd_job_id": gd_job_id, "error": err[:300]},
                )
                self._store.update_research_run(
                    run_id,
                    status="cancelled" if st == "cancelled" else "error",
                    current_step=st,
                    error=err[:400],
                    finished_at=now,
                )
                return
            await asyncio.sleep(max(0.01, float(self._gd_poll_interval_sec)))

    def _auto_track_done_run(self, symbol: str, company_name: str, period: str, finished_at: str) -> None:
        if not hasattr(self._store, "upsert_tracked_company"):
            return
        norm = normalize_symbol_to_canonical(symbol)
        code = norm[0] if norm else ""
        cli_sym = norm[1] if norm else (symbol or "").strip()
        mkt = norm[2] if norm else ""
        if not code:
            return
        try:
            self._store.upsert_tracked_company(
                canonical_code=code,
                symbol=cli_sym,
                name=(company_name or cli_sym).strip(),
                market=mkt,
                last_analyzed_period=(period or "").strip(),
                last_analyzed_at=finished_at,
                source="auto_research",
            )
        except Exception:
            pass

    def _run_auto_notify_step(
        self,
        run_id: str,
        company_name: str,
        period: str,
        l0_ok: bool,
        report_hint: str,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        status_label = "L0 全绿" if l0_ok else "L0 待核"
        summary = f"已完成 {company_name} {period or '最新一期'} 投研任务（{status_label}），可进入报告精读、追问与验收归档。"
        if report_hint:
            summary += f"\n输出：{report_hint}"
        notified_desktop = False
        if sys.platform == "darwin" and "PYTEST_CURRENT_TEST" not in os.environ:
            safe_title = "AI Desk 投研完成"
            safe_msg = f"{company_name} {period or '最新一期'}（{status_label}）已就绪".replace('"', "'").replace("\\", "")
            try:
                subprocess.run(
                    ["/usr/bin/osascript", "-e", f'display notification "{safe_msg}" with title "{safe_title}"'],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=3.0,
                    check=False,
                )
                notified_desktop = True
            except Exception:
                notified_desktop = False
        self._store.upsert_research_step(
            run_id=run_id,
            step_key="auto_notify",
            label=STEP_LABELS["auto_notify"],
            status="done",
            l0_passed=True,
            log_tail=summary[-2000:],
            finished_at=now,
        )
        return {"ok": True, "summary": summary, "desktop_notified": notified_desktop, "at": now}

    async def _run_pi_prep_step(
        self,
        run_id: str,
        symbol: str,
        canonical_code: str,
        company_name: str,
        work_dir: Path,
        *,
        steps: list[str],
        period: str,
        allow_fallback: bool,
        cancel_ev: asyncio.Event,
    ) -> dict[str, Any]:
        if self._prep_runner_fn is not None:
            return await self._prep_runner_fn(
                {
                    "symbol": symbol,
                    "work_dir": str(work_dir),
                    "steps": list(steps),
                    "period": period,
                }
            )

        bundle_out = work_dir / "bundle.json"
        manifest_out = work_dir / "bundle_manifest.json"
        cli_args = _build_prep_cli_args(symbol, bundle_out, steps=steps, period=period)
        prep_cmd_str = (
            f"{self._settings.uv_bin} run --project {self._settings.data_pipeline_dir} "
            f"python {self._settings.data_pipeline_dir / 'scripts' / 'data_pipeline.py'} "
            + " ".join(cli_args)
        )
        prompt = (
            f"你是两段式投研流水线的 Stage 1（数据准备专属 Agent）。目标：为「{company_name}」（`{symbol}`，`{period or '最新一期'}`）跑完 `data-pipeline`。\n"
            f"请执行以下标准命令完成材料准备与数据包生成：\n`{prep_cmd_str}`\n"
            f"环境变量：`IR_MATERIALS={self._settings.ir_materials_dir}`、`INVEST_DB_ROOT={self._settings.invest_db_dir}`。\n"
            f"验收标准：确认 `{bundle_out}` 存在且 `validation.passed` 为真（若有缺口先尝试补齐短公告或复核）。\n"
            "完成后立即停止并汇报结果 JSON 摘要。**严禁撰写 3R/排雷/拆解分析报告**（后续分析由 GeminiDock 接手）。"
        )
        trace_lines: list[str] = []
        last_flush = 0.0

        async def _on_trace(line: str) -> None:
            nonlocal last_flush
            if not line:
                return
            trace_lines.append(line)
            append_step_log(work_dir, "prep", line)
            now_m = time.monotonic()
            if now_m - last_flush >= 1.5:
                last_flush = now_m
                self._store.upsert_research_step(
                    run_id=run_id,
                    step_key="prep",
                    label=STEP_LABELS["prep"],
                    status="running",
                    log_tail="\n".join(trace_lines)[-2000:],
                )

        pi_cfg = (
            self._store.get_pi_agent_config()
            if hasattr(self._store, "get_pi_agent_config")
            else {}
        )
        eff_thinking = str(pi_cfg.get("thinking") or self._settings.pi_thinking)
        eff_skills = tuple(
            str(s).strip()
            for s in (pi_cfg.get("skills") or STEP_SKILL_MAP["prep"])
            if str(s).strip()
        )
        prep_skills = tuple(dict.fromkeys((*STEP_SKILL_MAP["prep"], *eff_skills))) if "data-pipeline" in eff_skills else STEP_SKILL_MAP["prep"]
        eff_allow_fb = bool(allow_fallback or pi_cfg.get("auto_fallback", False))
        if self._pi_runner_fn is not None:
            pi_res = await self._pi_runner_fn(
                step_key="prep",
                symbol=symbol,
                prompt=prompt,
                work_dir=work_dir,
                report_file=bundle_out,
                allow_fallback=eff_allow_fb,
                cancel_event=cancel_ev,
                thinking=eff_thinking,
            )
        else:
            pi_res = await run_pi_json_turn(
                self._settings,
                prompt=prompt,
                cwd=work_dir,
                store=self._store,
                skills=prep_skills,
                thinking=eff_thinking,
                allow_fallback=eff_allow_fb,
                heartbeat_timeout_sec=float(pi_cfg.get("heartbeat_timeout_sec") or self._settings.pi_heartbeat_timeout_sec),
                on_tool_trace=_on_trace,
                cancel_event=cancel_ev,
                check_runner_fn=self._pi_auth_check_runner,
                extra_env=self._trace_env(run_id, work_dir),
            )
        if pi_res.get("auth_error"):
            self._emit_ev(
                work_dir,
                run_id,
                "pi.auth_error",
                level="ERROR",
                status="error",
                reason_code="PI_AUTH_ERROR",
                symbol=symbol,
                period=period,
                detail={"step_key": "prep", "error": str(pi_res.get("error") or "")[:300]},
            )
        if pi_res.get("cancelled"):
            return {
                "ok": False,
                "cancelled": True,
                "bundle_path": "",
                "manifest_path": "",
                "log_tail": "\n".join(trace_lines)[-2000:],
                "error": "已取消",
            }
        self._store.update_research_run(run_id, pi_session_id=str(pi_res.get("session_id") or ""))
        if bundle_out.is_file():
            return {
                "ok": True,
                "cancelled": False,
                "bundle_path": str(bundle_out),
                "manifest_path": str(manifest_out) if manifest_out.is_file() else "",
                "log_tail": (
                    "\n".join(pi_res.get("tool_traces") or trace_lines)
                    + ("\n" + str(pi_res.get("reply") or "")[:400] if pi_res.get("reply") else "")
                ).strip()[-2000:],
                "error": "",
            }
        # Deterministic single fallback if Pi finished without creating bundle.json
        fb = await self._run_prep_step(
            run_id,
            symbol,
            work_dir,
            steps=steps,
            period=period,
            cancel_ev=cancel_ev,
        )
        if fb.get("ok") and manifest_out.is_file():
            fb["manifest_path"] = str(manifest_out)
        return fb

    async def _execute_hybrid_pipeline(
        self,
        run_id: str,
        symbol: str,
        canonical_code: str,
        company_name: str,
        period: str,
        user_prompt: str,
        steps: list[str],
        work_dir: Path,
        allow_fallback: bool,
        cancel_ev: asyncio.Event,
        workup_options: dict[str, Any] | None = None,
    ) -> None:
        opts = dict(workup_options or {})
        clean_as_of = str(opts.get("as_of") or "").strip()
        isolated = bool(clean_as_of) or bool(opts.get("no_prior_context"))
        is_dry_run = bool(opts.get("dry_run"))
        bundle_path = str(opts.get("bundle_path") or "").strip()
        manifest_path = str(opts.get("manifest_path") or "").strip()
        archive_dir = str(work_dir)
        l0_ok = True
        l0_results: dict[str, Any] = {}
        skill_versions = read_current_skill_versions(self._settings)

        # Stage 1: Pi Agent (Helium xhigh) prepares data-pipeline materials & bundle.json
        if "prep" in steps:
            if cancel_ev.is_set():
                self._store.upsert_research_step(run_id=run_id, step_key="prep", label=STEP_LABELS["prep"], status="cancelled", finished_at=utc_now_iso())
                self._store.update_research_run(run_id, status="cancelled", finished_at=utc_now_iso(), error="已取消")
                return
            self._store.update_research_run(run_id, current_step="prep:pi_helium_xhigh")
            self._store.upsert_research_step(
                run_id=run_id,
                step_key="prep",
                label=STEP_LABELS["prep"],
                status="running",
                started_at=utc_now_iso(),
            )
            prep_timer = MonotonicTimer()
            self._emit_ev(work_dir, run_id, "step.start", symbol=symbol, period=period, detail={"step_key": "prep", "mode": "pi"})
            prep = await self._run_pi_prep_step(
                run_id,
                symbol,
                canonical_code,
                company_name,
                work_dir,
                steps=steps,
                period=period,
                allow_fallback=allow_fallback,
                cancel_ev=cancel_ev,
            )
            if prep.get("cancelled"):
                self._emit_ev(
                    work_dir,
                    run_id,
                    "step.end",
                    level="WARN",
                    status="cancelled",
                    reason_code="RUN_CANCELLED",
                    duration_ms=prep_timer.elapsed_ms(),
                    symbol=symbol,
                    period=period,
                    detail={"step_key": "prep"},
                )
                self._store.upsert_research_step(
                    run_id=run_id,
                    step_key="prep",
                    label=STEP_LABELS["prep"],
                    status="cancelled",
                    log_tail=str(prep.get("log_tail") or "已取消")[-2000:],
                    finished_at=utc_now_iso(),
                )
                self._store.update_research_run(run_id, status="cancelled", finished_at=utc_now_iso(), error="已取消")
                return
            if not prep.get("ok"):
                err = str(prep.get("error") or "Pi 数据备料失败")
                self._emit_ev(
                    work_dir,
                    run_id,
                    "step.end",
                    level="ERROR",
                    status="error",
                    reason_code="SUBPROCESS_FAILED",
                    duration_ms=prep_timer.elapsed_ms(),
                    symbol=symbol,
                    period=period,
                    detail={"step_key": "prep", "error": err[:300]},
                )
                self._store.upsert_research_step(
                    run_id=run_id,
                    step_key="prep",
                    label=STEP_LABELS["prep"],
                    status="error",
                    log_tail=str(prep.get("log_tail") or err)[-2000:],
                    finished_at=utc_now_iso(),
                )
                self._store.update_research_run(run_id, status="error", error=err, finished_at=utc_now_iso())
                return
            bundle_path = str(prep.get("bundle_path") or "")
            manifest_path = str(prep.get("manifest_path") or "")
            self._emit_ev(
                work_dir,
                run_id,
                "step.end",
                duration_ms=prep_timer.elapsed_ms(),
                symbol=symbol,
                period=period,
                detail={"step_key": "prep", "bundle_path": bundle_path},
            )
            self._store.upsert_research_step(
                run_id=run_id,
                step_key="prep",
                label=STEP_LABELS["prep"],
                status="done",
                report_path=bundle_path,
                l0_passed=True,
                log_tail=str(prep.get("log_tail") or "备料完成")[-2000:],
                finished_at=utc_now_iso(),
            )

        # Stage 2: GeminiDock executes requested analysis ring(s) reusing bundle.json
        ring_map = {"3r": "3r", "risk": "risk-scan", "teardown": "teardown"}
        analysis_steps = [sk for sk in ("3r", "risk", "teardown") if sk in steps]
        gd_rings = [ring_map[sk] for sk in analysis_steps]
        if gd_rings:
            if cancel_ev.is_set():
                self._store.update_research_run(run_id, status="cancelled", finished_at=utc_now_iso(), error="已取消")
                return
            gd_started = time.monotonic()
            self._store.update_research_run(run_id, current_step="geminidock_queued")
            enq = await enqueue_invest_workup_job(
                self._settings,
                symbol=symbol,
                company_name=company_name,
                period="" if period == "最新一期" else period,
                focus=user_prompt,
                rings=gd_rings,
                bundle_path=bundle_path,
                manifest_path=manifest_path,
                ir_root=str(opts.get("ir_root") or "").strip(),
                db_root=str(opts.get("db_root") or "").strip(),
                peers=list(opts.get("peers") or []),
                case_id=str(opts.get("case_id") or "").strip(),
                as_of=str(opts.get("as_of") or "").strip(),
                no_prior_context=bool(opts.get("no_prior_context")),
                rehearsal_prior=str(opts.get("rehearsal_prior") or "").strip(),
                work_data_root=str(opts.get("work_data_root") or "").strip(),
                archive_root=str(opts.get("archive_root") or "").strip(),
                export_audit_dir=str(opts.get("export_audit_dir") or "").strip(),
                prepare_materials=(not bool(bundle_path)),
                fast=True,
                dry_run=is_dry_run,
                submit_companion=False,
                transport=self._gd_transport,
            )
            gd_job_id = enq["job_id"]
            self._store.update_research_run(run_id, gd_job_id=gd_job_id, current_step="geminidock_running")
            for sk in analysis_steps:
                self._store.upsert_research_step(
                    run_id=run_id,
                    step_key=sk,
                    label=STEP_LABELS[sk],
                    status="running",
                    started_at=utc_now_iso(),
                )
            gd_timer = MonotonicTimer()
            self._emit_ev(
                work_dir,
                run_id,
                "step.start",
                symbol=symbol,
                period=period,
                detail={"step_key": "geminidock", "gd_job_id": gd_job_id, "rings": gd_rings},
            )
            last_poll_key: tuple[str, str] | None = None
            while True:
                if cancel_ev.is_set():
                    try:
                        await cancel_gemini_dock_job(self._settings, gd_job_id, transport=self._gd_transport)
                    except Exception:
                        pass
                    self._emit_ev(
                        work_dir,
                        run_id,
                        "step.end",
                        level="WARN",
                        status="cancelled",
                        reason_code="RUN_CANCELLED",
                        duration_ms=gd_timer.elapsed_ms(),
                        symbol=symbol,
                        period=period,
                        detail={"step_key": "geminidock", "gd_job_id": gd_job_id},
                    )
                    now = utc_now_iso()
                    for sk in analysis_steps:
                        self._store.upsert_research_step(
                            run_id=run_id, step_key=sk, label=STEP_LABELS[sk], status="cancelled", finished_at=now
                        )
                    self._store.update_research_run(run_id, status="cancelled", finished_at=now, error="已取消")
                    return
                info = await get_gemini_dock_job(self._settings, gd_job_id, transport=self._gd_transport)
                st = info["status"]
                stage = info.get("stage") or st
                poll_key = (str(st), str(stage))
                if poll_key != last_poll_key:
                    last_poll_key = poll_key
                    append_step_log(work_dir, "gd", f"[{utc_now_iso()}] status={st} stage={stage}")
                    self._emit_ev(
                        work_dir,
                        run_id,
                        "gd.poll",
                        symbol=symbol,
                        period=period,
                        detail={"gd_job_id": gd_job_id, "status": st, "stage": stage},
                    )
                elapsed_s = int(time.monotonic() - gd_started)
                self._store.update_research_run(run_id, current_step=f"geminidock:{stage}")
                if st == "done":
                    res = info.get("result") or {}
                    raw_arch = str(res.get("archive_dir") or "").strip()
                    archive_dir = resolve_geminidock_archive_dir(self._settings, raw_arch) if raw_arch else str(work_dir)
                    l0_ok = bool(res.get("l0_passed", True))
                    self._emit_ev(
                        work_dir,
                        run_id,
                        "step.end",
                        level="INFO" if l0_ok else "WARN",
                        status="ok",
                        reason_code="" if l0_ok else "GATE_FAIL",
                        duration_ms=gd_timer.elapsed_ms(),
                        symbol=symbol,
                        period=period,
                        detail={"step_key": "geminidock", "gd_job_id": gd_job_id, "l0_passed": l0_ok, "archive_dir": archive_dir},
                    )
                    now = utc_now_iso()
                    for sk in analysis_steps:
                        self._store.upsert_research_step(
                            run_id=run_id,
                            step_key=sk,
                            label=STEP_LABELS[sk],
                            status="done",
                            l0_passed=l0_ok,
                            log_tail=f"GeminiDock 完成（{elapsed_s}s）",
                            finished_at=now,
                        )
                    l0_results["geminidock"] = {"passed": l0_ok, "rings": gd_rings, "gd_job_id": gd_job_id}
                    break
                if st in ("failed", "cancelled"):
                    now = utc_now_iso()
                    err = str(info.get("error") or ("任务已取消" if st == "cancelled" else "GeminiDock 执行失败"))
                    final_st = "cancelled" if st == "cancelled" else "error"
                    self._emit_ev(
                        work_dir,
                        run_id,
                        "step.end",
                        level="WARN" if final_st == "cancelled" else "ERROR",
                        status=final_st,
                        reason_code="RUN_CANCELLED" if final_st == "cancelled" else "SUBPROCESS_FAILED",
                        duration_ms=gd_timer.elapsed_ms(),
                        symbol=symbol,
                        period=period,
                        detail={"step_key": "geminidock", "gd_job_id": gd_job_id, "error": err[:300]},
                    )
                    for sk in analysis_steps:
                        self._store.upsert_research_step(
                            run_id=run_id, step_key=sk, label=STEP_LABELS[sk], status=final_st, log_tail=err[:2000], finished_at=now
                        )
                    self._store.update_research_run(run_id, status=final_st, current_step=st, error=err[:400], finished_at=now)
                    return
                for sk in analysis_steps:
                    self._store.upsert_research_step(
                        run_id=run_id,
                        step_key=sk,
                        label=STEP_LABELS[sk],
                        status="running",
                        log_tail=f"GeminiDock {stage}（已运行 {elapsed_s}s）",
                    )
                await asyncio.sleep(max(0.01, float(self._gd_poll_interval_sec)))

        # Optional L2 blind review via Pi
        if "l2_blind" in steps and not cancel_ev.is_set():
            sk = "l2_blind"
            report_file = work_dir / STEP_REPORT_FILENAME[sk]
            self._store.update_research_run(run_id, current_step=sk)
            self._store.upsert_research_step(run_id=run_id, step_key=sk, label=STEP_LABELS[sk], status="running", started_at=utc_now_iso())
            prompt = f"请对 {company_name}（{symbol} {period or '最新一期'}）在 {archive_dir} 中的报告做 L2 独立盲审，输出写入 {report_file}。"
            if self._pi_runner_fn is not None:
                res = await self._pi_runner_fn(
                    step_key=sk, symbol=symbol, prompt=prompt, work_dir=work_dir, report_file=report_file, allow_fallback=allow_fallback, cancel_event=cancel_ev
                )
            else:
                pi_cfg = (
                    self._store.get_pi_agent_config()
                    if hasattr(self._store, "get_pi_agent_config")
                    else {}
                )
                res = await run_pi_json_turn(
                    self._settings,
                    prompt=prompt,
                    cwd=work_dir,
                    store=self._store,
                    skills=STEP_SKILL_MAP[sk],
                    thinking=str(pi_cfg.get("thinking") or self._settings.pi_thinking),
                    allow_fallback=bool(allow_fallback or pi_cfg.get("auto_fallback", False)),
                    heartbeat_timeout_sec=float(pi_cfg.get("heartbeat_timeout_sec") or self._settings.pi_heartbeat_timeout_sec),
                    cancel_event=cancel_ev,
                    check_runner_fn=self._pi_auth_check_runner,
                    extra_env=self._trace_env(run_id, work_dir),
                )
            if res.get("auth_error"):
                self._emit_ev(
                    work_dir,
                    run_id,
                    "pi.auth_error",
                    level="ERROR",
                    status="error",
                    reason_code="PI_AUTH_ERROR",
                    symbol=symbol,
                    period=period,
                    detail={"step_key": sk, "error": str(res.get("error") or "")[:300]},
                )
            if res.get("ok"):
                if not report_file.is_file() and res.get("reply"):
                    report_file.write_text(str(res["reply"]), encoding="utf-8")
                self._store.upsert_research_step(
                    run_id=run_id, step_key=sk, label=STEP_LABELS[sk], status="done", report_path=str(report_file), l0_passed=True, finished_at=utc_now_iso()
                )
            else:
                err = str(res.get("error") or "L2 盲审失败")
                self._store.upsert_research_step(
                    run_id=run_id, step_key=sk, label=STEP_LABELS[sk], status="error", log_tail=err, finished_at=utc_now_iso()
                )

        notify_res = (
            self._run_auto_notify_step(run_id, company_name, period, l0_ok, archive_dir)
            if "auto_notify" in steps
            else None
        )
        l0_sum: dict[str, Any] = {
            "all_passed": l0_ok,
            "engine": "hybrid",
            "rings": gd_rings,
            "steps": l0_results,
            "skill_versions": skill_versions,
        }
        if isolated:
            l0_sum["isolated"] = True
        if clean_as_of:
            l0_sum["as_of"] = clean_as_of
        if is_dry_run:
            l0_sum["dry_run"] = True
        if notify_res is not None:
            l0_sum["notification"] = notify_res
        if not (isolated or is_dry_run):
            self._auto_track_done_run(symbol, company_name, period, utc_now_iso())
        self._store.update_research_run(
            run_id,
            status="done",
            current_step="done",
            archive_dir=archive_dir,
            l0_summary=l0_sum,
            finished_at=utc_now_iso(),
        )

    async def _run_prep_step(
        self,
        run_id: str,
        symbol: str,
        work_dir: Path,
        *,
        steps: list[str],
        period: str,
        cancel_ev: asyncio.Event,
    ) -> dict[str, Any]:
        if self._prep_runner_fn is not None:
            return await self._prep_runner_fn(
                {
                    "symbol": symbol,
                    "work_dir": str(work_dir),
                    "steps": list(steps),
                    "period": period,
                }
            )

        script = self._settings.data_pipeline_dir / "scripts" / "data_pipeline.py"
        if not script.is_file():
            return {"ok": False, "cancelled": False, "error": f"未找到 data-pipeline 脚本：{script}"}
        env = self._trace_env(run_id, work_dir)
        env["IR_MATERIALS"] = str(self._settings.ir_materials_dir)
        env["INVEST_DB_ROOT"] = str(self._settings.invest_db_dir)
        env["PYTHONUNBUFFERED"] = "1"
        bundle_out = work_dir / "bundle.json"
        cli_args = _build_prep_cli_args(symbol, bundle_out, steps=steps, period=period)
        cmd = [
            self._settings.uv_bin,
            "run",
            "--project",
            str(self._settings.data_pipeline_dir),
            "python",
            str(script),
            *cli_args,
        ]
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(self._settings.data_pipeline_dir),
            env=env,
            start_new_session=True,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        started = time.monotonic()
        last_flush = 0.0
        log_buf = ""
        stdout_buf = bytearray()
        assert proc.stdout is not None
        try:
            while True:
                if cancel_ev.is_set():
                    await _terminate_proc(proc)
                    return {
                        "ok": False,
                        "cancelled": True,
                        "bundle_path": "",
                        "log_tail": log_buf[-2000:],
                        "error": "已取消",
                    }
                elapsed = time.monotonic() - started
                if elapsed >= self._prep_timeout_sec:
                    await _terminate_proc(proc)
                    return {
                        "ok": False,
                        "cancelled": False,
                        "bundle_path": "",
                        "log_tail": log_buf[-2000:],
                        "error": f"data-pipeline prepare 超时 ({self._prep_timeout_sec:.0f}s)",
                    }
                wait_slice = min(1.0, max(0.05, self._prep_timeout_sec - elapsed))
                line_b = await _read_stdout_line(proc.stdout, stdout_buf, wait_slice)
                if line_b is None:
                    continue
                if not line_b:
                    break
                line = line_b.decode("utf-8", errors="replace").rstrip("\r\n")
                if line:
                    append_step_log(work_dir, "prep", line)
                    log_buf = (log_buf + "\n" + line if log_buf else line)[-2000:]
                    now_m = time.monotonic()
                    if now_m - last_flush >= 1.0:
                        last_flush = now_m
                        self._store.upsert_research_step(
                            run_id=run_id,
                            step_key="prep",
                            label=STEP_LABELS["prep"],
                            status="running",
                            log_tail=log_buf,
                        )
            rc = await proc.wait()
        except asyncio.CancelledError:
            await _terminate_proc(proc)
            raise
        tail = log_buf.strip()[-2000:]
        return {
            "ok": rc == 0,
            "cancelled": False,
            "bundle_path": str(bundle_out) if bundle_out.is_file() else "",
            "log_tail": tail,
            "error": tail[-320:] if rc != 0 else "",
        }

    async def _execute_pi_pipeline(
        self,
        run_id: str,
        symbol: str,
        canonical_code: str,
        company_name: str,
        period: str,
        user_prompt: str,
        steps: list[str],
        work_dir: Path,
        allow_fallback: bool,
        cancel_ev: asyncio.Event,
        workup_options: dict[str, Any] | None = None,
    ) -> None:
        l0_results: dict[str, Any] = {}
        prior_reports: list[str] = []
        bundle_path = ""
        for sk in EXEC_ORDER:
            if sk not in steps:
                continue
            if cancel_ev.is_set():
                self._store.upsert_research_step(run_id=run_id, step_key=sk, label=STEP_LABELS[sk], status="cancelled", finished_at=utc_now_iso())
                self._store.update_research_run(run_id, status="cancelled", finished_at=utc_now_iso(), error="已取消")
                return

            self._store.update_research_run(run_id, current_step=sk)
            self._store.upsert_research_step(
                run_id=run_id,
                step_key=sk,
                label=STEP_LABELS[sk],
                status="running",
                started_at=utc_now_iso(),
            )

            step_timer = MonotonicTimer()
            self._emit_ev(work_dir, run_id, "step.start", symbol=symbol, period=period, detail={"step_key": sk})
            if sk == "prep":
                prep = await self._run_prep_step(
                    run_id,
                    symbol,
                    work_dir,
                    steps=steps,
                    period=period,
                    cancel_ev=cancel_ev,
                )
                if prep.get("cancelled"):
                    self._emit_ev(
                        work_dir,
                        run_id,
                        "step.end",
                        level="WARN",
                        status="cancelled",
                        reason_code="RUN_CANCELLED",
                        duration_ms=step_timer.elapsed_ms(),
                        symbol=symbol,
                        period=period,
                        detail={"step_key": sk},
                    )
                    self._store.upsert_research_step(
                        run_id=run_id,
                        step_key=sk,
                        label=STEP_LABELS[sk],
                        status="cancelled",
                        log_tail=str(prep.get("log_tail") or "已取消"),
                        finished_at=utc_now_iso(),
                    )
                    self._store.update_research_run(run_id, status="cancelled", finished_at=utc_now_iso(), error="已取消")
                    return
                if not prep.get("ok"):
                    err = str(prep.get("error") or "数据备料失败")
                    self._emit_ev(
                        work_dir,
                        run_id,
                        "step.end",
                        level="ERROR",
                        status="error",
                        reason_code="SUBPROCESS_FAILED",
                        duration_ms=step_timer.elapsed_ms(),
                        symbol=symbol,
                        period=period,
                        detail={"step_key": sk, "error": err[:300]},
                    )
                    self._store.upsert_research_step(
                        run_id=run_id,
                        step_key=sk,
                        label=STEP_LABELS[sk],
                        status="error",
                        log_tail=str(prep.get("log_tail") or err)[-2000:],
                        finished_at=utc_now_iso(),
                    )
                    self._store.update_research_run(run_id, status="error", error=err, finished_at=utc_now_iso())
                    return
                bundle_path = str(prep.get("bundle_path") or "")
                self._emit_ev(
                    work_dir,
                    run_id,
                    "step.end",
                    duration_ms=step_timer.elapsed_ms(),
                    symbol=symbol,
                    period=period,
                    detail={"step_key": sk, "bundle_path": bundle_path},
                )
                self._store.upsert_research_step(
                    run_id=run_id,
                    step_key=sk,
                    label=STEP_LABELS[sk],
                    status="done",
                    report_path=bundle_path,
                    l0_passed=True,
                    log_tail=str(prep.get("log_tail") or "备料完成"),
                    finished_at=utc_now_iso(),
                )
                continue

            if sk == "auto_notify":
                self._run_auto_notify_step(
                    run_id,
                    company_name,
                    period,
                    bool(l0_results) and all(bool(v.get("passed")) for v in l0_results.values()),
                    str(work_dir),
                )
                self._emit_ev(
                    work_dir,
                    run_id,
                    "step.end",
                    duration_ms=step_timer.elapsed_ms(),
                    symbol=symbol,
                    period=period,
                    detail={"step_key": sk},
                )
                continue

            report_file = work_dir / STEP_REPORT_FILENAME[sk]
            prior_hint = "\n".join(f"- 前环报告：{p}" for p in prior_reports)
            prompt = (
                f"请执行公司「{company_name}」（代码 `{symbol}`，期次 `{period or '最新一期'}`）的【{STEP_LABELS[sk]}】环节。\n"
                f"用户原始需求：{user_prompt or STEP_LABELS[sk]}\n"
                f"工作输出目录（仅允许写入此目录）：{work_dir}\n"
                f"目标报告文件：{report_file}\n"
                f"数据包路径：{bundle_path or '请检查 ir-materials / invest-db'}\n"
                f"一手语料目录：{self._settings.ir_materials_dir / (canonical_code or symbol)}\n"
                f"{prior_hint}\n"
                "完成后请把完整纯 Markdown 报告写入上述目标报告文件。"
            )
            if self._pi_runner_fn is not None:
                res = await self._pi_runner_fn(
                    step_key=sk,
                    symbol=symbol,
                    prompt=prompt,
                    work_dir=work_dir,
                    report_file=report_file,
                    allow_fallback=allow_fallback,
                    cancel_event=cancel_ev,
                )
                for _tl in res.get("tool_traces") or []:
                    append_step_log(work_dir, sk, str(_tl))
                if not res.get("ok") and res.get("error"):
                    append_step_log(work_dir, sk, str(res["error"]))
            else:
                step_trace_lines: list[str] = []
                last_trace_flush = 0.0

                async def _on_pi_trace(trace_line: str, _step_key: str = sk) -> None:
                    nonlocal last_trace_flush
                    if not trace_line:
                        return
                    step_trace_lines.append(trace_line)
                    append_step_log(work_dir, _step_key, trace_line)
                    now_m = time.monotonic()
                    if now_m - last_trace_flush >= 1.5:
                        last_trace_flush = now_m
                        self._store.upsert_research_step(
                            run_id=run_id,
                            step_key=_step_key,
                            label=STEP_LABELS[_step_key],
                            status="running",
                            log_tail="\n".join(step_trace_lines)[-2000:],
                        )

                pi_cfg = (
                    self._store.get_pi_agent_config()
                    if hasattr(self._store, "get_pi_agent_config")
                    else {}
                )
                res = await run_pi_json_turn(
                    self._settings,
                    prompt=prompt,
                    cwd=work_dir,
                    store=self._store,
                    skills=STEP_SKILL_MAP.get(sk, STEP_SKILL_MAP["teardown"]),
                    thinking=str(pi_cfg.get("thinking") or self._settings.pi_thinking),
                    allow_fallback=bool(allow_fallback or pi_cfg.get("auto_fallback", False)),
                    heartbeat_timeout_sec=float(pi_cfg.get("heartbeat_timeout_sec") or self._settings.pi_heartbeat_timeout_sec),
                    on_tool_trace=_on_pi_trace,
                    cancel_event=cancel_ev,
                    check_runner_fn=self._pi_auth_check_runner,
                    extra_env=self._trace_env(run_id, work_dir),
                )

            if res.get("auth_error"):
                self._emit_ev(
                    work_dir,
                    run_id,
                    "pi.auth_error",
                    level="ERROR",
                    status="error",
                    reason_code="PI_AUTH_ERROR",
                    symbol=symbol,
                    period=period,
                    detail={"step_key": sk, "error": str(res.get("error") or "")[:300]},
                )

            if res.get("cancelled"):
                self._emit_ev(
                    work_dir,
                    run_id,
                    "step.end",
                    level="WARN",
                    status="cancelled",
                    reason_code="RUN_CANCELLED",
                    duration_ms=step_timer.elapsed_ms(),
                    symbol=symbol,
                    period=period,
                    detail={"step_key": sk},
                )
                self._store.upsert_research_step(run_id=run_id, step_key=sk, label=STEP_LABELS[sk], status="cancelled", finished_at=utc_now_iso())
                self._store.update_research_run(run_id, status="cancelled", finished_at=utc_now_iso(), error="已取消")
                return

            if not res.get("ok"):
                err = str(res.get("error") or f"{STEP_LABELS[sk]} 执行失败")
                self._emit_ev(
                    work_dir,
                    run_id,
                    "step.end",
                    level="ERROR",
                    status="error",
                    reason_code="PI_AUTH_ERROR" if res.get("auth_error") else "SUBPROCESS_FAILED",
                    duration_ms=step_timer.elapsed_ms(),
                    symbol=symbol,
                    period=period,
                    detail={"step_key": sk, "error": err[:300]},
                )
                self._store.upsert_research_step(
                    run_id=run_id, step_key=sk, label=STEP_LABELS[sk], status="error", log_tail=err, finished_at=utc_now_iso()
                )
                self._store.update_research_run(run_id, status="error", error=err, finished_at=utc_now_iso())
                return

            if not report_file.is_file() and res.get("reply"):
                report_file.write_text(str(res["reply"]), encoding="utf-8")

            l0_log_fp = step_log_path(work_dir, f"{sk}_l0")
            if self._l0_gate_fn is not None:
                gate = await self._l0_gate_fn(self._settings, sk, report_file)
                if gate.get("output"):
                    append_step_log(work_dir, f"{sk}_l0", str(gate["output"]))
            else:
                gate = await run_l0_report_gate(
                    self._settings,
                    sk,
                    report_file,
                    canonical_code=canonical_code,
                    extra_env=self._trace_env(run_id, work_dir),
                    full_log_path=l0_log_fp,
                )
            l0_ok = bool(gate.get("passed", False))
            self._emit_ev(
                work_dir,
                run_id,
                "l0.gate",
                level="INFO" if l0_ok else "WARN",
                status="ok" if l0_ok else "fail",
                reason_code="" if l0_ok else "GATE_FAIL",
                symbol=symbol,
                period=period,
                detail={"step_key": sk, "engine": gate.get("engine"), "exit_code": gate.get("exit_code")},
            )
            l0_results[sk] = gate
            prior_reports.append(str(report_file))
            self._store.update_research_run(run_id, pi_session_id=str(res.get("session_id") or ""))
            self._store.upsert_research_step(
                run_id=run_id,
                step_key=sk,
                label=STEP_LABELS[sk],
                status="done",
                report_path=str(report_file),
                l0_passed=l0_ok,
                l0_report=gate,
                log_tail="\n".join(res.get("tool_traces") or [])[-1200:] or str(gate.get("output") or "")[-1200:],
                finished_at=utc_now_iso(),
            )
            self._emit_ev(
                work_dir,
                run_id,
                "step.end",
                level="INFO" if l0_ok else "WARN",
                status="ok",
                reason_code="" if l0_ok else "GATE_FAIL",
                duration_ms=step_timer.elapsed_ms(),
                symbol=symbol,
                period=period,
                detail={"step_key": sk, "l0_passed": l0_ok, "report_path": str(report_file)},
            )

        opts = dict(workup_options or {})
        clean_as_of = str(opts.get("as_of") or "").strip()
        isolated = bool(clean_as_of) or bool(opts.get("no_prior_context"))
        is_dry_run = bool(opts.get("dry_run"))
        all_passed = bool(l0_results) and all(bool(v.get("passed")) for v in l0_results.values())
        fin_now = utc_now_iso()
        if not isolated and not is_dry_run:
            self._auto_track_done_run(symbol, company_name, period, fin_now)
        l0_sum: dict[str, Any] = {
            "all_passed": all_passed,
            "steps": l0_results,
            "engine": "pi",
            "skill_versions": read_current_skill_versions(self._settings),
        }
        if isolated:
            l0_sum["isolated"] = True
        if clean_as_of:
            l0_sum["as_of"] = clean_as_of
        if is_dry_run:
            l0_sum["dry_run"] = True
        self._store.update_research_run(
            run_id,
            status="done",
            current_step="done",
            archive_dir=str(work_dir),
            l0_summary=l0_sum,
            finished_at=utc_now_iso(),
        )

    async def cancel_run(self, run_id: str) -> dict[str, Any] | None:
        run = self._store.get_research_run(run_id)
        if run is None:
            return None
        ev = self._cancel_events.get(run_id)
        if ev is not None:
            ev.set()
        if run.get("engine") in ("geminidock", "hybrid") and run.get("gd_job_id"):
            try:
                await cancel_gemini_dock_job(self._settings, run["gd_job_id"], transport=self._gd_transport)
            except Exception:
                pass
        task = self._tasks.get(run_id)
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        return self._store.update_research_run(
            run_id,
            status="cancelled",
            current_step="cancelled",
            finished_at=utc_now_iso(),
            error="用户已取消",
        )

    def read_run_reports(self, run_id: str) -> dict[str, Any] | None:
        run = self._store.get_research_run(run_id)
        if run is None:
            return None
        raw_arch = str(run.get("archive_dir") or run.get("work_dir") or "").strip()
        arch = resolve_geminidock_archive_dir(self._settings, raw_arch) if raw_arch else ""
        if arch:
            ap = Path(arch)
            # Reuse GeminiDock archive reader if inside archive root
            try:
                if ap.resolve().is_relative_to(self._settings.gemini_dock_archive_dir.resolve()):
                    loaded = read_archive_reports(self._settings, ap.name)
                    if loaded is not None:
                        return loaded
            except OSError:
                pass
            if ap.is_dir():
                reports: list[dict[str, Any]] = []
                seen_keys: set[str] = set()
                for sk in ("3r", "risk", "teardown", "l2_blind"):
                    fp = ap / STEP_REPORT_FILENAME[sk]
                    if fp.is_file():
                        content = fp.read_text(encoding="utf-8", errors="replace")
                        reports.append(
                            {
                                "key": sk,
                                "label": STEP_LABELS[sk],
                                "filename": fp.name,
                                "rel_path": fp.name,
                                "content": content,
                                "char_count": len(content),
                            }
                        )
                        seen_keys.add(sk)
                rep_sub = ap / "reports"
                if rep_sub.is_dir():
                    pref_map = (
                        ("3r", "01_3r_"),
                        ("risk", "02_risk_scan_"),
                        ("teardown", "03_teardown_"),
                        ("l2_blind", "04_l2_blind_"),
                    )
                    for sk, pref in pref_map:
                        if sk in seen_keys:
                            continue
                        matches = sorted(p for p in rep_sub.glob(f"{pref}*.md") if p.is_file())
                        if matches:
                            fp = matches[0]
                            content = fp.read_text(encoding="utf-8", errors="replace")
                            reports.append(
                                {
                                    "key": sk,
                                    "label": STEP_LABELS[sk],
                                    "filename": fp.name,
                                    "rel_path": f"reports/{fp.name}",
                                    "content": content,
                                    "char_count": len(content),
                                }
                            )
                            seen_keys.add(sk)
                audit_meta: dict[str, Any] | None = None
                audit_fp = ap / "audit_meta.json"
                if audit_fp.is_file():
                    try:
                        parsed_meta = json.loads(audit_fp.read_text(encoding="utf-8"))
                        if isinstance(parsed_meta, dict):
                            audit_meta = parsed_meta
                    except (OSError, json.JSONDecodeError):
                        pass
                res_obj: dict[str, Any] = {
                    "run_id": run_id,
                    "symbol": run["symbol"],
                    "company_dir": run["canonical_code"],
                    "company_name": run["company_name"],
                    "period": run["period"],
                    "as_of": (run.get("updated_at") or "")[:10],
                    "model": run["engine"],
                    "l0_passed": run.get("l0_passed"),
                    "archive_dir": str(ap),
                    "reports": reports,
                }
                if audit_meta is not None:
                    res_obj["audit_meta"] = audit_meta
                return res_obj
        return {
            "run_id": run_id,
            "symbol": run["symbol"],
            "company_dir": run["canonical_code"],
            "company_name": run["company_name"],
            "period": run["period"],
            "as_of": (run.get("updated_at") or "")[:10],
            "model": run["engine"],
            "l0_passed": run.get("l0_passed"),
            "archive_dir": arch,
            "reports": [],
        }

    def read_run_events(
        self,
        run_id: str,
        *,
        level: str = "",
        layer: str = "",
        limit: int = 500,
    ) -> dict[str, Any] | None:
        run = self._store.get_research_run(run_id)
        if run is None:
            return None
        raw_wd = str(run.get("work_dir") or "").strip()
        raw_arch = str(run.get("archive_dir") or "").strip()
        arch = resolve_geminidock_archive_dir(self._settings, raw_arch) if raw_arch else ""
        wd = Path(raw_wd) if raw_wd else Path()
        events_fp = run_events_path(wd) if raw_wd else Path()
        if (not raw_wd or not events_fp.is_file()) and arch:
            alt_fp = Path(arch) / "logs" / "events.jsonl"
            if alt_fp.is_file():
                events_fp = alt_fp
        payload = _read_run_events_file(events_fp, level=level, layer=layer, limit=limit)
        payload["run_id"] = run_id
        payload["symbol"] = str(run.get("symbol") or "")
        payload["status"] = str(run.get("status") or "")
        payload["step_logs"] = list_step_logs(wd) if raw_wd and wd.is_dir() else []
        return payload

    def read_run_step_log(
        self,
        run_id: str,
        step_key: str,
        *,
        tail_lines: int = 400,
        max_bytes: int = 131072,
    ) -> dict[str, Any] | None:
        run = self._store.get_research_run(run_id)
        if run is None:
            return None
        raw_wd = str(run.get("work_dir") or "").strip()
        wd = Path(raw_wd) if raw_wd else (self._settings.research_runs_dir / run_id)
        payload = _read_step_log_file(wd, step_key, tail_lines=tail_lines, max_bytes=max_bytes)
        payload["run_id"] = run_id
        return payload

    async def shutdown(self) -> None:
        for rid in list(self._tasks.keys()):
            await self.cancel_run(rid)
