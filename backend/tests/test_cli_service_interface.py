"""Tests for Step B1: isolated research API passthrough and unified `ai-desk` service CLI (`research`, `inbox`, `data`)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from ai_desk.config import Settings
from ai_desk.db import DeskStore
from ai_desk.server import create_app


def _make_mock_app(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    gd_handler=None,
):
    monkeypatch.setenv("AI_DESK_WIKIS_JSON", "[]")
    data_dir = tmp_path / "container_data" / "state"
    arch_dir = tmp_path / "container_data" / "addons" / "geminidock-archive"
    arch_dir.mkdir(parents=True, exist_ok=True)
    cfg = Settings(data_dir=data_dir, gemini_dock_archive_dir=arch_dir)
    app = create_app(
        cfg,
        gemini_dock_transport=httpx.MockTransport(gd_handler) if gd_handler else None,
        gd_poll_interval_sec=0.01,
    )
    return cfg, app


def test_research_api_passthrough_isolation_and_audit_reports(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    container_root = tmp_path / "container_data"
    host_root = "/host/invest_data"
    monkeypatch.setenv("AI_DESK_HOST_PATH_MAP", f"{host_root}={container_root}")
    monkeypatch.delenv("AI_DESK_HOST_DATA_ROOT", raising=False)

    export_dir = container_root / "rehearsal" / "runs" / "aapl_2017_s0"
    (export_dir / "reports").mkdir(parents=True, exist_ok=True)
    (export_dir / "reports" / "01_3r_AAPL_2017Q2.md").write_text("# 3R AAPL 2017Q2\n护城河测试。\n", encoding="utf-8")
    (export_dir / "audit_meta.json").write_text(
        json.dumps({"case_id": "us_aapl_2017_s0", "as_of": "2017-05-03", "prior_moat_anchor_exists": False}),
        encoding="utf-8",
    )

    submitted: list[dict[str, Any]] = []

    def gd_handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST" and req.url.path == "/v1/jobs":
            body = json.loads(req.content.decode("utf-8"))
            submitted.append(body["payload"])
            return httpx.Response(202, json={"ok": True, "job": {"job_id": "gd-iso-1", "status": "queued"}})
        if req.method == "GET" and req.url.path == "/v1/jobs/gd-iso-1":
            return httpx.Response(
                200,
                json={
                    "ok": True,
                    "job": {
                        "job_id": "gd-iso-1",
                        "status": "done",
                        "result": {
                            "archive_dir": f"{host_root}/rehearsal/runs/aapl_2017_s0",
                            "audit_meta_path": f"{host_root}/rehearsal/runs/aapl_2017_s0/audit_meta.json",
                            "l0_passed": True,
                        },
                    },
                },
            )
        return httpx.Response(404, json={"ok": False})

    cfg, app = _make_mock_app(tmp_path, monkeypatch, gd_handler=gd_handler)
    client = TestClient(app)

    # 1) Invalid as_of rejected with 400
    bad = client.post(
        "/api/research/runs",
        json={"symbol": "AAPL", "steps": ["3r"], "engine": "geminidock", "as_of": "2017/05/03"},
    )
    assert bad.status_code == 400
    assert "as_of" in bad.json()["detail"]

    # 2) Valid isolated rehearsal run forwards mapped host paths + fail-closed flags + subset rings
    bundle_c = str(container_root / "rehearsal" / "capsules" / "aapl" / "bundle.json")
    prior_c = str(container_root / "rehearsal" / "runs" / "prior.md")
    resp = client.post(
        "/api/research/runs",
        json={
            "symbol": "AAPL",
            "company_name": "苹果",
            "period": "2017Q2",
            "steps": ["3r"],
            "engine": "geminidock",
            "case_id": "us_aapl_2017_s0",
            "bundle_path": bundle_c,
            "as_of": "2017-05-03",
            "rehearsal_prior": prior_c,
            "export_audit_dir": str(export_dir),
        },
    )
    assert resp.status_code == 200
    run_id = resp.json()["run"]["id"]

    for _ in range(50):
        st = client.get(f"/api/research/runs/{run_id}").json()["run"]["status"]
        if st == "done":
            break
        asyncio.run(asyncio.sleep(0.02))

    assert len(submitted) == 1
    p = submitted[0]
    assert p["rings"] == ["3r"]
    assert p["as_of"] == "2017-05-03"
    assert p["no_prior_context"] is True
    assert p["save_db"] is False
    assert p["submit_companion"] is False
    assert p["bundle_path"] == f"{host_root}/rehearsal/capsules/aapl/bundle.json"
    assert p["rehearsal_prior"] == f"{host_root}/rehearsal/runs/prior.md"
    assert p["export_audit_dir"] == f"{host_root}/rehearsal/runs/aapl_2017_s0"

    # 3) Must NOT pollute production tracked_companies
    store = DeskStore(cfg)
    assert store.list_tracked_companies(include_disabled=True) == []

    # 4) Reports endpoint reads custom export_audit_dir reports + audit_meta
    rep = client.get(f"/api/research/runs/{run_id}/reports")
    assert rep.status_code == 200
    rdata = rep.json()
    assert [r["key"] for r in rdata["reports"]] == ["3r"]
    assert rdata["audit_meta"]["case_id"] == "us_aapl_2017_s0"
    assert rdata["audit_meta"]["prior_moat_anchor_exists"] is False


def test_cli_client_research_and_inbox_roundtrip(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from ai_desk.cli_client import run_service_cli

    arch_run = tmp_path / "container_data" / "addons" / "geminidock-archive" / "IBM_2015Q1__cli"
    (arch_run / "reports").mkdir(parents=True, exist_ok=True)
    (arch_run / "reports" / "03_teardown_IBM_2015Q1.md").write_text("# IBM 2015Q1 Teardown\n", encoding="utf-8")

    def gd_handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST" and req.url.path == "/v1/jobs":
            return httpx.Response(202, json={"ok": True, "job": {"job_id": "gd-cli-1", "status": "queued"}})
        if req.method == "GET" and req.url.path == "/v1/jobs/gd-cli-1":
            return httpx.Response(
                200,
                json={
                    "ok": True,
                    "job": {
                        "job_id": "gd-cli-1",
                        "status": "done",
                        "result": {"archive_dir": str(arch_run), "l0_passed": True},
                    },
                },
            )
        return httpx.Response(404, json={"ok": False})

    _, app = _make_mock_app(tmp_path, monkeypatch, gd_handler=gd_handler)
    client = TestClient(app)

    # 1) inbox submit + list
    note_file = tmp_path / "alignment.md"
    note_file.write_text("# 停步对齐单\n本轮验收通过。\n", encoding="utf-8")
    rc = run_service_cli(
        ["inbox", "submit", "--file", str(note_file), "--title", "对齐单", "--source-hint", "rehearsal", "--json"],
        http_client=client,
    )
    assert rc == 0
    sub_out = json.loads(capsys.readouterr().out)
    assert sub_out["doc_id"]

    rc = run_service_cli(["inbox", "list", "--limit", "5", "--json"], http_client=client)
    assert rc == 0
    list_out = json.loads(capsys.readouterr().out)
    assert len(list_out["documents"]) == 1

    # 2) research run --wait + materialize reports to --out-dir
    out_dir = tmp_path / "cli_out"
    rc = run_service_cli(
        [
            "research",
            "run",
            "IBM",
            "--period",
            "2015Q1",
            "--rings",
            "teardown",
            "--engine",
            "geminidock",
            "--as-of",
            "2015-05-01",
            "--wait",
            "--poll-interval",
            "0.02",
            "--out-dir",
            str(out_dir),
            "--json",
        ],
        http_client=client,
    )
    assert rc == 0
    run_out = json.loads(capsys.readouterr().out)
    assert run_out["run"]["status"] == "done"
    assert (out_dir / "reports" / "03_teardown_IBM_2015Q1.md").is_file()


def test_cli_client_data_locates_flat_and_nested_skills(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capfd: pytest.CaptureFixture[str],
) -> None:
    from ai_desk.cli_client import run_service_cli

    skills_root = tmp_path / "invest-skills"
    dp_script = skills_root / "data-pipeline" / "scripts" / "data_pipeline.py"
    dp_script.parent.mkdir(parents=True)
    dp_script.write_text(
        "import json, sys\nprint(json.dumps({'ok': True, 'argv': sys.argv[1:]}))\n",
        encoding="utf-8",
    )
    val_script = skills_root / "invest-shared" / "scripts" / "validate_bundle.py"
    val_script.parent.mkdir(parents=True)
    val_script.write_text(
        "import json, sys\nprint(json.dumps({'validated': True, 'argv': sys.argv[1:]}))\n",
        encoding="utf-8",
    )

    monkeypatch.setenv("AI_DESK_INVEST_SKILLS_DIR", str(skills_root))
    rc = run_service_cli(["data", "doctor"])
    assert rc == 0
    out = json.loads(capfd.readouterr().out)
    assert out["ok"] is True
    assert out["argv"] == ["doctor"]

    rc2 = run_service_cli(["data", "validate", "/tmp/fake_bundle.json", "--target", "teardown"])
    assert rc2 == 0
    out2 = json.loads(capfd.readouterr().out)
    assert out2["validated"] is True
    assert out2["argv"] == ["/tmp/fake_bundle.json", "--target", "teardown"]


def test_isolated_and_legacy_rehearsal_runs_excluded_from_radar(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ai_desk.desk_radar import load_recent_research

    container_root = tmp_path / "container_data"
    export_dir = container_root / "rehearsal" / "runs" / "aapl_radar_s0"
    (export_dir / "reports").mkdir(parents=True, exist_ok=True)
    (export_dir / "reports" / "01_3r_AAPL.md").write_text("# 3R AAPL\n", encoding="utf-8")

    def gd_handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST" and req.url.path == "/v1/jobs":
            return httpx.Response(202, json={"ok": True, "job": {"job_id": "gd-rad-1", "status": "queued"}})
        if req.method == "GET" and req.url.path == "/v1/jobs/gd-rad-1":
            return httpx.Response(
                200,
                json={
                    "ok": True,
                    "job": {
                        "job_id": "gd-rad-1",
                        "status": "done",
                        "result": {"archive_dir": str(export_dir), "l0_passed": True},
                    },
                },
            )
        return httpx.Response(404, json={"ok": False})

    cfg, app = _make_mock_app(tmp_path, monkeypatch, gd_handler=gd_handler)
    client = TestClient(app)

    resp = client.post(
        "/api/research/runs",
        json={
            "symbol": "AAPL",
            "company_name": "苹果",
            "steps": ["3r"],
            "engine": "geminidock",
            "as_of": "2017-05-03",
            "export_audit_dir": str(export_dir),
        },
    )
    assert resp.status_code == 200
    iso_run_id = resp.json()["run"]["id"]

    final_run: dict[str, Any] = {}
    for _ in range(50):
        final_run = client.get(f"/api/research/runs/{iso_run_id}").json()["run"]
        if final_run["status"] == "done":
            break
        asyncio.run(asyncio.sleep(0.02))

    assert final_run["status"] == "done"
    assert final_run["l0_summary"]["isolated"] is True
    assert final_run["l0_summary"]["as_of"] == "2017-05-03"

    # Legacy rehearsal run without l0_summary["isolated"] flag
    store = DeskStore(cfg)
    legacy_id = "run-legacy-rehearsal"
    store.create_research_run(
        run_id=legacy_id,
        symbol="IBM",
        canonical_code="usIBM",
        company_name="IBM",
        period="",
        user_prompt="",
        intent_kind="broad",
        steps=["3r", "risk"],
        engine="geminidock",
        status="done",
        work_dir=str(container_root / "state" / "research_runs" / legacy_id),
    )
    store.update_research_run(
        legacy_id,
        archive_dir="/data/rehearsal/runs/smoke_b2_s0/us_ibm_2015/audit_s0",
        l0_summary={"all_passed": True},
    )

    # Normal production run must remain visible
    prod_id = "run-prod-normal"
    store.create_research_run(
        run_id=prod_id,
        symbol="MSFT",
        canonical_code="usMSFT",
        company_name="微软",
        period="2026Q3",
        user_prompt="",
        intent_kind="broad",
        steps=["3r"],
        engine="geminidock",
        status="done",
        work_dir=str(container_root / "state" / "research_runs" / prod_id),
    )
    store.update_research_run(prod_id, l0_summary={"all_passed": True})

    radar = client.get("/api/desk/radar").json()
    radar_ids = {r["run_id"] for r in radar["recent_research"]}
    assert prod_id in radar_ids
    assert iso_run_id not in radar_ids
    assert legacy_id not in radar_ids

    default_ids = {r["run_id"] for r in load_recent_research(cfg, store)}
    assert prod_id in default_ids
    assert iso_run_id not in default_ids
    assert legacy_id not in default_ids

    all_ids = {r["run_id"] for r in load_recent_research(cfg, store, include_isolated=True)}
    assert {prod_id, iso_run_id, legacy_id}.issubset(all_ids)

    # Isolated run and reports remain directly readable
    assert client.get(f"/api/research/runs/{iso_run_id}/reports").status_code == 200


def test_dry_run_api_and_cli_passthrough(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from ai_desk.cli_client import run_service_cli
    from ai_desk.desk_radar import load_recent_research

    submitted: list[dict[str, Any]] = []

    def gd_handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST" and req.url.path == "/v1/jobs":
            body = json.loads(req.content.decode("utf-8"))
            submitted.append(body["payload"])
            jid = f"gd-dry-{len(submitted)}"
            return httpx.Response(202, json={"ok": True, "job": {"job_id": jid, "status": "queued"}})
        if req.method == "GET" and req.url.path.startswith("/v1/jobs/gd-dry-"):
            jid = req.url.path.rsplit("/", 1)[-1]
            return httpx.Response(
                200,
                json={"ok": True, "job": {"job_id": jid, "status": "done", "result": {"l0_passed": True}}},
            )
        return httpx.Response(404, json={"ok": False})

    cfg, app = _make_mock_app(tmp_path, monkeypatch, gd_handler=gd_handler)
    client = TestClient(app)

    # 1) API dry_run=True forwards to geminidockd, tags l0_summary, skips tracking & radar
    resp = client.post(
        "/api/research/runs",
        json={"symbol": "AAPL", "steps": ["3r"], "engine": "geminidock", "dry_run": True},
    )
    assert resp.status_code == 200
    run_id = resp.json()["run"]["id"]
    final_run: dict[str, Any] = {}
    for _ in range(50):
        final_run = client.get(f"/api/research/runs/{run_id}").json()["run"]
        if final_run["status"] == "done":
            break
        asyncio.run(asyncio.sleep(0.02))

    assert final_run["status"] == "done"
    assert final_run["l0_summary"]["dry_run"] is True
    assert submitted[0]["dry_run"] is True

    store = DeskStore(cfg)
    assert store.list_tracked_companies(include_disabled=True) == []
    assert run_id not in {r["run_id"] for r in load_recent_research(cfg, store)}

    # 2) CLI --dry-run sends dry_run=True
    rc = run_service_cli(
        ["research", "run", "AAPL", "--rings", "3r", "--engine", "geminidock", "--dry-run", "--wait", "--poll-interval", "0.02", "--json"],
        http_client=client,
    )
    assert rc == 0
    cli_out = json.loads(capsys.readouterr().out)
    assert cli_out["run"]["status"] == "done"
    assert submitted[1]["dry_run"] is True


def test_pi_pipeline_preserves_isolation_skips_tracking_and_rejects_dry_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ai_desk.desk_radar import load_recent_research

    monkeypatch.setenv("AI_DESK_WIKIS_JSON", "[]")
    data_dir = tmp_path / "container_data" / "state"
    arch_dir = tmp_path / "container_data" / "addons" / "geminidock-archive"
    arch_dir.mkdir(parents=True, exist_ok=True)
    pi_calls: list[str] = []

    async def auth_ok(_b: str, _p: str):
        return 0, json.dumps({"status": "ready"}), ""

    async def pi_fn(**kwargs):
        pi_calls.append(f"{kwargs['symbol']}:{kwargs['step_key']}")
        Path(kwargs["report_file"]).write_text("# 3R IBM\n隔离运行。\n", encoding="utf-8")
        return {"ok": True, "session_id": "sess-iso", "reply": "done", "tool_traces": []}

    async def gate_fn(_s: Settings, _step_key: str, _rp: Path):
        return {"passed": True, "exit_code": 0, "engine": "mock_l0", "output": "PASS"}

    cfg = Settings(data_dir=data_dir, gemini_dock_archive_dir=arch_dir)
    app = create_app(
        cfg,
        pi_auth_check_runner=auth_ok,
        research_pi_runner=pi_fn,
        research_l0_gate_fn=gate_fn,
    )
    client = TestClient(app)

    # A1) Explicit engine="pi" with dry_run=True rejected with 400 and never invokes Pi
    bad_pi = client.post(
        "/api/research/runs",
        json={"symbol": "AAPL", "steps": ["3r"], "engine": "pi", "dry_run": True},
    )
    assert bad_pi.status_code == 400
    assert "dry_run" in bad_pi.json()["detail"]
    assert pi_calls == []

    # A2) Implicit fallback from geminidock -> pi when GeminiDock disabled also rejects dry_run=True
    cfg_no_gd = Settings(
        data_dir=tmp_path / "container_data_nogd" / "state",
        gemini_dock_archive_dir=arch_dir,
        gemini_dock_enabled=False,
    )
    app_no_gd = create_app(
        cfg_no_gd,
        pi_auth_check_runner=auth_ok,
        research_pi_runner=pi_fn,
        research_l0_gate_fn=gate_fn,
    )
    client_no_gd = TestClient(app_no_gd)
    bad_fb = client_no_gd.post(
        "/api/research/runs",
        json={"symbol": "AAPL", "steps": ["3r"], "engine": "geminidock", "dry_run": True},
    )
    assert bad_fb.status_code == 400
    assert "dry_run" in bad_fb.json()["detail"]
    assert pi_calls == []

    # B) Isolated Pi run preserves isolated/as_of in final l0_summary and skips tracked_companies & radar
    resp = client.post(
        "/api/research/runs",
        json={"symbol": "IBM", "steps": ["3r"], "engine": "pi", "as_of": "2017-05-03"},
    )
    assert resp.status_code == 200
    run_id = resp.json()["run"]["id"]

    final_run: dict[str, Any] = {}
    for _ in range(50):
        final_run = client.get(f"/api/research/runs/{run_id}").json()["run"]
        if final_run["status"] == "done":
            break
        asyncio.run(asyncio.sleep(0.02))

    assert final_run["status"] == "done"
    assert final_run["l0_summary"]["engine"] == "pi"
    assert final_run["l0_summary"]["isolated"] is True
    assert final_run["l0_summary"]["as_of"] == "2017-05-03"

    store = DeskStore(cfg)
    assert store.list_tracked_companies(include_disabled=True) == []
    assert run_id not in {r["run_id"] for r in load_recent_research(cfg, store)}


def test_dry_run_geminidock_forces_save_db_and_submit_companion_false(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ai_desk.gemini_dock_bridge import enqueue_invest_workup_job

    monkeypatch.setenv("AI_DESK_WIKIS_JSON", "[]")
    cfg = Settings(data_dir=tmp_path / "state")
    captured: list[dict[str, Any]] = []

    def gd_handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST" and req.url.path == "/v1/jobs":
            body = json.loads(req.content.decode("utf-8"))
            captured.append(body["payload"])
            return httpx.Response(202, json={"ok": True, "job": {"job_id": "gd-fc-1", "status": "queued"}})
        return httpx.Response(404, json={"ok": False})

    res = asyncio.run(
        enqueue_invest_workup_job(
            cfg,
            symbol="AAPL",
            rings=["3r"],
            dry_run=True,
            save_db=True,
            submit_companion=True,
            transport=httpx.MockTransport(gd_handler),
        )
    )
    assert res["ok"] is True
    assert len(captured) == 1
    payload = captured[0]
    assert payload["dry_run"] is True
    assert payload["save_db"] is False
    assert payload["submit_companion"] is False
    assert "no_prior_context" not in payload
