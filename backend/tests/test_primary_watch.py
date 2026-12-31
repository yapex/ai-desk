"""Offline unit & integration tests for Primary Info Watch (Migration v12, pool discovery, Layer A/B, dedup, API/CLI)."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from ai_desk.cli_client import run_service_cli
from ai_desk.config import Settings
from ai_desk.db import DeskStore
from ai_desk.gemini_dock_bridge import GeminiDockError
from ai_desk.inbox_store import InboxStore
from ai_desk.llm import LLMAPIError, complete_llm_prompt
from ai_desk.loop_scheduler import LoopSchedulerManager
from ai_desk.migrations import apply_schema_migrations
from ai_desk.portfolio_tracker import resolve_tracked_company
from ai_desk.wiki_index import WikiIndexManager
from ai_desk.primary_watch import (
    WebResearchUnavailableError,
    assert_web_research_profile,
    classify_and_filter_l1_notice,
    run_primary_watch,
)
from ai_desk.primary_watch_pool import (
    discover_primary_watch_pool,
    resolve_dual_listing_primary,
    select_watch_targets,
    sync_primary_watch_pool,
)
from ai_desk.server import create_app


def _make_settings(tmp_path: Path) -> Settings:
    data_dir = tmp_path / "state"
    data_dir.mkdir(parents=True, exist_ok=True)
    return Settings(
        data_dir=data_dir,
        gemini_dock_archive_dir=tmp_path / "gd_archive",
        ir_materials_dir=tmp_path / "ir_materials",
        invest_db_dir=tmp_path / "invest_db",
    )


def _seed_fake_yapex_ob(wiki_root: Path) -> None:
    """Create a realistic offline 24-company trio corpus plus non-company / non-trio distractors."""
    reports = wiki_root / "raw" / "reports"
    entities = wiki_root / "entities"
    reports.mkdir(parents=True, exist_ok=True)
    entities.mkdir(parents=True, exist_ok=True)
    (wiki_root / "index.md").write_text("# Fake OB\n", encoding="utf-8")

    # 24 trio companies matching production yapex_ob
    trio_companies: list[tuple[str, str, str]] = [
        ("携程集团", "携程集团-3R分析.md", "# 携程集团 (09961.HK)\n## 当前判定\n好生意。\n"),
        ("港交所", "港交所-2026Q3财报拆解.md", "# 港交所 (00388.HK)\n## 当前判定\n独占枢纽。\n"),
        ("腾讯控股", "腾讯控股-3R分析.md", "# 腾讯控股 (00700.HK)\n## 当前判定\n社交壁垒。\n"),
        ("贵州茅台", "贵州茅台-排雷报告.md", "# 贵州茅台 (600519.SH)\n## 当前判定\n现金奶牛。\n"),
        ("分众传媒", "分众传媒-3R分析.md", "# 分众传媒 (002027.SZ)\n## 当前判定\n梯媒龙头。\n"),
        ("泡泡玛特", "泡泡玛特-2026H1财报拆解.md", "# 泡泡玛特 (09992.HK)\n## 当前判定\nIP 飞轮。\n"),
        ("谷歌", "谷歌-2026Q3财报拆解.md", "# 谷歌 (GOOGL)\n"),
        ("穆迪", "穆迪-3R分析.md", "# 穆迪 (MCO)\n"),
        ("标普全球", "标普全球-排雷报告.md", "# 标普全球 (SPGI)\n"),
        ("AppLovin", "AppLovin-3R分析.md", "# AppLovin 实体页\n"),
        ("任天堂", "任天堂-3R分析.md", "# 任天堂 (NTDOY)\n"),
        ("唯品会", "唯品会-3R分析.md", "# 唯品会 (VIPS)\n"),
        ("阿里巴巴", "阿里巴巴-FY2027Q2财报拆解.md", "# 阿里巴巴 (09988.HK)\n"),
        ("IDEXX", "IDEXX-3R分析.md", "# IDEXX (IDXX) 实体页\n"),
        ("TJX", "TJX-3R分析.md", "# TJX 实体页\n"),
        ("Visa", "Visa-3R分析.md", "# Visa (V) 实体页\n"),
        ("苹果", "苹果-2026Q3财报拆解.md", "# 苹果 (AAPL)\n"),
        ("百胜中国", "百胜中国-2026Q3财报拆解.md", "# 百胜中国 (YUMC)\n"),
        ("宁德时代", "宁德时代-3R分析.md", "# 宁德时代 (300750.SZ)\n"),
        ("安琪酵母", "安琪酵母-排雷报告.md", "# 安琪酵母 (600298.SH)\n"),
        ("海天味业", "海天味业-排雷报告.md", "# 海天味业 (603288.SH)\n"),
        ("海康威视", "海康威视-3R分析.md", "# 海康威视 (002415.SZ)\n"),
        ("福耀玻璃", "福耀玻璃-3R分析.md", "# 福耀玻璃 (600660.SH)\n"),
        ("长江电力", "长江电力-3R分析.md", "# 长江电力 (600900.SH)\n"),
    ]
    for name, report_file, entity_md in trio_companies:
        d = reports / name
        d.mkdir(parents=True, exist_ok=True)
        (d / report_file).write_text(f"# {name}\n正文。\n", encoding="utf-8")
        (entities / f"{name}.md").write_text(entity_md, encoding="utf-8")

    # Distractors that MUST be excluded
    # 1. Non-company directory with '排雷' in filename, no entity file, no ticker
    d_bad = reports / "估值排雷回溯体系"
    d_bad.mkdir(parents=True, exist_ok=True)
    (d_bad / "估值排雷回溯体系-优化过程-20261226.md").write_text("# 回溯体系\n无股票代码。\n", encoding="utf-8")

    # 2. Entities that exist but have NO trio report
    for non_trio in ("英伟达", "Costco开市客", "亚马逊AWS"):
        d = reports / non_trio
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{non_trio}-行业笔记.md").write_text(f"# {non_trio}\n非三件套。\n", encoding="utf-8")
        (entities / f"{non_trio}.md").write_text(f"# {non_trio}\n", encoding="utf-8")

    # 3. Non-company topical folders
    for topic in ("段永平", "组合", "指数基金"):
        d = reports / topic
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{topic}-合集.md").write_text(f"# {topic}\n", encoding="utf-8")


# ---------- 1. Migration v12 Idempotency ----------


def test_migration_v12_idempotent(tmp_path: Path) -> None:
    db_file = tmp_path / "legacy.sqlite"
    con = sqlite3.connect(str(db_file))
    # Minimal pre-v12 tracked_companies table
    con.execute(
        """
        CREATE TABLE tracked_companies (
            canonical_code TEXT PRIMARY KEY,
            symbol TEXT NOT NULL,
            name TEXT NOT NULL DEFAULT '',
            market TEXT NOT NULL DEFAULT '',
            tier TEXT NOT NULL DEFAULT '观察',
            tracking_enabled INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    con.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL)")
    for v in range(1, 12):
        con.execute("INSERT INTO schema_migrations VALUES (?, ?, '2026-01-01T00:00:00Z')", (v, f"m{v}"))
    con.commit()

    applied = apply_schema_migrations(con)
    assert applied == [12]

    cols = {r[1] for r in con.execute("PRAGMA table_info(tracked_companies)").fetchall()}
    assert "watch_policy" in cols
    assert "alias_codes_json" in cols

    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    assert "primary_watch_watermarks" in tables
    assert "primary_watch_seen" in tables

    # Re-applying is strictly idempotent
    assert apply_schema_migrations(con) == []
    con.close()


# ---------- 2. llm.py enable_web_search passthrough ----------


@pytest.mark.asyncio
async def test_complete_llm_prompt_gemini_web_search_passthrough(tmp_path: Path) -> None:
    captured_payloads: list[dict[str, Any]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured_payloads.append(body)
        sse = 'data: {"candidates":[{"content":{"parts":[{"text":"[]"}]}}]}\n\n'
        return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})

    transport = httpx.MockTransport(_handler)
    cfg = _make_settings(tmp_path)
    profile = {
        "protocol": "gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta",
        "api_key": "fake-key",
        "model": "gemini-2.5-flash",
    }

    reply_web = await complete_llm_prompt(
        cfg,
        profile,
        system_instruction="sys",
        prompt="hello",
        enable_web_search=True,
        transport=transport,
    )
    assert reply_web == "[]"
    assert captured_payloads[0].get("tools") == [{"google_search": {}}]

    reply_plain = await complete_llm_prompt(
        cfg,
        profile,
        system_instruction="sys",
        prompt="hello",
        enable_web_search=False,
        transport=transport,
    )
    assert reply_plain == "[]"
    assert "tools" not in captured_payloads[1]


# ---------- 3. Three-source pool discovery, dual listing, muted policy, holdings scope ----------


def test_pool_discovery_24_companies_dual_listing_and_policy(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    store = DeskStore(cfg)
    wiki_root = tmp_path / "yapex_ob"
    _seed_fake_yapex_ob(wiki_root)

    # Add a GeminiDock runs_index.json entry using dual-listing secondary codes (usTCOM / usBABA / hk09987)
    cfg.gemini_dock_archive_dir.mkdir(parents=True, exist_ok=True)
    runs_index = {
        "runs": [
            {
                "run_id": "run_tcom",
                "symbol": "TCOM",
                "company_dir": "usTCOM",
                "company_name": "携程集团",
                "status": "done",
                "rings": ["3r"],
            },
            {
                "run_id": "run_baba",
                "symbol": "BABA",
                "company_dir": "usBABA",
                "company_name": "阿里巴巴",
                "status": "done",
                "rings": ["teardown"],
            },
        ]
    }
    (cfg.gemini_dock_archive_dir / "runs_index.json").write_text(
        json.dumps(runs_index, ensure_ascii=False), encoding="utf-8"
    )

    # Verify dual-listing resolution directly
    assert resolve_dual_listing_primary("usTCOM") == ("hk09961", ["usTCOM"])
    assert resolve_dual_listing_primary("hk09987") == ("usYUMC", ["hk09987"])
    assert resolve_dual_listing_primary("usBABA") == ("hk09988", ["usBABA"])

    # Pre-seed a muted company (唯品会) to verify sync_pool never re-enables muted companies
    store.upsert_tracked_company(
        canonical_code="usVIPS",
        symbol="VIPS",
        name="唯品会",
        market="US",
        tier="观察",
        tracking_enabled=False,
        watch_policy="muted",
    )

    disc = discover_primary_watch_pool(cfg, store, wiki_roots=[wiki_root])
    names = {x["name"] for x in disc["discovered"]}
    codes = {x["canonical_code"] for x in disc["discovered"]}
    assert len(disc["discovered"]) == 24
    assert len(disc["unmapped"]) == 0
    for must_have in ("谷歌", "穆迪", "标普全球", "AppLovin", "任天堂", "唯品会", "阿里巴巴"):
        assert must_have in names
    assert "usAPP" in codes
    assert "hk09961" in codes and "usTCOM" not in codes
    assert "hk09988" in codes and "usBABA" not in codes
    for must_exclude in ("估值排雷回溯体系", "英伟达", "Costco开市客", "亚马逊AWS", "段永平", "组合"):
        assert must_exclude not in names

    # Sync pool into SQLite
    sync_res = sync_primary_watch_pool(cfg, store, dry_run=False, wiki_roots=[wiki_root])
    assert len(sync_res["discovered"]) == 24
    assert len(sync_res["skipped_muted"]) == 1
    assert sync_res["skipped_muted"][0]["canonical_code"] == "usVIPS"
    vips = store.get_tracked_company("usVIPS")
    assert vips is not None and vips["watch_policy"] == "muted" and vips["tracking_enabled"] is False

    # Mark 6 holdings
    holdings_codes = ("hk09961", "hk00388", "hk00700", "sh600519", "sz002027", "hk09992")
    for c in holdings_codes:
        co = store.get_tracked_company(c)
        assert co is not None
        store.upsert_tracked_company(canonical_code=c, symbol=co["symbol"], tier="持仓")

    # Holdings scope selects exactly 6
    targets_h = select_watch_targets(store, scope="holdings", max_items=10)
    assert {t["canonical_code"] for t in targets_h} == set(holdings_codes)

    # Pinning 1 extra company includes it in holdings scope
    store.upsert_tracked_company(canonical_code="usGOOGL", symbol="GOOGL", watch_policy="pinned")
    targets_h2 = select_watch_targets(store, scope="holdings", max_items=10)
    assert "usGOOGL" in {t["canonical_code"] for t in targets_h2}

    # All scope excludes muted (23 active)
    targets_all = select_watch_targets(store, scope="all", max_items=50)
    assert len(targets_all) == 23
    assert "usVIPS" not in {t["canonical_code"] for t in targets_all}


# ---------- 4. Layer A noise filtering & HK next-day aggregation ----------


def test_l1_notice_filter_and_classification() -> None:
    # Noise should be dropped
    assert classify_and_filter_l1_notice({"title": "截至2026年12月31日止月份之股份发行人的证券变动月报表"}, "HK")[0] is False
    assert classify_and_filter_l1_notice({"title": "海外监管公告"}, "HK")[0] is False
    assert classify_and_filter_l1_notice({"title": "关于使用闲置资金购买理财产品的进展公告"}, "CN")[0] is False
    assert classify_and_filter_l1_notice({"title": "独立董事候选人声明"}, "CN")[0] is False
    assert classify_and_filter_l1_notice({"title": "Statement of Changes in Beneficial Ownership", "form": "4"}, "US")[0] is False
    assert classify_and_filter_l1_notice({"title": "Employee Stock Plan", "form": "S-8"}, "US")[0] is False

    # High-value notices should be kept with right categories
    assert classify_and_filter_l1_notice({"title": "2026年第三季度业绩公告"}, "HK") == (True, "earnings", False)
    assert classify_and_filter_l1_notice({"title": "翌日披露报表 - 股份购回"}, "HK") == (True, "capital", True)
    assert classify_and_filter_l1_notice({"title": "关于2026年度利润分配方案的公告"}, "CN") == (True, "capital", False)
    assert classify_and_filter_l1_notice({"title": "Form 10-Q Quarterly Report", "form": "10-Q"}, "US") == (True, "earnings", False)
    assert classify_and_filter_l1_notice({"title": "Current Report - Strategic Acquisition", "form": "8-K", "items": "2.01"}, "US") == (True, "material", False)


# ---------- 5. Layer B fail-fast gate & never degrade ----------


@pytest.mark.asyncio
async def test_layer_b_fail_fast_never_degrades(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    store = DeskStore(cfg)

    # Configure research route to a non-web protocol (openai_compatible)
    store.save_llm_config(
        profiles=[
            {
                "id": "local-nonweb",
                "name": "Local OpenAI",
                "protocol": "openai_compatible",
                "base_url": "http://127.0.0.1:11434/v1",
                "api_key": "",
                "requires_api_key": False,
                "model": "qwen2.5",
            }
        ],
        default_profile_id="local-nonweb",
        task_routes={"research": "local-nonweb"},
    )

    with pytest.raises(WebResearchUnavailableError, match="不支持联网搜索"):
        await assert_web_research_profile(cfg, store)

    # Gemini protocol without API key must fail fast
    store.save_llm_config(
        profiles=[
            {
                "id": "gem-nokey",
                "name": "Gemini",
                "protocol": "gemini",
                "base_url": "https://generativelanguage.googleapis.com/v1beta",
                "api_key": "",
                "model": "gemini-2.5-flash",
            }
        ],
        default_profile_id="gem-nokey",
        task_routes={"research": "gem-nokey"},
    )

    with pytest.raises(WebResearchUnavailableError, match="API Key"):
        await assert_web_research_profile(cfg, store)

    # GeminiDock unreachable must fail fast
    store.save_llm_config(
        profiles=[
            {
                "id": "gd-down",
                "name": "GeminiDock",
                "protocol": "gemini_dock",
                "base_url": "http://127.0.0.1:19999",
                "model": "gemini-2.5-pro",
            }
        ],
        default_profile_id="gd-down",
        task_routes={"research": "gd-down"},
    )

    async def _down_health(_settings: Settings, base_url: str | None = None) -> dict[str, Any]:
        return {"reachable": False, "detail": "connection refused"}

    with pytest.raises(WebResearchUnavailableError, match="不可达"):
        await assert_web_research_profile(cfg, store, health_checker=_down_health)


# ---------- 6. End-to-end watch run: dedup, partial failure isolation, HK aggregation, zero wiki writes ----------


@pytest.mark.asyncio
async def test_primary_watch_e2e_dedup_isolation_and_zero_wiki_write(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    store = DeskStore(cfg)
    inbox = InboxStore(cfg)

    wiki_root = tmp_path / "yapex_ob"
    _seed_fake_yapex_ob(wiki_root)
    store.upsert_wiki(
        wiki_id="yapex_ob",
        name="yapex_ob",
        root_path=str(wiki_root),
    )
    # Snapshot mtimes of all files in wiki_root to prove zero writes
    before_files = {
        str(p): (p.stat().st_mtime_ns, p.read_bytes())
        for p in wiki_root.rglob("*")
        if p.is_file()
    }

    # Seed 2 holding companies
    store.upsert_tracked_company(
        canonical_code="hk00700", symbol="00700.HK", name="腾讯控股", market="HK", tier="持仓"
    )
    store.upsert_tracked_company(
        canonical_code="sh600519", symbol="600519.SH", name="贵州茅台", market="CN", tier="持仓"
    )

    # Configure non-web research route so Layer B fails explicitly (must NOT block Layer A)
    store.save_llm_config(
        profiles=[
            {
                "id": "nonweb",
                "name": "NoWeb",
                "protocol": "openai_compatible",
                "base_url": "http://127.0.0.1:11434/v1",
                "api_key": "",
                "requires_api_key": False,
                "model": "local",
            }
        ],
        default_profile_id="nonweb",
        task_routes={"research": "nonweb"},
    )

    def _mock_events(symbol: str) -> list[dict[str, Any]]:
        if symbol == "00700.HK":
            return [
                {"title": "翌日披露报表 - 股份购回 1", "time": "2026-12-30", "url": "https://hkex.com/nd1?utm_source=x"},
                {"title": "翌日披露报表 - 股份购回 2", "time": "2026-12-31", "url": "https://hkex.com/nd2"},
                {"title": "证券变动月报表", "time": "2026-12-31", "url": "https://hkex.com/monthly"},
            ]
        raise RuntimeError("simulated cninfo timeout")

    res1 = await run_primary_watch(
        cfg,
        store,
        inbox,
        job_cfg={"scope": "holdings", "max_items": 6, "enable_ir_web": True, "lookback_days": 7},
        target_wiki_id="yapex_ob",
        today="2026-12-31",
        events_fetcher=_mock_events,
        retry_delay_sec=0.0,
    )

    # Tencent succeeded Layer A (2 next-day disclosures aggregated into 1 item), Moutai failed Layer A,
    # Layer B blocked with WEB_RESEARCH_UNAVAILABLE for both
    assert res1["status"] == "partial_error"
    assert res1["created_count"] == 1
    assert res1["filtered_noise_count"] == 1
    assert any(e["code"] == "WEB_RESEARCH_UNAVAILABLE" for e in res1["errors"])
    assert any(e["code"] == "L1_FETCH_ERROR" and e["canonical_code"] == "sh600519" for e in res1["errors"])

    # Check inbox document is pending, channel=primary_watch, contains Layer B warning and aggregated item
    docs = inbox.list_recent(status="pending", channel="primary_watch")
    assert len(docs) == 1
    doc = inbox.get_doc(docs[0]["doc_id"])
    assert doc["review_status"] == "pending"
    assert doc["ingest_meta"]["loop_channel"] == "primary_watch"
    assert doc["ingest_meta"]["event_count"] == 1  # 2 next-day disclosures aggregated into 1
    md_text = inbox.read_context_text(doc["doc_id"])
    assert "Layer B 联网搜索告警" in md_text
    assert "翌日披露报表聚合（2 条" in md_text

    # Watermarks: hk00700 l1_events advanced, ir_web did NOT advance; sh600519 l1_events did NOT advance
    wm_tx_l1 = store.get_primary_watch_watermark("hk00700", "l1_events")
    wm_tx_ir = store.get_primary_watch_watermark("hk00700", "ir_web")
    wm_mt_l1 = store.get_primary_watch_watermark("sh600519", "l1_events")
    assert wm_tx_l1 is not None and wm_tx_l1["last_event_date"] == "2026-12-31" and wm_tx_l1["consecutive_failures"] == 0
    assert wm_tx_ir is not None and wm_tx_ir["last_event_date"] == "" and wm_tx_ir["consecutive_failures"] == 1
    assert wm_mt_l1 is not None and wm_mt_l1["last_event_date"] == "" and wm_mt_l1["consecutive_failures"] == 1

    # Second run on same window -> strictly idempotent (0 new docs for Tencent)
    res2 = await run_primary_watch(
        cfg,
        store,
        inbox,
        job_cfg={"scope": "holdings", "max_items": 6, "enable_ir_web": False, "lookback_days": 7},
        target_wiki_id="yapex_ob",
        today="2026-12-31",
        events_fetcher=_mock_events,
        retry_delay_sec=0.0,
    )
    assert res2["created_count"] == 0
    assert len(inbox.list_recent(status="pending", channel="primary_watch")) == 1

    # All companies fail Layer A -> status=error and advance_run_date=False
    res_all_fail = await run_primary_watch(
        cfg,
        store,
        inbox,
        job_cfg={"scope": "holdings", "max_items": 6, "enable_ir_web": False, "lookback_days": 7},
        target_wiki_id="yapex_ob",
        today="2026-12-31",
        events_fetcher=lambda _s: (_ for _ in ()).throw(RuntimeError("network down")),
        retry_delay_sec=0.0,
    )
    assert res_all_fail["status"] == "error"
    assert res_all_fail["advance_run_date"] is False

    # Verify ZERO writes to yapex_ob
    after_files = {
        str(p): (p.stat().st_mtime_ns, p.read_bytes())
        for p in wiki_root.rglob("*")
        if p.is_file()
    }
    assert after_files == before_files


@pytest.mark.asyncio
async def test_layer_b_filters_community_domains_and_dedups_with_layer_a(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    store = DeskStore(cfg)
    inbox = InboxStore(cfg)
    store.upsert_tracked_company(
        canonical_code="hk00700", symbol="00700.HK", name="腾讯控股", market="HK", tier="持仓"
    )

    store.save_llm_config(
        profiles=[
            {
                "id": "gem-ok",
                "name": "Gemini",
                "protocol": "gemini",
                "base_url": "https://generativelanguage.googleapis.com/v1beta",
                "api_key": "fake-key",
                "model": "gemini-2.5-flash",
            }
        ],
        default_profile_id="gem-ok",
        task_routes={"research": "gem-ok"},
    )

    async def _mock_ir_web(**_kwargs: Any) -> list[dict[str, Any]]:
        return [
            {
                "title": "雪球热议腾讯",
                "published_at": "2026-12-30",
                "event_type": "ir_press",
                "url": "https://xueqiu.com/12345/67890",
                "facts": ["社区传闻"],
            },
            {
                "title": "无链接传闻",
                "published_at": "2026-12-30",
                "event_type": "ir_press",
                "url": "",
                "facts": [],
            },
            {
                "title": "腾讯发布 AI 战略官方新闻稿",
                "published_at": "2026-12-30",
                "event_type": "ir_press",
                "source_tier": "L1-IR",
                "source_name": "Tencent IR",
                "url": "https://www.tencent.com/en-us/articles/2202000.html",
                "facts": ["2026年12月30日官方发布"],
            },
        ]

    res = await run_primary_watch(
        cfg,
        store,
        inbox,
        job_cfg={"scope": "holdings", "max_items": 6, "enable_ir_web": True, "lookback_days": 7},
        today="2026-12-31",
        events_fetcher=lambda _s: [],
        ir_web_fetcher=_mock_ir_web,
        retry_delay_sec=0.0,
    )
    assert res["status"] == "done"
    assert res["created_count"] == 1
    docs = inbox.list_recent(status="pending", channel="primary_watch")
    assert len(docs) == 1
    assert docs[0]["ingest_meta"]["event_count"] == 1
    assert docs[0]["ingest_meta"]["events"][0]["url"] == "https://www.tencent.com/en-us/articles/2202000.html"


# ---------- 7. HTTP API & CLI Integration ----------


def test_http_api_and_cli_integration(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    cfg = _make_settings(tmp_path)
    wiki_root = tmp_path / "yapex_ob"
    _seed_fake_yapex_ob(wiki_root)

    app = create_app(cfg)
    with TestClient(app) as client:
        # Register our offline wiki in store via API
        r_wiki = client.post(
            "/api/wikis",
            json={"id": "yapex_ob", "name": "yapex_ob", "root_path": str(wiki_root)},
        )
        assert r_wiki.status_code == 200

        # Default scheduler prefs include primary_watch disabled at 08:00 holdings
        sched = client.get("/api/loop/scheduler").json()["prefs"]
        pw = sched["jobs"]["primary_watch"]
        assert pw["enabled"] is False
        assert pw["time"] == "08:00"
        assert pw["scope"] == "holdings"

        # CLI: track sync-pool --dry-run --json
        rc = run_service_cli(["track", "sync-pool", "--dry-run", "--json"], http_client=client)
        assert rc == 0
        out = json.loads(capsys.readouterr().out)
        assert len(out["discovered"]) == 24

        # Sync for real
        sync_real = client.post("/api/desk/tracked/sync-pool", json={"dry_run": False}).json()
        assert len(sync_real["added"]) == 24

        # CLI: track policy 唯品会 muted --json
        rc = run_service_cli(["track", "policy", "唯品会", "muted", "--json"], http_client=client)
        assert rc == 0
        pol_out = json.loads(capsys.readouterr().out)
        assert pol_out["item"]["watch_policy"] == "muted"

        # Invalid watch_policy via PATCH returns 400
        bad = client.patch("/api/desk/tracked/hk00700", json={"watch_policy": "invalid"})
        assert bad.status_code == 400

        # CLI: inbox submit --no-auto-format --ingest-meta
        rc = run_service_cli(
            [
                "inbox",
                "submit",
                "--text",
                "# [一手追踪] 腾讯控股（00700.HK）· 2026-12-31\n\n测试正文",
                "--title",
                "[一手追踪] 腾讯控股（00700.HK）· 2026-12-31（1条新动态）",
                "--source-hint",
                "一手信息追踪",
                "--no-auto-format",
                "--ingest-meta",
                '{"loop_channel":"primary_watch","canonical_code":"hk00700"}',
                "--json",
            ],
            http_client=client,
        )
        assert rc == 0
        sub_out = json.loads(capsys.readouterr().out)
        assert sub_out["review_status"] == "pending"
        assert sub_out["ingest_meta"]["loop_channel"] == "primary_watch"

        # Channel counts & filtering
        docs_res = client.get("/api/docs", params={"channel": "primary_watch", "status": "pending"}).json()
        assert docs_res["channel_counts"]["primary_watch"] == 1
        assert len(docs_res["documents"]) == 1


# ---------- 8. Review P0/P1/P2 Regression Tests ----------


@pytest.mark.asyncio
async def test_p0_1_pi_protocol_blocked_for_web_search(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    store = DeskStore(cfg)
    store.save_llm_config(
        profiles=[
            {
                "id": "pi-default",
                "name": "Pi Agent",
                "protocol": "pi",
                "provider": "openai",
                "model": "gpt-5",
            }
        ],
        default_profile_id="pi-default",
        task_routes={"research": "pi-default"},
    )
    with pytest.raises(WebResearchUnavailableError, match="Pi 协议"):
        await assert_web_research_profile(cfg, store)

    with pytest.raises(LLMAPIError, match="Pi 协议"):
        await complete_llm_prompt(
            cfg,
            {"protocol": "pi", "provider": "openai", "model": "gpt-5"},
            system_instruction="sys",
            prompt="hello",
            enable_web_search=True,
        )


@pytest.mark.asyncio
async def test_p0_2_watermark_future_date_clamped_and_monotonic(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    store = DeskStore(cfg)
    inbox = InboxStore(cfg)
    store.upsert_tracked_company(
        canonical_code="hk00700", symbol="00700.HK", name="腾讯控股", market="HK", tier="持仓"
    )
    store.save_llm_config(
        profiles=[
            {
                "id": "gem-ok",
                "name": "Gemini",
                "protocol": "gemini",
                "base_url": "https://generativelanguage.googleapis.com/v1beta",
                "api_key": "fake-key",
                "model": "gemini-2.5-flash",
            }
        ],
        default_profile_id="gem-ok",
        task_routes={"research": "gem-ok"},
    )

    # DB watermark strict monotonicity
    wm1 = store.upsert_primary_watch_watermark("hk00700", "l1_events", last_event_date="2026-12-30")
    assert wm1["last_event_date"] == "2026-12-30"
    wm2 = store.upsert_primary_watch_watermark("hk00700", "l1_events", last_event_date="2026-12-28")
    assert wm2["last_event_date"] == "2026-12-30"

    # Layer A future date clamped <= today_str; Layer B future date > today + 1d filtered out
    async def _mock_ir_future(**_kwargs: Any) -> list[dict[str, Any]]:
        return [
            {
                "title": "幻觉未来新闻",
                "published_at": "2027-12-31",
                "event_type": "ir_press",
                "url": "https://www.tencent.com/en-us/articles/future.html",
                "facts": ["future"],
            }
        ]

    res = await run_primary_watch(
        cfg,
        store,
        inbox,
        job_cfg={"scope": "holdings", "max_items": 6, "enable_ir_web": True, "lookback_days": 7},
        today="2026-12-31",
        events_fetcher=lambda _s: [
            {"title": "2026年业绩公告", "time": "2027-06-01", "url": "https://hkex.com/future_l1"}
        ],
        ir_web_fetcher=_mock_ir_future,
        retry_delay_sec=0.0,
    )
    assert res["status"] == "done"
    assert res["created_count"] == 1
    wm_l1 = store.get_primary_watch_watermark("hk00700", "l1_events")
    wm_ir = store.get_primary_watch_watermark("hk00700", "ir_web")
    assert wm_l1 is not None and wm_l1["last_event_date"] == "2026-12-31"
    assert wm_ir is not None and wm_ir["last_event_date"] == "2026-12-31"


@pytest.mark.asyncio
async def test_p0_3_scheduler_failure_backoff_and_daily_retry_cap(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    store = DeskStore(cfg)
    inbox = InboxStore(cfg)
    index_mgr = WikiIndexManager()

    store.save_loop_scheduler_prefs(
        {
            "enabled": True,
            "jobs": {"primary_watch": {"enabled": True, "time": "08:00", "max_items": 6}},
        }
    )

    mgr = LoopSchedulerManager(cfg, store, inbox, index_mgr)

    async def _always_fail(_prefs: dict[str, Any], _today: str, *, dry_run: bool = False) -> dict[str, Any]:
        return {
            "status": "error",
            "summary": "全部失败",
            "created_count": 0,
            "items": [],
            "errors": [{"code": "L1_FETCH_ERROR", "message": "down"}],
            "advance_run_date": False,
        }

    mgr._run_primary_watch = _always_fail  # type: ignore[method-assign]

    t0 = datetime(2026, 12, 31, 8, 5, tzinfo=timezone.utc)
    # 1st scheduled run executes and fails
    runs1 = await mgr.tick_once(now=t0)
    assert len(runs1) == 1 and runs1[0]["status"] == "error"

    # Patch the stored finished_at to t0 so we can deterministically test cooldown elapsed
    with store._conn() as conn:
        conn.execute("UPDATE loop_job_runs SET started_at = ?, finished_at = ?", (t0.isoformat().replace("+00:00", "Z"), t0.isoformat().replace("+00:00", "Z")))

    # 10 minutes later -> inside 30-min cooldown -> skipped
    runs_cool = await mgr.tick_once(now=t0 + timedelta(minutes=10))
    assert runs_cool == []

    # 35 minutes later -> 2nd scheduled attempt allowed
    t1 = t0 + timedelta(minutes=35)
    runs2 = await mgr.tick_once(now=t1)
    assert len(runs2) == 1
    with store._conn() as conn:
        conn.execute("UPDATE loop_job_runs SET started_at = ?, finished_at = ? WHERE id = ?", (t1.isoformat().replace("+00:00", "Z"), t1.isoformat().replace("+00:00", "Z"), runs2[0]["id"]))

    # 70 minutes later -> 3rd scheduled attempt allowed (reaches daily cap of 3)
    t2 = t1 + timedelta(minutes=35)
    runs3 = await mgr.tick_once(now=t2)
    assert len(runs3) == 1
    with store._conn() as conn:
        conn.execute("UPDATE loop_job_runs SET started_at = ?, finished_at = ? WHERE id = ?", (t2.isoformat().replace("+00:00", "Z"), t2.isoformat().replace("+00:00", "Z"), runs3[0]["id"]))

    # Even 2 hours later -> capped at 3 scheduled failures/day -> skipped
    runs4 = await mgr.tick_once(now=t2 + timedelta(hours=2))
    assert runs4 == []

    # Manual trigger is NOT blocked by scheduled backoff
    manual_rec = await mgr.run_job("primary_watch", trigger="manual", now=t2 + timedelta(hours=2), dry_run=True)
    assert manual_rec["summary"].startswith("[dry-run]")
    assert manual_rec["created_count"] == 0

    # P0-3b: Naive local datetime.now() must convert via system local tz to UTC so cooldown works in non-UTC (e.g. CST)
    cfg2 = _make_settings(tmp_path / "naive_tz")
    store2 = DeskStore(cfg2)
    inbox2 = InboxStore(cfg2)
    store2.save_loop_scheduler_prefs(
        {
            "enabled": True,
            "jobs": {"primary_watch": {"enabled": True, "time": "00:00", "max_items": 6}},
        }
    )
    mgr2 = LoopSchedulerManager(cfg2, store2, inbox2, index_mgr)
    mgr2._run_primary_watch = _always_fail  # type: ignore[method-assign]
    naive_now = datetime.now()
    r_naive_1 = await mgr2.tick_once(now=naive_now)
    assert len(r_naive_1) == 1 and r_naive_1[0]["status"] == "error"
    # +1 minute with naive local datetime must hit the 30-min cooldown and NOT retry
    r_naive_2 = await mgr2.tick_once(now=naive_now + timedelta(minutes=1))
    assert r_naive_2 == []


@pytest.mark.asyncio
async def test_p1_1_2_3_4_5_regressions(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    store = DeskStore(cfg)
    inbox = InboxStore(cfg)

    # P1-1: complete_llm_prompt forwards timeout_min and allow_web to gemini_dock_ask_fn
    captured_gd: dict[str, Any] = {}

    async def _fake_gd_ask(**kwargs: Any) -> dict[str, Any]:
        captured_gd.update(kwargs)
        return {"reply": "[]"}

    reply = await complete_llm_prompt(
        cfg,
        {"protocol": "gemini_dock", "base_url": "http://127.0.0.1:8788", "model": "gemini-2.5-pro"},
        system_instruction="sys",
        prompt="hi",
        timeout=90.0,
        enable_web_search=True,
        gemini_dock_ask_fn=_fake_gd_ask,
    )
    assert reply == "[]"
    assert captured_gd["timeout_min"] == 1.5
    assert captured_gd["allow_web"] is True

    # P1-2: primary_watch max_items allows up to 50 (not capped at 20)
    saved = store.save_loop_scheduler_prefs({"jobs": {"primary_watch": {"max_items": 30}}})
    assert saved["jobs"]["primary_watch"]["max_items"] == 30
    saved_cap = store.save_loop_scheduler_prefs({"jobs": {"primary_watch": {"max_items": 99}}})
    assert saved_cap["jobs"]["primary_watch"]["max_items"] == 50

    # P1-3 & P1-4: Layer B blocks localhost/private IPs; HK next-day dedup within batch & across Layer B;
    # Layer A markdown escaping and scheme validation
    store.upsert_tracked_company(
        canonical_code="hk00700", symbol="00700.HK", name="腾讯控股", market="HK", tier="持仓"
    )
    store.save_llm_config(
        profiles=[
            {
                "id": "gem-ok",
                "name": "Gemini",
                "protocol": "gemini",
                "base_url": "https://generativelanguage.googleapis.com/v1beta",
                "api_key": "fake-key",
                "model": "gemini-2.5-flash",
            }
        ],
        default_profile_id="gem-ok",
        task_routes={"research": "gem-ok"},
    )

    async def _mock_ir_ssrf_and_dup(**_kwargs: Any) -> list[dict[str, Any]]:
        return [
            {
                "title": "内网元数据",
                "published_at": "2026-12-31",
                "url": "http://169.254.169.254/latest/meta-data",
                "facts": [],
            },
            {
                "title": "回环地址",
                "published_at": "2026-12-31",
                "url": "http://localhost:8785/api/health",
                "facts": [],
            },
            {
                "title": "与第2条翌日披露重复URL",
                "published_at": "2026-12-31",
                "url": "https://hkex.com/nd2(test)",
                "facts": [],
            },
        ]

    res = await run_primary_watch(
        cfg,
        store,
        inbox,
        job_cfg={"scope": "holdings", "max_items": 6, "enable_ir_web": True, "lookback_days": 7},
        today="2026-12-31",
        events_fetcher=lambda _s: [
            {"title": "翌日披露报表 - 股份购回 1", "time": "2026-12-30", "url": "https://hkex.com/nd1(a)"},
            {"title": "翌日披露报表 - 股份购回 1", "time": "2026-12-30", "url": "https://hkex.com/nd1(a)"},
            {"title": "翌日披露报表 - 股份购回 2", "time": "2026-12-31", "url": "https://hkex.com/nd2(test)"},
            {"title": "2026年业绩公告", "time": "2026-12-31", "url": "javascript:alert(1)"},
        ],
        ir_web_fetcher=_mock_ir_ssrf_and_dup,
        retry_delay_sec=0.0,
    )
    assert res["status"] == "done"
    assert res["created_count"] == 1
    docs = inbox.list_recent(status="pending", channel="primary_watch")
    md_text = inbox.read_context_text(docs[0]["doc_id"])
    # Duplicate nd1 deduplicated -> aggregated count is 2, not 3; Layer B dup of nd2 also skipped
    assert "翌日披露报表聚合（2 条" in md_text
    assert "169.254.169.254" not in md_text
    assert "localhost" not in md_text
    assert "javascript:alert" not in md_text
    assert "https://hkex.com/nd2%28test%29" in md_text

    # P1-5: resolve_tracked_company finds by alias_codes; sync_pool inherits muted on legacy secondary code
    store.upsert_tracked_company(
        canonical_code="hk09961",
        symbol="09961.HK",
        name="携程集团",
        market="HK",
        alias_codes=["usTCOM"],
    )
    assert resolve_tracked_company(store, "usTCOM")["canonical_code"] == "hk09961"  # type: ignore[index]
    assert resolve_tracked_company(store, "TCOM")["canonical_code"] == "hk09961"  # type: ignore[index]

    # Legacy secondary code usBABA marked muted -> sync_pool skips it and does NOT create duplicate hk09988
    store.upsert_tracked_company(
        canonical_code="usBABA",
        symbol="BABA",
        name="阿里巴巴",
        market="US",
        tracking_enabled=False,
        watch_policy="muted",
    )
    wiki_root = tmp_path / "mini_ob"
    (wiki_root / "raw" / "reports" / "阿里巴巴").mkdir(parents=True)
    (wiki_root / "entities").mkdir(parents=True)
    (wiki_root / "raw" / "reports" / "阿里巴巴" / "阿里巴巴-3R分析.md").write_text("# 阿里巴巴\n", encoding="utf-8")
    (wiki_root / "entities" / "阿里巴巴.md").write_text("# 阿里巴巴 (09988.HK)\n", encoding="utf-8")

    sync_res = sync_primary_watch_pool(cfg, store, dry_run=False, wiki_roots=[wiki_root])
    assert len(sync_res["skipped_muted"]) == 1
    assert store.get_tracked_company("hk09988") is None


# ---------- 9. Live Dry-Run Bugfix Regressions ----------


@pytest.mark.asyncio
async def test_gemini_dock_health_contract_and_fail_closed(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    store = DeskStore(cfg)
    store.save_llm_config(
        profiles=[
            {
                "id": "gd-live",
                "name": "GeminiDock",
                "protocol": "gemini_dock",
                "base_url": "http://host.docker.internal:8788",
                "model": "Neon",
            }
        ],
        default_profile_id="gd-live",
        task_routes={"research": "gd-live"},
    )

    # Real check_gemini_dock_health() contract: {"ok": True, "model": "Neon"} -> allowed
    async def _ok_health(_settings: Settings, base_url: str | None = None) -> dict[str, Any]:
        return {"ok": True, "model": "Neon", "daemon_url": base_url or ""}

    prof = await assert_web_research_profile(cfg, store, health_checker=_ok_health)
    assert prof["protocol"] == "gemini_dock"

    # {"ok": False} -> fail-closed
    async def _not_ok_health(_settings: Settings, base_url: str | None = None) -> dict[str, Any]:
        return {"ok": False, "detail": "daemon unhealthy"}

    with pytest.raises(WebResearchUnavailableError, match="daemon unhealthy"):
        await assert_web_research_profile(cfg, store, health_checker=_not_ok_health)

    # {"reachable": False} -> fail-closed
    async def _unreach_health(_settings: Settings, base_url: str | None = None) -> dict[str, Any]:
        return {"reachable": False, "detail": "connection refused"}

    with pytest.raises(WebResearchUnavailableError, match="connection refused"):
        await assert_web_research_profile(cfg, store, health_checker=_unreach_health)

    # Empty dict {} -> fail-closed
    async def _empty_health(_settings: Settings, base_url: str | None = None) -> dict[str, Any]:
        return {}

    with pytest.raises(WebResearchUnavailableError, match="不可达"):
        await assert_web_research_profile(cfg, store, health_checker=_empty_health)

    # GeminiDockError raised by check_gemini_dock_health -> converted to WebResearchUnavailableError
    async def _raise_dock_err(_settings: Settings, base_url: str | None = None) -> dict[str, Any]:
        raise GeminiDockError("无法连接本机 geminidockd 控制面")

    with pytest.raises(WebResearchUnavailableError, match="geminidockd"):
        await assert_web_research_profile(cfg, store, health_checker=_raise_dock_err)


def test_cli_loop_run_uses_840s_timeout(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    from ai_desk import cli_client

    seen_timeouts: list[float] = []

    class _FakeResp:
        status_code = 200

        def __init__(self, payload: dict[str, Any]) -> None:
            self._payload = payload

        def json(self) -> dict[str, Any]:
            return self._payload

    class _FakeClient:
        def post(self, path: str, params: dict[str, Any] | None = None) -> _FakeResp:
            assert path == "/api/loop/jobs/primary_watch/run"
            return _FakeResp({"run": {"status": "done", "created_count": 0}})

        def get(self, path: str, params: dict[str, Any] | None = None) -> _FakeResp:
            return _FakeResp({"prefs": {"enabled": False}, "recent_runs": []})

        def close(self) -> None:
            pass

    def _fake_open_client(server_url: str, *, timeout: float = 60.0, http_client: Any | None = None):
        seen_timeouts.append(timeout)
        return _FakeClient(), False

    monkeypatch.setattr(cli_client, "_open_client", _fake_open_client)

    rc_run = run_service_cli(["loop", "run", "primary_watch", "--dry-run", "--json"])
    assert rc_run == 0
    assert seen_timeouts[-1] == 840.0

    rc_status = run_service_cli(["loop", "status", "--json"])
    assert rc_status == 0
    assert seen_timeouts[-1] == 60.0
    capsys.readouterr()


@pytest.mark.asyncio
async def test_ir_web_error_includes_exception_class_and_default_150s_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio
    import inspect
    from ai_desk import primary_watch as pw_mod

    # Default parameter checks: 150s per-company Layer B, 780s total
    sig = inspect.signature(run_primary_watch)
    assert sig.parameters["ir_web_company_timeout_sec"].default == 150.0
    assert sig.parameters["total_timeout_sec"].default == 780.0

    # Pure helper formatting checks
    assert pw_mod._format_exc_detail(TimeoutError(), timeout_sec=150.0) == "TimeoutError: exceeded 150s"
    assert pw_mod._format_exc_detail(TimeoutError()) == "TimeoutError"
    assert pw_mod._format_exc_detail(RuntimeError("boom")) == "RuntimeError: boom"
    assert pw_mod._format_exc_detail(ValueError()) == "ValueError"

    cfg = _make_settings(tmp_path)
    store = DeskStore(cfg)
    inbox = InboxStore(cfg)
    store.upsert_tracked_company(
        canonical_code="hk00700", symbol="00700.HK", name="腾讯控股", market="HK", tier="持仓"
    )
    store.upsert_tracked_company(
        canonical_code="sh600519", symbol="600519.SH", name="贵州茅台", market="CN", tier="持仓"
    )
    store.save_llm_config(
        profiles=[
            {
                "id": "gem-ok",
                "name": "Gemini",
                "protocol": "gemini",
                "base_url": "https://generativelanguage.googleapis.com/v1beta",
                "api_key": "fake-key",
                "model": "gemini-2.5-flash",
            }
        ],
        default_profile_id="gem-ok",
        task_routes={"research": "gem-ok"},
    )

    # Capture effective timeout passed to fetch_ir_web_events
    seen_fetch_timeouts: list[float] = []
    orig_fetch_ir = pw_mod.fetch_ir_web_events

    async def _spy_fetch_ir(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        seen_fetch_timeouts.append(float(kwargs.get("timeout_sec") or 0.0))
        return await orig_fetch_ir(*args, **kwargs)

    monkeypatch.setattr(pw_mod, "fetch_ir_web_events", _spy_fetch_ir)

    async def _mock_ir_errors(**kwargs: Any) -> list[dict[str, Any]]:
        co = kwargs["company"]
        if co["canonical_code"] == "hk00700":
            raise TimeoutError()  # empty-message TimeoutError
        raise RuntimeError("boom")

    res = await run_primary_watch(
        cfg,
        store,
        inbox,
        job_cfg={"scope": "holdings", "max_items": 6, "enable_ir_web": True, "lookback_days": 7},
        today="2026-12-31",
        events_fetcher=lambda _s: [],
        ir_web_fetcher=_mock_ir_errors,
        retry_delay_sec=0.0,
    )
    assert res["status"] == "partial_error"
    assert seen_fetch_timeouts and all(t == 150.0 for t in seen_fetch_timeouts)

    err_by_code = {e["canonical_code"]: e for e in res["errors"]}
    assert err_by_code["hk00700"]["code"] == "IR_WEB_ERROR"
    assert err_by_code["hk00700"]["message"] == "TimeoutError: exceeded 150s"
    assert err_by_code["sh600519"]["code"] == "IR_WEB_ERROR"
    assert err_by_code["sh600519"]["message"] == "RuntimeError: boom"

    wm_tx = store.get_primary_watch_watermark("hk00700", "ir_web")
    wm_mt = store.get_primary_watch_watermark("sh600519", "ir_web")
    assert wm_tx is not None and "TimeoutError: exceeded 150s" in wm_tx["last_error"]
    assert wm_mt is not None and "RuntimeError: boom" in wm_mt["last_error"]

    # Also verify real asyncio.wait_for timeout with custom small ir_web_company_timeout_sec
    async def _slow_ir(**_kwargs: Any) -> list[dict[str, Any]]:
        await asyncio.sleep(1.0)
        return []

    res_wait = await run_primary_watch(
        cfg,
        store,
        inbox,
        job_cfg={"scope": "holdings", "max_items": 1, "enable_ir_web": True, "lookback_days": 7},
        today="2026-12-31",
        events_fetcher=lambda _s: [],
        ir_web_fetcher=_slow_ir,
        ir_web_company_timeout_sec=0.05,
        retry_delay_sec=0.0,
    )
    assert res_wait["status"] == "partial_error"
    assert res_wait["errors"][0]["code"] == "IR_WEB_ERROR"
    assert "TimeoutError: exceeded 0s" in res_wait["errors"][0]["message"]

