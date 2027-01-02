"""Phase 1 tests: Migration v13, Risk-First Gate state machine, dual-quota policy,
ordered fallback_chain & circuit breaker, GeminiDock serial cap (batch_budget=1),
batch concurrency, and quota-stats API/CLI."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ai_desk.cli_client import run_service_cli
from ai_desk.config import Settings
from ai_desk.db import DeskStore as StateStore
from ai_desk.research_fastpath import ChannelRouter, PiFastpathRunner, evaluate_risk_gate
from ai_desk.research_orchestrator import ResearchOrchestrator
from ai_desk.server import create_app


def _make_settings(tmp_path: Path) -> Settings:
    data_dir = tmp_path / "state"
    return Settings(
        data_dir=data_dir,
        ir_materials_dir=tmp_path / "ir",
        invest_db_dir=tmp_path / "db",
        invest_skills_dir=tmp_path / "skills",
        gemini_dock_enabled=True,
    )


def test_migration_v13_and_waiting_human_survives_restart(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    store = StateStore(cfg)
    run_wait = store.create_research_run(
        symbol="09961.HK",
        company_name="携程集团",
        period="2026Q3",
        steps=["risk", "3r", "teardown"],
        engine="pi_fastpath",
        status="waiting_human",
        work_dir=str(tmp_path / "w1"),
        batch_id="batch-1",
        topology="risk_first_gate",
    )
    run_active = store.create_research_run(
        symbol="00700.HK",
        company_name="腾讯控股",
        period="2026Q3",
        steps=["risk", "3r", "teardown"],
        engine="pi_fastpath",
        status="running",
        work_dir=str(tmp_path / "w2"),
    )

    orch = ResearchOrchestrator(cfg, store)
    reconciled = orch.reconcile_interrupted_runs()
    assert reconciled == 1

    # waiting_human MUST survive restart untouched; running becomes error
    assert store.get_research_run(run_wait["id"])["status"] == "waiting_human"
    assert store.get_research_run(run_wait["id"])["batch_id"] == "batch-1"
    assert store.get_research_run(run_wait["id"])["topology"] == "risk_first_gate"
    assert store.get_research_run(run_active["id"])["status"] == "error"


def test_quota_policy_balanced_and_quota_save_routing() -> None:
    router = ChannelRouter()
    cfg = StateStore.default_research_fastpath_config()

    # balanced: high-priority -> pi_oauth first; routine/primary_watch -> geminidock_web first
    r_inter = router.resolve_route(cfg, task_class="interactive")
    assert r_inter[0]["quota_pool"] == "pi_oauth"
    r_hold = router.resolve_route(cfg, task_class="holdings_batch")
    assert r_hold[0]["quota_pool"] == "pi_oauth"
    r_watch = router.resolve_route(cfg, task_class="primary_watch")
    assert r_watch[0]["quota_pool"] == "geminidock_web"
    r_routine = router.resolve_route(cfg, task_class="watchlist_routine")
    assert r_routine[0]["quota_pool"] == "geminidock_web"

    # quota_save: all tasks route to geminidock_web unless explicit pi_fastpath override
    cfg_save = {**cfg, "quota_policy": "quota_save"}
    r_save = router.resolve_route(cfg_save, task_class="interactive")
    assert [n["quota_pool"] for n in r_save] == ["geminidock_web"]

    # speed_first: pi_oauth -> magpie -> geminidock_web
    cfg_speed = {**cfg, "quota_policy": "speed_first"}
    r_speed = router.resolve_route(cfg_speed, task_class="watchlist_routine")
    assert [n["quota_pool"] for n in r_speed] == ["pi_oauth", "magpie", "geminidock_web"]


@pytest.mark.asyncio
async def test_fallback_chain_429_and_circuit_breaker_cooldown(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    store = StateStore(cfg)
    fp_cfg = store.get_research_fastpath_config()
    fp_cfg["rate_limit_max_retries"] = 1
    store.set_research_fastpath_config(fp_cfg)
    router = ChannelRouter()

    calls: list[str] = []

    async def fake_pi_exec(*, prompt: str, provider: str, model: str, thinking: str, timeout_sec: int, **kw: Any) -> dict[str, Any]:
        calls.append(f"pi:{provider}")
        if provider == "google-ai-ultra":
            return {"ok": False, "error": "HTTP 429 quota exceeded", "text": "", "wall_ms": 5}
        if provider == "magpie":
            return {"ok": False, "error": "magpie 503 unavailable", "text": "", "wall_ms": 5}
        return {"ok": True, "text": "ok", "wall_ms": 10}

    async def fake_gd_exec(*, ring: str, **kw: Any) -> dict[str, Any]:
        calls.append("gd:gemini_dock")
        return {"ok": True, "text": "gd fallback judgment", "wall_ms": 15, "effective_model": "gemini-app-current"}

    runner = PiFastpathRunner(cfg, store, router, pi_exec_fn=fake_pi_exec, gd_exec_fn=fake_gd_exec)
    route = router.resolve_route(fp_cfg, task_class="interactive")
    fb_events: list[dict[str, Any]] = []
    rl_hits = [0]

    res = await runner._run_ring_with_fallback(
        ring="risk-scan",
        brief_text="test brief",
        symbol="09961.HK",
        period="2026Q3",
        company_name="携程集团",
        cfg=fp_cfg,
        route=route,
        fallback_events=fb_events,
        rate_limit_hits_ref=rl_hits,
    )
    assert res["ok"] is True
    assert res["quota_pool"] == "geminidock_web"
    assert res["effective_engine"] == "geminidock"
    assert rl_hits[0] >= 1
    assert len(fb_events) == 2
    assert fb_events[0]["from_pool"] == "pi_oauth" and fb_events[0]["to_pool"] == "magpie"
    assert fb_events[0]["circuit_opened"] is True  # quota_exhausted opens circuit immediately
    assert fb_events[1]["from_pool"] == "magpie" and fb_events[1]["to_pool"] == "geminidock_web"

    # Circuit breaker for pi-ultra is now OPEN; after cooldown_sec it transitions to half_open
    snaps = {b["id"]: b for b in router.snapshot_breakers(fp_cfg)}
    assert snaps["pi-ultra"]["status"] == "open"
    snaps_later = {b["id"]: b for b in router.snapshot_breakers(fp_cfg, now=1e12)}
    assert snaps_later["pi-ultra"]["status"] == "half_open"


@pytest.mark.asyncio
async def test_geminidock_serial_cap_enforces_batch_budget_1(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    store = StateStore(cfg)
    router = ChannelRouter()

    fp_cfg = store.get_research_fastpath_config()
    fp_cfg["quota_policy"] = "quota_save"
    fp_cfg["company_concurrency"] = 6

    conc, eng = router.effective_batch_concurrency(fp_cfg, task_class="holdings_batch", requested_concurrency=6)
    assert eng == "geminidock"
    assert conc == 1

    # Also verify runtime semaphore serializes concurrent GeminiDock fallback calls
    in_flight = 0
    max_in_flight = 0

    async def fake_gd_exec(*, ring: str, **kw: Any) -> dict[str, Any]:
        nonlocal in_flight, max_in_flight
        in_flight += 1
        max_in_flight = max(max_in_flight, in_flight)
        await asyncio.sleep(0.03)
        in_flight -= 1
        return {"ok": True, "text": "ok", "wall_ms": 30}

    runner = PiFastpathRunner(cfg, store, router, gd_exec_fn=fake_gd_exec)
    route = router.resolve_route(fp_cfg, task_class="holdings_batch")
    await asyncio.gather(
        *(
            runner._run_ring_with_fallback(
                ring="risk-scan",
                brief_text="b",
                symbol=f"S{i}",
                period="2026Q3",
                company_name=f"C{i}",
                cfg=fp_cfg,
                route=route,
                fallback_events=[],
                rate_limit_hits_ref=[0],
            )
            for i in range(3)
        )
    )
    assert max_in_flight == 1


@pytest.mark.asyncio
async def test_risk_first_gate_waiting_human_continue_and_stop_archive(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    store = StateStore(cfg)
    router = ChannelRouter()

    executed_rings: list[tuple[str, str]] = []
    captured_human_notes: list[str] = []

    async def fake_prepare(*, symbol: str, canonical_code: str, period: str, work_dir: Path):
        bp = work_dir / "bundle.json"
        bp.write_text("{}", encoding="utf-8")
        return bp, None, None

    async def fake_compile(*, out_dir: Path, rings: list[str], human_note: str = "", **kw: Any) -> dict[str, Any]:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "dossier.json").write_text("{}", encoding="utf-8")
        if human_note:
            captured_human_notes.append(human_note)
        briefs = {}
        for r in rings:
            bf = out_dir / f"brief_{r}.md"
            bf.write_text(f"# brief {r}\n{human_note}", encoding="utf-8")
            briefs[r] = str(bf)
        return {"ok": True, "briefs": briefs}

    async def fake_pi_exec(*, prompt: str, provider: str, model: str, thinking: str, timeout_sec: int, **kw: Any) -> dict[str, Any]:
        ring = "risk-scan" if "brief risk-scan" in prompt else ("3r" if "brief 3r" in prompt else "teardown")
        executed_rings.append((ring, model))
        return {"ok": True, "text": f"judgment for {ring}", "wall_ms": 12}

    tier_by_symbol = {"09961.HK": "medium", "BADCO": "high", "STOPCO": "exclude"}

    async def fake_hydrate(*, ring: str, out_path: Path, **kw: Any) -> dict[str, Any]:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(f"# report {ring}\n", encoding="utf-8")
        sym = "BADCO" if "BADCO" in out_path.name else ("STOPCO" if "STOPCO" in out_path.name else "09961.HK")
        res: dict[str, Any] = {"ok": True, "report_path": str(out_path), "failed_codes": []}
        if ring == "risk-scan":
            tc = tier_by_symbol[sym]
            res["risk_gate"] = {
                "tier_code": tc,
                "tier_label": f"tier:{tc}",
                "headline": f"{sym} headline",
                "red_flags": ["M5"] if tc != "medium" else [],
                "top_doubt": "doubt",
                "l0_passed": True,
            }
        return res

    runner = PiFastpathRunner(
        cfg, store, router,
        pi_exec_fn=fake_pi_exec,
        compile_fn=fake_compile,
        hydrate_fn=fake_hydrate,
        prepare_fn=fake_prepare,
    )
    orch = ResearchOrchestrator(cfg, store, channel_router=router, fastpath_runner=runner)

    # Case 1: medium -> auto-completes Wave 1 + concurrent Wave 2 [3r // teardown] -> done + yellow signal
    r_ok = await orch.start_run(
        symbol="09961.HK", company_name="携程集团", period="2026Q3",
        steps=["risk", "3r", "teardown"], engine_override="pi_fastpath",
    )
    await orch._tasks[r_ok["id"]]
    fin_ok = store.get_research_run(r_ok["id"])
    assert fin_ok["status"] == "done"
    assert fin_ok["risk_gate"]["passed"] is True
    assert fin_ok["risk_gate"]["signal"] == "yellow"
    assert fin_ok["risk_gate"]["badge"] == "🟡 排雷中风险"
    tm = fin_ok["timing"]
    for k in ("effective_engine", "effective_provider", "quota_pool", "effective_model", "fallback_events", "rate_limit_hits", "wall_ms"):
        assert k in tm
    manifest = json.loads((Path(fin_ok["work_dir"]) / "run_manifest.json").read_text(encoding="utf-8"))
    assert manifest["quota_pool"] == "pi_oauth"

    # Case 2: high -> NO human-loop pause; auto-completes Wave 2 with red traffic-light reminder
    executed_rings.clear()
    r_bad = await orch.start_run(
        symbol="BADCO", company_name="高风险公司", period="2026Q3",
        steps=["risk", "3r", "teardown"], engine_override="pi_fastpath",
    )
    await orch._tasks[r_bad["id"]]
    fin_bad = store.get_research_run(r_bad["id"])
    assert fin_bad["status"] == "done"
    assert sorted(x[0] for x in executed_rings) == ["3r", "risk-scan", "teardown"]
    assert fin_bad["risk_gate"]["passed"] is False
    assert fin_bad["risk_gate"]["signal"] == "red"
    assert fin_bad["risk_gate"]["badge"] == "🔴 排雷高风险"

    # Verify desk radar and report reader expose risk_gate traffic-light payload
    from ai_desk.desk_radar import load_recent_research

    recent = load_recent_research(cfg, store, limit=10, dedupe=False)
    bad_recent = next(it for it in recent if it["run_id"] == r_bad["id"])
    assert bad_recent["risk_gate"]["signal"] == "red"
    assert bad_recent["risk_gate"]["badge"] == "🔴 排雷高风险"
    rep_view = orch.read_run_reports(r_bad["id"])
    assert rep_view is not None
    assert rep_view["risk_gate"]["signal"] == "red"
    assert rep_view["risk_gate"]["badge"] == "🔴 排雷高风险"

    # Case 3: exclude -> NO human-loop pause; auto-completes Wave 2 with red exclude badge
    executed_rings.clear()
    r_stop = await orch.start_run(
        symbol="STOPCO", company_name="排除公司", period="2026Q3",
        steps=["risk", "3r", "teardown"], engine_override="pi_fastpath",
    )
    await orch._tasks[r_stop["id"]]
    fin_stop = store.get_research_run(r_stop["id"])
    assert fin_stop["status"] == "done"
    assert sorted(x[0] for x in executed_rings) == ["3r", "risk-scan", "teardown"]
    assert fin_stop["risk_gate"]["signal"] == "red"
    assert fin_stop["risk_gate"]["badge"] == "🔴 排雷排除"

    # Case 4: backward-compat for legacy waiting_human:risk_gate rows via submit_gate_decision
    # 4a) continue resumes Wave 2 only (no risk-scan rerun) and forwards human_note
    executed_rings.clear()
    captured_human_notes.clear()
    legacy_cont = store.create_research_run(
        symbol="LEGACY_CONT", company_name="历史续跑公司", period="2026Q3",
        steps=["risk", "3r", "teardown"], engine="pi_fastpath", status="waiting_human",
    )
    store.update_research_run(
        legacy_cont["id"],
        current_step="waiting_human:risk_gate",
        risk_gate={"tier_code": "high", "signal": "red", "badge": "🔴 排雷高风险", "passed": False},
    )
    store.upsert_research_step(run_id=legacy_cont["id"], step_key="3r", label="3R", status="paused")
    store.upsert_research_step(run_id=legacy_cont["id"], step_key="teardown", label="拆解", status="paused")
    await orch.submit_gate_decision(
        legacy_cont["id"], action="continue", rings=["3r", "teardown"], human_note="重点查抽佣率"
    )
    await orch._tasks[legacy_cont["id"]]
    fin_legacy = store.get_research_run(legacy_cont["id"])
    assert fin_legacy["status"] == "done"
    assert sorted(x[0] for x in executed_rings) == ["3r", "teardown"]
    assert "重点查抽佣率" in captured_human_notes
    assert fin_legacy["risk_gate"]["signal"] == "red"

    # 4b) stop_and_archive transitions to done_gated and rejects further decisions
    legacy_run = store.create_research_run(
        symbol="LEGACY", company_name="历史挂起公司", period="2026Q3",
        steps=["risk", "3r", "teardown"], engine="pi_fastpath", status="waiting_human",
    )
    store.update_research_run(legacy_run["id"], current_step="waiting_human:risk_gate")
    store.upsert_research_step(run_id=legacy_run["id"], step_key="3r", label="3R", status="paused")
    gated = await orch.submit_gate_decision(legacy_run["id"], action="stop_and_archive", human_note="确认归档")
    assert gated["status"] == "done_gated"
    with pytest.raises(RuntimeError):
        await orch.submit_gate_decision(legacy_run["id"], action="continue")


@pytest.mark.asyncio
async def test_batch_holdings_waiting_human_does_not_block_peers(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    store = StateStore(cfg)
    router = ChannelRouter()

    async def fake_prepare(*, work_dir: Path, **kw: Any):
        bp = work_dir / "bundle.json"
        bp.write_text("{}", encoding="utf-8")
        return bp, None, None

    async def fake_compile(*, out_dir: Path, rings: list[str], **kw: Any) -> dict[str, Any]:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "dossier.json").write_text("{}", encoding="utf-8")
        for r in rings:
            (out_dir / f"brief_{r}.md").write_text(f"# {r}", encoding="utf-8")
        return {"ok": True}

    async def fake_pi_exec(**kw: Any) -> dict[str, Any]:
        await asyncio.sleep(0.01)
        return {"ok": True, "text": "ok", "wall_ms": 10}

    async def fake_hydrate(*, ring: str, out_path: Path, **kw: Any) -> dict[str, Any]:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text("# rep", encoding="utf-8")
        is_risky = "RISKY" in out_path.name
        res: dict[str, Any] = {"ok": True, "report_path": str(out_path), "failed_codes": []}
        if ring == "risk-scan":
            res["risk_gate"] = {
                "tier_code": "high" if is_risky else "low",
                "tier_label": "🔴 高风险" if is_risky else "🟢 低风险",
                "headline": "h",
                "red_flags": [],
                "top_doubt": "",
                "l0_passed": True,
            }
        return res

    runner = PiFastpathRunner(
        cfg, store, router,
        pi_exec_fn=fake_pi_exec, compile_fn=fake_compile, hydrate_fn=fake_hydrate, prepare_fn=fake_prepare,
    )
    orch = ResearchOrchestrator(cfg, store, channel_router=router, fastpath_runner=runner)

    batch = await orch.start_batch(
        scope="custom",
        symbols=["SAFE1", "RISKY", "SAFE2"],
        rings=["risk", "3r", "teardown"],
        engine="pi_fastpath",
        concurrency=2,
    )
    bt = orch._batch_tasks.get(batch["id"])
    if bt is not None:
        await bt
    fin = store.get_research_batch(batch["id"])
    assert fin["done_count"] == 3
    assert fin["waiting_count"] == 0
    assert fin["error_count"] == 0
    assert fin["status"] == "done"
    risky_runs = [store.get_research_run(rid) for rid in fin["run_ids"]]
    risky = next(r for r in risky_runs if r and r["symbol"] == "RISKY")
    assert risky["risk_gate"]["signal"] == "red"
    assert risky["risk_gate"]["badge"] == "🔴 排雷高风险"


def test_quota_stats_api_and_cli_and_settings_hot_update(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    cfg = _make_settings(tmp_path)
    app = create_app(cfg)
    with TestClient(app) as client:
        # 1. Settings hot-update quota_policy
        r_get = client.get("/api/settings")
        assert r_get.status_code == 200
        fp = r_get.json()["research_fastpath_config"]
        assert fp["quota_policy"] == "balanced"
        fp["quota_policy"] = "quota_save"
        r_put = client.put("/api/settings", json={"research_fastpath_config": fp})
        assert r_put.status_code == 200
        assert r_put.json()["research_fastpath_config"]["quota_policy"] == "quota_save"

        # 2. Seed a run with timing telemetry and verify GET /api/research/quota-stats
        store = app.state.store
        run = store.create_research_run(
            symbol="09961.HK", company_name="携程集团", period="2026Q3",
            steps=["risk", "3r", "teardown"], engine="pi_fastpath", status="done",
        )
        store.update_research_run(
            run["id"],
            timing={
                "wall_ms": 42000,
                "quota_policy": "balanced",
                "effective_engine": "pi_fastpath",
                "effective_provider": "google-ai-ultra",
                "quota_pool": "pi_oauth",
                "effective_model": "gemini-4-neon:medium",
                "fallback_events": [{"from_pool": "pi_oauth", "to_pool": "magpie"}],
                "rate_limit_hits": 1,
                "rings": {"risk-scan": {"wall_ms": 15000}, "3r": {"wall_ms": 27000}},
            },
        )
        r_qs = client.get("/api/research/quota-stats?days=14&group_by=day")
        assert r_qs.status_code == 200
        qs = r_qs.json()
        assert qs["quota_policy"] == "quota_save"
        assert qs["pools"]["pi_oauth"]["run_count"] == 1
        assert qs["pools"]["pi_oauth"]["rate_limit_hits"] == 1
        assert qs["pools"]["pi_oauth"]["fallback_count"] == 1
        assert isinstance(qs["circuit_breakers"], list) and len(qs["circuit_breakers"]) >= 1

        # 3. CLI quota-stats via TestClient
        rc = run_service_cli(["research", "quota-stats", "--days", "14", "--json"], http_client=client)
        assert rc == 0
        out = json.loads(capsys.readouterr().out)
        assert "pools" in out and "daily" in out and "circuit_breakers" in out


@pytest.mark.asyncio
async def test_orchestrator_real_geminidock_single_ring_fallback_handler(tmp_path: Path) -> None:
    import httpx

    seen_payloads: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/v1/jobs":
            body = json.loads(request.content.decode("utf-8"))
            seen_payloads.append(body)
            return httpx.Response(200, json={"ok": True, "job": {"job_id": "job_gd_single_1", "status": "queued"}})
        if request.method == "GET" and request.url.path == "/v1/jobs/job_gd_single_1":
            return httpx.Response(
                200,
                json={
                    "ok": True,
                    "job": {
                        "job_id": "job_gd_single_1",
                        "status": "done",
                        "result": {"ok": True, "model": "Neon", "reply": "<!-- BLOCK: meta -->\n{\"risk_tier\": \"🟢 低风险\"}\n"},
                    },
                },
            )
        return httpx.Response(404, json={"ok": False})

    cfg = _make_settings(tmp_path)
    store = StateStore(cfg)
    orch = ResearchOrchestrator(
        cfg,
        store,
        gd_transport=httpx.MockTransport(handler),
        gd_poll_interval_sec=0.01,
    )
    assert orch._fastpath_runner._gd_exec_fn is not None
    res = await orch._run_geminidock_single_ring(
        ring="risk-scan",
        brief_text="# brief",
        symbol="09961.HK",
        period="2026Q3",
        company_name="携程集团",
    )
    assert res["ok"] is True
    assert res["completed_by_gd"] is True
    assert res["gd_job_id"] == "job_gd_single_1"
    assert res["effective_model"] == "Neon"
    assert len(seen_payloads) == 1
    assert seen_payloads[0]["task_type"] == "invest.workup"
    assert seen_payloads[0]["payload"]["rings"] == ["risk-scan"]


def test_desk_radar_surfaces_waiting_human_runs_and_sorts_utc_vs_offset(tmp_path: Path) -> None:
    from ai_desk.desk_radar import _parse_iso_epoch

    # 03:14:18Z == 11:14:18+08:00, which MUST sort newer than 10:08:43+08:00
    assert _parse_iso_epoch("2027-01-02T03:14:18Z") > _parse_iso_epoch("2027-01-02T10:08:43+08:00")
    # Naive & date-only timestamps must NOT raise NameError
    assert _parse_iso_epoch("2027-01-02T10:08:43") > 0.0
    assert _parse_iso_epoch("2027-01-02") > 0.0

    cfg = _make_settings(tmp_path)
    app = create_app(cfg)
    with TestClient(app) as client:
        store = app.state.store
        w_run = store.create_research_run(
            symbol="09992.HK",
            company_name="泡泡玛特",
            period="2026H1",
            steps=["risk", "3r", "teardown"],
            engine="pi_fastpath",
            status="waiting_human",
            work_dir=str(tmp_path / "popmart"),
        )
        store.update_research_run(
            w_run["id"],
            risk_gate={"tier_code": "unknown", "tier_label": "🟢 低风险", "headline": "待人工核验", "passed": False},
        )
        r1 = client.get("/api/desk/radar")
        assert r1.status_code == 200
        waiting = r1.json().get("waiting_human_runs") or []
        assert len(waiting) == 1 and waiting[0]["id"] == w_run["id"]

        # Submitting stop_and_archive invalidates radar cache and clears waiting_human_runs
        dec = client.post(
            f"/api/research/runs/{w_run['id']}/gate-decision",
            json={"action": "stop_and_archive", "human_note": "已复核"},
        )
        assert dec.status_code == 200
        r2 = client.get("/api/desk/radar")
        assert r2.status_code == 200
        assert (r2.json().get("waiting_human_runs") or []) == []



def test_migration_v13_upgrades_real_v12_db_with_existing_runs(tmp_path: Path) -> None:
    import sqlite3

    cfg = _make_settings(tmp_path)
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    db_path = cfg.db_path
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            name TEXT NOT NULL DEFAULT '',
            applied_at TEXT NOT NULL DEFAULT ''
        );
        INSERT OR REPLACE INTO schema_migrations(version, name, applied_at) VALUES (12, 'primary_watch', '2026-12-30T00:00:00Z');
        CREATE TABLE IF NOT EXISTS research_runs (
            id TEXT PRIMARY KEY,
            symbol TEXT NOT NULL,
            canonical_code TEXT NOT NULL DEFAULT '',
            company_name TEXT NOT NULL DEFAULT '',
            period TEXT NOT NULL DEFAULT '',
            user_prompt TEXT NOT NULL DEFAULT '',
            intent_kind TEXT NOT NULL DEFAULT 'broad',
            steps_json TEXT NOT NULL DEFAULT '[]',
            engine TEXT NOT NULL DEFAULT 'pi',
            status TEXT NOT NULL DEFAULT 'running',
            current_step TEXT NOT NULL DEFAULT '',
            gd_job_id TEXT NOT NULL DEFAULT '',
            work_dir TEXT NOT NULL DEFAULT '',
            archive_dir TEXT NOT NULL DEFAULT '',
            pi_session_id TEXT NOT NULL DEFAULT '',
            l0_summary_json TEXT NOT NULL DEFAULT '{}',
            error TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            finished_at TEXT
        );
        INSERT INTO research_runs (id, symbol, company_name, created_at, updated_at)
        VALUES ('legacy-1', '00700.HK', '腾讯控股', '2026-12-20T00:00:00Z', '2026-12-20T00:00:00Z');
        """
    )
    conn.commit()
    conn.close()

    # Must NOT raise OperationalError: no such column: batch_id
    store = StateStore(cfg)
    legacy = store.get_research_run("legacy-1")
    assert legacy is not None
    assert legacy["symbol"] == "00700.HK"
    assert legacy["batch_id"] == ""
    assert legacy["topology"] == "risk_first_gate"


@pytest.mark.asyncio
async def test_phase1_review_regressions_gate_breaker_gd_skip_stats_and_batch_error(tmp_path: Path) -> None:
    from ai_desk.research_fastpath import aggregate_quota_stats, is_quota_exhausted_error

    # P1-1: empty auto_pass_tiers MUST fail-closed (never silently fall back to ["low", "medium"])
    gate = evaluate_risk_gate(
        {"tier_code": "low", "tier_label": "🟢 低风险"},
        l0_passed=True,
        cfg={"risk_gate_auto_pass_tiers": [], "require_l0_for_gate_pass": True},
    )
    assert gate["passed"] is False
    assert gate["auto_pass_tiers"] == []
    assert gate["signal"] == "green"
    assert gate["badge"] == "🟢 排雷低风险"

    # Traffic-light mapping across all tier_code + L0 fail states
    assert evaluate_risk_gate({"tier_code": "medium"}, l0_passed=True, cfg={})["signal"] == "yellow"
    assert evaluate_risk_gate({"tier_code": "medium_high"}, l0_passed=True, cfg={})["signal"] == "red"
    assert evaluate_risk_gate({"tier_code": "high"}, l0_passed=True, cfg={})["signal"] == "red"
    assert evaluate_risk_gate({"tier_code": "exclude"}, l0_passed=True, cfg={})["signal"] == "red"
    gate_l0_fail = evaluate_risk_gate({"tier_code": "low"}, l0_passed=False, cfg={})
    assert gate_l0_fail["signal"] == "yellow"
    assert gate_l0_fail["badge"] == "🟡 排雷待核"
    # Red-tier findings take precedence over L0 failure (never downgraded to yellow)
    gate_high_l0_fail = evaluate_risk_gate({"tier_code": "high"}, l0_passed=False, cfg={})
    assert gate_high_l0_fail["signal"] == "red"
    assert gate_high_l0_fail["badge"] == "🔴 排雷高风险"

    # P1-2: tighter _QUOTA_EXHAUSTED_RE + single half-open probe + no silent fail-open when all open
    assert is_quota_exhausted_error("unauthorized api call") is False
    assert is_quota_exhausted_error("oauth handshake reset") is False
    assert is_quota_exhausted_error("HTTP 429 quota exceeded") is True

    cfg = _make_settings(tmp_path)
    store = StateStore(cfg)
    router = ChannelRouter()
    fp_cfg = store.get_research_fastpath_config()
    for node in fp_cfg["fallback_chain"]:
        router.record_failure(node["id"], "quota exceeded", force_open=True, now=100.0)
    assert router.resolve_route(fp_cfg, task_class="interactive", now=105.0) == []

    first_node = fp_cfg["fallback_chain"][0]
    ok1, probe1 = router.try_acquire_channel(first_node, now=1000.0)
    ok2, probe2 = router.try_acquire_channel(first_node, now=1000.0)
    assert (ok1, probe1) == (True, True)
    assert (ok2, probe2) == (False, False)
    router.release_half_open_probe(first_node["id"])

    # P1-3: completed_by_gd skips local hydrate_fn
    hydrate_called = False

    async def fake_gd_done(**kw: Any) -> dict[str, Any]:
        return {
            "ok": True,
            "completed_by_gd": True,
            "report_path": "/tmp/gd_final.md",
            "l0_passed": True,
            "risk_gate": {"tier_code": "low", "tier_label": "🟢 低风险"},
            "wall_ms": 20,
        }

    async def fail_if_hydrated(**kw: Any) -> dict[str, Any]:
        nonlocal hydrate_called
        hydrate_called = True
        raise AssertionError("hydrate_fn must NOT be called when completed_by_gd=True")

    runner = PiFastpathRunner(cfg, store, ChannelRouter(), gd_exec_fn=fake_gd_done, hydrate_fn=fail_if_hydrated)
    wd = tmp_path / "gd_skip"
    comp = wd / "compiled"
    comp.mkdir(parents=True, exist_ok=True)
    (comp / "brief_risk-scan.md").write_text("# b", encoding="utf-8")
    gd_route = [n for n in fp_cfg["fallback_chain"] if n["engine"] == "geminidock"]
    res_gd = await runner.execute_ring(
        ring="risk-scan", compiled_dir=comp, work_dir=wd, symbol="09961.HK",
        period="2026Q3", company_name="携程", cfg=fp_cfg, route=gd_route,
        fallback_events=[], rate_limit_hits_ref=[0],
    )
    assert res_gd["ok"] is True and res_gd["report_path"] == "/tmp/gd_final.md"
    assert hydrate_called is False

    # P2: aggregate_quota_stats tolerates non-numeric timing + excludes untimed legacy rows from avg + group_by=pool
    r_bad = store.create_research_run(symbol="BAD1", company_name="b", steps=["risk"], engine="pi_fastpath", status="done")
    store.update_research_run(r_bad["id"], timing={"quota_pool": "pi_oauth", "wall_ms": "abc", "rate_limit_hits": "x"})
    r_leg = store.create_research_run(symbol="LEG1", company_name="l", steps=["risk"], engine="pi_fastpath", status="done")
    r_ok = store.create_research_run(symbol="OK1", company_name="o", steps=["risk"], engine="pi_fastpath", status="done")
    store.update_research_run(r_ok["id"], timing={"quota_pool": "pi_oauth", "wall_ms": 40000, "rate_limit_hits": 2})
    qs = aggregate_quota_stats(store, ChannelRouter(), days=14, group_by="pool")
    assert qs["daily"] == {}
    assert qs["pools"]["pi_oauth"]["run_count"] == 3
    assert qs["pools"]["pi_oauth"]["timed_run_count"] == 1
    assert qs["pools"]["pi_oauth"]["avg_wall_ms"] == 40000
    assert qs["pools"]["pi_oauth"]["rate_limit_hits"] == 2

    # P2: start_batch captures start_run exception and reaches terminal error state (never stuck running)
    orch = ResearchOrchestrator(cfg, store)

    async def boom_start_run(**kw: Any) -> dict[str, Any]:
        raise RuntimeError("boom start_run")

    orch.start_run = boom_start_run  # type: ignore[method-assign]
    batch = await orch.start_batch(scope="custom", symbols=["FAILCO"], engine="pi_fastpath")
    await orch._batch_tasks[batch["id"]]
    fin_b = store.get_research_batch(batch["id"])
    assert fin_b["error_count"] == 1
    assert fin_b["status"] != "running"


