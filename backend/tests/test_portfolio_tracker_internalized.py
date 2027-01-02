"""TDD tests for full internalization of portfolio-tracker into AI Desk."""

from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ai_desk.cli_client import run_service_cli
from ai_desk.config import Settings, list_available_invest_skills
from ai_desk.db import DeskStore
from ai_desk.server import create_app

REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AI_DESK_WIKIS_JSON", "[]")
    cfg = Settings(
        data_dir=tmp_path / "state",
        portfolio_tracking_path=tmp_path / "missing-tracking.json",
        builtin_skills_dir=REPO_ROOT / "skills",
    )
    store = DeskStore(cfg)
    app = create_app(cfg)
    return cfg, store, TestClient(app)


def test_schema_migration_v10_creates_portfolio_tracker_tables(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg, _store, _client = _make_app(tmp_path, monkeypatch)
    con = sqlite3.connect(str(cfg.db_path))
    try:
        vers = [r[0] for r in con.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall()]
        assert vers == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13]
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert {"tracking_items", "tracking_assumptions", "tracking_price_lines"}.issubset(tables)
        cols = {r[1] for r in con.execute("PRAGMA table_info(tracked_companies)").fetchall()}
        assert {"currency", "added_at", "frozen_since"}.issubset(cols)
    finally:
        con.close()


def test_tracking_items_parity_id_seq_validation_frozen_and_due_filter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ai_desk import portfolio_tracker as pt

    _cfg, store, client = _make_app(tmp_path, monkeypatch)

    # Add companies with currency & tier
    r_pm = client.post(
        "/api/desk/tracked",
        json={"symbol": "09992.HK", "name": "泡泡玛特", "market": "HK", "currency": "HKD", "tier": "持仓"},
    )
    assert r_pm.status_code == 200
    assert r_pm.json()["item"]["currency"] == "HKD"

    r_cj = client.post(
        "/api/desk/tracked",
        json={"symbol": "600900", "name": "长江电力", "market": "CN", "currency": "CNY", "tier": "观察"},
    )
    assert r_cj.status_code == 200

    r_md = client.post(
        "/api/desk/tracked",
        json={"symbol": "000333", "name": "美的集团", "market": "CN", "currency": "CNY", "tier": "观察"},
    )
    assert r_md.status_code == 200
    cj_code = r_cj.json()["item"]["canonical_code"]

    r_mco = client.post(
        "/api/desk/tracked",
        json={"symbol": "MCO", "name": "穆迪", "market": "US", "currency": "USD", "tier": "观察"},
    )
    assert r_mco.status_code == 200

    # Sequential IDs: ABBREV / digits[:4] / alpha[:4]
    soon = (date.today() + timedelta(days=5)).isoformat()
    far = (date.today() + timedelta(days=60)).isoformat()
    it1 = client.post(
        "/api/desk/tracking/items",
        json={
            "company": "泡泡玛特",
            "content": "年报存货>150天验证",
            "trigger_type": "到期",
            "due": soon,
            "source": "2026H1拆解",
        },
    )
    assert it1.status_code == 200 and it1.json()["item"]["id"] == "PM-001"
    it2 = client.post(
        "/api/desk/tracking/items",
        json={
            "company": "泡泡玛特",
            "content": "远期回购核销",
            "trigger_type": "到期",
            "due": far,
            "source": "2026H1拆解",
        },
    )
    assert it2.status_code == 200 and it2.json()["item"]["id"] == "PM-002"
    it_cj = client.post(
        "/api/desk/tracking/items",
        json={"company": "长江电力", "content": "分红率跟踪", "trigger_type": "事件", "source": "测试"},
    )
    assert it_cj.status_code == 200 and it_cj.json()["item"]["id"] == "CJ-001"
    it_md = client.post(
        "/api/desk/tracking/items",
        json={"company": "美的集团", "content": "空调均价", "trigger_type": "事件", "source": "测试"},
    )
    assert it_md.status_code == 200 and it_md.json()["item"]["id"] == "0003-001"
    it_mco = client.post(
        "/api/desk/tracking/items",
        json={"company": "穆迪", "content": "发债量", "trigger_type": "事件", "source": "测试"},
    )
    assert it_mco.status_code == 200 and it_mco.json()["item"]["id"] == "MCO-001"

    # Validation: 到期 without due; 条件 without falsifier
    assert (
        client.post(
            "/api/desk/tracking/items",
            json={"company": "泡泡玛特", "content": "x", "trigger_type": "到期", "source": "s"},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/desk/tracking/items",
            json={"company": "泡泡玛特", "content": "x", "trigger_type": "条件", "source": "s"},
        ).status_code
        == 400
    )

    # Resolve & disallow double resolve / empty note
    assert (
        client.post("/api/desk/tracking/items/PM-002/resolve", json={"status": "done", "note": ""}).status_code == 400
    )
    ok_res = client.post(
        "/api/desk/tracking/items/PM-002/resolve",
        json={"status": "done", "note": "验证✓ 已回购30亿"},
    )
    assert ok_res.status_code == 200 and ok_res.json()["item"]["status"] == "done"
    dup_res = client.post(
        "/api/desk/tracking/items/PM-002/resolve",
        json={"status": "done", "note": "again"},
    )
    assert dup_res.status_code == 400 and "不可重复" in dup_res.json()["detail"]

    # due_within filter
    r_due = client.get("/api/desk/tracking/items?due_within=30d")
    assert r_due.status_code == 200
    assert [x["id"] for x in r_due.json()["items"]] == ["PM-001"]

    # Freeze company -> sets frozen_since, blocks writes, hides items unless include_frozen=true
    r_off = client.patch(f"/api/desk/tracked/{cj_code}", json={"tracking_enabled": False})
    assert r_off.status_code == 200
    assert r_off.json()["item"]["frozen_since"] != ""

    r_blk = client.post(
        "/api/desk/tracking/items",
        json={"company": "长江电力", "content": "blocked", "trigger_type": "事件", "source": "s"},
    )
    assert r_blk.status_code == 400 and "frozen" in r_blk.json()["detail"]
    with pytest.raises(ValueError, match="frozen"):
        pt.set_company_calendar(store, "长江电力", next_report="2027-04-30", period="FY2026")
    with pytest.raises(ValueError, match="frozen"):
        pt.upsert_assumption(
            store,
            company="长江电力",
            assumption_id="CJ-01",
            hypothesis="电价稳定",
            verify="公告",
            falsifier="降价>10%",
        )

    assert all(x["id"] != "CJ-001" for x in client.get("/api/desk/tracking/items").json()["items"])
    assert any(
        x["id"] == "CJ-001" for x in client.get("/api/desk/tracking/items?include_frozen=true").json()["items"]
    )

    # Unfreeze clears frozen_since
    r_on = client.patch(f"/api/desk/tracked/{cj_code}", json={"tracking_enabled": True})
    assert r_on.status_code == 200 and r_on.json()["item"]["frozen_since"] == ""


def test_assumptions_five_state_machine_and_crud(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _cfg, _store, client = _make_app(tmp_path, monkeypatch)
    client.post(
        "/api/desk/tracked",
        json={"symbol": "600519.SH", "name": "贵州茅台", "market": "CN", "currency": "CNY", "tier": "持仓"},
    )
    # Legacy "watch" normalizes to "leading"
    cr = client.post(
        "/api/desk/tracking/assumptions",
        json={
            "company": "贵州茅台",
            "id": "MT-01",
            "hypothesis": "飞天批价体系稳定",
            "verify": "查批价",
            "falsifier": "连续两周<2200",
            "type": "绝对点位型",
            "status": "watch",
            "next_check": "每周五",
        },
    )
    assert cr.status_code == 200
    assert cr.json()["item"]["status"] == "leading"

    # Invalid status rejected
    bad = client.post(
        "/api/desk/tracking/assumptions",
        json={
            "company": "贵州茅台",
            "id": "MT-02",
            "hypothesis": "bad",
            "verify": "v",
            "falsifier": "f",
            "status": "unknown_state",
        },
    )
    assert bad.status_code == 400

    # List, patch, delete
    assert len(client.get("/api/desk/tracking/assumptions").json()["items"]) == 1
    pr = client.patch("/api/desk/tracking/assumptions/MT-01", json={"status": "triggered"})
    assert pr.status_code == 200 and pr.json()["item"]["status"] == "triggered"
    dr = client.delete("/api/desk/tracking/assumptions/MT-01")
    assert dr.status_code == 200
    assert client.get("/api/desk/tracking/assumptions").json()["items"] == []


def test_price_watch_monotonic_retry_dry_run_and_alert_format(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ai_desk import portfolio_tracker as pt

    cfg, store, _client = _make_app(tmp_path, monkeypatch)
    today = "2026-10-30"

    assert pt.judge_price_line({"threshold": 415, "status": "healthy"}, 414.9) == "triggered"
    assert pt.judge_price_line({"threshold": 375, "status": "healthy"}, 375.0) == "leading"
    assert pt.judge_price_line({"threshold": 375, "status": "healthy"}, 382.4) == "leading"
    assert pt.judge_price_line({"threshold": 375, "status": "healthy"}, 382.6) == "healthy"

    # Retry once succeeds; twice None fails gracefully
    calls: list[str] = []

    def flaky(t: str) -> float | None:
        calls.append(t)
        if len(calls) == 1:
            raise RuntimeError("quote down")
        return 380.0

    assert pt.get_price_with_retry("00700.HK", flaky) == 380.0
    assert len(calls) == 2

    calls.clear()
    assert pt.get_price_with_retry("00700.HK", lambda _t: (calls.append("x") or None)) is None
    assert len(calls) == 2

    store.upsert_tracked_company(canonical_code="hk00700", symbol="00700.HK", name="腾讯控股", market="HK", currency="HKD", tier="持仓")
    store.upsert_tracked_company(canonical_code="hk00001", symbol="00001.HK", name="长和", market="HK", currency="HKD", tier="观察")
    pt.upsert_price_lines(
        store,
        company="腾讯控股",
        source_report="3R分析-20261004",
        lines=[
            {"action": "分批买入", "threshold": 415, "status": "healthy", "triggered_at": None, "note": ""},
            {"action": "重手①", "threshold": 375, "status": "healthy", "triggered_at": None, "note": "盘中触及"},
            {"action": "重手②", "threshold": 340, "status": "healthy", "triggered_at": None, "note": ""},
        ],
    )
    pt.upsert_price_lines(
        store,
        company="长和",
        source_report="3R",
        lines=[{"action": "击球线", "threshold": 50, "status": "healthy", "triggered_at": None, "note": ""}],
    )

    # Dry-run with partial failure: hk00001 returns None, hk00700 returns 380.0
    res_dry = pt.run_price_watch(
        cfg,
        store,
        dry_run=True,
        today=today,
        price_fetcher=lambda t: None if "00001" in t else 380.0,
    )
    assert res_dry["all_failed"] is False
    assert len(res_dry["failed"]) == 1
    txt = res_dry["alert_text"]
    assert "📉 价格线触发 · 2026-10-30" in txt
    assert "✅→ 已在下方：分批买入 415（2026-10-30 触发）" in txt
    assert "⚠️ leading：重手① 375（现价距 1.3%；盘中触及）" in txt
    assert "重手②" not in txt
    assert "判定权在老板，本提醒不带建议。" in txt
    # DB unchanged after dry_run
    tx_row = pt.list_price_lines(store, company="腾讯控股")[0]
    assert tx_row["last_checked"] == ""
    assert tx_row["lines"][0]["status"] == "healthy"

    # Real run persists upgrade & auto-populates note when empty
    res_live = pt.run_price_watch(
        cfg,
        store,
        company="腾讯控股",
        dry_run=False,
        today=today,
        price_fetcher=lambda _t: 370.0,
    )
    assert res_live["all_failed"] is False
    tx_row2 = pt.list_price_lines(store, company="腾讯控股")[0]
    assert tx_row2["last_checked"] == today
    assert tx_row2["last_price"] == 370.0
    assert tx_row2["lines"][0]["status"] == "triggered"
    assert tx_row2["lines"][0]["note"] == "收盘 370 破线"
    assert tx_row2["lines"][1]["note"] == "盘中触及"  # manual note preserved

    # No auto-downgrade when price rebounds to 500.0; alert_text is empty (silent watchdog)
    res_up = pt.run_price_watch(
        cfg,
        store,
        company="腾讯控股",
        dry_run=False,
        today="2026-10-31",
        price_fetcher=lambda _t: 500.0,
    )
    assert res_up["alert_text"] == ""
    tx_row3 = pt.list_price_lines(store, company="腾讯控股")[0]
    assert tx_row3["lines"][0]["status"] == "triggered"
    assert tx_row3["lines"][0]["triggered_at"] == today

    # All failed -> all_failed True
    res_fail = pt.run_price_watch(
        cfg,
        store,
        company="腾讯控股",
        dry_run=True,
        today="2026-11-01",
        price_fetcher=lambda _t: None,
    )
    assert res_fail["all_failed"] is True


def test_import_export_tracking_json_and_radar_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _cfg, _store, client = _make_app(tmp_path, monkeypatch)
    src = tmp_path / "legacy_tracking.json"
    payload = {
        "updated_at": "2026-12-25",
        "companies": [
            {
                "ticker": "00700.HK",
                "name": "腾讯控股",
                "market": "港股",
                "currency": "HKD",
                "tier": "持仓",
                "tracking_enabled": True,
                "added_at": "2026-08-29",
                "earnings_calendar": {"next_report": "2027-03-20", "period": "FY2026", "source": "规律"},
                "assumptions": [
                    {
                        "id": "TX-01",
                        "hypothesis": "游戏流水稳健",
                        "verify": "季报",
                        "falsifier": "连续两季负增长",
                        "type": "比率型",
                        "status": "watch",
                        "next_check": "FY2026",
                    }
                ],
            }
        ],
        "items": [
            {
                "id": "TX-001",
                "company": "腾讯控股",
                "source": "3R分析",
                "content": "跟踪回购节奏",
                "trigger_type": "到期",
                "due": (date.today() + timedelta(days=3)).isoformat(),
                "falsifier": None,
                "status": "open",
                "resolved_note": None,
                "created_at": "2026-12-01",
            }
        ],
        "price_lines": [
            {
                "company": "腾讯控股",
                "ticker": "00700",
                "source_report": "3R分析-20261004",
                "enabled": True,
                "lines": [
                    {"action": "分批买入", "threshold": 415, "status": "triggered", "triggered_at": "2026-10-08", "note": ""}
                ],
                "last_checked": "2026-12-23",
                "last_price": 400.0,
            }
        ],
    }
    raw_before = json.dumps(payload, ensure_ascii=False, indent=2)
    src.write_text(raw_before, encoding="utf-8")

    imp = client.post("/api/desk/tracking/import", json={"path": str(src)})
    assert imp.status_code == 200
    stats = imp.json()["stats"]
    assert stats["companies"] == 1
    assert stats["items"] == 1
    assert stats["assumptions"] == 1
    assert stats["price_lines"] == 1
    assert src.read_text(encoding="utf-8") == raw_before  # source JSON untouched

    exp = client.get("/api/desk/tracking/export")
    assert exp.status_code == 200
    exported = exp.json()
    assert len(exported["companies"]) == 1
    assert exported["companies"][0]["assumptions"][0]["status"] == "leading"
    assert exported["items"][0]["id"] == "TX-001"
    assert exported["price_lines"][0]["lines"][0]["status"] == "triggered"

    radar = client.get("/api/desk/radar").json()
    assert "tracking" in radar
    tr = radar["tracking"]
    assert tr["open_items_count"] == 1
    assert len(tr["leading_assumptions"]) == 1
    assert len(tr["triggered_price_lines"]) == 1


def test_unified_track_cli_http_and_local_and_builtin_skill(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _cfg, _store, client = _make_app(tmp_path, monkeypatch)

    # HTTP thin-client CLI flow
    assert (
        run_service_cli(
            ["track", "add-company", "--ticker", "09992.HK", "--company", "泡泡玛特", "--market", "HK", "--currency", "HKD", "--tier", "持仓"],
            http_client=client,
        )
        == 0
    )
    assert (
        run_service_cli(
            ["track", "add", "--company", "泡泡玛特", "--content", "IP复购率", "--trigger", "事件", "--source", "3R"],
            http_client=client,
        )
        == 0
    )
    assert (
        run_service_cli(
            ["track", "price-line-set", "--company", "泡泡玛特", "--source", "3R", "--line", "击球线:120", "--line", "公平上限:150"],
            http_client=client,
        )
        == 0
    )
    assert (
        run_service_cli(
            ["track", "price-watch", "--dry-run", "--watchdog", "--price-map", json.dumps({"09992.HK": 115.0})],
            http_client=client,
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "击球线" in out

    # Local SQLite CLI mode
    local_dir = tmp_path / "local_state"
    assert (
        run_service_cli(
            ["track", "--local", "--data-dir", str(local_dir), "add-company", "--ticker", "AAPL", "--company", "苹果", "--market", "US", "--currency", "USD"],
        )
        == 0
    )
    assert (
        run_service_cli(
            ["track", "--local", "--data-dir", str(local_dir), "list", "--json"],
        )
        == 0
    )
    assert (
        run_service_cli(
            ["track", "--local", "--data-dir", str(local_dir), "off", "苹果"],
        )
        == 0
    )
    assert (
        run_service_cli(
            ["track", "--local", "--data-dir", str(local_dir), "on", "苹果"],
        )
        == 0
    )

    # Built-in skill survives external invest-skills override & is copied in Dockerfile
    ext_skills = tmp_path / "ext_invest_skills"
    (ext_skills / "data-pipeline").mkdir(parents=True)
    (ext_skills / "data-pipeline" / "SKILL.md").write_text("---\nname: data-pipeline\n---\n", encoding="utf-8")
    listed = list_available_invest_skills(ext_skills, extra_dirs=[REPO_ROOT / "skills"])
    ids = {x["id"] for x in listed}
    assert {"llm-wiki", "portfolio-tracker"}.issubset(ids)
    assert (REPO_ROOT / "skills" / "portfolio-tracker" / "SKILL.md").is_file()
    assert (REPO_ROOT / "skills" / "portfolio-tracker" / "templates" / "weekly-report-template.html").is_file()
    dockerfile_txt = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "COPY skills/portfolio-tracker /opt/ai-desk/builtin-skills/portfolio-tracker" in dockerfile_txt
