"""Phase 2 tests: concurrent primary_watch Layer A, async loop job trigger (202),
concurrent portfolio_tracker watch/sentinel, and slow endpoint TTL caches."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ai_desk.config import Settings
from ai_desk.db import DeskStore
from ai_desk.inbox_store import InboxStore
from ai_desk.portfolio_tracker import run_earnings_sentinel, run_price_watch
from ai_desk.primary_watch import run_primary_watch
from ai_desk.server import create_app


def _make_settings(tmp_path: Path) -> Settings:
    return Settings(
        data_dir=tmp_path / "state",
        ir_materials_dir=tmp_path / "ir",
        invest_db_dir=tmp_path / "db",
        invest_skills_dir=tmp_path / "skills",
        gemini_dock_enabled=False,
    )


@pytest.mark.asyncio
async def test_primary_watch_layer_a_runs_concurrently(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    store = DeskStore(cfg)
    inbox = InboxStore(cfg)
    for idx in range(4):
        store.upsert_tracked_company(
            canonical_code=f"hk0070{idx}",
            symbol=f"0070{idx}.HK",
            name=f"测试公司{idx}",
            market="HK",
            tier="持仓",
            tracking_enabled=True,
        )

    active = 0
    max_active = 0

    async def slow_fetcher(symbol: str) -> list[dict[str, Any]]:
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        await asyncio.sleep(0.06)
        active -= 1
        return []

    t0 = time.monotonic()
    res = await run_primary_watch(
        cfg,
        store,
        inbox,
        job_cfg={"scope": "holdings", "max_items": 6, "enable_ir_web": False, "lookback_days": 7},
        dry_run=True,
        events_fetcher=slow_fetcher,
        l1_concurrency=4,
    )
    dt = time.monotonic() - t0
    assert res["status"] == "done"
    assert max_active >= 2, f"Expected concurrent Layer A fetches, got max_active={max_active}"
    assert dt < 0.22, f"Expected concurrent wall time < 0.22s, got {dt:.2f}s"


def test_portfolio_tracker_concurrent_price_watch_and_earnings_sentinel(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    store = DeskStore(cfg)
    for idx, (cc, sym, name) in enumerate([
        ("hk00700", "00700.HK", "腾讯控股"),
        ("hk09961", "09961.HK", "携程集团"),
        ("sh600519", "600519.SH", "贵州茅台"),
    ]):
        store.upsert_tracked_company(canonical_code=cc, symbol=sym, name=name, market="HK", tier="持仓")
        store.upsert_tracking_price_line(
            canonical_code=cc,
            company=name,
            ticker=sym,
            source_report="test",
            enabled=True,
            lines=[{"action": "加仓", "threshold": 100.0, "status": "watching"}],
            last_checked="",
            last_price=None,
        )

    def fetch_px(ticker: str) -> float:
        time.sleep(0.03)
        return 95.0

    t0 = time.monotonic()
    pw = run_price_watch(cfg, store, dry_run=True, price_fetcher=fetch_px)
    assert pw["checked_count"] == 3
    assert pw["alert_count"] == 3
    assert (time.monotonic() - t0) < 0.2

    def fetch_notices(sym: str) -> list[dict[str, Any]]:
        time.sleep(0.03)
        return [{"title": f"{sym} 2026年第三季度业绩公告"}]

    hits = run_earnings_sentinel(cfg, store, notices_fetcher=fetch_notices)
    assert len(hits) == 3


def test_slow_endpoints_ttl_cache_and_async_loop_trigger(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    app = create_app(cfg)
    with TestClient(app) as client:
        # Warm and verify all 4 cached endpoints respond quickly (< 200ms on warm hit)
        for ep in ("/api/config", "/api/wikis", "/api/desk/radar", "/api/agent/auth/status"):
            r1 = client.get(ep)
            assert r1.status_code == 200
            t0 = time.monotonic()
            r2 = client.get(ep)
            dt = time.monotonic() - t0
            assert r2.status_code == 200
            assert dt < 0.2, f"{ep} warm hit took {dt:.3f}s"

        # Default POST /api/loop/jobs/{job_key}/run returns 202 async immediately
        t0 = time.monotonic()
        r_async = client.post("/api/loop/jobs/primary_watch/run", params={"dry_run": "true"})
        dt_async = time.monotonic() - t0
        assert r_async.status_code == 202
        assert r_async.json()["accepted"] is True
        assert dt_async < 0.2

        # ?sync=1 preserves synchronous run response
        r_sync = client.post("/api/loop/jobs/primary_watch/run", params={"dry_run": "true", "sync": "1"})
        assert r_sync.status_code == 200
        assert "run" in r_sync.json()

        # Verify wiki PATCH and DELETE invalidate /api/wikis TTL cache immediately
        wdir = tmp_path / "demo_wiki"
        wdir.mkdir(parents=True, exist_ok=True)
        (wdir / "index.md").write_text("# Demo\n", encoding="utf-8")
        r_add = client.post("/api/wikis", json={"id": "demo_wiki", "name": "Demo V1", "root_path": str(wdir)})
        assert r_add.status_code == 200
        w1 = {w["id"]: w["name"] for w in client.get("/api/wikis").json()["wikis"]}
        assert w1.get("demo_wiki") == "Demo V1"

        r_patch = client.patch("/api/wikis/demo_wiki", json={"name": "Demo V2"})
        assert r_patch.status_code == 200
        w2 = {w["id"]: w["name"] for w in client.get("/api/wikis").json()["wikis"]}
        assert w2.get("demo_wiki") == "Demo V2"

        r_del = client.delete("/api/wikis/demo_wiki")
        assert r_del.status_code == 200
        w3 = {w["id"]: w["name"] for w in client.get("/api/wikis").json()["wikis"]}
        assert "demo_wiki" not in w3
