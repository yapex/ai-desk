"""Async on-demand firsthand filing & earnings-call downloader backed by data-pipeline CLI."""

from __future__ import annotations

import asyncio
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable

from .config import Settings
from .ir_materials_qa import inspect_company_inventory, normalize_symbol_to_canonical

ALLOWED_MODES = frozenset({"filings", "transcript", "prepare"})
ALLOWED_FILING_KINDS = frozenset({"annual", "interim", "semiannual", "quarterly", "q1", "q3", "report", "notice"})
_PERIOD_RE = re.compile(r"^20\d{2}(FY|H1|Q[1-4])$", re.IGNORECASE)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


class IrDownloadValidationError(ValueError):
    """Raised when download parameters fail strict allowlist validation."""


class IrDownloadManager:
    def __init__(
        self,
        settings: Settings,
        *,
        runner_fn: Callable[[dict[str, Any]], Awaitable[dict[str, Any]]] | None = None,
    ) -> None:
        self._settings = settings
        self._runner_fn = runner_fn
        self._jobs: dict[str, dict[str, Any]] = {}
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._procs: dict[str, asyncio.subprocess.Process] = {}

    def validate_and_build_spec(
        self,
        *,
        symbol: str,
        mode: str = "prepare",
        year: int | None = None,
        filing_kind: str = "annual",
        period: str = "",
        include_bundle: bool = False,
    ) -> dict[str, Any]:
        norm = normalize_symbol_to_canonical(symbol)
        if not norm:
            raise IrDownloadValidationError(f"无效的标的代码：{symbol}")
        code, cli_symbol, market = norm

        eff_mode = (mode or "prepare").strip().lower()
        if eff_mode not in ALLOWED_MODES:
            raise IrDownloadValidationError(f"不支持的拉取模式：{mode}")

        eff_kind = (filing_kind or "annual").strip().lower()
        if eff_kind not in ALLOWED_FILING_KINDS:
            raise IrDownloadValidationError(f"不支持的财报类型：{filing_kind}")

        eff_year: int | None = None
        if eff_mode == "filings":
            if year is None:
                raise IrDownloadValidationError("按年份拉取财报必须指定 year")
            eff_year = int(year)
            if not (1995 <= eff_year <= 2030):
                raise IrDownloadValidationError(f"年份超出支持范围：{eff_year}")

        eff_period = (period or "").strip().upper()
        if eff_mode == "transcript":
            if not eff_period or not _PERIOD_RE.match(eff_period):
                raise IrDownloadValidationError(f"无效的电话会期次（示例 2026Q3 / 2025FY）：{period}")

        if eff_mode == "filings":
            args = ["filings", cli_symbol, "--year", str(eff_year), "--kind", eff_kind]
        elif eff_mode == "transcript":
            args = ["transcript", cli_symbol, "--period", eff_period]
        else:
            args = ["prepare", cli_symbol, "--latest-only"]
            if not include_bundle:
                args.append("--materials-only")

        return {
            "code": code,
            "symbol": cli_symbol,
            "market": market,
            "mode": eff_mode,
            "year": eff_year,
            "filing_kind": eff_kind,
            "period": eff_period,
            "include_bundle": bool(include_bundle),
            "cli_args": args,
        }

    def start_download(self, **kwargs: Any) -> dict[str, Any]:
        spec = self.validate_and_build_spec(**kwargs)
        job_id = f"ir-{uuid.uuid4().hex[:10]}"
        job: dict[str, Any] = {
            "id": job_id,
            "code": spec["code"],
            "symbol": spec["symbol"],
            "mode": spec["mode"],
            "year": spec["year"],
            "filing_kind": spec["filing_kind"],
            "period": spec["period"],
            "status": "running",
            "stage": "starting",
            "started_at": _now_iso(),
            "finished_at": None,
            "log_tail": "",
            "error": "",
            "inventory": None,
        }
        self._jobs[job_id] = job
        task = asyncio.create_task(self._execute(job_id, spec))
        self._tasks[job_id] = task
        return dict(job)

    async def _execute(self, job_id: str, spec: dict[str, Any]) -> None:
        job = self._jobs[job_id]
        try:
            job["stage"] = "downloading"
            if self._runner_fn is not None:
                res = await self._runner_fn(spec)
                ok = bool(res.get("ok", True))
                out = str(res.get("stdout") or "")
                err = str(res.get("stderr") or "")
                job["log_tail"] = (out + ("\n" + err if err else "")).strip()[-1200:]
                if not ok:
                    job["status"] = "error"
                    job["stage"] = "error"
                    job["error"] = err or out or "拉取失败"
                    job["finished_at"] = _now_iso()
                    return
            else:
                pipeline_dir = self._settings.data_pipeline_dir
                script = pipeline_dir / "scripts" / "data_pipeline.py"
                if not script.is_file():
                    job["status"] = "error"
                    job["stage"] = "error"
                    job["error"] = f"未找到 data-pipeline 脚本：{script}"
                    job["finished_at"] = _now_iso()
                    return

                env = dict(os.environ)
                env["IR_MATERIALS"] = str(self._settings.ir_materials_dir)
                env["INVEST_DB_ROOT"] = str(self._settings.invest_db_dir)
                cmd = [
                    self._settings.uv_bin,
                    "run",
                    "--project",
                    str(pipeline_dir),
                    "python",
                    str(script),
                    *spec["cli_args"],
                ]
                proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    cwd=str(pipeline_dir),
                    env=env,
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                self._procs[job_id] = proc
                try:
                    out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=240.0)
                except asyncio.TimeoutError:
                    proc.kill()
                    await proc.wait()
                    job["status"] = "error"
                    job["stage"] = "error"
                    job["error"] = "拉取超时（超过 240s）"
                    job["finished_at"] = _now_iso()
                    return
                finally:
                    self._procs.pop(job_id, None)

                out = out_b.decode("utf-8", errors="replace")
                err = err_b.decode("utf-8", errors="replace")
                job["log_tail"] = (out + ("\n" + err if err else "")).strip()[-1200:]
                if proc.returncode != 0:
                    job["status"] = "error"
                    job["stage"] = "error"
                    job["error"] = (err or out or f"退出码 {proc.returncode}")[-320:]
                    job["finished_at"] = _now_iso()
                    return

                # Best-effort incremental local zg index refresh
                company_dir = self._settings.ir_materials_dir / spec["code"]
                if company_dir.is_dir() and self._settings.zg_bin and Path(self._settings.zg_bin).is_file():
                    job["stage"] = "indexing"
                    try:
                        zproc = await asyncio.create_subprocess_exec(
                            self._settings.zg_bin,
                            "--index",
                            cwd=str(company_dir),
                            stdin=asyncio.subprocess.DEVNULL,
                            stdout=asyncio.subprocess.PIPE,
                            stderr=asyncio.subprocess.PIPE,
                        )
                        try:
                            await asyncio.wait_for(zproc.communicate(), timeout=45.0)
                        except asyncio.TimeoutError:
                            zproc.kill()
                            await zproc.wait()
                    except Exception:
                        pass

            job["inventory"] = inspect_company_inventory(self._settings, spec["code"])
            job["status"] = "done"
            job["stage"] = "done"
            job["finished_at"] = _now_iso()
        except asyncio.CancelledError:
            job["status"] = "cancelled"
            job["stage"] = "cancelled"
            job["finished_at"] = _now_iso()
            raise
        except Exception as exc:
            job["status"] = "error"
            job["stage"] = "error"
            job["error"] = str(exc)[:320]
            job["finished_at"] = _now_iso()
        finally:
            self._tasks.pop(job_id, None)

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        j = self._jobs.get(job_id)
        return dict(j) if j is not None else None

    def list_jobs(self) -> list[dict[str, Any]]:
        return [dict(j) for j in sorted(self._jobs.values(), key=lambda x: x["started_at"], reverse=True)[:20]]

    async def cancel_job(self, job_id: str) -> dict[str, Any] | None:
        job = self._jobs.get(job_id)
        if job is None:
            return None
        if job["status"] != "running":
            return dict(job)
        proc = self._procs.get(job_id)
        if proc is not None and proc.returncode is None:
            proc.terminate()
        task = self._tasks.get(job_id)
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        return dict(job)

    async def shutdown(self) -> None:
        for jid in list(self._tasks.keys()):
            await self.cancel_job(jid)
