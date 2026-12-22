"""Orchestrator for user-confirmed investment research runs (GeminiDock 3-ring & isolated Pi Agent)."""

from __future__ import annotations

import asyncio
import json
import os
import time
import uuid
from pathlib import Path
from typing import Any, Awaitable, Callable

import httpx

from .config import Settings
from .db import DeskStore, utc_now_iso
from .desk_radar import read_archive_reports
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

EXEC_ORDER = ("prep", "3r", "risk", "teardown", "l2_blind")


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
    ) -> dict[str, Any]:
        norm = normalize_symbol_to_canonical(symbol)
        canonical_code = norm[0] if norm else ""
        cli_sym = norm[1] if norm else symbol.strip()
        clean_steps = [s for s in steps if s in STEP_LABELS]
        if not clean_steps:
            raise ValueError("至少需要勾选一个流程步骤。")

        rec_engine, _ = recommend_engine_for_steps(clean_steps)
        eff_engine = engine_override if engine_override in ("geminidock", "pi") else rec_engine

        # Pre-flight Google OAuth check when routing to Pi (fail-fast HTTP 409 before spawning!)
        if eff_engine == "pi":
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

        ev = asyncio.Event()
        self._cancel_events[run_id] = ev
        task = asyncio.create_task(
            self._execute_run(run_id, cli_sym, canonical_code, run["company_name"], run["period"], user_prompt, clean_steps, eff_engine, work_dir, allow_fallback, ev)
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
    ) -> None:
        try:
            if engine == "geminidock":
                await self._execute_geminidock(run_id, symbol, company_name, period, user_prompt, steps, cancel_ev)
            else:
                await self._execute_pi_pipeline(run_id, symbol, canonical_code, company_name, period, user_prompt, steps, work_dir, allow_fallback, cancel_ev)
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
        finally:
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
        cancel_ev: asyncio.Event,
    ) -> None:
        self._store.update_research_run(run_id, current_step="geminidock_queued")
        enq = await enqueue_invest_workup_job(
            self._settings,
            symbol=symbol,
            company_name=company_name,
            period="" if period == "最新一期" else period,
            focus=focus,
            fast=True,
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

        while True:
            if cancel_ev.is_set():
                try:
                    await cancel_gemini_dock_job(self._settings, gd_job_id, transport=self._gd_transport)
                except Exception:
                    pass
                self._store.update_research_run(run_id, status="cancelled", finished_at=utc_now_iso(), error="已取消")
                return

            info = await get_gemini_dock_job(self._settings, gd_job_id, transport=self._gd_transport)
            st = info["status"]
            stage = info.get("stage") or st
            self._store.update_research_run(run_id, current_step=f"geminidock:{stage}")
            if st == "done":
                res = info.get("result") or {}
                arch_dir = str(res.get("archive_dir") or "").strip()
                l0_ok = bool(res.get("l0_passed", True))
                now = utc_now_iso()
                for sk in EXEC_ORDER:
                    if sk in steps:
                        self._store.upsert_research_step(
                            run_id=run_id,
                            step_key=sk,
                            label=STEP_LABELS[sk],
                            status="done",
                            l0_passed=l0_ok,
                            finished_at=now,
                        )
                self._store.update_research_run(
                    run_id,
                    status="done",
                    current_step="done",
                    archive_dir=arch_dir,
                    l0_summary={"all_passed": l0_ok, "engine": "geminidock"},
                    finished_at=now,
                )
                return
            if st in ("failed", "cancelled"):
                now = utc_now_iso()
                err = str(info.get("error") or ("任务已取消" if st == "cancelled" else "GeminiDock 执行失败"))
                self._store.update_research_run(
                    run_id,
                    status="cancelled" if st == "cancelled" else "error",
                    current_step=st,
                    error=err[:400],
                    finished_at=now,
                )
                return
            await asyncio.sleep(max(0.01, float(self._gd_poll_interval_sec)))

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
        env = dict(os.environ)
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
            else:
                step_trace_lines: list[str] = []
                last_trace_flush = 0.0

                async def _on_pi_trace(trace_line: str, _step_key: str = sk) -> None:
                    nonlocal last_trace_flush
                    if not trace_line:
                        return
                    step_trace_lines.append(trace_line)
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

                res = await run_pi_json_turn(
                    self._settings,
                    prompt=prompt,
                    cwd=work_dir,
                    store=self._store,
                    skills=STEP_SKILL_MAP.get(sk, STEP_SKILL_MAP["teardown"]),
                    allow_fallback=allow_fallback,
                    on_tool_trace=_on_pi_trace,
                    cancel_event=cancel_ev,
                    check_runner_fn=self._pi_auth_check_runner,
                )

            if res.get("cancelled"):
                self._store.upsert_research_step(run_id=run_id, step_key=sk, label=STEP_LABELS[sk], status="cancelled", finished_at=utc_now_iso())
                self._store.update_research_run(run_id, status="cancelled", finished_at=utc_now_iso(), error="已取消")
                return

            if not res.get("ok"):
                err = str(res.get("error") or f"{STEP_LABELS[sk]} 执行失败")
                self._store.upsert_research_step(
                    run_id=run_id, step_key=sk, label=STEP_LABELS[sk], status="error", log_tail=err, finished_at=utc_now_iso()
                )
                self._store.update_research_run(run_id, status="error", error=err, finished_at=utc_now_iso())
                return

            if not report_file.is_file() and res.get("reply"):
                report_file.write_text(str(res["reply"]), encoding="utf-8")

            if self._l0_gate_fn is not None:
                gate = await self._l0_gate_fn(self._settings, sk, report_file)
            else:
                gate = await run_l0_report_gate(
                    self._settings,
                    sk,
                    report_file,
                    canonical_code=canonical_code,
                )
            l0_ok = bool(gate.get("passed", False))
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

        all_passed = bool(l0_results) and all(bool(v.get("passed")) for v in l0_results.values())
        self._store.update_research_run(
            run_id,
            status="done",
            current_step="done",
            archive_dir=str(work_dir),
            l0_summary={"all_passed": all_passed, "steps": l0_results, "engine": "pi"},
            finished_at=utc_now_iso(),
        )

    async def cancel_run(self, run_id: str) -> dict[str, Any] | None:
        run = self._store.get_research_run(run_id)
        if run is None:
            return None
        ev = self._cancel_events.get(run_id)
        if ev is not None:
            ev.set()
        if run.get("engine") == "geminidock" and run.get("gd_job_id"):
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
        arch = str(run.get("archive_dir") or run.get("work_dir") or "").strip()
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
                return {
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

    async def shutdown(self) -> None:
        for rid in list(self._tasks.keys()):
            await self.cancel_run(rid)
