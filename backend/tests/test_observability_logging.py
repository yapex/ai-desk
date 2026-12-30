"""Tests for AI Desk Phase 2 lightweight JSONL observability logging."""

from __future__ import annotations

import asyncio
import json
import os
import time
from datetime import datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from ai_desk.cli_client import run_service_cli
from ai_desk.config import Settings
from ai_desk.db import DeskStore
from ai_desk.desk_logger import (
    append_step_log,
    emit_run_event,
    emit_service_event,
    query_recent_logs,
    read_run_events,
    read_step_log,
    run_events_path,
    runs_index_path,
    safe_step_key,
    service_log_path,
)
from ai_desk.research_orchestrator import ResearchOrchestrator
from ai_desk.server import create_app


def _make_settings(tmp_path: Path) -> Settings:
    data_dir = tmp_path / "state"
    ir_dir = tmp_path / "ir-materials"
    db_dir = tmp_path / "invest-db"
    for d in (data_dir, ir_dir, db_dir):
        d.mkdir(parents=True, exist_ok=True)
    return Settings(
        data_dir=data_dir,
        ir_materials_dir=ir_dir,
        invest_db_dir=db_dir,
        gemini_dock_enabled=False,
        auto_init_playground=False,
    )


def test_desk_logger_rotation_and_retention(tmp_path: Path) -> None:
    data_dir = tmp_path / "state"
    logs_dir = data_dir / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)

    # Plant an expired rotated file (40 days old) and a yesterday active log
    old_day = (datetime.now().astimezone() - timedelta(days=40)).date().isoformat()
    old_file = logs_dir / f"ai_desk.{old_day}.jsonl"
    old_file.write_text('{"ts":"2020-01-01T00:00:00+08:00","level":"INFO","event":"old"}\n', encoding="utf-8")

    active = service_log_path(data_dir)
    yesterday = datetime.now().astimezone() - timedelta(days=1)
    y_day = yesterday.date().isoformat()
    active.write_text(
        json.dumps({"ts": yesterday.isoformat(timespec="milliseconds"), "level": "WARN", "event": "prev"}) + "\n",
        encoding="utf-8",
    )
    os.utime(active, (yesterday.timestamp(), yesterday.timestamp()))

    emit_service_event(data_dir, component="test", event="today.ok", level="INFO")

    assert (logs_dir / f"ai_desk.{y_day}.jsonl").is_file()
    assert not old_file.exists()
    assert active.is_file()

    res = query_recent_logs(data_dir, source="service", since="3d", limit=10)
    events = [item["event"] for item in res["items"]]
    assert "prev" in events
    assert "today.ok" in events


def test_step_log_safety_and_untruncated_read(tmp_path: Path) -> None:
    work_dir = tmp_path / "run-1"
    with pytest.raises(ValueError):
        safe_step_key("../escape")
    with pytest.raises(ValueError):
        safe_step_key("a/b")
    with pytest.raises(ValueError):
        safe_step_key("..")

    # Write >6000 chars across multiple lines
    lines = [f"line-{i:03d} " + ("x" * 60) for i in range(100)]
    for ln in lines:
        append_step_log(work_dir, "teardown", ln)

    full = read_step_log(work_dir, "teardown", tail_lines=500, max_bytes=131072)
    assert full["exists"] is True
    assert full["truncated"] is False
    assert full["size_bytes"] > 6000
    assert full["line_count"] == 100
    assert "line-000" in full["content"]
    assert "line-099" in full["content"]

    tailed = read_step_log(work_dir, "teardown", tail_lines=10, max_bytes=2048)
    assert tailed["truncated"] is True
    assert tailed["line_count"] <= 10
    assert "line-099" in tailed["content"]


def test_orchestrator_pi_pipeline_events_step_logs_and_reconcile(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    store = DeskStore(settings)

    long_traces = [f"trace-{i:03d}: " + ("A" * 70) for i in range(80)]  # > 6000 chars

    async def fake_auth_check(provider: str, model: str) -> tuple[int, str, str]:
        return 0, "", ""

    async def fake_pi_runner(**kwargs):
        rf = Path(kwargs["report_file"])
        rf.write_text("# 拆解报告\n\n测试内容。" * 10, encoding="utf-8")
        return {
            "ok": True,
            "cancelled": False,
            "session_id": "sess-1",
            "tool_traces": long_traces,
            "reply": "# ok",
        }

    async def fake_l0_gate(cfg, step_key: str, report_path: Path):
        return {
            "passed": False,
            "exit_code": 1,
            "engine": "accept_report.py",
            "output": "FAIL H1: " + ("G" * 2500),
        }

    orch = ResearchOrchestrator(
        settings,
        store,
        pi_runner_fn=fake_pi_runner,
        l0_gate_fn=fake_l0_gate,
        pi_auth_check_runner=fake_auth_check,
    )

    async def _run():
        run = await orch.start_run(
            symbol="600519.SH",
            company_name="贵州茅台",
            period="2025年报",
            steps=["teardown"],
            engine_override="pi",
        )
        rid = run["id"]
        task = orch._tasks.get(rid)
        if task is not None:
            await task
        return rid

    run_id = asyncio.run(_run())
    final_run = store.get_research_run(run_id)
    assert final_run is not None
    assert final_run["status"] == "done"

    # SQLite preview remains capped at <=2000 chars, while raw step log preserves all >6000 chars
    step_rec = final_run["step_records"][0]
    assert len(step_rec["log_tail"]) <= 2000

    step_log = orch.read_run_step_log(run_id, "teardown", tail_lines=500, max_bytes=131072)
    assert step_log is not None and step_log["exists"] is True
    assert step_log["size_bytes"] > 6000
    assert "trace-000" in step_log["content"]
    assert "trace-079" in step_log["content"]

    l0_log = orch.read_run_step_log(run_id, "teardown_l0", tail_lines=500, max_bytes=131072)
    assert l0_log is not None and l0_log["size_bytes"] > 2500

    ev_payload = orch.read_run_events(run_id)
    assert ev_payload is not None and ev_payload["exists"] is True
    event_names = [e["event"] for e in ev_payload["events"]]
    assert "run.start" in event_names
    assert "step.start" in event_names
    assert "l0.gate" in event_names
    assert "step.end" in event_names
    assert "run.end" in event_names
    assert "GATE_FAIL" in ev_payload["summary"]["reason_codes"]
    assert {s["step_key"] for s in ev_payload["step_logs"]} >= {"teardown", "teardown_l0"}

    # runs_index.jsonl recorded the run with GATE_FAIL
    idx = query_recent_logs(settings.data_dir, source="runs", reason_code="GATE_FAIL", limit=10)
    assert any(item["run_id"] == run_id for item in idx["items"])

    # Reconcile interrupted run writes RUN_INTERRUPTED event & index row
    stale_wd = settings.research_runs_dir / "run-stale"
    stale_wd.mkdir(parents=True, exist_ok=True)
    store.create_research_run(
        run_id="run-stale",
        symbol="AAPL",
        canonical_code="AAPL",
        company_name="Apple",
        period="FY2025",
        user_prompt="test",
        intent_kind="broad",
        steps=["3r"],
        engine="pi",
        status="running",
        work_dir=str(stale_wd),
    )
    store.upsert_research_step(run_id="run-stale", step_key="3r", label="3R", status="running")
    assert orch.reconcile_interrupted_runs() == 1
    stale_evs = read_run_events(run_events_path(stale_wd))
    assert "RUN_INTERRUPTED" in stale_evs["summary"]["reason_codes"]
    assert runs_index_path(settings.data_dir).is_file()


def test_http_middleware_endpoints_and_logs_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    settings = _make_settings(tmp_path)

    async def _mock_probe(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"ok": True})

    app = create_app(settings, extension_probe_transport=httpx.MockTransport(_mock_probe))
    with TestClient(app) as client:
        # 1. X-Request-Id header & 404 logged to ai_desk.jsonl
        r_nf = client.get("/api/research/runs/nonexistent")
        assert r_nf.status_code == 404
        assert r_nf.headers.get("X-Request-Id", "").startswith("req_")

        # 2. Extension probe logged
        r_probe = client.post("/api/extensions/probe", json={"service": "mineru", "url": "http://127.0.0.1:9999"})
        assert r_probe.status_code == 200
        assert r_probe.json()["ok"] is True

        # 3. Seed a run with events.jsonl, step log, and runs_index entry
        store = DeskStore(settings)
        wd = settings.research_runs_dir / "run-demo"
        wd.mkdir(parents=True, exist_ok=True)
        store.create_research_run(
            run_id="run-demo",
            symbol="00700.HK",
            canonical_code="00700.HK",
            company_name="腾讯控股",
            period="2025年报",
            user_prompt="排雷",
            intent_kind="risk",
            steps=["risk"],
            engine="pi",
            status="error",
            work_dir=str(wd),
        )
        ep = run_events_path(wd)
        emit_run_event(ep, run_id="run-demo", layer="orchestrator", component="test", event="run.start", symbol="00700.HK")
        emit_run_event(
            ep,
            run_id="run-demo",
            layer="gate",
            component="risk-scan.lint",
            event="gate.result",
            level="ERROR",
            status="fail",
            reason_code="GATE_FAIL",
            symbol="00700.HK",
        )
        append_step_log(wd, "risk", "step line 1\nstep line 2")
        from ai_desk.desk_logger import append_runs_index

        append_runs_index(
            settings.data_dir,
            run_id="run-demo",
            symbol="00700.HK",
            period="2025年报",
            engine="pi",
            status="error",
            duration_ms=1234.5,
            events_path=ep,
        )

        # 4. Endpoints
        r_ev = client.get("/api/research/runs/run-demo/events", params={"level": "ERROR"})
        assert r_ev.status_code == 200
        assert r_ev.json()["filtered_count"] == 1
        assert r_ev.json()["events"][0]["reason_code"] == "GATE_FAIL"

        r_log = client.get("/api/research/runs/run-demo/steps/risk/log")
        assert r_log.status_code == 200
        assert "step line 2" in r_log.json()["content"]

        r_bad = client.get("/api/research/runs/run-demo/steps/bad$key/log")
        assert r_bad.status_code == 400

        r_srv = client.get("/api/logs/recent", params={"source": "service", "limit": 20})
        assert r_srv.status_code == 200
        srv_events = [item["event"] for item in r_srv.json()["items"]]
        assert "http.client_error" in srv_events
        assert "extension.probe" in srv_events

        r_runs = client.get("/api/logs/recent", params={"source": "runs", "level": "ERROR", "since": "1d"})
        assert r_runs.status_code == 200
        assert any(it["run_id"] == "run-demo" for it in r_runs.json()["items"])

        # 5. CLI `ai-desk logs`
        assert run_service_cli(["logs", "tail", "run-demo", "--json"], http_client=client) == 0
        out_tail = json.loads(capsys.readouterr().out)
        assert out_tail["total_events"] == 2

        assert run_service_cli(["logs", "tail", "run-demo", "--step", "risk"], http_client=client) == 0
        assert "step line 1" in capsys.readouterr().out

        assert run_service_cli(["logs", "failures", "--since", "7d", "--json"], http_client=client) == 0
        out_fail = json.loads(capsys.readouterr().out)
        assert any(it["run_id"] == "run-demo" for it in out_fail["items"])

        assert run_service_cli(["logs", "recent", "--source", "service", "--limit", "10"], http_client=client) == 0
        assert "source=service" in capsys.readouterr().out
