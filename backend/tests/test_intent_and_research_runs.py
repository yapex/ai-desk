"""Tests for M2: natural-language intent routing, unconfirmed zero-execution, and dual-engine orchestration."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from ai_desk.config import Settings
from ai_desk.db import DeskStore
from ai_desk.intent_router import classify_desk_intent
from ai_desk.research_orchestrator import ResearchOrchestrator, _build_prep_cli_args
from ai_desk.server import create_app


def test_intent_router_separates_general_precise_and_broad(tmp_path: Path) -> None:
    cfg = Settings(data_dir=tmp_path / "state")

    # 1) Pure general Q&A
    g1 = classify_desk_intent(cfg, text="我库里最近记了哪些关于定价权的笔记？")
    assert g1["kind"] == "general_qa"
    assert g1["draft_plan"] is None

    g2 = classify_desk_intent(cfg, text="巴菲特怎么看苹果的资本配置与回购？")
    assert g2["kind"] == "general_qa"

    # 2) Precise single-step research -> prep + teardown + auto_notify -> hybrid (Pi prep -> GeminiDock analysis)
    p = classify_desk_intent(cfg, text="帮我拆解腾讯最新一期财报")
    assert p["kind"] == "research_precise"
    assert p["draft_plan"]["canonical_code"] == "hk00700"
    assert p["draft_plan"]["selected_steps"] == ["prep", "teardown", "auto_notify"]
    assert p["draft_plan"]["recommended_engine"] == "hybrid"

    # 3) Broad company research -> full 3-piece default -> hybrid engine
    b = classify_desk_intent(cfg, text="我要分析腾讯这家公司")
    assert b["kind"] == "research_broad"
    assert set(["prep", "3r", "risk", "teardown"]).issubset(set(b["draft_plan"]["selected_steps"]))
    assert b["draft_plan"]["recommended_engine"] == "hybrid"

    # 4) VIC handoff -> configurable full 3-piece
    v = classify_desk_intent(
        cfg,
        text="转入投研",
        extra_company={"symbol": "usFICO", "name": "费埃哲", "from_vic": True},
    )
    assert v["kind"] == "research_broad"
    assert v["draft_plan"]["intent_kind"] == "vic"
    assert v["draft_plan"]["symbol"] == "FICO"


def test_research_run_requires_explicit_confirm_and_runs_pi_with_l0_gate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AI_DESK_WIKIS_JSON", "[]")
    cfg = Settings(data_dir=tmp_path / "state")
    calls: list[str] = []

    async def auth_ok(_b: str, _p: str):
        return 0, json.dumps({"status": "ready"}), ""

    async def prep_fn(spec: dict):
        calls.append(f"prep:{spec['symbol']}")
        b = Path(spec["work_dir"]) / "bundle.json"
        b.write_text("{}", encoding="utf-8")
        return {"ok": True, "bundle_path": str(b), "log_tail": "bundle ok"}

    async def pi_fn(**kwargs):
        calls.append(f"pi:{kwargs['step_key']}")
        Path(kwargs["report_file"]).write_text("# 2026Q3 财报拆解\n营收增长扎实。", encoding="utf-8")
        return {"ok": True, "session_id": "sess-1", "reply": "done", "tool_traces": ["bash: calc_verify.py"]}

    async def gate_fn(_s: Settings, step_key: str, _rp: Path):
        calls.append(f"l0:{step_key}")
        return {"passed": True, "exit_code": 0, "engine": "mock_l0", "output": "PASS"}

    app = create_app(
        cfg,
        pi_auth_check_runner=auth_ok,
        research_prep_runner=prep_fn,
        research_pi_runner=pi_fn,
        research_l0_gate_fn=gate_fn,
    )
    client = TestClient(app)

    # Calling /api/desk/intent MUST NOT start any execution
    ri = client.post("/api/desk/intent", json={"text": "帮我拆一下腾讯 2026Q3 财报"})
    assert ri.status_code == 200
    assert ri.json()["kind"] == "research_precise"
    assert calls == []

    # Explicit confirmation starts the standalone Pi run
    rs = client.post(
        "/api/research/runs",
        json={
            "symbol": "00700.HK",
            "company_name": "腾讯控股",
            "period": "2026Q3",
            "intent_kind": "precise",
            "steps": ["prep", "teardown", "auto_notify"],
            "engine": "pi",
        },
    )
    assert rs.status_code == 200
    run_id = rs.json()["run"]["id"]

    # Poll briefly until done
    for _ in range(40):
        rr = client.get(f"/api/research/runs/{run_id}")
        if rr.json()["run"]["status"] == "done":
            break
        asyncio.run(asyncio.sleep(0.05))
    final = client.get(f"/api/research/runs/{run_id}").json()["run"]
    assert final["status"] == "done"
    assert final["engine"] == "pi"
    assert final["l0_passed"] is True
    assert calls == ["prep:00700.HK", "pi:teardown", "l0:teardown"]

    rep = client.get(f"/api/research/runs/{run_id}/reports")
    assert rep.status_code == 200
    assert rep.json()["reports"][0]["key"] == "teardown"


def test_research_run_routes_full_3piece_to_geminidock(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AI_DESK_WIKIS_JSON", "[]")
    arch_dir = tmp_path / "archive"
    arch_dir.mkdir()
    run_arch = arch_dir / "SPGI_2026Q3__test"
    (run_arch / "reports").mkdir(parents=True)
    (run_arch / "reports" / "01_3r_SPGI.md").write_text("# 3R SPGI", encoding="utf-8")

    gd_calls: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST" and req.url.path == "/v1/jobs":
            body = json.loads(req.content.decode("utf-8"))
            assert body["task_type"] == "invest.workup"
            gd_calls.append("submit")
            return httpx.Response(202, json={"ok": True, "job": {"job_id": "gd-999", "status": "queued"}})
        if req.method == "GET" and req.url.path == "/v1/jobs/gd-999":
            gd_calls.append("poll")
            return httpx.Response(
                200,
                json={
                    "ok": True,
                    "job": {
                        "job_id": "gd-999",
                        "status": "done",
                        "result": {"archive_dir": str(run_arch), "l0_passed": True},
                    },
                },
            )
        return httpx.Response(404, json={"ok": False})

    cfg = Settings(data_dir=tmp_path / "state", gemini_dock_archive_dir=arch_dir)
    app = create_app(cfg, gemini_dock_transport=httpx.MockTransport(handler), gd_poll_interval_sec=0.01)
    client = TestClient(app)

    rs = client.post(
        "/api/research/runs",
        json={
            "symbol": "SPGI",
            "company_name": "标普全球",
            "period": "2026Q3",
            "steps": ["prep", "3r", "risk", "teardown", "auto_notify"],
            "engine": "geminidock",
        },
    )
    assert rs.status_code == 200
    run_id = rs.json()["run"]["id"]
    assert rs.json()["run"]["engine"] == "geminidock"

    for _ in range(40):
        st = client.get(f"/api/research/runs/{run_id}").json()["run"]["status"]
        if st == "done":
            break
        asyncio.run(asyncio.sleep(0.03))
    final = client.get(f"/api/research/runs/{run_id}").json()["run"]
    assert final["status"] == "done"
    assert final["archive_dir"] == str(run_arch)
    assert "submit" in gd_calls and "poll" in gd_calls
    assert client.get(f"/api/research/runs/{run_id}/reports").json()["reports"][0]["key"] == "3r"


def test_pi_run_returns_409_when_google_auth_expired(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AI_DESK_WIKIS_JSON", "[]")
    cfg = Settings(data_dir=tmp_path / "state")

    async def auth_fail(_b: str, _p: str):
        return 1, json.dumps({"status": "not_ready"}), "expired"

    client = TestClient(create_app(cfg, pi_auth_check_runner=auth_fail))
    r = client.post(
        "/api/research/runs",
        json={
            "symbol": "00700.HK",
            "steps": ["prep", "teardown"],
        },
    )
    assert r.status_code == 409
    assert r.json()["error"] == "pi_auth_expired"
    assert r.json()["reauth_available"] is True


def test_build_prep_cli_args_targets_single_step_and_period(tmp_path: Path) -> None:
    bundle_out = tmp_path / "bundle.json"

    a1 = _build_prep_cli_args("09961.HK", bundle_out, steps=["prep", "teardown", "auto_notify"], period="2026Q3")
    assert a1 == ["prepare", "09961.HK", "--target", "teardown", "--out", str(bundle_out), "--latest-only", "--period", "2026Q3"]

    a2 = _build_prep_cli_args("09961.HK", bundle_out, steps=["prep", "teardown"], period="最新一期")
    assert "--target" in a2 and a2[a2.index("--target") + 1] == "teardown"
    assert "--latest-only" in a2
    assert "--period" not in a2

    a3 = _build_prep_cli_args("09961.HK", bundle_out, steps=["prep", "3r", "risk", "teardown"], period="2026Q3")
    assert "--target" in a3 and a3[a3.index("--target") + 1] == "all"
    assert "--latest-only" not in a3
    assert "--period" in a3 and a3[a3.index("--period") + 1] == "2026Q3"


def _make_fake_uv_with_grandchild(dp_dir: Path, child_pid_file: Path) -> Path:
    scripts_dir = dp_dir / "scripts"
    scripts_dir.mkdir(parents=True, exist_ok=True)
    (scripts_dir / "data_pipeline.py").write_text("# stub\n", encoding="utf-8")
    fake_uv = dp_dir / "fake_uv.sh"
    fake_uv.write_text(
        f"""#!/bin/sh
/bin/sleep 60 &
echo "$!" > '{child_pid_file}'
echo "PROGRESS: fetching 09961.HK"
exec /bin/sleep 60
""",
        encoding="utf-8",
    )
    fake_uv.chmod(0o755)
    return fake_uv


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


@pytest.mark.asyncio
async def test_prep_step_timeout_kills_grandchild_and_captures_log_tail(tmp_path: Path) -> None:
    dp_dir = tmp_path / "dp"
    child_pid_file = tmp_path / "child.pid"
    fake_uv = _make_fake_uv_with_grandchild(dp_dir, child_pid_file)

    cfg = Settings(data_dir=tmp_path / "state", data_pipeline_dir=dp_dir, uv_bin=str(fake_uv))
    store = DeskStore(cfg)
    store.create_research_run(
        run_id="run-to",
        symbol="09961.HK",
        canonical_code="hk09961",
        company_name="携程集团",
        period="2026Q3",
        user_prompt="test",
        intent_kind="precise",
        steps=["prep", "teardown"],
        engine="pi",
        status="running",
        work_dir=str(tmp_path / "work"),
    )
    orch = ResearchOrchestrator(cfg, store, prep_timeout_sec=5.0)
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    res = await orch._run_prep_step(
        "run-to",
        "09961.HK",
        work_dir,
        steps=["prep", "teardown"],
        period="2026Q3",
        cancel_ev=asyncio.Event(),
    )
    assert res["ok"] is False
    assert res["cancelled"] is False
    assert "超时" in res["error"]
    assert "PROGRESS: fetching 09961.HK" in res["log_tail"]
    child_pid = int(child_pid_file.read_text(encoding="utf-8").strip())
    await asyncio.sleep(0.2)
    assert not _pid_alive(child_pid)


@pytest.mark.asyncio
async def test_prep_step_cancel_kills_grandchild(tmp_path: Path) -> None:
    dp_dir = tmp_path / "dp"
    child_pid_file = tmp_path / "child.pid"
    fake_uv = _make_fake_uv_with_grandchild(dp_dir, child_pid_file)

    cfg = Settings(data_dir=tmp_path / "state", data_pipeline_dir=dp_dir, uv_bin=str(fake_uv))
    store = DeskStore(cfg)
    store.create_research_run(
        run_id="run-cancel",
        symbol="09961.HK",
        canonical_code="hk09961",
        company_name="携程集团",
        period="2026Q3",
        user_prompt="test",
        intent_kind="precise",
        steps=["prep", "teardown"],
        engine="pi",
        status="running",
        work_dir=str(tmp_path / "work"),
    )
    orch = ResearchOrchestrator(cfg, store, prep_timeout_sec=15.0)
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    cancel_ev = asyncio.Event()

    async def trigger_cancel() -> None:
        for _ in range(40):
            if child_pid_file.is_file():
                break
            await asyncio.sleep(0.05)
        cancel_ev.set()

    c_task = asyncio.create_task(trigger_cancel())
    res = await orch._run_prep_step(
        "run-cancel",
        "09961.HK",
        work_dir,
        steps=["prep", "teardown"],
        period="2026Q3",
        cancel_ev=cancel_ev,
    )
    await c_task
    assert res["ok"] is False
    assert res["cancelled"] is True
    child_pid = int(child_pid_file.read_text(encoding="utf-8").strip())
    await asyncio.sleep(0.2)
    assert not _pid_alive(child_pid)


def test_research_run_marks_running_step_error_on_unhandled_exception(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AI_DESK_WIKIS_JSON", "[]")
    cfg = Settings(data_dir=tmp_path / "state")

    async def auth_ok(_b: str, _p: str):
        return 0, json.dumps({"status": "ready"}), ""

    async def prep_ok(spec: dict):
        b = Path(spec["work_dir"]) / "bundle.json"
        b.write_text("{}", encoding="utf-8")
        return {"ok": True, "bundle_path": str(b), "log_tail": "bundle ok"}

    async def pi_boom(**_kwargs):
        raise RuntimeError("boom: stream overflow")

    app = create_app(
        cfg,
        pi_auth_check_runner=auth_ok,
        research_prep_runner=prep_ok,
        research_pi_runner=pi_boom,
    )
    client = TestClient(app)
    rs = client.post(
        "/api/research/runs",
        json={
            "symbol": "09961.HK",
            "company_name": "携程集团",
            "period": "2026Q3",
            "intent_kind": "precise",
            "steps": ["prep", "teardown"],
            "engine": "pi",
        },
    )
    assert rs.status_code == 200
    run_id = rs.json()["run"]["id"]

    final = None
    for _ in range(40):
        final = client.get(f"/api/research/runs/{run_id}").json()["run"]
        if final["status"] in ("error", "done", "cancelled"):
            break
        asyncio.run(asyncio.sleep(0.05))
    assert final is not None
    assert final["status"] == "error"
    assert "boom: stream overflow" in final["error"]
    td_step = [s for s in final["step_records"] if s["step_key"] == "teardown"][0]
    assert td_step["status"] == "error"
    assert td_step["finished_at"] is not None
    assert "boom: stream overflow" in td_step["log_tail"]


def test_hybrid_pipeline_runs_pi_prep_then_geminidock_subset_rings_with_auto_notify(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AI_DESK_WIKIS_JSON", "[]")
    skills_root = tmp_path / "skills"
    td_dir = skills_root / "earnings-teardown"
    td_dir.mkdir(parents=True)
    (td_dir / "SKILL.md").write_text("---\nname: earnings-teardown\nversion: 4.2.1\n---\n", encoding="utf-8")

    arch_dir = tmp_path / "archive"
    arch_dir.mkdir()
    run_arch = arch_dir / "hk09961_2026Q3__hyb"
    (run_arch / "reports").mkdir(parents=True)
    (run_arch / "reports" / "03_teardown_hk09961.md").write_text("# 携程 2026Q3", encoding="utf-8")

    captured_gd: list[dict] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST" and req.url.path == "/v1/jobs":
            body = json.loads(req.content.decode("utf-8"))
            captured_gd.append(body)
            return httpx.Response(202, json={"ok": True, "job": {"job_id": "gd-hyb-1", "status": "queued"}})
        if req.method == "GET" and req.url.path == "/v1/jobs/gd-hyb-1":
            return httpx.Response(
                200,
                json={
                    "ok": True,
                    "job": {
                        "job_id": "gd-hyb-1",
                        "status": "done",
                        "result": {"archive_dir": str(run_arch), "l0_passed": True},
                    },
                },
            )
        return httpx.Response(404)

    async def auth_ok(_b: str, _p: str):
        return 0, json.dumps({"status": "ready"}), ""

    async def prep_fn(spec: dict):
        wd = Path(spec["work_dir"])
        b = wd / "bundle.json"
        m = wd / "bundle_manifest.json"
        b.write_text("{}", encoding="utf-8")
        m.write_text("{}", encoding="utf-8")
        return {"ok": True, "bundle_path": str(b), "manifest_path": str(m), "log_tail": "prep ok"}

    cfg = Settings(data_dir=tmp_path / "state", gemini_dock_archive_dir=arch_dir, invest_skills_dir=skills_root)
    client = TestClient(
        create_app(
            cfg,
            pi_auth_check_runner=auth_ok,
            research_prep_runner=prep_fn,
            gemini_dock_transport=httpx.MockTransport(handler),
            gd_poll_interval_sec=0.01,
        )
    )
    rs = client.post(
        "/api/research/runs",
        json={
            "symbol": "09961.HK",
            "company_name": "携程集团",
            "period": "2026Q3",
            "intent_kind": "precise",
            "steps": ["prep", "teardown", "auto_notify"],
        },
    )
    assert rs.status_code == 200
    run_id = rs.json()["run"]["id"]
    assert rs.json()["run"]["engine"] == "hybrid"

    final = None
    for _ in range(40):
        final = client.get(f"/api/research/runs/{run_id}").json()["run"]
        if final["status"] in ("done", "error", "cancelled"):
            break
        asyncio.run(asyncio.sleep(0.03))
    assert final is not None and final["status"] == "done"
    assert len(captured_gd) == 1
    gd_payload = captured_gd[0]["payload"]
    assert gd_payload["rings"] == ["teardown"]
    assert gd_payload["prepare_materials"] is False
    assert gd_payload["bundle_path"].endswith("bundle.json")
    assert gd_payload["manifest_path"].endswith("bundle_manifest.json")
    assert final["l0_summary"]["skill_versions"]["teardown"] == "4.2.1"
    notify_step = [s for s in final["step_records"] if s["step_key"] == "auto_notify"][0]
    assert notify_step["status"] == "done"


def test_intent_router_detects_existing_analysis_and_skill_version_change(tmp_path: Path) -> None:
    skills_root = tmp_path / "skills"
    td_dir = skills_root / "earnings-teardown"
    td_dir.mkdir(parents=True)
    skill_md = td_dir / "SKILL.md"
    skill_md.write_text("---\nname: earnings-teardown\nversion: 4.2.1\n---\n", encoding="utf-8")

    cfg = Settings(
        data_dir=tmp_path / "state",
        invest_skills_dir=skills_root,
        gemini_dock_archive_dir=tmp_path / "archive",
    )
    store = DeskStore(cfg)
    store.create_research_run(
        run_id="run-prev",
        symbol="09961.HK",
        canonical_code="hk09961",
        company_name="携程集团",
        period="2026Q3",
        user_prompt="拆解携程2026Q3",
        intent_kind="precise",
        steps=["prep", "teardown", "auto_notify"],
        engine="hybrid",
        status="done",
        work_dir=str(tmp_path / "work"),
    )
    store.upsert_research_step(run_id="run-prev", step_key="teardown", label="财报拆解", status="done")
    store.update_research_run(
        "run-prev",
        l0_summary={"all_passed": True, "skill_versions": {"teardown": "4.2.1"}},
    )

    same = classify_desk_intent(cfg, text="拆解携程 2026Q3 财报", store=store)
    hint1 = same["draft_plan"]["existing_analysis"]
    assert hint1 is not None
    assert hint1["run_id"] == "run-prev"
    assert hint1["skill_changed"] is False
    assert hint1["recommend_skip"] is True

    skill_md.write_text("---\nname: earnings-teardown\nversion: 4.3.0\n---\n", encoding="utf-8")
    bumped = classify_desk_intent(cfg, text="拆解携程 2026Q3 财报", store=store)
    hint2 = bumped["draft_plan"]["existing_analysis"]
    assert hint2 is not None
    assert hint2["skill_changed"] is True
    assert hint2["changed_skills"] == ["teardown"]
    assert hint2["recommend_skip"] is False


def test_reconcile_interrupted_runs_closes_stale_running_run_and_step(tmp_path: Path) -> None:
    cfg = Settings(data_dir=tmp_path / "state")
    store = DeskStore(cfg)
    store.create_research_run(
        run_id="run-stale",
        symbol="09961.HK",
        canonical_code="hk09961",
        company_name="携程集团",
        period="2026Q3",
        user_prompt="test",
        intent_kind="precise",
        steps=["prep", "teardown"],
        engine="hybrid",
        status="running",
        work_dir=str(tmp_path / "work"),
    )
    store.upsert_research_step(run_id="run-stale", step_key="prep", label="数据备料与原件", status="running")
    orch = ResearchOrchestrator(cfg, store)
    count = orch.reconcile_interrupted_runs()
    assert count == 1
    run = store.get_research_run("run-stale")
    assert run is not None and run["status"] == "error"
    assert "服务重启中断" in run["error"]
    assert run["step_records"][0]["status"] == "error"


def test_recent_research_dedupes_fy_period_and_shared_archive_dir(tmp_path: Path) -> None:
    from ai_desk.desk_radar import load_recent_research

    arch_root = tmp_path / "archive"
    shared_arch = arch_root / "AAPL_2026Q4__20261223-150825"
    shared_arch.mkdir(parents=True)
    other_arch = arch_root / "AAPL_2026Q4__20261223-140000"
    other_arch.mkdir(parents=True)
    (arch_root / "runs_index.json").write_text(
        json.dumps(
            {
                "runs": [
                    {
                        "run_id": "AAPL_2026Q4__20261223-150825",
                        "symbol": "AAPL",
                        "company_dir": "usAAPL",
                        "company_name": "苹果",
                        "period": "2026Q4",
                        "created_at": "2026-12-23T15:08:25+08:00",
                        "archive_dir": str(shared_arch),
                        "rings": ["teardown"],
                    },
                    {
                        "run_id": "AAPL_2026Q4__20261223-140000",
                        "symbol": "AAPL",
                        "company_dir": "usAAPL",
                        "company_name": "苹果",
                        "period": "FY2026Q4",
                        "created_at": "2026-12-23T14:00:00+08:00",
                        "archive_dir": str(other_arch),
                        "rings": ["teardown"],
                    },
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    cfg = Settings(data_dir=tmp_path / "state", gemini_dock_archive_dir=arch_root)
    store = DeskStore(cfg)
    store.create_research_run(
        run_id="run-aapl-local",
        symbol="AAPL",
        canonical_code="usAAPL",
        company_name="苹果",
        period="FY2026Q4",
        user_prompt="拆解苹果 Q4",
        intent_kind="precise",
        steps=["prep", "teardown"],
        engine="hybrid",
        status="done",
        work_dir=str(tmp_path / "work"),
    )
    store.update_research_run("run-aapl-local", archive_dir=str(shared_arch))

    items = load_recent_research(cfg, store=store, limit=10)
    aapl_items = [x for x in items if x["symbol"] == "AAPL"]
    assert len(aapl_items) == 1

    # Shared archive_dir dedupe even when periods look completely different
    store.create_research_run(
        run_id="run-aapl-arch-only",
        symbol="MSFT",
        canonical_code="usMSFT",
        company_name="微软",
        period="2026Q1",
        user_prompt="test",
        intent_kind="precise",
        steps=["prep", "teardown"],
        engine="hybrid",
        status="done",
        work_dir=str(tmp_path / "work2"),
    )
    store.update_research_run("run-aapl-arch-only", archive_dir=str(shared_arch))
    items2 = load_recent_research(cfg, store=store, limit=10)
    assert len([x for x in items2 if x.get("archive_dir") == str(shared_arch)]) == 1


def test_read_archive_reports_excludes_summary_from_business_tabs_and_keeps_internal_log(
    tmp_path: Path,
) -> None:
    from ai_desk.desk_radar import read_archive_reports

    arch_root = tmp_path / "archive"

    # 1) Legacy archive with reports/00_summary_*.md
    legacy_dir = arch_root / "AAPL_2026Q4__legacy"
    (legacy_dir / "reports").mkdir(parents=True)
    (legacy_dir / "reports" / "00_summary_AAPL_2026Q4.md").write_text("# 内部执行总表\n", encoding="utf-8")
    (legacy_dir / "reports" / "03_teardown_AAPL_2026Q4.md").write_text("# 苹果 Q4 拆解\n", encoding="utf-8")

    legacy_res = read_archive_reports(Settings(data_dir=tmp_path / "state", gemini_dock_archive_dir=arch_root), "AAPL_2026Q4__legacy")
    assert legacy_res is not None
    assert [r["key"] for r in legacy_res["reports"]] == ["teardown"]
    assert legacy_res["internal_log"] is not None
    assert legacy_res["internal_log"]["rel_path"] == "reports/00_summary_AAPL_2026Q4.md"

    # 2) New archive with logs/run_summary_*.md
    new_dir = arch_root / "AAPL_2026Q4__new"
    (new_dir / "reports").mkdir(parents=True)
    (new_dir / "logs").mkdir(parents=True)
    (new_dir / "logs" / "run_summary_AAPL_2026Q4.md").write_text("# 新版内部日志\n", encoding="utf-8")
    (new_dir / "reports" / "03_teardown_AAPL_2026Q4.md").write_text("# 苹果 Q4 拆解\n", encoding="utf-8")

    new_res = read_archive_reports(Settings(data_dir=tmp_path / "state", gemini_dock_archive_dir=arch_root), "AAPL_2026Q4__new")
    assert new_res is not None
    assert [r["key"] for r in new_res["reports"]] == ["teardown"]
    assert new_res["internal_log"] is not None
    assert new_res["internal_log"]["rel_path"] == "logs/run_summary_AAPL_2026Q4.md"


def test_bidirectional_host_container_path_mapping(monkeypatch: pytest.MonkeyPatch) -> None:
    from ai_desk.config import map_container_to_host_path, map_host_to_container_path

    monkeypatch.setenv(
        "AI_DESK_HOST_PATH_MAP",
        "/Users/Shared/workspace/gemini-dock/sandbox/archive=/data/addons/geminidock-archive;"
        "/Users/Shared/workspace/ir-materials=/data/ir-materials",
    )
    monkeypatch.setenv("AI_DESK_HOST_DATA_ROOT", "/Users/yapex/invest_data")

    # Container -> Host (longest prefix wins: /data/ir-materials before /data)
    assert (
        map_container_to_host_path("/data/state/research/run-1/bundle.json")
        == "/Users/yapex/invest_data/state/research/run-1/bundle.json"
    )
    assert (
        map_container_to_host_path("/data/addons/geminidock-archive/09961.HK_2026Q3__x")
        == "/Users/Shared/workspace/gemini-dock/sandbox/archive/09961.HK_2026Q3__x"
    )
    assert map_container_to_host_path("/data/ir-materials/hk09961") == "/Users/Shared/workspace/ir-materials/hk09961"
    assert map_container_to_host_path("/unrelated/path") == "/unrelated/path"

    # Host -> Container
    assert (
        map_host_to_container_path("/Users/Shared/workspace/gemini-dock/sandbox/archive/09961.HK_2026Q3__x")
        == "/data/addons/geminidock-archive/09961.HK_2026Q3__x"
    )
    assert (
        map_host_to_container_path("/Users/yapex/invest_data/state/research/run-1")
        == "/data/state/research/run-1"
    )

    # Also auto-derives /data mapping from compose env AI_DESK_DATA_ROOT when absolute, ignores relative ./invest_data
    monkeypatch.delenv("AI_DESK_HOST_DATA_ROOT", raising=False)
    monkeypatch.delenv("AI_DESK_HOST_PATH_MAP", raising=False)
    monkeypatch.setenv("AI_DESK_DATA_ROOT", "/Users/yapex/invest_data")
    assert map_container_to_host_path("/data/state/b.json") == "/Users/yapex/invest_data/state/b.json"
    monkeypatch.setenv("AI_DESK_DATA_ROOT", "./invest_data")
    assert map_container_to_host_path("/data/state/b.json") == "/data/state/b.json"


def test_hybrid_run_maps_outbound_bundle_and_inbound_host_archive_dir(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AI_DESK_WIKIS_JSON", "[]")
    data_dir = tmp_path / "container_data" / "state"
    arch_dir = tmp_path / "container_data" / "addons" / "geminidock-archive"
    run_arch = arch_dir / "09961.HK_2026Q3__mapped"
    (run_arch / "reports").mkdir(parents=True)
    (run_arch / "reports" / "03_teardown_09961.HK_2026Q3.md").write_text(
        "# 携程集团 FY2026Q3 财报拆解\n营收 192.53 亿元。\n",
        encoding="utf-8",
    )

    host_data_root = "/host/invest_data"
    host_archive_root = "/host/gemini-dock/sandbox/archive"
    container_data_root = str(tmp_path / "container_data")
    monkeypatch.setenv(
        "AI_DESK_HOST_PATH_MAP",
        f"{host_archive_root}={arch_dir};{host_data_root}={container_data_root}",
    )
    monkeypatch.delenv("AI_DESK_HOST_DATA_ROOT", raising=False)

    submitted_payloads: list[dict[str, Any]] = []

    async def prep_fn(spec: dict):
        b = Path(spec["work_dir"]) / "bundle.json"
        m = Path(spec["work_dir"]) / "manifest.json"
        b.write_text("{}", encoding="utf-8")
        m.write_text("{}", encoding="utf-8")
        return {"ok": True, "bundle_path": str(b), "manifest_path": str(m), "log_tail": "prep ok"}

    def gd_handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST" and req.url.path == "/v1/jobs":
            body = json.loads(req.content.decode("utf-8"))
            submitted_payloads.append(body["payload"])
            return httpx.Response(202, json={"ok": True, "job": {"job_id": "gd-map-1", "status": "queued"}})
        if req.method == "GET" and req.url.path == "/v1/jobs/gd-map-1":
            return httpx.Response(
                200,
                json={
                    "ok": True,
                    "job": {
                        "job_id": "gd-map-1",
                        "status": "done",
                        "result": {
                            "archive_dir": f"{host_archive_root}/09961.HK_2026Q3__mapped",
                            "l0_passed": True,
                        },
                    },
                },
            )
        return httpx.Response(404, json={"ok": False})

    async def auth_ok(_b: str, _p: str):
        return 0, json.dumps({"status": "ready"}), ""

    cfg = Settings(data_dir=data_dir, gemini_dock_archive_dir=arch_dir)
    app = create_app(
        cfg,
        pi_auth_check_runner=auth_ok,
        research_prep_runner=prep_fn,
        gemini_dock_transport=httpx.MockTransport(gd_handler),
        gd_poll_interval_sec=0.01,
    )
    client = TestClient(app)

    rs = client.post(
        "/api/research/runs",
        json={
            "symbol": "09961.HK",
            "company_name": "携程集团",
            "period": "2026Q3",
            "steps": ["prep", "teardown"],
            "engine": "hybrid",
        },
    )
    assert rs.status_code == 200
    run_id = rs.json()["run"]["id"]

    for _ in range(50):
        st = client.get(f"/api/research/runs/{run_id}").json()["run"]["status"]
        if st == "done":
            break
        asyncio.run(asyncio.sleep(0.03))

    assert len(submitted_payloads) == 1
    assert submitted_payloads[0]["bundle_path"].startswith(host_data_root + "/state/")
    assert submitted_payloads[0]["manifest_path"].startswith(host_data_root + "/state/")

    final = client.get(f"/api/research/runs/{run_id}").json()["run"]
    assert final["status"] == "done"
    assert final["archive_dir"] == str(run_arch)

    rep = client.get(f"/api/research/runs/{run_id}/reports")
    assert rep.status_code == 200
    assert [r["key"] for r in rep.json()["reports"]] == ["teardown"]

    # Also verify pre-existing DB rows with raw unmapped host archive_dir work on read even without map entry
    monkeypatch.delenv("AI_DESK_HOST_PATH_MAP", raising=False)
    store = DeskStore(cfg)
    store.create_research_run(
        run_id="run-legacy-host-arch",
        symbol="09961.HK",
        canonical_code="hk09961",
        company_name="携程集团",
        period="2026Q3",
        user_prompt="拆解",
        intent_kind="precise",
        steps=["teardown"],
        engine="hybrid",
        status="done",
        work_dir=str(tmp_path / "work_legacy"),
    )
    store.update_research_run(
        "run-legacy-host-arch",
        archive_dir="/Users/Shared/workspace/gemini-dock/sandbox/archive/09961.HK_2026Q3__mapped",
    )
    rep_legacy = client.get("/api/research/runs/run-legacy-host-arch/reports")
    assert rep_legacy.status_code == 200
    assert [r["key"] for r in rep_legacy.json()["reports"]] == ["teardown"]


def test_intent_router_matches_short_aliases_and_tracked_companies(tmp_path: Path) -> None:
    cfg = Settings(data_dir=tmp_path / "state")
    store = DeskStore(cfg)

    fz = classify_desk_intent(cfg, text="对分众重新做一次完整的三件套分析", store=store)
    assert fz["kind"] == "research_broad"
    assert fz["draft_plan"]["canonical_code"] == "sz002027"
    assert fz["draft_plan"]["symbol"] == "002027.SZ"

    hk = classify_desk_intent(cfg, text="帮我排雷一下海康", store=store)
    assert hk["kind"] == "research_precise"
    assert hk["draft_plan"]["canonical_code"] == "sz002415"

    store.upsert_tracked_company(
        canonical_code="usIDXX",
        symbol="IDXX",
        name="IDEXX实验室",
        market="US",
    )
    idx = classify_desk_intent(cfg, text="给IDEXX实验室做个三件套分析", store=store)
    assert idx["kind"] == "research_broad"
    assert idx["draft_plan"]["canonical_code"] == "usIDXX"
