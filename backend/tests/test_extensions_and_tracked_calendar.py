"""Tests for hot-toggle amplifier extensions, onboarding status, and auto-maintained earnings calendar."""

from __future__ import annotations

import asyncio
import json
from datetime import date
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from ai_desk.config import Settings
from ai_desk.db import DeskStore
from ai_desk.desk_radar import estimate_next_earnings_window, load_earnings_reminders
from ai_desk.server import create_app


def test_extensions_hot_toggle_probe_and_onboarding_state(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AI_DESK_WIKIS_JSON", "[]")
    monkeypatch.setenv("AI_DESK_ENABLE_GEMINIDOCK", "0")
    monkeypatch.setenv("AI_DESK_ENABLE_MAGPIE", "0")
    monkeypatch.setenv("MINERU_SERVICE_ENABLED", "0")
    for ek in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "DEEPSEEK_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(ek, raising=False)

    cfg = Settings(
        data_dir=tmp_path / "state",
        pi_auth_file=tmp_path / "missing-auth.json",
    )

    def _probe_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(200, json={"status": "ok"})
        if request.url.path == "/v1/health":
            return httpx.Response(200, json={"ok": True, "model": "Hydrogen"})
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": []})
        return httpx.Response(404)

    app = create_app(
        cfg,
        extension_probe_transport=httpx.MockTransport(_probe_handler),
    )
    client = TestClient(app)

    # Zero-config fresh boot requests onboarding
    s0 = client.get("/api/settings").json()
    assert s0["needs_onboarding"] is True
    assert s0["capabilities"] == {
        "gemini_dock_enabled": False,
        "magpie_enabled": False,
        "mineru_enabled": False,
    }

    # Probe all 3 amplifiers without restarting
    for svc, url in (
        ("mineru", "http://host.docker.internal:8792"),
        ("gemini_dock", "http://host.docker.internal:8790"),
        ("magpie", "http://host.docker.internal:3425/v1"),
    ):
        pr = client.post("/api/extensions/probe", json={"service": svc, "url": url}).json()
        assert pr["ok"] is True
        assert pr["status_code"] == 200

    # Hot-toggle MinerU + GeminiDock ON live
    upd = client.put(
        "/api/extensions",
        json={
            "mineru": {"enabled": True, "url": "http://host.docker.internal:8792"},
            "gemini_dock": {"enabled": True, "url": "http://host.docker.internal:8790"},
        },
    ).json()
    assert upd["capabilities"]["mineru_enabled"] is True
    assert upd["capabilities"]["gemini_dock_enabled"] is True
    assert cfg.mineru_service_url == "http://host.docker.internal:8792"
    assert cfg.gemini_dock_enabled is True
    assert cfg.gemini_dock_url == "http://host.docker.internal:8790"

    # Toggle GeminiDock back OFF and configure a single LLM key -> onboarding clears
    client.put("/api/extensions", json={"gemini_dock": {"enabled": False}})
    assert cfg.gemini_dock_enabled is False
    s_after = client.put(
        "/api/settings",
        json={
            "pi_agent_config": {
                "provider": "anthropic",
                "model": "claude-sonnet-4-20250514",
                "api_key": "sk-ant-onboard-1234",
            }
        },
    ).json()
    assert s_after["needs_onboarding"] is False


def test_tracked_companies_crud_auto_earnings_calendar_and_research_auto_track(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AI_DESK_WIKIS_JSON", "[]")
    monkeypatch.setenv("AI_DESK_ENABLE_GEMINIDOCK", "0")
    monkeypatch.setenv("AI_DESK_ENABLE_MAGPIE", "0")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-track-test")
    monkeypatch.setenv("AI_DESK_PI_PROVIDER", "anthropic")

    cfg = Settings(
        data_dir=tmp_path / "state",
        portfolio_tracking_path=tmp_path / "nonexistent-tracking.json",
    )

    # Deterministic market window estimation
    p_hk, d_hk = estimate_next_earnings_window("HK", today=date(2026, 6, 1))
    assert p_hk == "2026H1" and d_hk == "2026-08-31"
    p_cn, d_cn = estimate_next_earnings_window("CN", today=date(2026, 9, 1))
    assert p_cn == "2026Q3" and d_cn == "2026-10-31"
    p_us, d_us = estimate_next_earnings_window("US", today=date(2026, 6, 1))
    assert p_us == "2026Q2" and d_us == "2026-08-15"

    async def prep_fn(spec: dict):
        b = Path(spec["work_dir"]) / "bundle.json"
        b.write_text("{}", encoding="utf-8")
        return {"ok": True, "bundle_path": str(b), "log_tail": "ok"}

    async def pi_fn(**kwargs):
        Path(kwargs["report_file"]).write_text("# 拆解\n正文。", encoding="utf-8")
        return {"ok": True, "session_id": "s1", "reply": "done", "tool_traces": []}

    async def gate_fn(_s: Settings, _k: str, _rp: Path):
        return {"passed": True, "exit_code": 0, "engine": "mock", "output": "PASS"}

    app = create_app(
        cfg,
        research_prep_runner=prep_fn,
        research_pi_runner=pi_fn,
        research_l0_gate_fn=gate_fn,
    )
    client = TestClient(app)

    # Manual tracked company CRUD
    cr = client.post(
        "/api/desk/tracked",
        json={"symbol": "00700.HK", "name": "腾讯控股", "tier": "持仓"},
    )
    assert cr.status_code == 200
    assert cr.json()["item"]["canonical_code"] == "hk00700"

    # Radar auto-generates earnings calendar even without tracking.json
    radar = client.get("/api/desk/radar").json()
    assert radar["earnings"]["tracking_available"] is True
    assert any(x["canonical_code"] == "hk00700" for x in radar["earnings"]["calendar_items"])
    assert any(x["source"] == "auto_estimated" for x in radar["earnings"]["calendar_items"])

    # Running research automatically tracks a brand-new company without losing user tier on existing ones
    rs = client.post(
        "/api/research/runs",
        json={
            "symbol": "AAPL",
            "company_name": "苹果",
            "period": "2026Q3",
            "steps": ["prep", "teardown", "auto_notify"],
            "engine": "pi",
        },
    )
    assert rs.status_code == 200
    rid = rs.json()["run"]["id"]
    for _ in range(40):
        rr = client.get(f"/api/research/runs/{rid}").json()["run"]
        if rr["status"] == "done":
            break
        asyncio.run(asyncio.sleep(0.05))

    items = client.get("/api/desk/tracked").json()["items"]
    by_code = {x["canonical_code"]: x for x in items}
    assert "usAAPL" in by_code
    assert by_code["usAAPL"]["last_analyzed_period"] == "2026Q3"

    # Patch & delete work cleanly
    pr = client.patch("/api/desk/tracked/hk00700", json={"next_report_date": "2026-08-19", "next_period": "2026H1"})
    assert pr.status_code == 200
    assert pr.json()["item"]["next_report_date"] == "2026-08-19"
    assert client.delete("/api/desk/tracked/hk00700").status_code == 200
    assert all(x["canonical_code"] != "hk00700" for x in client.get("/api/desk/tracked").json()["items"])
