"""Tests for Stage 2: find_existing_bundle fix, compile_error.log, Wave 0 Data Quality Gate,
GET /api/research/runs/{id}/data-quality, and Wave 0 three-action gate-decision."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from ai_desk.config import Settings
from ai_desk.db import DeskStore
from ai_desk.research_fastpath import ChannelRouter, PiFastpathRunner, find_existing_bundle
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
    )


def test_find_existing_bundle_prefers_canonical_fy_and_newest_mtime(tmp_path: Path) -> None:
    """600519 regression: must pick 600519/bundles/FY2026Q3.json over stale sh600519/bundles/2026Q3.json."""
    settings = _make_settings(tmp_path)
    old_dir = settings.invest_db_dir / "sh600519" / "bundles"
    new_dir = settings.invest_db_dir / "600519" / "bundles"
    old_dir.mkdir(parents=True)
    new_dir.mkdir(parents=True)

    old_bundle = old_dir / "2026Q3.json"
    new_bundle = new_dir / "FY2026Q3.json"
    old_bundle.write_text("{}", encoding="utf-8")
    new_bundle.write_text("{}", encoding="utf-8")
    os.utime(old_bundle, (1700000000, 1700000000))
    os.utime(new_bundle, (1750000000, 1750000000))

    picked, _manifest = find_existing_bundle(
        settings,
        canonical_code="sh600519",
        symbol="600519.SH",
        period="FY2026Q3",
    )
    assert picked == new_bundle

    # Even if non-FY file has a slightly newer mtime, canonical FY key wins
    os.utime(old_bundle, (1760000000, 1760000000))
    picked2, _ = find_existing_bundle(
        settings,
        canonical_code="sh600519",
        symbol="600519.SH",
        period="FY2026Q3",
    )
    assert picked2 == new_bundle


def test_compile_error_writes_log_and_preserves_up_to_2000_chars(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    store = DeskStore(settings)
    router = ChannelRouter()

    long_err_lines = "\n".join(f"[ERROR] field_{i} missing mandatory period FY2026Q3" for i in range(1, 30))

    async def fake_prepare(**_kw: Any):
        bp = tmp_path / "b.json"
        bp.write_text("{}", encoding="utf-8")
        return bp, None, None

    async def fake_compile(**_kw: Any):
        return {
            "ok": False,
            "validation": {
                "passed": False,
                "rings": {"risk-scan": {"ok": False, "output": long_err_lines}},
            },
        }

    runner = PiFastpathRunner(settings, store, router, prepare_fn=fake_prepare, compile_fn=fake_compile)
    work_dir = tmp_path / "run_err"
    work_dir.mkdir()
    run = store.create_research_run(
        symbol="600519.SH",
        canonical_code="sh600519",
        company_name="贵州茅台",
        period="FY2026Q3",
        user_prompt="test",
        intent_kind="company_workup",
        engine="pi_fastpath",
        steps=["risk", "3r", "teardown"],
        work_dir=str(work_dir),
    )

    try:
        asyncio.run(
            runner.execute_pipeline(
                run_id=run["id"],
                symbol="600519.SH",
                canonical_code="sh600519",
                company_name="贵州茅台",
                period="FY2026Q3",
                steps=["risk", "3r", "teardown"],
                work_dir=work_dir,
            )
        )
        assert False, "expected RuntimeError"
    except RuntimeError as exc:
        msg = str(exc)
        assert "validation[risk-scan]" in msg
        assert "[ERROR] field_1" in msg
        assert len(msg) <= 2000

    err_log = work_dir / "compiled" / "compile_error.log"
    assert err_log.is_file()
    saved = json.loads(err_log.read_text(encoding="utf-8"))
    assert saved["validation"]["passed"] is False


def test_wave0_dq_gate_auto_reprepares_once_and_pauses_zero_token(tmp_path: Path) -> None:
    """Wave 0: red DQ triggers 1 auto-reprepare, still red -> waiting_human:data_quality_gate with 0 LLM calls."""
    settings = _make_settings(tmp_path)
    store = DeskStore(settings)
    router = ChannelRouter()

    prepare_calls: list[bool] = []
    pi_calls: list[str] = []

    async def fake_prepare(*, force_refresh: bool = False, **_kw: Any):
        prepare_calls.append(force_refresh)
        bp = tmp_path / "b.json"
        bp.write_text("{}", encoding="utf-8")
        return bp, None, None

    async def fake_compile(*, out_dir: Path, **_kw: Any):
        dq_full = {
            "schema_version": "1.0",
            "grade": "red",
            "badge": "🔴 数据阻断",
            "gate_passed": False,
            "headline": "同比基期 FY2025Q3 营收漏抓",
            "summary_counts": {
                "blocking": 1,
                "warning": 0,
                "info": 0,
                "by_reason": {"missed_extract": 1, "basis_anomaly": 0, "undisclosed": 0, "industry_na": 0},
            },
            "items": [{"footnote_no": 1, "field": "total_revenue", "period": "FY2025Q3", "severity": "blocking", "reason_code": "missed_extract", "reason_zh": "缺基期"}],
        }
        dq_path = out_dir / "data_quality_report.json"
        dq_path.write_text(json.dumps(dq_full, ensure_ascii=False), encoding="utf-8")
        (out_dir / "brief_risk-scan.md").write_text("brief", encoding="utf-8")
        return {"ok": True, "data_quality_json": str(dq_path), "data_quality": dq_full}

    async def fake_pi(**_kw: Any):
        pi_calls.append("called")
        return {"ok": True, "text": "unused", "wall_ms": 10}

    runner = PiFastpathRunner(
        settings,
        store,
        router,
        prepare_fn=fake_prepare,
        compile_fn=fake_compile,
        pi_exec_fn=fake_pi,
    )
    work_dir = tmp_path / "run_dq"
    work_dir.mkdir()
    run = store.create_research_run(
        symbol="00700.HK",
        canonical_code="hk00700",
        company_name="腾讯控股",
        period="FY2026Q3",
        user_prompt="test",
        intent_kind="company_workup",
        engine="pi_fastpath",
        steps=["risk", "3r", "teardown"],
        work_dir=str(work_dir),
    )

    res = asyncio.run(
        runner.execute_pipeline(
            run_id=run["id"],
            symbol="00700.HK",
            canonical_code="hk00700",
            company_name="腾讯控股",
            period="FY2026Q3",
            steps=["risk", "3r", "teardown"],
            work_dir=work_dir,
        )
    )
    assert prepare_calls == [False, True]
    assert pi_calls == []  # 0 Token spent!
    assert res["status"] == "waiting_human"
    assert res["current_step"] == "waiting_human:data_quality_gate"
    dq_snap = (res.get("l0_summary") or {}).get("data_quality") or {}
    assert dq_snap["grade"] == "red"
    assert dq_snap["auto_reprepared"] is True


def test_wave0_api_data_quality_and_three_gate_actions(tmp_path: Path) -> None:
    """Test GET /api/research/runs/{id}/data-quality and Wave 0 gate-decision actions."""
    settings = _make_settings(tmp_path)
    app = create_app(settings)
    client = TestClient(app)

    store = DeskStore(settings)

    # 1) Create a run paused at Wave 0 with data_quality_report.json on disk
    wdir = settings.research_runs_dir / "run-dq-api"
    (wdir / "compiled").mkdir(parents=True)
    dq_payload = {
        "grade": "red",
        "badge": "🔴 数据阻断",
        "gate_passed": False,
        "headline": "分众营收口径异常",
        "summary_counts": {"blocking": 1, "warning": 0, "info": 0},
        "items": [{"footnote_no": 1, "field": "operating_revenue", "period": "FY2025", "severity": "blocking", "reason_code": "basis_anomaly", "reason_zh": "抽错行"}],
    }
    (wdir / "compiled" / "data_quality_report.json").write_text(json.dumps(dq_payload, ensure_ascii=False), encoding="utf-8")

    run = store.create_research_run(
        symbol="002027.SZ",
        canonical_code="sz002027",
        company_name="分众传媒",
        period="FY2026Q3",
        user_prompt="test",
        intent_kind="company_workup",
        engine="pi_fastpath",
        steps=["risk", "3r", "teardown"],
        work_dir=str(wdir),
    )
    store.upsert_research_step(run_id=run["id"], step_key="risk", label="排雷", status="paused")
    store.update_research_run(
        run["id"],
        status="waiting_human",
        current_step="waiting_human:data_quality_gate",
        l0_summary={"data_quality": {"grade": "red", "badge": "🔴 数据阻断", "gate_passed": False}},
    )

    r_dq = client.get(f"/api/research/runs/{run['id']}/data-quality")
    assert r_dq.status_code == 200
    body = r_dq.json()
    assert body["available"] is True
    assert body["source"] == "file"
    assert body["data_quality"]["items"][0]["field"] == "operating_revenue"

    # Invalid action on Wave 0 gate returns 400
    r_bad = client.post(
        f"/api/research/runs/{run['id']}/gate-decision",
        json={"action": "continue_partial"},
    )
    assert r_bad.status_code == 400

    # stop_and_archive transitions to done_gated and records gate_type='data_quality_gate'
    r_stop = client.post(
        f"/api/research/runs/{run['id']}/gate-decision",
        json={"action": "stop_and_archive", "human_note": "先修数再跑"},
    )
    assert r_stop.status_code == 200
    stopped = r_stop.json()["run"]
    assert stopped["status"] == "done_gated"
    assert stopped["human_decision"]["gate_type"] == "data_quality_gate"
    assert stopped["human_decision"]["action"] == "stop_and_archive"
    assert len(stopped["human_decision"]["decisions"]) == 1


def test_wave0_continue_with_gaps_and_retry_prepare_orchestrator(tmp_path: Path) -> None:
    """Orchestrator submit_gate_decision supports continue_with_gaps and retry_prepare on Wave 0."""
    settings = _make_settings(tmp_path)
    store = DeskStore(settings)
    orch = ResearchOrchestrator(settings, store)

    captured_calls: list[dict[str, Any]] = []

    async def fake_execute_pipeline(**kw: Any):
        captured_calls.append(kw)
        store.update_research_run(kw["run_id"], status="done", current_step="done")
        return store.get_research_run(kw["run_id"]) or {}

    orch._fastpath_runner.execute_pipeline = fake_execute_pipeline  # type: ignore[method-assign]

    async def _run_both() -> None:
        for act, exp_skip, exp_force in (
            ("continue_with_gaps", True, False),
            ("retry_prepare", False, True),
        ):
            r = store.create_research_run(
                symbol="00700.HK",
                canonical_code="hk00700",
                company_name="腾讯控股",
                period="FY2026Q3",
                user_prompt="test",
                intent_kind="company_workup",
                engine="pi_fastpath",
                steps=["risk", "3r", "teardown"],
                work_dir=str(tmp_path / f"w_{act}"),
            )
            store.update_research_run(
                r["id"],
                status="waiting_human",
                current_step="waiting_human:data_quality_gate",
            )
            await orch.submit_gate_decision(r["id"], action=act, human_note=f"note-{act}")
            task = orch._tasks.get(r["id"])
            if task is not None:
                await task
            last = captured_calls[-1]
            assert last["skip_dq_gate"] is exp_skip
            assert last["force_reprepare"] is exp_force
            assert last["resume_wave2_only"] is False

    asyncio.run(_run_both())
    assert len(captured_calls) == 2
