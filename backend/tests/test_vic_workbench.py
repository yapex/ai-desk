"""Tests for VIC 挖宝 v2 workbench: full catalog, 3-market filter, priority, and AI screening."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ai_desk.config import Settings
from ai_desk.db import DeskStore
from ai_desk.server import create_app
from ai_desk.vic_catalog import build_vic_catalog, classify_vic_market


_SEC_SAMPLE = {
    "0": {"ticker": "MCO", "title": "MOODYS CORP /DE/"},
    "1": {"ticker": "SRAD", "title": "Sportradar Group AG"},
    "2": {"ticker": "OMAB", "title": "Central North Airport Group"},
    "3": {"ticker": "FUN", "title": "Six Flags Entertainment Corporation"},
    "4": {"ticker": "VIPS", "title": "Vipshop Holdings Ltd"},
    "5": {"ticker": "BFAM", "title": "Bright Horizons Family Solutions Inc."},
}


def _write_lib_md(
    lib_dir: Path,
    idea_id: str,
    file_ticker: str,
    title: str,
    *,
    idea_date: str = "October 15, 2026",
    author: str = "alice",
    body_title_line: str = "",
    body: str = "",
) -> None:
    line = body_title_line or f"{title} {file_ticker}"
    text = (
        f"# {title}\n\n"
        f"- idea 日期：**{idea_date}**\n"
        f"- 作者：{author}\n"
        f"- 方向：long\n"
        f"- 链接：https://www.valueinvestorsclub.com/idea/TEST/{idea_id}\n"
        f"- 抓取时间：2026-12-20T03:00:00Z\n\n"
        f"{line}\n\n"
        f"{body}\n"
    )
    (lib_dir / f"{idea_id}_{file_ticker}.md").write_text(text, encoding="utf-8")


def _seed_vic_env(tmp_path: Path) -> tuple[Settings, Path]:
    vic_dir = tmp_path / "vic-dig"
    lib_dir = vic_dir / "library"
    state_dir = vic_dir / "state"
    board_dir = vic_dir / "board"
    arch_dir = tmp_path / "archive"
    for d in (lib_dir, state_dir, board_dir, arch_dir):
        d.mkdir(parents=True)

    sec_path = tmp_path / "sec_company_tickers.json"
    sec_path.write_text(json.dumps(_SEC_SAMPLE, ensure_ascii=False), encoding="utf-8")

    # 1. US equity, apostrophe name match (MCO / Moody's) + Yes from GD manifest
    _write_lib_md(lib_dir, "3663394121", "MCO", "Moody's Corp (MCO)", idea_date="October 05, 2026", body="NYSE ratings duopoly.")
    # 2. US equity, unscreened actionable (FUN)
    _write_lib_md(lib_dir, "0196724929", "FUN", "SIX FLAGS ENTERTAINMENT CORP (FUN)", idea_date="October 29, 2026", body="Theme park operator.")
    # 3. US equity short detected via trailing " S" (BFAM)
    _write_lib_md(
        lib_dir,
        "3429032293",
        "BFAM",
        "Bright Horizons Family Soltn (BFAM)",
        idea_date="October 28, 2026",
        body_title_line="BRIGHT HORIZONS FAMILY SOLTN BFAM S",
        body="Short thesis on daycare.",
    )
    # 4. US equity resolved from NA filename, already in vault (VIPS)
    _write_lib_md(
        lib_dir,
        "8962495451",
        "NA",
        "Vipshop Holdings Ltd (VIPS)",
        idea_date="September 20, 2026",
        body_title_line="VIPSHOP HOLDINGS LTD VIPS",
        body="China discount online retail.",
    )
    # 5. HK numeric equity (1530)
    _write_lib_md(lib_dir, "1281935650", "1530", "3SBio Inc. (1530)", idea_date="October 20, 2026", body="HKD biotech, RMB 9.1B revenue in China.")
    # 6. CN A-share (600519)
    _write_lib_md(lib_dir, "2000000001", "600519", "Kweichow Moutai (600519)", idea_date="October 10, 2026", body="Baijiu leader.")
    # 7. SRAD Stelrad colliding with SEC Sportradar -> filtered
    _write_lib_md(lib_dir, "0331500051", "SRAD", "Stelrad (SRAD)", idea_date="November 04, 2026", body="£200mn market cap European radiators.")
    # 8. Non-equity bond / ETF -> filtered
    _write_lib_md(lib_dir, "3000000001", "XRX", "Xerox Holdings Corp 5.5% Sr Unsecured Notes", idea_date="September 21, 2026")
    _write_lib_md(lib_dir, "3000000002", "TCPA", "Transcanada Pipels Ca Nt 85", idea_date="September 22, 2026")
    _write_lib_md(lib_dir, "3000000003", "ITB", "Ishares Us Home Constr Etf", idea_date="October 14, 2026")
    # 9. Taiwan / Japan / LSE / Brazil / OTC -> filtered
    _write_lib_md(lib_dir, "7295897377", "8464", "Nien Made (8464)", idea_date="September 24, 2026", body="Nien Made (8464, Taiwan) window coverings.")
    _write_lib_md(lib_dir, "9276516755", "4088", "Air Water (4088)", idea_date="October 06, 2026", body="Japan industrial gas, JPY 2,900.")
    _write_lib_md(lib_dir, "1930721851", "AUTO-LN", "Autotrader Group Plc", idea_date="September 25, 2026", body="UK classifieds.")
    _write_lib_md(lib_dir, "4000000001", "HBSA3", "Hidrovias do Brasil", idea_date="September 17, 2026", body="Brazil river logistics.")
    _write_lib_md(lib_dir, "4898016964", "NTDOY", "Nintendo Co Ltd", idea_date="September 23, 2026", body="Gaming platform.")
    _write_lib_md(lib_dir, "4000000002", "CPH-", "Cipher Pharmaceuticals Inc", idea_date="September 21, 2026", body="TSX pharma.")

    (state_dir / "analyzed.jsonl").write_text(
        json.dumps({"ticker": "VIPS", "name": "唯品会", "source": "vault-entity"}, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    (state_dir / "quick-done.jsonl").write_text(
        json.dumps({"id": "3663394121", "ticker": "MCO", "date": "2026-12-14", "verdict": "Yes", "market": "US", "workup_symbol": "usMCO", "company_cn": "穆迪"}, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    (board_dir / "blurbs.json").write_text(
        json.dumps({"items": {"0196724929": {"ticker": "FUN", "what": "北美主题乐园龙头", "why": "合并协同"}}}, ensure_ascii=False),
        encoding="utf-8",
    )

    vs = arch_dir / "VIC_SCREEN__20261214-205422"
    vs.mkdir()
    (vs / "vic_manifest.json").write_text(
        json.dumps(
            {
                "run_id": "VIC_SCREEN__20261214-205422",
                "run_date": "2026-12-14",
                "created_at": "2026-12-14T20:55:42+08:00",
                "verdict_counts": {"Yes": 1, "No": 0, "Too Hard": 0},
                "yes_3market": [
                    {
                        "id": "3663394121",
                        "ticker": "MCO",
                        "company_cn": "穆迪",
                        "market": "US",
                        "exchange": "NYSE",
                        "workup_symbol": "usMCO",
                        "verdict": "Yes",
                        "one_liner": "信用评级双寡头",
                        "reason": "极强护城河",
                        "five_q": {"q1": "EBITDA 率 51%"},
                    }
                ],
                "non_3market_yes": [],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    cfg = Settings(
        data_dir=tmp_path / "ai-desk-state",
        vic_dig_dir=vic_dir,
        gemini_dock_archive_dir=arch_dir,
        sec_tickers_cache_path=sec_path,
        portfolio_tracking_path=tmp_path / "missing-tracking.json",
    )
    return cfg, vic_dir


def test_classify_vic_market_edge_cases() -> None:
    sec = {v["ticker"]: v["title"] for v in _SEC_SAMPLE.values()}
    assert classify_vic_market(ticker="MCO", raw_h1="Moody's Corp", name="Moody's Corp", sec_tickers=sec)["workup_eligible"] is True
    assert classify_vic_market(ticker="OMAB", raw_h1="Grupo Aeroportuario Del Cent", name="Grupo Aeroportuario Del Cent", sec_tickers=sec)["workup_eligible"] is True

    srad = classify_vic_market(ticker="SRAD", raw_h1="Stelrad", name="Stelrad", head_snippet="£200mn market cap", sec_tickers=sec)
    assert srad["workup_eligible"] is False
    assert "撞车" in srad["ineligible_reason"]

    assert classify_vic_market(ticker="1530", raw_h1="3SBio", name="3SBio", head_snippet="HKD biotech RMB revenue", sec_tickers=sec)["market"] == "HK"
    assert classify_vic_market(ticker="8464", raw_h1="Nien Made", name="Nien Made", head_snippet="Taiwan maker", sec_tickers=sec)["workup_eligible"] is False
    assert classify_vic_market(ticker="4088", raw_h1="Air Water", name="Air Water", head_snippet="JPY Japan", sec_tickers=sec)["workup_eligible"] is False
    assert classify_vic_market(ticker="600519", raw_h1="Moutai", name="Moutai", sec_tickers=sec)["market"] == "CN"

    for bad_tk, title in (
        ("XRX", "Xerox Holdings Corp 5.5% Sr Unsecured"),
        ("TCPA", "Transcanada Pipels Ca Nt 85"),
        ("ITB", "Ishares Us Home Constr Etf"),
        ("AUTO-LN", "Autotrader Group Plc"),
        ("HBSA3", "Hidrovias do Brasil"),
        ("NTDOY", "Nintendo Co Ltd"),
        ("CPH-", "Cipher Pharmaceuticals Inc"),
    ):
        res = classify_vic_market(ticker=bad_tk, raw_h1=title, name=title, sec_tickers=sec)
        assert res["workup_eligible"] is False, f"{bad_tk} should be filtered"


def test_vic_catalog_buckets_and_sorting(tmp_path: Path) -> None:
    cfg, _ = _seed_vic_env(tmp_path)
    store = DeskStore(cfg)

    cat = build_vic_catalog(cfg, store, tab="all")
    assert cat["counts"]["total"] == 16
    assert cat["counts"]["actionable"] == 4  # MCO, FUN, 1530, 600519
    assert cat["counts"]["short_vault"] == 2  # BFAM (short), VIPS (in vault via NA resolve)
    assert cat["counts"]["filtered"] == 10

    act = build_vic_catalog(cfg, store, tab="actionable")["items"]
    assert act[0]["ticker"] == "MCO"  # Yes -> P1 auto first
    assert act[0]["effective_priority"] == "P1"
    assert [x["ticker"] for x in act[1:]] == ["FUN", "1530", "600519"]  # newest idea_date first

    sv = build_vic_catalog(cfg, store, tab="short_vault")["items"]
    by_tk = {x["ticker"]: x for x in sv}
    assert by_tk["BFAM"]["side"] == "short"
    assert by_tk["VIPS"]["in_vault"] is True


def test_vic_workbench_endpoints_and_async_screener(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg, vic_dir = _seed_vic_env(tmp_path)
    monkeypatch.setenv("AI_DESK_WIKIS_JSON", "[]")
    before_files = sorted(p.relative_to(vic_dir).as_posix() for p in vic_dir.rglob("*") if p.is_file())

    async def check_fn(_b: str, _p: str):
        return 0, json.dumps({"status": "ready"}), ""

    async def mock_screen(item: dict[str, Any], _text: str) -> dict[str, Any]:
        return {
            "company_cn": "六旗娱乐" if item["ticker"] == "FUN" else item["company_cn"],
            "market": "US",
            "exchange": "NYSE",
            "workup_symbol": f"us{item['ticker']}",
            "one_liner": "北美主题乐园运营商",
            "why_author": "合并后去杠杆",
            "verdict": "Yes",
            "suggested_priority": "P1",
            "reason": "资产稀缺且整合改善现金流 🟡",
            "top_l1_to_verify": "10-K 客流与净债",
            "five_q": {"q1": "恢复中 🟡"},
        }

    with TestClient(create_app(cfg, pi_auth_check_runner=check_fn, vic_screen_llm_fn=mock_screen)) as client:
        radar = client.get("/api/desk/radar").json()
        assert radar["vic"]["catalog_available"] is True
        assert radar["vic"]["counts"]["actionable"] == 4
        assert radar["vic"]["top_items"][0]["ticker"] == "MCO"

        # Patch user priority & ignore
        r_pin = client.patch("/api/desk/vic/items/0196724929", json={"user_priority": "pinned"})
        assert r_pin.status_code == 200
        assert r_pin.json()["item"]["effective_priority"] == "pinned"

        act = client.get("/api/desk/vic/items?tab=actionable").json()["items"]
        assert act[0]["ticker"] == "FUN"

        # Detail endpoint + invalid id guard
        det = client.get("/api/desk/vic/items/3663394121")
        assert det.status_code == 200
        assert "NYSE ratings duopoly" in det.json()["original_markdown"]
        assert client.get("/api/desk/vic/items/not-an-id").status_code == 404

        # Async AI screening preserves user_priority="pinned"
        r_scr = client.post("/api/desk/vic/screen", json={"idea_ids": ["0196724929"]})
        assert r_scr.status_code == 200
        job_id = r_scr.json()["job"]["job_id"]
        job = None
        for _ in range(50):
            job = client.get(f"/api/desk/vic/screen/{job_id}").json()["job"]
            if job["status"] != "running":
                break
            time.sleep(0.05)
        assert job is not None and job["status"] == "done"
        assert job["completed"] == 1

        refreshed = client.get("/api/desk/vic/items/0196724929").json()["item"]
        assert refreshed["verdict"] == "Yes"
        assert refreshed["company_cn"] == "六旗娱乐"
        assert refreshed["user_priority"] == "pinned"
        assert refreshed["effective_priority"] == "pinned"

        # Ignore & restore
        r_ign = client.patch("/api/desk/vic/items/1281935650", json={"ignored": True})
        assert r_ign.status_code == 200
        assert r_ign.json()["counts"]["ignored"] == 1
        assert r_ign.json()["counts"]["actionable"] == 3

        # Batch parallel all_pending=True screens remaining unscreened actionable items (600519)
        r_all = client.post("/api/desk/vic/screen", json={"all_pending": True})
        assert r_all.status_code == 200
        all_job_id = r_all.json()["job"]["job_id"]
        assert r_all.json()["job"]["total"] == 1
        all_job = None
        for _ in range(50):
            all_job = client.get(f"/api/desk/vic/screen/{all_job_id}").json()["job"]
            if all_job["status"] != "running":
                break
            time.sleep(0.05)
        assert all_job is not None and all_job["status"] == "done"
        assert all_job["completed"] == 1
        assert all_job["results"][0]["ticker"] == "600519"

        # Confirm vic-dig directory untouched
        after_files = sorted(p.relative_to(vic_dir).as_posix() for p in vic_dir.rglob("*") if p.is_file())
        assert after_files == before_files
