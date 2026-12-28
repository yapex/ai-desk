"""Tests for progressive OKF v0.3 metadata absorption (description, generated/verified, stale_after)."""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ai_desk.config import Settings
from ai_desk.db import DeskStore
from ai_desk.knowledge_cards import build_knowledge_loop_radar_summary, build_wiki_cards, collect_stale_wiki_pages
from ai_desk.search import search_pages_metadata
from ai_desk.server import create_app
from ai_desk.wiki_engine import init_llm_wiki, run_wiki_cli, write_wiki_page
from ai_desk.wiki_index import WikiIndexManager
from ai_desk.wiki_metadata import (
    compute_freshness,
    compute_trust_tier,
    extract_okf_metadata,
    is_human_actor,
    parse_okf_timestamp,
    patch_frontmatter_metadata,
)


def test_parse_okf_timestamp_and_human_actor() -> None:
    assert parse_okf_timestamp("2026-12-27") == datetime(2026, 12, 27, 0, 0, tzinfo=timezone.utc)
    assert parse_okf_timestamp('"2026-12-27T14:30:00Z"') == datetime(2026, 12, 27, 14, 30, tzinfo=timezone.utc)
    assert parse_okf_timestamp("2026-12-27T22:30:00+08:00") == datetime(2026, 12, 27, 14, 30, tzinfo=timezone.utc)
    # Naive timestamps without offset are rejected per OKF §5
    assert parse_okf_timestamp("2026-12-27T14:30:00") is None
    assert parse_okf_timestamp(datetime(2026, 12, 27, 14, 30)) is None
    assert parse_okf_timestamp("not-a-date") is None
    assert parse_okf_timestamp("") is None
    assert parse_okf_timestamp(None) is None

    assert is_human_actor("human:yapex") is True
    assert is_human_actor("human:") is False
    assert is_human_actor("team:research") is False
    assert is_human_actor("ai-desk/wiki-engine") is False


def test_compute_trust_tier_and_freshness_rules() -> None:
    # Unset metadata
    t0 = compute_trust_tier(None, [])
    assert t0["trust_tier"] == "unverified"
    assert t0["has_trust_metadata"] is False
    assert t0["verified_stale_after_edit"] is False

    # Bare dict verified without generated -> human-reviewed
    ext = extract_okf_metadata(
        {"verified": {"by": "human:yapex", "at": "2026-12-20T09:00:00Z"}}
    )
    assert ext["trust_tier"] == "human-reviewed"
    assert ext["has_trust_metadata"] is True
    assert ext["verified_stale_after_edit"] is False
    assert ext["latest_verified_by"] == "human:yapex"

    # Non-human current verification -> machine-confirmed
    t_machine = compute_trust_tier(
        {"by": "ai-desk/wiki-engine", "at": "2026-12-20T08:00:00Z"},
        [{"by": "process:nightly", "at": "2026-12-20T09:00:00Z"}],
    )
    assert t_machine["trust_tier"] == "machine-confirmed"

    # Edit after human verification downgrades tier to unverified & flags stale after edit
    t_downgraded = compute_trust_tier(
        {"by": "ai-desk/wiki-engine", "at": "2026-12-22T08:00:00Z"},
        [
            {"by": "human:yapex", "at": "2026-12-20T09:00:00Z"},
            {"by": "missing-at-only"},
        ],
    )
    assert t_downgraded["trust_tier"] == "unverified"
    assert t_downgraded["verified_stale_after_edit"] is True
    assert len(t_downgraded["verified"]) == 1
    assert t_downgraded["verified"][0]["is_current"] is False

    # Freshness rules
    now = datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc)
    f_unset = compute_freshness(None, now=now)
    assert f_unset["stale_state"] == "unset"
    assert f_unset["is_stale"] is False

    f_fresh = compute_freshness("2027-01-05", now=now)
    assert f_fresh["stale_state"] == "fresh"
    assert f_fresh["is_stale"] is False
    assert f_fresh["days_until_stale"] == 8

    f_stale = compute_freshness("2026-12-27", now=now)
    assert f_stale["stale_state"] == "stale"
    assert f_stale["is_stale"] is True

    # Malformed stale_after MUST NOT be treated as fresh (OKF §5.5)
    f_bad = compute_freshness("tomorrow-ish", now=now)
    assert f_bad["stale_state"] == "malformed"
    assert f_bad["is_stale"] is True


def test_patch_frontmatter_preserves_inline_sources_and_body() -> None:
    original = (
        "---\n"
        "title: 腾讯控股\n"
        "created: 2026-08-30\n"
        "updated: 2026-12-09\n"
        "type: entity\n"
        "tags: [company, hk-stock]\n"
        "sources: [raw/reports/腾讯控股/, ~/workspace/ir-materials/hk00700/]\n"
        "x-custom: keep-me\n"
        "---\n"
        "# 正文标题\n\n"
        "保持正文原样：[[腾讯控股-历史更新]]\n"
    )
    patched = patch_frontmatter_metadata(
        original,
        description="社交与游戏平台，AI 资本开支追踪中",
        add_verified={"by": "human:yapex", "at": "2026-12-27T12:30:00Z"},
        stale_after="2027-03-31",
    )
    assert "sources: [raw/reports/腾讯控股/, ~/workspace/ir-materials/hk00700/]" in patched
    assert "x-custom: keep-me" in patched
    assert 'description: 社交与游戏平台，AI 资本开支追踪中' in patched or 'description: "社交与游戏平台，AI 资本开支追踪中"' in patched
    assert 'stale_after: "2027-03-31"' in patched
    assert 'by: "human:yapex"' in patched
    assert patched.endswith("# 正文标题\n\n保持正文原样：[[腾讯控股-历史更新]]\n")

    # Adding duplicate (by, at) does not duplicate entry; clear_stale_after removes field
    patched2 = patch_frontmatter_metadata(
        patched,
        add_verified={"by": "human:yapex", "at": "2026-12-27T12:30:00Z"},
        clear_stale_after=True,
    )
    assert patched2.count('by: "human:yapex"') == 1
    assert "stale_after:" not in patched2

    # Invalid stale_after raises ValueError
    with pytest.raises(ValueError):
        patch_frontmatter_metadata(original, stale_after="2026-12-27T10:00:00")

    # File without frontmatter gets minimal header prepended
    bare = "# 无头文档\n\n内容。\n"
    wrapped = patch_frontmatter_metadata(
        bare,
        description="摘要",
        default_title="无头文档",
        default_type="concept",
    )
    assert wrapped.startswith("---\n")
    assert wrapped.endswith("# 无头文档\n\n内容。\n")


def test_read_search_cards_radar_and_cli_verify(
    tmp_path: Path,
    capsys,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("WIKI_DESK_WIKIS_JSON", "[]")
    monkeypatch.setenv("AI_DESK_WIKIS_JSON", "[]")
    monkeypatch.setenv("AI_DESK_AUTO_INIT_PLAYGROUND", "0")
    vault = tmp_path / "vault"
    init_llm_wiki(vault, title="OKF Test", init_git=True, today_iso="2026-12-20")

    write_wiki_page(
        vault,
        page_type="entity",
        name="茅台",
        markdown="# 茅台\n正文里没有提到这个检索关键词。\n",
        tags=["a-stock"],
        sources=["raw/reports/茅台/"],
        description="高端白酒批价定价权样本",
        stale_after="2026-12-01",
        generated_by="ai-desk/wiki-engine",
        generated_at="2026-12-20T08:00:00Z",
        today_iso="2026-12-20",
    )
    write_wiki_page(
        vault,
        page_type="concept",
        name="护城河",
        markdown="# 护城河\n长期竞争优势。\n",
        tags=["moat"],
        sources=["manual"],
        description="结构性竞争壁垒定义",
        stale_after="not-a-valid-date",
        generated_by="ai-desk/wiki-engine",
        generated_at="2026-12-20T08:00:00Z",
        today_iso="2026-12-20",
    )

    # CLI verify command works and preserves content
    rc = run_wiki_cli([
        "verify",
        "--vault",
        str(vault),
        "--path",
        "entities/茅台.md",
        "--by",
        "human:yapex",
        "--stale-after",
        "2027-03-31",
        "--json",
    ])
    assert rc == 0
    cli_out = json.loads(capsys.readouterr().out)
    assert cli_out["trust_tier"] == "human-reviewed"
    assert cli_out["stale_state"] == "fresh"

    cfg = Settings(data_dir=tmp_path / "state")
    store = DeskStore(cfg)
    store.upsert_wiki(wiki_id="test_wiki", name="Test Wiki", root_path=str(vault))
    idx_mgr = WikiIndexManager()
    wiki = store.get_wiki("test_wiki")
    assert wiki is not None
    snap = idx_mgr.get_snapshot(wiki, force=True)

    # Search hits description and returns description field
    hits = search_pages_metadata(snap, "批价定价权")
    assert len(hits) == 1
    assert hits[0]["rel_path"] == "entities/茅台.md"
    assert hits[0]["description"] == "高端白酒批价定价权样本"

    # Cards prefer description and expose trust/freshness signals
    cards_res = build_wiki_cards(cfg, store, idx_mgr, "test_wiki", include_linked=False)
    by_path = {c["rel_path"]: c for c in cards_res["cards"]}
    assert by_path["entities/茅台.md"]["summary"] == "高端白酒批价定价权样本"
    assert by_path["entities/茅台.md"]["trust_tier"] == "human-reviewed"
    assert by_path["entities/茅台.md"]["is_stale"] is False
    assert by_path["concepts/护城河.md"]["stale_state"] == "malformed"
    assert by_path["concepts/护城河.md"]["is_stale"] is True

    # Stale pages collector & radar include malformed page
    stale_pages, reverify_count = collect_stale_wiki_pages(
        store,
        idx_mgr,
        now=datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc),
    )
    assert len(stale_pages) == 1
    assert stale_pages[0]["rel_path"] == "concepts/护城河.md"
    assert stale_pages[0]["stale_state"] == "malformed"
    assert reverify_count == 0

    from ai_desk.inbox_store import InboxStore

    radar_summary = build_knowledge_loop_radar_summary(
        cfg, store, InboxStore(cfg), idx_mgr, wiki_id="test_wiki"
    )
    assert radar_summary["stale_page_count"] == 1
    assert radar_summary["stale_pages"][0]["rel_path"] == "concepts/护城河.md"

    # Updating existing page via write_wiki_page refreshes generated.at and downgrades human review
    write_wiki_page(
        vault,
        page_type="entity",
        name="茅台",
        markdown="补充最新批价观察。\n",
        generated_by="ai-desk/wiki-engine",
        generated_at="2027-01-01T00:00:00Z",
        today_iso="2027-01-01",
    )
    snap2 = idx_mgr.get_snapshot(wiki, force=True)
    ext2 = extract_okf_metadata(snap2.pages["entities/茅台.md"].frontmatter)
    assert ext2["trust_tier"] == "unverified"
    assert ext2["verified_stale_after_edit"] is True


def test_metadata_patch_endpoint_and_git_single_file_commit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    vault = tmp_path / "api_vault"
    init_llm_wiki(vault, title="API Vault", init_git=True, today_iso="2026-12-20")
    ent_path = vault / "entities" / "苹果.md"
    ent_path.write_text(
        "---\n"
        "title: 苹果\n"
        "created: 2026-12-01\n"
        "updated: 2026-12-01\n"
        "type: entity\n"
        "tags: [us-stock]\n"
        "sources: [raw/reports/苹果/]\n"
        "---\n"
        "# 苹果\n\n服务收入高毛利。\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "-C", str(vault), "add", "entities/苹果.md"], check=True)
    subprocess.run(["git", "-C", str(vault), "commit", "-m", "add apple"], check=True, capture_output=True)

    # Create an unrelated untracked file to prove single-file commit never stages it
    (vault / "unrelated.txt").write_text("leave me alone\n", encoding="utf-8")

    data_dir = tmp_path / "state"
    monkeypatch.setenv("WIKI_DESK_DATA_DIR", str(data_dir))
    monkeypatch.setenv(
        "WIKI_DESK_WIKIS_JSON",
        json.dumps([
            {
                "id": "api_wiki",
                "name": "API Wiki",
                "root_path": str(vault),
                "entry_page": "index.md",
                "schema_page": "SCHEMA.md",
                "log_page": "log.md",
            }
        ]),
    )
    app = create_app(Settings(data_dir=data_dir))
    client = TestClient(app)

    # Invalid stale_after returns 400
    bad_resp = client.patch(
        "/api/wikis/api_wiki/page/metadata",
        json={"path": "entities/苹果.md", "stale_after": "2026-12-27T12:00:00"},
    )
    assert bad_resp.status_code == 400

    # Valid update sets description, verify, and stale_after
    ok_resp = client.patch(
        "/api/wikis/api_wiki/page/metadata",
        json={
            "path": "entities/苹果.md",
            "description": "消费电子生态与服务现金牛",
            "verify": True,
            "verify_by": "human:yapex",
            "stale_after": "2027-06-30",
        },
    )
    assert ok_resp.status_code == 200
    data = ok_resp.json()
    assert data["trust_tier"] == "human-reviewed"
    assert data["description"] == "消费电子生态与服务现金牛"
    assert data["stale_after"] == "2027-06-30"
    assert data["committed"] is True

    # GET page reflects updated OKF metadata
    pg = client.get("/api/wikis/api_wiki/page", params={"path": "entities/苹果.md"}).json()
    assert pg["trust_tier"] == "human-reviewed"
    assert pg["description"] == "消费电子生态与服务现金牛"
    assert pg["stale_state"] == "fresh"

    # Sources inline array preserved verbatim and unrelated file remains untracked
    disk_txt = ent_path.read_text(encoding="utf-8")
    assert "sources: [raw/reports/苹果/]" in disk_txt
    st_out = subprocess.run(
        ["git", "-C", str(vault), "status", "--porcelain"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    assert "?? unrelated.txt" in st_out
    assert "entities/苹果.md" not in st_out

    # Path traversal rejected
    sec_resp = client.patch(
        "/api/wikis/api_wiki/page/metadata",
        json={"path": "../secret.md", "verify": True},
    )
    assert sec_resp.status_code == 403
