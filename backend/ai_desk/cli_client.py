"""Unified service CLI for AI Desk: `ai-desk {research,inbox,data,track,loop,logs}`."""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx

from .config import Settings

DEFAULT_SERVER_URL = "http://127.0.0.1:8785"


def _resolve_server_url(explicit: str | None) -> str:
    raw = (explicit or os.environ.get("AI_DESK_URL") or DEFAULT_SERVER_URL).strip()
    return (raw or DEFAULT_SERVER_URL).rstrip("/")


def _open_client(server_url: str, *, timeout: float = 60.0, http_client: Any | None = None):
    if http_client is not None:
        return http_client, False
    return httpx.Client(base_url=server_url, trust_env=False, timeout=timeout), True


def _emit(payload: Any, *, as_json: bool, summary: str = "") -> None:
    if as_json or not summary:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(summary)


def _check_resp(resp: Any) -> dict[str, Any]:
    try:
        data = resp.json()
    except Exception:
        data = {"detail": getattr(resp, "text", "")}
    if resp.status_code >= 400:
        detail = data.get("detail") or data.get("error") or str(data)
        raise RuntimeError(f"HTTP {resp.status_code}: {detail}")
    return data if isinstance(data, dict) else {"data": data}


def _materialize_reports(reports_payload: dict[str, Any], out_dir: Path) -> list[str]:
    out_dir.mkdir(parents=True, exist_ok=True)
    rep_dir = out_dir / "reports"
    rep_dir.mkdir(parents=True, exist_ok=True)
    written: list[str] = []
    for item in reports_payload.get("reports") or []:
        if not isinstance(item, dict):
            continue
        fname = Path(str(item.get("filename") or f"{item.get('key', 'report')}.md")).name
        dest = rep_dir / fname
        dest.write_text(str(item.get("content") or ""), encoding="utf-8")
        written.append(str(dest))
    audit_meta = reports_payload.get("audit_meta")
    if isinstance(audit_meta, dict):
        meta_path = out_dir / "audit_meta.json"
        meta_path.write_text(json.dumps(audit_meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        written.append(str(meta_path))
    return written


def _parse_rings_to_steps(rings_raw: str | None, steps_raw: str | None) -> list[str]:
    if steps_raw:
        return [s.strip() for s in steps_raw.split(",") if s.strip()]
    if rings_raw:
        alias = {"3r": "3r", "risk": "risk", "risk-scan": "risk", "teardown": "teardown", "earnings-teardown": "teardown"}
        steps: list[str] = []
        for tok in rings_raw.split(","):
            key = tok.strip().lower()
            if not key:
                continue
            steps.append(alias.get(key, key))
        return steps
    return ["3r", "risk", "teardown"]


def _handle_research(args: argparse.Namespace, *, http_client: Any | None = None) -> int:
    server = _resolve_server_url(getattr(args, "server", None))
    client, owns_client = _open_client(server, http_client=http_client)
    try:
        cmd = args.subcmd
        if cmd == "quota-stats":
            data = _check_resp(client.get(f"/api/research/quota-stats?days={int(args.days)}&group_by={args.group_by}"))
            _emit(
                data,
                as_json=args.as_json,
                summary=f"policy={data.get('quota_policy')} pools={list((data.get('pools') or {}).keys())}",
            )
            return 0

        if cmd == "gate":
            rings = [x.strip() for x in (args.rings or "").split(",") if x.strip()]
            body = {
                "action": args.action,
                "rings": rings,
                "human_note": args.note or "",
            }
            data = _check_resp(client.post(f"/api/research/runs/{args.run_id}/gate-decision", json=body))
            run = data.get("run") or {}
            _emit(data, as_json=args.as_json, summary=f"{args.run_id}: action={args.action} status={run.get('status')}")
            return 0

        if cmd == "batch":
            syms = [x.strip() for x in (args.symbols or "").split(",") if x.strip()]
            rings = [x.strip() for x in (args.rings or "risk,3r,teardown").split(",") if x.strip()]
            body: dict[str, Any] = {
                "scope": args.scope,
                "symbols": syms,
                "period": args.period or "",
                "rings": rings,
                "topology": args.topology or "risk_first_gate",
            }
            if args.engine and args.engine != "auto":
                body["engine"] = args.engine
            if args.concurrency:
                body["concurrency"] = int(args.concurrency)
            started = _check_resp(client.post("/api/research/batches", json=body))
            batch = started.get("batch") or {}
            bid = str(batch.get("id") or "")
            if not args.wait:
                _emit(batch, as_json=args.as_json, summary=f"已提交批量任务 {bid} (total={batch.get('total_count')}, concurrency={batch.get('concurrency')})")
                return 0
            poll_sec = max(0.05, float(args.poll_interval))
            t0 = time.monotonic()
            timeout_sec = float(args.timeout or 0.0)
            final_b = batch
            while True:
                res = _check_resp(client.get(f"/api/research/batches/{bid}"))
                final_b = res.get("batch") or final_b
                if str(final_b.get("status") or "") in ("done", "waiting_human", "partial_error", "cancelled"):
                    break
                if timeout_sec > 0 and (time.monotonic() - t0) >= timeout_sec:
                    break
                time.sleep(poll_sec)
            _emit(
                final_b,
                as_json=args.as_json,
                summary=f"{bid}: status={final_b.get('status')} done={final_b.get('done_count')} waiting={final_b.get('waiting_count')} err={final_b.get('error_count')}",
            )
            return 0 if int(final_b.get("error_count") or 0) == 0 else 1

        if cmd == "list":
            data = _check_resp(client.get("/api/research/runs"))
            runs = data.get("runs") or []
            if getattr(args, "limit", None):
                runs = runs[: int(args.limit)]
            _emit({"runs": runs}, as_json=args.as_json, summary=f"共 {len(runs)} 条投研记录")
            return 0

        if cmd == "status":
            data = _check_resp(client.get(f"/api/research/runs/{args.run_id}"))
            run = data.get("run") or {}
            _emit(
                data,
                as_json=args.as_json,
                summary=f"{run.get('id')}: status={run.get('status')} step={run.get('current_step')} archive={run.get('archive_dir')}",
            )
            return 0

        if cmd == "cancel":
            data = _check_resp(client.post(f"/api/research/runs/{args.run_id}/cancel"))
            run = data.get("run") or {}
            _emit(data, as_json=args.as_json, summary=f"{run.get('id')}: status={run.get('status')}")
            return 0

        if cmd == "reports":
            data = _check_resp(client.get(f"/api/research/runs/{args.run_id}/reports"))
            written: list[str] = []
            if args.out_dir:
                written = _materialize_reports(data, Path(args.out_dir).expanduser())
                data["written_files"] = written
            _emit(
                data,
                as_json=args.as_json,
                summary=f"{args.run_id}: {len(data.get('reports') or [])} 份报告" + (f" -> {args.out_dir}" if written else ""),
            )
            return 0

        if cmd == "run":
            steps = _parse_rings_to_steps(args.rings, args.steps)
            peers: list[str] = []
            for p_entry in args.peers or []:
                for seg in str(p_entry).split(","):
                    if seg.strip():
                        peers.append(seg.strip())
            body: dict[str, Any] = {
                "symbol": args.symbol,
                "company_name": args.company_name or "",
                "period": args.period or "",
                "user_prompt": args.prompt or "",
                "steps": steps,
                "allow_fallback": bool(args.allow_fallback),
            }
            if args.engine and args.engine != "auto":
                body["engine"] = args.engine
            for key, attr in (
                ("bundle_path", "bundle"),
                ("manifest_path", "manifest"),
                ("ir_root", "ir_root"),
                ("db_root", "db_root"),
                ("case_id", "case_id"),
                ("as_of", "as_of"),
                ("rehearsal_prior", "prior_file"),
                ("work_data_root", "work_data_root"),
                ("archive_root", "archive_root"),
                ("export_audit_dir", "export_audit_dir"),
            ):
                val = getattr(args, attr, "") or ""
                if val:
                    body[key] = val
            if args.no_prior_context:
                body["no_prior_context"] = True
            if args.dry_run:
                body["dry_run"] = True
            if peers:
                body["peers"] = peers

            started = _check_resp(client.post("/api/research/runs", json=body))
            run = started.get("run") or {}
            run_id = str(run.get("id") or "")
            if not args.wait:
                _emit(started, as_json=args.as_json, summary=f"已提交投研任务 {run_id} (status={run.get('status')})")
                return 0

            cancelled_by_signal = False
            prev_int = signal.getsignal(signal.SIGINT)
            prev_term = signal.getsignal(signal.SIGTERM)

            def _on_signal(_signum, _frame):
                nonlocal cancelled_by_signal
                cancelled_by_signal = True
                try:
                    client.post(f"/api/research/runs/{run_id}/cancel")
                except Exception:
                    pass

            try:
                signal.signal(signal.SIGINT, _on_signal)
                signal.signal(signal.SIGTERM, _on_signal)
            except ValueError:
                pass  # Not in main thread (e.g., unit tests)

            t0 = time.monotonic()
            timeout_sec = float(args.timeout or 0.0)
            poll_sec = max(0.01, float(args.poll_interval))
            final_data = started
            try:
                while True:
                    if cancelled_by_signal:
                        final_data = _check_resp(client.get(f"/api/research/runs/{run_id}"))
                        _emit(final_data, as_json=args.as_json, summary=f"{run_id}: cancelled by signal")
                        return 130
                    final_data = _check_resp(client.get(f"/api/research/runs/{run_id}"))
                    st = str((final_data.get("run") or {}).get("status") or "")
                    if st in ("done", "done_gated", "waiting_human", "error", "cancelled"):
                        break
                    if timeout_sec > 0 and (time.monotonic() - t0) >= timeout_sec:
                        try:
                            client.post(f"/api/research/runs/{run_id}/cancel")
                        except Exception:
                            pass
                        raise RuntimeError(f"等待任务 {run_id} 超时（{timeout_sec}s），已发送取消指令")
                    time.sleep(poll_sec)
            finally:
                try:
                    signal.signal(signal.SIGINT, prev_int)
                    signal.signal(signal.SIGTERM, prev_term)
                except ValueError:
                    pass

            final_run = final_data.get("run") or {}
            if args.out_dir and final_run.get("status") == "done":
                rep_data = _check_resp(client.get(f"/api/research/runs/{run_id}/reports"))
                final_data["written_files"] = _materialize_reports(rep_data, Path(args.out_dir).expanduser())
                if "audit_meta" in rep_data:
                    final_data["audit_meta"] = rep_data["audit_meta"]

            _emit(
                final_data,
                as_json=args.as_json,
                summary=f"{run_id}: status={final_run.get('status')} archive={final_run.get('archive_dir')}",
            )
            return 0 if final_run.get("status") == "done" else 1
        raise RuntimeError(f"未知 research 子命令：{cmd}")
    finally:
        if owns_client:
            client.close()


def _handle_inbox(args: argparse.Namespace, *, http_client: Any | None = None) -> int:
    server = _resolve_server_url(getattr(args, "server", None))
    client, owns_client = _open_client(server, http_client=http_client)
    try:
        cmd = args.subcmd
        if cmd == "quota-stats":
            data = _check_resp(client.get(f"/api/research/quota-stats?days={int(args.days)}&group_by={args.group_by}"))
            _emit(
                data,
                as_json=args.as_json,
                summary=f"policy={data.get('quota_policy')} pools={list((data.get('pools') or {}).keys())}",
            )
            return 0

        if cmd == "gate":
            rings = [x.strip() for x in (args.rings or "").split(",") if x.strip()]
            body = {
                "action": args.action,
                "rings": rings,
                "human_note": args.note or "",
            }
            data = _check_resp(client.post(f"/api/research/runs/{args.run_id}/gate-decision", json=body))
            run = data.get("run") or {}
            _emit(data, as_json=args.as_json, summary=f"{args.run_id}: action={args.action} status={run.get('status')}")
            return 0

        if cmd == "batch":
            syms = [x.strip() for x in (args.symbols or "").split(",") if x.strip()]
            rings = [x.strip() for x in (args.rings or "risk,3r,teardown").split(",") if x.strip()]
            body: dict[str, Any] = {
                "scope": args.scope,
                "symbols": syms,
                "period": args.period or "",
                "rings": rings,
                "topology": args.topology or "risk_first_gate",
            }
            if args.engine and args.engine != "auto":
                body["engine"] = args.engine
            if args.concurrency:
                body["concurrency"] = int(args.concurrency)
            started = _check_resp(client.post("/api/research/batches", json=body))
            batch = started.get("batch") or {}
            bid = str(batch.get("id") or "")
            if not args.wait:
                _emit(batch, as_json=args.as_json, summary=f"已提交批量任务 {bid} (total={batch.get('total_count')}, concurrency={batch.get('concurrency')})")
                return 0
            poll_sec = max(0.05, float(args.poll_interval))
            t0 = time.monotonic()
            timeout_sec = float(args.timeout or 0.0)
            final_b = batch
            while True:
                res = _check_resp(client.get(f"/api/research/batches/{bid}"))
                final_b = res.get("batch") or final_b
                if str(final_b.get("status") or "") in ("done", "waiting_human", "partial_error", "cancelled"):
                    break
                if timeout_sec > 0 and (time.monotonic() - t0) >= timeout_sec:
                    break
                time.sleep(poll_sec)
            _emit(
                final_b,
                as_json=args.as_json,
                summary=f"{bid}: status={final_b.get('status')} done={final_b.get('done_count')} waiting={final_b.get('waiting_count')} err={final_b.get('error_count')}",
            )
            return 0 if int(final_b.get("error_count") or 0) == 0 else 1

        if cmd == "list":
            params = {"limit": int(args.limit), "status": args.status, "q": args.q or ""}
            data = _check_resp(client.get("/api/docs", params=params))
            docs = data.get("documents") or []
            _emit(data, as_json=args.as_json, summary=f"收件箱共 {len(docs)} 篇文档")
            return 0

        if cmd == "url":
            payload: dict[str, Any] = {
                "url": args.url,
                "title": args.title or "",
                "source_hint": args.source_hint or "CLI 投递",
                "parse_mode": args.parse_mode,
            }
            data = _check_resp(client.post("/api/docs/url", json=payload))
            _emit(data, as_json=args.as_json, summary=f"已入收件箱 doc_id={data.get('doc_id')} title={data.get('title')}")
            return 0

        if cmd == "submit":
            if args.file and args.file != "-":
                fpath = Path(args.file).expanduser()
                if not fpath.is_file():
                    raise RuntimeError(f"文件不存在：{fpath}")
                if fpath.suffix.lower() == ".pdf":
                    with fpath.open("rb") as fh:
                        resp = client.post(
                            "/api/docs/upload",
                            files={"file": (fpath.name, fh, "application/pdf")},
                            data={
                                "title": args.title or "",
                                "source_hint": args.source_hint or "CLI 上传",
                                "parse_mode": args.parse_mode,
                            },
                        )
                    data = _check_resp(resp)
                    _emit(data, as_json=args.as_json, summary=f"PDF 已入收件箱 doc_id={data.get('doc_id')}")
                    return 0
                content = fpath.read_text(encoding="utf-8")
                fmt = args.format
                if fmt == "auto":
                    fmt = "html" if fpath.suffix.lower() in (".html", ".htm") else "markdown"
                title = args.title or fpath.stem
            elif args.file == "-":
                content = sys.stdin.read()
                fmt = "markdown" if args.format == "auto" else args.format
                title = args.title or ""
            elif args.text is not None:
                content = args.text
                fmt = "markdown" if args.format == "auto" else args.format
                title = args.title or ""
            else:
                raise RuntimeError("请提供 --file <路径|-> 或 --text <内容>")

            ingest_meta_obj: dict[str, Any] | None = None
            raw_meta = getattr(args, "ingest_meta", "") or ""
            if raw_meta.strip():
                try:
                    parsed_meta = json.loads(raw_meta)
                except json.JSONDecodeError as exc:
                    raise RuntimeError(f"--ingest-meta 不是合法 JSON: {exc}") from exc
                if not isinstance(parsed_meta, dict):
                    raise RuntimeError("--ingest-meta 必须是 JSON 对象")
                ingest_meta_obj = parsed_meta

            payload = {
                "content": content,
                "format": fmt,
                "title": title or None,
                "source_key": args.source_key or None,
                "source_hint": args.source_hint or "CLI 投递",
                "auto_format": not bool(getattr(args, "no_auto_format", False)),
            }
            if ingest_meta_obj is not None:
                payload["ingest_meta"] = ingest_meta_obj
            data = _check_resp(client.post("/api/docs", json=payload))
            _emit(data, as_json=args.as_json, summary=f"已入收件箱 doc_id={data.get('doc_id')} title={data.get('title')}")
            return 0
        raise RuntimeError(f"未知 inbox 子命令：{cmd}")
    finally:
        if owns_client:
            client.close()


def _resolve_invest_skills_base() -> Path:
    cfg = Settings()
    candidates = [cfg.invest_skills_dir]
    if (cfg.invest_skills_dir / "skills").is_dir():
        candidates.append(cfg.invest_skills_dir / "skills")
    for cand in candidates:
        if (cand / "data-pipeline" / "scripts" / "data_pipeline.py").is_file() or (
            cand / "invest-shared" / "scripts" / "validate_bundle.py"
        ).is_file():
            return cand
    return cfg.invest_skills_dir


def _handle_data(args: argparse.Namespace, extra: list[str]) -> int:
    skills_base = _resolve_invest_skills_base()
    cmd = args.subcmd
    if cmd == "validate":
        script = skills_base / "invest-shared" / "scripts" / "validate_bundle.py"
        if not script.is_file():
            raise RuntimeError(f"未找到 validate_bundle.py（检查 AI_DESK_INVEST_SKILLS_DIR={skills_base}）")
        argv = [sys.executable, str(script), args.bundle, *extra]
    elif cmd in ("doctor", "prepare", "build"):
        script = skills_base / "data-pipeline" / "scripts" / "data_pipeline.py"
        if not script.is_file():
            raise RuntimeError(f"未找到 data_pipeline.py（检查 AI_DESK_INVEST_SKILLS_DIR={skills_base}）")
        argv = [sys.executable, str(script), cmd, *extra]
    else:
        raise RuntimeError(f"未知 data 子命令：{cmd}")

    proc = subprocess.run(argv, check=False)
    return int(proc.returncode)


def _handle_loop(args: argparse.Namespace, *, http_client: Any | None = None) -> int:
    server = _resolve_server_url(getattr(args, "server", None))
    req_timeout = 840.0 if args.subcmd == "run" else 60.0
    client, owns_client = _open_client(server, timeout=req_timeout, http_client=http_client)
    try:
        cmd = args.subcmd
        if cmd == "status":
            data = _check_resp(client.get("/api/loop/scheduler"))
            prefs = data.get("prefs") or {}
            _emit(
                data,
                as_json=args.as_json,
                summary=f"loop scheduler enabled={prefs.get('enabled')} runs={len(data.get('recent_runs') or [])}",
            )
            return 0
        if cmd == "run":
            params = {"dry_run": "true"} if getattr(args, "dry_run", False) else {}
            params["sync"] = "1"
            data = _check_resp(client.post(f"/api/loop/jobs/{args.job_key}/run", params=params))
            run = data.get("run") or {}
            _emit(
                data,
                as_json=args.as_json,
                summary=f"{args.job_key}: status={run.get('status')} created={run.get('created_count')}",
            )
            return 0 if run.get("status") == "done" else 1
        if cmd == "questions":
            params = {"status": args.status} if getattr(args, "status", "") else {}
            data = _check_resp(client.get("/api/loop/questions", params=params))
            qs = data.get("questions") or []
            _emit(data, as_json=args.as_json, summary=f"活跃问题池共 {len(qs)} 条")
            return 0
        raise RuntimeError(f"未知 loop 子命令：{cmd}")
    finally:
        if owns_client:
            client.close()


def _format_event_line(ev: dict[str, Any]) -> str:
    ts = str(ev.get("ts") or "")
    lvl = str(ev.get("level") or "INFO")
    lyr = str(ev.get("layer") or "")
    evt = str(ev.get("event") or "")
    st = str(ev.get("status") or "")
    rc = str(ev.get("reason_code") or "")
    dur = ev.get("duration_ms")
    dur_s = f" {dur:.0f}ms" if isinstance(dur, (int, float)) else ""
    rc_s = f" [{rc}]" if rc else ""
    return f"{ts} {lvl:<5} {lyr:<12} {evt} status={st}{rc_s}{dur_s}"


def _handle_logs(args: argparse.Namespace, *, http_client: Any | None = None) -> int:
    server = _resolve_server_url(getattr(args, "server", None))
    client, owns_client = _open_client(server, http_client=http_client)
    try:
        cmd = args.subcmd
        if cmd == "tail":
            if getattr(args, "step", ""):
                params = {
                    "tail_lines": int(getattr(args, "limit", 400)),
                }
                data = _check_resp(client.get(f"/api/research/runs/{args.run_id}/steps/{args.step}/log", params=params))
                _emit(
                    data,
                    as_json=args.as_json,
                    summary=str(data.get("content") or f"（步骤 {args.step} 暂无日志）"),
                )
                return 0
            params = {"limit": int(args.limit)}
            if args.level:
                params["level"] = args.level
            if args.layer:
                params["layer"] = args.layer
            data = _check_resp(client.get(f"/api/research/runs/{args.run_id}/events", params=params))
            events = data.get("events") or []
            if args.as_json:
                _emit(data, as_json=True)
            else:
                lines = [_format_event_line(ev) for ev in events if isinstance(ev, dict)]
                s = data.get("summary") or {}
                hdr = f"run={args.run_id} events={data.get('filtered_count', len(events))}/{data.get('total_events', len(events))} warn={s.get('warn_count', 0)} err={s.get('error_count', 0)}"
                _emit(data, as_json=False, summary="\n".join([hdr, *lines]))
            return 0

        if cmd == "failures":
            params = {"source": "runs", "level": "WARN", "since": args.since, "limit": int(args.limit)}
            if args.reason_code:
                params["reason_code"] = args.reason_code
            data = _check_resp(client.get("/api/logs/recent", params=params))
            items = data.get("items") or []
            if args.as_json:
                _emit(data, as_json=True)
            else:
                lines = [
                    f"{r.get('ts','')} {r.get('run_id','')} {r.get('symbol','')} status={r.get('status','')} warn={r.get('warn_count',0)} err={r.get('error_count',0)} codes={','.join(r.get('reason_codes') or [])}"
                    for r in items
                    if isinstance(r, dict)
                ]
                _emit(data, as_json=False, summary="\n".join([f"异常/告警运行记录 {len(items)} 条（since={args.since}）", *lines]))
            return 0

        if cmd == "recent":
            params = {"source": args.source, "limit": int(args.limit)}
            if args.level:
                params["level"] = args.level
            if args.reason_code:
                params["reason_code"] = args.reason_code
            if args.since:
                params["since"] = args.since
            data = _check_resp(client.get("/api/logs/recent", params=params))
            items = data.get("items") or []
            if args.as_json:
                _emit(data, as_json=True)
            else:
                if args.source == "runs":
                    lines = [
                        f"{r.get('ts','')} {r.get('run_id','')} {r.get('symbol','')} status={r.get('status','')} warn={r.get('warn_count',0)} err={r.get('error_count',0)}"
                        for r in items
                        if isinstance(r, dict)
                    ]
                else:
                    lines = [_format_event_line(r) for r in items if isinstance(r, dict)]
                _emit(data, as_json=False, summary="\n".join([f"source={args.source} count={len(items)}", *lines]))
            return 0

        raise RuntimeError(f"未知 logs 子命令：{cmd}")
    finally:
        if owns_client:
            client.close()


def run_service_cli(argv: list[str], *, http_client: Any | None = None) -> int:
    """Entry point for `ai-desk {research,inbox,data,track,loop,logs} ...`."""
    if not argv:
        print("Usage: ai-desk {research|inbox|data|track|loop|logs|wiki|curate-sessions} ...", file=sys.stderr)
        return 2

    domain = argv[0]
    rest = argv[1:]

    try:
        if domain == "track":
            from .portfolio_tracker import run_track_cli

            return run_track_cli(rest, http_client=http_client)

        if domain == "loop":
            p = argparse.ArgumentParser(prog="ai-desk loop", description="AI Desk knowledge loop CLI")
            sub = p.add_subparsers(dest="subcmd", required=True)
            sp_st = sub.add_parser("status", help="Show loop scheduler status and recent runs")
            sp_st.add_argument("--server", default=None)
            sp_st.add_argument("--json", action="store_true", dest="as_json")

            sp_run = sub.add_parser("run", help="Trigger a loop job immediately")
            sp_run.add_argument(
                "job_key",
                choices=["daily_sprout", "nightly_curate", "cluster_mature", "conflict_scan", "primary_watch"],
            )
            sp_run.add_argument("--dry-run", action="store_true", help="Run without writing inbox docs or advancing watermarks")
            sp_run.add_argument("--server", default=None)
            sp_run.add_argument("--json", action="store_true", dest="as_json")

            sp_q = sub.add_parser("questions", help="List active questions in Question Tank")
            sp_q.add_argument("--status", default="open")
            sp_q.add_argument("--server", default=None)
            sp_q.add_argument("--json", action="store_true", dest="as_json")

            args = p.parse_args(rest)
            return _handle_loop(args, http_client=http_client)

        if domain == "research":
            p = argparse.ArgumentParser(prog="ai-desk research", description="AI Desk unified research service CLI")
            sub = p.add_subparsers(dest="subcmd", required=True)

            p_run = sub.add_parser("run", help="Submit (and optionally wait for) a research run")
            p_run.add_argument("symbol", help="Ticker/symbol, e.g. 00700.HK / AAPL / 600519.SH")
            p_run.add_argument("--period", default="")
            p_run.add_argument("--company-name", default="")
            p_run.add_argument("--prompt", default="")
            p_run.add_argument("--rings", default="", help="Comma-separated rings: 3r,risk,teardown")
            p_run.add_argument("--steps", default="", help="Explicit comma-separated steps")
            p_run.add_argument("--engine", choices=["auto", "pi_fastpath", "geminidock", "pi", "hybrid"], default="auto")
            p_run.add_argument("--bundle", default="")
            p_run.add_argument("--manifest", default="")
            p_run.add_argument("--ir-root", default="")
            p_run.add_argument("--db-root", default="")
            p_run.add_argument("--peers", action="append", default=[])
            p_run.add_argument("--case-id", default="")
            p_run.add_argument("--as-of", default="", help="Time-lock cutoff YYYY-MM-DD (enables fail-closed isolation)")
            p_run.add_argument("--no-prior-context", action="store_true")
            p_run.add_argument("--prior-file", default="")
            p_run.add_argument("--work-data-root", default="")
            p_run.add_argument("--archive-root", default="")
            p_run.add_argument("--export-audit-dir", default="")
            p_run.add_argument("--dry-run", action="store_true", help="Compile briefs without running LLM generation")
            p_run.add_argument("--allow-fallback", action="store_true")
            p_run.add_argument("--wait", action="store_true")
            p_run.add_argument("--poll-interval", type=float, default=5.0)
            p_run.add_argument("--timeout", type=float, default=0.0)
            p_run.add_argument("--out-dir", default="", help="Materialize reports & audit_meta.json into local directory")
            p_run.add_argument("--server", default=None)
            p_run.add_argument("--json", action="store_true", dest="as_json")

            for name, help_txt in (
                ("status", "Get run status"),
                ("cancel", "Cancel a running research run"),
            ):
                sp = sub.add_parser(name, help=help_txt)
                sp.add_argument("run_id")
                sp.add_argument("--server", default=None)
                sp.add_argument("--json", action="store_true", dest="as_json")

            p_rep = sub.add_parser("reports", help="Fetch reports (and optional audit_meta.json) for a run")
            p_rep.add_argument("run_id")
            p_rep.add_argument("--out-dir", default="")
            p_rep.add_argument("--server", default=None)
            p_rep.add_argument("--json", action="store_true", dest="as_json")

            p_ls = sub.add_parser("list", help="List recent research runs")
            p_ls.add_argument("--limit", type=int, default=20)
            p_ls.add_argument("--server", default=None)
            p_ls.add_argument("--json", action="store_true", dest="as_json")

            p_gate = sub.add_parser("gate", help="Submit human gate decision for a waiting_human run")
            p_gate.add_argument("run_id")
            p_gate.add_argument("--action", choices=["continue", "continue_partial", "stop_and_archive", "stop"], required=True)
            p_gate.add_argument("--rings", default="", help="Optional comma-separated rings for continue_partial")
            p_gate.add_argument("--note", default="", help="Optional human guidance note injected into Wave-2")
            p_gate.add_argument("--server", default=None)
            p_gate.add_argument("--json", action="store_true", dest="as_json")

            p_batch = sub.add_parser("batch", help="Submit a batch research job for holdings or custom symbols")
            p_batch.add_argument("--scope", choices=["holdings", "custom"], default="holdings")
            p_batch.add_argument("--symbols", default="", help="Comma-separated symbols when --scope custom")
            p_batch.add_argument("--period", default="")
            p_batch.add_argument("--rings", default="risk,3r,teardown")
            p_batch.add_argument("--engine", choices=["auto", "pi_fastpath", "geminidock", "pi"], default="auto")
            p_batch.add_argument("--topology", default="risk_first_gate")
            p_batch.add_argument("--concurrency", type=int, default=0)
            p_batch.add_argument("--wait", action="store_true")
            p_batch.add_argument("--poll-interval", type=float, default=2.0)
            p_batch.add_argument("--timeout", type=float, default=0.0)
            p_batch.add_argument("--server", default=None)
            p_batch.add_argument("--json", action="store_true", dest="as_json")

            p_qs = sub.add_parser("quota-stats", help="Query quota pool usage and circuit breaker status")
            p_qs.add_argument("--days", type=int, default=14)
            p_qs.add_argument("--group-by", default="day")
            p_qs.add_argument("--server", default=None)
            p_qs.add_argument("--json", action="store_true", dest="as_json")

            args = p.parse_args(rest)
            return _handle_research(args, http_client=http_client)

        if domain == "inbox":
            p = argparse.ArgumentParser(prog="ai-desk inbox", description="AI Desk inbox submission service CLI")
            sub = p.add_subparsers(dest="subcmd", required=True)

            p_sub = sub.add_parser("submit", help="Submit markdown/html/pdf into inbox")
            p_sub.add_argument("--file", default="", help="File path or '-' for stdin")
            p_sub.add_argument("--text", default=None, help="Inline text content")
            p_sub.add_argument("--title", default="")
            p_sub.add_argument("--format", choices=["auto", "markdown", "html"], default="auto")
            p_sub.add_argument("--source-key", default="")
            p_sub.add_argument("--source-hint", default="CLI 投递")
            p_sub.add_argument("--parse-mode", choices=["auto", "fast", "mineru"], default="auto")
            p_sub.add_argument("--no-auto-format", action="store_true", help="Disable LLM auto-formatting on submit")
            p_sub.add_argument("--ingest-meta", default="", help="Optional JSON object string for ingest_meta")
            p_sub.add_argument("--server", default=None)
            p_sub.add_argument("--json", action="store_true", dest="as_json")

            p_url = sub.add_parser("url", help="Fetch and submit a web/article/PDF URL into inbox")
            p_url.add_argument("url")
            p_url.add_argument("--title", default="")
            p_url.add_argument("--source-hint", default="CLI 投递")
            p_url.add_argument("--parse-mode", choices=["auto", "fast", "mineru"], default="auto")
            p_url.add_argument("--server", default=None)
            p_url.add_argument("--json", action="store_true", dest="as_json")

            p_ls = sub.add_parser("list", help="List inbox documents")
            p_ls.add_argument("--limit", type=int, default=20)
            p_ls.add_argument("--status", default="all")
            p_ls.add_argument("--q", default="")
            p_ls.add_argument("--server", default=None)
            p_ls.add_argument("--json", action="store_true", dest="as_json")

            args = p.parse_args(rest)
            return _handle_inbox(args, http_client=http_client)

        if domain == "data":
            p = argparse.ArgumentParser(prog="ai-desk data", description="AI Desk data-pipeline facade CLI")
            sub = p.add_subparsers(dest="subcmd", required=True)
            sub.add_parser("doctor", help="Check data-pipeline runtime health")
            sub.add_parser("prepare", help="Prepare IR materials and build bundle.json (forwards extra flags)")
            sub.add_parser("build", help="Build bundle.json from local materials (forwards extra flags)")
            p_val = sub.add_parser("validate", help="Validate bundle.json via invest-shared")
            p_val.add_argument("bundle")
            args, extra = p.parse_known_args(rest)
            return _handle_data(args, extra)

        if domain == "logs":
            p = argparse.ArgumentParser(prog="ai-desk logs", description="AI Desk observability logs CLI")
            sub = p.add_subparsers(dest="subcmd", required=True)

            sp_tail = sub.add_parser("tail", help="Inspect events or step log for a research run")
            sp_tail.add_argument("run_id")
            sp_tail.add_argument("--level", default="")
            sp_tail.add_argument("--layer", default="")
            sp_tail.add_argument("--step", default="", help="Read full raw step log instead of events.jsonl")
            sp_tail.add_argument("--limit", type=int, default=500)
            sp_tail.add_argument("--server", default=None)
            sp_tail.add_argument("--json", action="store_true", dest="as_json")

            sp_fail = sub.add_parser("failures", help="List failed/warned runs from runs_index.jsonl")
            sp_fail.add_argument("--since", default="7d")
            sp_fail.add_argument("--reason-code", default="")
            sp_fail.add_argument("--limit", type=int, default=50)
            sp_fail.add_argument("--server", default=None)
            sp_fail.add_argument("--json", action="store_true", dest="as_json")

            sp_rec = sub.add_parser("recent", help="Query recent service or run logs")
            sp_rec.add_argument("--source", choices=["service", "runs"], default="service")
            sp_rec.add_argument("--level", default="")
            sp_rec.add_argument("--reason-code", default="")
            sp_rec.add_argument("--since", default="")
            sp_rec.add_argument("--limit", type=int, default=50)
            sp_rec.add_argument("--server", default=None)
            sp_rec.add_argument("--json", action="store_true", dest="as_json")

            args = p.parse_args(rest)
            return _handle_logs(args, http_client=http_client)

        raise RuntimeError(f"未知服务域：{domain}")
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
