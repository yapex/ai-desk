"""Tests for M1: read-only AI Desk radar (recent research, earnings alerts, VIC dig)."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ai_desk.config import Settings
from ai_desk.db import DeskStore
from ai_desk.desk_radar import (
    load_earnings_reminders,
    load_recent_research,
    load_vic_opportunities,
    read_archive_reports,
    read_vic_digest,
)
from ai_desk.server import create_app


def _seed_radar_fixtures(tmp_path: Path) -> tuple[Path, Path, Path]:
    arch = tmp_path / "archive"
    arch.mkdir()
    vic_dir = tmp_path / "vic-dig"
    (vic_dir / "analysis" / "quick").mkdir(parents=True)
    tracking = tmp_path / "tracking.json"

    # Seed GeminiDock runs_index.json + archived markdown report dir
    tx_dir = arch / "00700.HK_2026Q3__20261216-171832"
    (tx_dir / "reports").mkdir(parents=True)
    (tx_dir / "run_manifest.json").write_text(
        json.dumps(
            {
                "symbol": "00700.HK",
                "company_dir": "hk00700",
                "company_name": "腾讯控股",
                "period": "2026Q3",
                "l0_passed": True,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (tx_dir / "reports" / "01_3r_00700.HK_2026Q3.md").write_text("# 3R\n护城河强。", encoding="utf-8")
    (tx_dir / "reports" / "02_risk_scan_00700.HK_2026Q3.md").write_text("# 排雷\n低风险。", encoding="utf-8")
    (tx_dir / "reports" / "03_teardown_00700.HK_2026Q3.md").write_text("# 拆解\n毛利扩张。", encoding="utf-8")

    (arch / "runs_index.json").write_text(
        json.dumps(
            {
                "runs": [
                    {
                        "run_id": "00700.HK_2026Q3__20261216-171832",
                        "symbol": "00700.HK",
                        "company_dir": "hk00700",
                        "company_name": "腾讯控股",
                        "period": "2026Q3",
                        "as_of": "2026-12-16",
                        "model": "Neon",
                        "status": "archived",
                        "l0_passed": True,
                        "created_at": "2026-12-16T17:18:32+08:00",
                        "archive_dir": str(tx_dir),
                    }
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    # Seed VIC screen
    vs = arch / "VIC_SCREEN__20261214-205422"
    vs.mkdir()
    (vs / "vic_manifest.json").write_text(
        json.dumps(
            {
                "run_id": "VIC_SCREEN__20261214-205422",
                "run_date": "2026-12-14",
                "created_at": "2026-12-14T20:55:42+08:00",
                "verdict_counts": {"Yes": 2, "No": 1, "Too Hard": 0},
                "yes_3market": [
                    {
                        "id": "123",
                        "ticker": "FICO",
                        "workup_symbol": "usFICO",
                        "name": "Fair Isaac",
                        "company_cn": "费埃哲",
                        "verdict": "Yes",
                        "one_liner": "信用评分收费站",
                        "reason": "极强提价权",
                        "workup_eligible": True,
                    }
                ],
                "non_3market_yes": [
                    {
                        "id": "456",
                        "ticker": "AUTO-LN",
                        "name": "Auto Trader",
                        "verdict": "Yes",
                        "workup_eligible": False,
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (vs / "vic_digest.md").write_text("# VIC 日报\n$FICO 值得深挖。", encoding="utf-8")
    (vic_dir / "analysis" / "quick" / "2026-12-14.md").write_text("# quick", encoding="utf-8")
    (vic_dir / "analysis" / "quick" / "FRAMEWORK.md").write_text("# framework", encoding="utf-8")

    # Seed tracking.json: 1 held due_pending, 1 held done, 1 watch due_pending, 1 upcoming
    tracking.write_text(
        json.dumps(
            {
                "companies": [
                    {
                        "ticker": "00388.HK",
                        "name": "港交所",
                        "tier": "持仓",
                        "tracking_enabled": True,
                        "earnings_calendar": {"next_report": "2026-11-06", "period": "2026Q1-Q3"},
                    },
                    {
                        "ticker": "00700.HK",
                        "name": "腾讯控股",
                        "tier": "持仓",
                        "tracking_enabled": True,
                        "earnings_calendar": {"next_report": "2026-11-18", "period": "2026Q3"},
                    },
                    {
                        "ticker": "600519",
                        "name": "贵州茅台",
                        "tier": "观察",
                        "tracking_enabled": True,
                        "earnings_calendar": {"next_report": "2026-10-31", "period": "2026Q3"},
                    },
                    {
                        "ticker": "AAPL",
                        "name": "苹果",
                        "tier": "观察",
                        "tracking_enabled": True,
                        "earnings_calendar": {"next_report": "2026-12-28", "period": "2027Q1"},
                    },
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return arch, vic_dir, tracking


def test_radar_earnings_and_vic_filtering(tmp_path: Path) -> None:
    arch, vic_dir, tracking = _seed_radar_fixtures(tmp_path)
    cfg = Settings(
        data_dir=tmp_path / "state",
        gemini_dock_archive_dir=arch,
        vic_dig_dir=vic_dir,
        portfolio_tracking_path=tracking,
    )
    recent = load_recent_research(cfg)
    assert len(recent) == 1
    assert recent[0]["company_name"] == "腾讯控股"

    earnings = load_earnings_reminders(cfg, recent, today=date(2026, 12, 22))
    # Only held due_pending company appears in explicit_alerts!
    assert [a["name"] for a in earnings["explicit_alerts"]] == ["港交所"]
    by_name = {c["name"]: c["status"] for c in earnings["calendar_items"]}
    assert by_name == {
        "港交所": "due_pending",
        "腾讯控股": "done",
        "贵州茅台": "due_pending",
        "苹果": "upcoming",
    }

    vic = load_vic_opportunities(cfg)
    assert vic["latest_run_id"] == "VIC_SCREEN__20261214-205422"
    assert len(vic["yes_items"]) == 1
    assert vic["yes_items"][0]["workup_symbol"] == "usFICO"
    assert len(vic["non_3market_yes"]) == 1
    assert [q["name"] for q in vic["quick_files"]] == ["2026-12-14.md"]


def test_radar_graceful_when_external_dirs_missing(tmp_path: Path) -> None:
    cfg = Settings(
        data_dir=tmp_path / "state",
        gemini_dock_archive_dir=tmp_path / "no-archive",
        vic_dig_dir=tmp_path / "no-vic",
        portfolio_tracking_path=tmp_path / "no-tracking.json",
    )
    assert load_recent_research(cfg) == []
    assert load_earnings_reminders(cfg, [])["tracking_available"] is False
    assert load_vic_opportunities(cfg)["yes_items"] == []


def test_radar_endpoints_and_path_traversal_blocked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    arch, vic_dir, tracking = _seed_radar_fixtures(tmp_path)
    monkeypatch.setenv("AI_DESK_WIKIS_JSON", "[]")
    cfg = Settings(
        data_dir=tmp_path / "state",
        gemini_dock_archive_dir=arch,
        vic_dig_dir=vic_dir,
        portfolio_tracking_path=tracking,
    )

    async def check_fn(_b: str, _p: str):
        return 0, json.dumps({"status": "ready"}), ""

    client = TestClient(create_app(cfg, pi_auth_check_runner=check_fn))
    r = client.get("/api/desk/radar")
    assert r.status_code == 200
    body = r.json()
    assert len(body["recent_research"]) == 1
    assert len(body["vic"]["yes_items"]) == 1

    rv = client.get("/api/desk/vic/VIC_SCREEN__20261214-205422")
    assert rv.status_code == 200
    assert "$FICO" in rv.json()["digest_markdown"]

    ra = client.get("/api/desk/archive/00700.HK_2026Q3__20261216-171832")
    assert ra.status_code == 200
    keys = [rep["key"] for rep in ra.json()["reports"]]
    assert keys == ["3r", "risk", "teardown"]

    # Path traversal blocked
    assert read_vic_digest(cfg, "../etc") is None
    assert read_archive_reports(cfg, "../../etc") is None
    assert client.get("/api/desk/vic/00700.HK_2026Q3__20261216-171832").status_code == 404


def test_recent_research_filters_failed_and_dedupes_company_period(tmp_path: Path) -> None:
    arch, vic_dir, tracking = _seed_radar_fixtures(tmp_path)
    # Add an older duplicate archived run for 00700.HK 2026Q3
    runs_idx = arch / "runs_index.json"
    idx_data = json.loads(runs_idx.read_text(encoding="utf-8"))
    idx_data["runs"].append(
        {
            "run_id": "00700.HK_2026Q3__20261210-100000",
            "symbol": "00700.HK",
            "company_dir": "hk00700",
            "company_name": "腾讯控股",
            "period": "2026Q3",
            "as_of": "2026-12-10",
            "model": "Neon",
            "status": "archived",
            "l0_passed": True,
            "created_at": "2026-12-10T10:00:00+08:00",
            "archive_dir": "",
        }
    )
    runs_idx.write_text(json.dumps(idx_data, ensure_ascii=False), encoding="utf-8")

    cfg = Settings(
        data_dir=tmp_path / "state",
        gemini_dock_archive_dir=arch,
        vic_dig_dir=vic_dir,
        portfolio_tracking_path=tracking,
    )
    store = DeskStore(cfg)
    store.create_research_run(
        run_id="run-err",
        symbol="09961.HK",
        canonical_code="hk09961",
        company_name="携程集团",
        period="2026Q3",
        engine="pi",
        status="error",
    )
    store.create_research_run(
        run_id="run-cancel",
        symbol="09961.HK",
        canonical_code="hk09961",
        company_name="携程集团",
        period="2026Q3",
        engine="hybrid",
        status="cancelled",
    )
    store.create_research_run(
        run_id="run-done",
        symbol="09961.HK",
        canonical_code="hk09961",
        company_name="携程集团",
        period="2026Q3",
        engine="pi",
        status="done",
    )
    store.create_research_run(
        run_id="run-running",
        symbol="00700.HK",
        canonical_code="hk00700",
        company_name="腾讯控股",
        period="2026Q3",
        engine="hybrid",
        status="running",
    )

    default_items = load_recent_research(cfg, store)
    default_ids = [item["id"] for item in default_items]
    assert "run-err" not in default_ids
    assert "run-cancel" not in default_ids
    assert "run-done" in default_ids
    assert "run-running" in default_ids
    # Older archived duplicate of 00700.HK 2026Q3 is collapsed, keeping newest archived + running
    assert "00700.HK_2026Q3__20261216-171832" in default_ids
    assert "00700.HK_2026Q3__20261210-100000" not in default_ids

    with_failed_ids = [item["id"] for item in load_recent_research(cfg, store, include_failed=True, dedupe=False)]
    assert "run-err" in with_failed_ids
    assert "run-cancel" in with_failed_ids
    assert "00700.HK_2026Q3__20261210-100000" in with_failed_ids
    assert "00700.HK_2026Q3__20261216-171832" in with_failed_ids
