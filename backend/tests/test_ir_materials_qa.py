"""Tests for proactive ir-materials / invest-db suggestion, opt-in Q&A injection, and async downloads."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from ai_desk.config import Settings
from ai_desk.server import create_app


def _seed_env(tmp_path: Path, monkeypatch) -> tuple[Path, Path, Path, Path]:
    wiki_root = tmp_path / "buffett"
    wiki_root.mkdir()
    (wiki_root / "index.md").write_text("# 巴菲特 Wiki\n收录苹果与腾讯案例。\n", encoding="utf-8")
    (wiki_root / "SCHEMA.md").write_text("# SCHEMA\n", encoding="utf-8")

    ir_root = tmp_path / "ir-materials"
    aapl_dir = ir_root / "usAAPL"
    (aapl_dir / "transcripts").mkdir(parents=True)
    (aapl_dir / "AAPL_Apple_2016_an.txt").write_text(
        "Apple Inc. Form 10-K FY2016\nTotal net sales were $215,639 million in fiscal 2016.\n"
        "iPhone net sales were $136,700 million.\n",
        encoding="utf-8",
    )
    (aapl_dir / "AAPL_Apple_2025_an.txt").write_text(
        "Apple Inc. Form 10-K FY2025\nTotal net sales were $416,161 million in fiscal 2025.\n",
        encoding="utf-8",
    )
    (aapl_dir / "transcripts" / "2025Q4_transcript.md").write_text(
        "# Apple Q4 2025 Earnings Call\nServices revenue hit a new all-time record in Q4.\n",
        encoding="utf-8",
    )

    invest_db = tmp_path / "invest-db"
    aapl_disc = invest_db / "usAAPL" / "disclosures"
    aapl_disc.mkdir(parents=True)
    (aapl_disc / "2025FY.json").write_text(
        json.dumps(
            {
                "period": "2025FY",
                "company": "Apple",
                "currency": "USD millions",
                "source": "~/workspace/ir-materials/usAAPL/AAPL_Apple_2025_an.txt",
                "category_revenue": {
                    "_loc": "L853-863",
                    "iPhone": {"2025": "209,586", "2024": "201,183"},
                    "Services": {"2025": "109,158", "2024": "96,169"},
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    # Unprefixed invest-db dir (matches real ~/workspace/invest-db/00700 layout)
    hk_bundle_dir = invest_db / "00700" / "bundles"
    hk_bundle_dir.mkdir(parents=True)
    (hk_bundle_dir / "FY2026Q3.json").write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "meta": {
                    "company": "腾讯控股有限公司",
                    "code": "00700",
                    "market": "hk",
                    "currency": "CNY",
                    "quote_currency": "HKD",
                    "data_through": "FY2026Q3",
                    "period_end": "2026-09-30",
                    "as_of": "2026-12-04",
                },
                "fields": {
                    "operating_revenue": {
                        "unit": "CNY_mn",
                        "cumulative": True,
                        "values": {
                            "FY2025": {
                                "value": 750000.0,
                                "source": {
                                    "tier": "L1",
                                    "file": "hk00700/00700_腾讯控股_2025_an.txt",
                                    "line": 100,
                                },
                            }
                        },
                    }
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    data_dir = tmp_path / "state"
    monkeypatch.setenv("WIKI_DESK_DATA_DIR", str(data_dir))
    monkeypatch.setenv("WIKI_DESK_IR_MATERIALS_DIR", str(ir_root))
    monkeypatch.setenv("WIKI_DESK_INVEST_DB_DIR", str(invest_db))
    monkeypatch.setenv(
        "WIKI_DESK_WIKIS_JSON",
        json.dumps([{"id": "buffett", "name": "巴菲特 Wiki", "root_path": str(wiki_root)}]),
    )
    return wiki_root, ir_root, invest_db, data_dir


def test_detect_ir_suggestion_local_and_missing(tmp_path: Path, monkeypatch) -> None:
    _, ir_root, invest_db, data_dir = _seed_env(tmp_path, monkeypatch)
    cfg = Settings(data_dir=data_dir, ir_materials_dir=ir_root, invest_db_dir=invest_db)
    client = TestClient(create_app(cfg))

    r1 = client.get("/api/ir/suggest", params={"query": "巴菲特 2016 年买苹果时苹果财务状况如何", "wiki_id": "buffett"})
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["detected"] is True
    assert d1["code"] == "usAAPL"
    assert d1["symbol"] == "AAPL"
    assert d1["has_local_materials"] is True
    assert d1["has_invest_db"] is True
    assert d1["filing_count"] >= 2
    assert d1["transcript_count"] == 1
    assert 2016 in d1["years_covered"]
    assert d1["missing_years"] == []

    r2 = client.get("/api/ir/suggest", params={"query": "苹果 2026 年报和 2026Q4 电话会怎么说", "wiki_id": "buffett"})
    assert r2.status_code == 200
    d2 = r2.json()
    assert d2["code"] == "usAAPL"
    assert 2026 in d2["missing_years"]
    assert d2["missing_transcript"] is True
    assert d2["suggested_download"] is not None

    r3 = client.get("/api/ir/suggest", params={"query": "伯克希尔 BRK.B 最新年报", "wiki_id": "buffett"})
    assert r3.status_code == 200
    d3 = r3.json()
    assert d3["detected"] is True
    assert d3["code"] == "usBRK.B"
    assert d3["symbol"] == "BRK.B"
    assert d3["has_local_materials"] is False
    assert d3["suggested_download"]["mode"] == "prepare"

    r4 = client.get("/api/ir/suggest", params={"query": "腾讯 2026 业绩", "wiki_id": "buffett"})
    assert r4.status_code == 200
    d4 = r4.json()
    assert d4["code"] == "hk00700"
    assert d4["has_invest_db"] is True
    assert d4["invest_db_summary"]["has_bundle"] is True


def test_wiki_qa_opt_in_ir_codes_and_invest_db_injection(tmp_path: Path, monkeypatch) -> None:
    _, ir_root, invest_db, data_dir = _seed_env(tmp_path, monkeypatch)
    cfg = Settings(data_dir=data_dir, ir_materials_dir=ir_root, invest_db_dir=invest_db)

    captured: list[tuple[str, str]] = []

    async def fake_t3_ask(**kwargs: Any) -> dict[str, Any]:
        captured.append(
            (
                f"{kwargs.get('system_instruction') or ''}\n\n{kwargs.get('prompt') or ''}",
                str(kwargs.get("fallback_prompt") or ""),
            )
        )
        return {"reply": "ok", "thread_id": "t3-1", "thread_link": ""}

    app = create_app(cfg, pi_ask_fn=fake_t3_ask)
    client = TestClient(app)

    # Ensure qa routes to builtin-pi so fake_t3_ask captures exact prompt
    client.put(
        "/api/settings",
        json={"task_routes": {"overview": "builtin-pi", "qa": "builtin-pi"}},
    )

    # 1) Without ir_codes -> strict opt-in (MUST NOT inject ir-materials or invest-db)
    resp1 = client.post(
        "/api/qa/ask",
        json={
            "scope_type": "wiki",
            "scope_id": "buffett",
            "question": "巴菲特 2016 年买苹果时苹果营收多少？",
            "mode": "qa",
        },
    )
    assert resp1.status_code == 200
    assert len(captured) == 1
    assert "AAPL_Apple_2016_an.txt" not in captured[0][0]
    assert "215,639" not in captured[0][0]
    assert "209,586" not in captured[0][0]

    # 2) With explicit ir_codes=["usAAPL"] -> injects L1 filing + invest-db + Three-Tier rules
    resp2 = client.post(
        "/api/qa/ask",
        json={
            "scope_type": "wiki",
            "scope_id": "buffett",
            "question": "巴菲特 2016 年买苹果时苹果营收多少？",
            "mode": "qa",
            "ir_codes": ["usAAPL"],
        },
    )
    assert resp2.status_code == 200
    assert len(captured) == 2
    p2 = captured[1][0]
    assert "[[filing:usAAPL/AAPL_Apple_2016_an.txt]]" in p2
    assert "L1" in p2
    assert "215,639" in p2
    assert "209,586" in p2
    assert "L1.5" in p2


def test_ir_async_download_job_lifecycle_and_negative_controls(tmp_path: Path, monkeypatch) -> None:
    _, ir_root, invest_db, data_dir = _seed_env(tmp_path, monkeypatch)
    cfg = Settings(data_dir=data_dir, ir_materials_dir=ir_root, invest_db_dir=invest_db)

    async def fake_runner(job_spec: dict[str, Any]) -> dict[str, Any]:
        target_dir = ir_root / job_spec["code"]
        target_dir.mkdir(parents=True, exist_ok=True)
        (target_dir / "NVDA_2025_an.txt").write_text("NVIDIA FY2025 10-K revenue", encoding="utf-8")
        return {"ok": True, "stdout": "downloaded NVDA_2025_an.txt", "stderr": ""}

    app = create_app(cfg, ir_download_runner=fake_runner)
    client = TestClient(app)

    # Negative controls
    bad_sym = client.post("/api/ir/download", json={"symbol": "../etc/passwd", "mode": "prepare"})
    assert bad_sym.status_code == 400
    bad_kind = client.post(
        "/api/ir/download",
        json={"symbol": "NVDA", "mode": "filings", "year": 2025, "filing_kind": "rm -rf"},
    )
    assert bad_kind.status_code == 400

    # Positive async download flow
    start = client.post(
        "/api/ir/download",
        json={"symbol": "NVDA", "mode": "filings", "year": 2025, "filing_kind": "annual"},
    )
    assert start.status_code == 200
    job = start.json()["job"]
    assert job["code"] == "usNVDA"
    job_id = job["id"]

    final_job = job
    for _ in range(30):
        poll = client.get(f"/api/ir/jobs/{job_id}")
        assert poll.status_code == 200
        final_job = poll.json()["job"]
        if final_job["status"] in ("done", "error", "cancelled"):
            break
        time.sleep(0.05)

    assert final_job["status"] == "done"
    assert final_job["inventory"]["has_local_materials"] is True
    assert final_job["inventory"]["filing_count"] == 1
