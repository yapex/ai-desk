"""Tests for hybrid search (metadata, lexical fallback, zg parser) and RAG context assembly."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from wiki_desk.config import Settings
from wiki_desk.rag_context import build_wiki_qa_context
from wiki_desk.search import parse_zg_output
from wiki_desk.server import create_app


def _seed_search_wiki(root: Path) -> Path:
    (root / "entities").mkdir(parents=True)
    (root / "research").mkdir(parents=True)
    (root / "SCHEMA.md").write_text("# Schema\n遵守规则一二三。", encoding="utf-8")
    (root / "index.md").write_text("# Index\n[[腾讯控股]]\n", encoding="utf-8")
    (root / "entities" / "腾讯控股.md").write_text(
        "---\ntitle: 腾讯控股\ntags: [company, moat]\n---\n# 腾讯控股\n微信社交网络壁垒稳固，AI 资本开支增加。\n",
        encoding="utf-8",
    )
    (root / "research" / "腾讯资本开支.md").write_text(
        "---\ntitle: 腾讯资本开支专题\ntags: [fcf]\n---\n# 腾讯资本开支专题\n## GPU 采购\n算力预付余额达 3233 亿元。\n",
        encoding="utf-8",
    )
    return root


def test_search_metadata_tags_and_lexical_fallback(tmp_path: Path, monkeypatch) -> None:
    wiki_root = _seed_search_wiki(tmp_path / "wiki")
    data_dir = tmp_path / "state"
    monkeypatch.setenv("WIKI_DESK_DATA_DIR", str(data_dir))
    monkeypatch.setenv(
        "WIKI_DESK_WIKIS_JSON",
        json.dumps([{"id": "s_wiki", "name": "S", "root_path": str(wiki_root)}]),
    )
    app = create_app(Settings(data_dir=data_dir))
    client = TestClient(app)

    # Tag search
    tag_resp = client.get("/api/wikis/s_wiki/search", params={"q": "tag:moat"})
    assert tag_resp.status_code == 200
    assert [h["rel_path"] for h in tag_resp.json()["page_hits"]] == ["entities/腾讯控股.md"]

    # Lexical multi-token search (no .zvec-grep in fixture -> falls back automatically)
    lex_resp = client.get("/api/wikis/s_wiki/search", params={"q": "算力预付 3233"})
    assert lex_resp.status_code == 200
    body = lex_resp.json()
    assert body["engine"] == "lexical"
    assert len(body["content_hits"]) == 1
    assert body["content_hits"][0]["rel_path"] == "research/腾讯资本开支.md"
    assert body["content_hits"][0]["heading"] == "GPU 采购"


def test_parse_zg_output_and_rag_context(tmp_path: Path, monkeypatch) -> None:
    wiki_root = _seed_search_wiki(tmp_path / "wiki")
    data_dir = tmp_path / "state"
    monkeypatch.setenv("WIKI_DESK_DATA_DIR", str(data_dir))
    monkeypatch.setenv(
        "WIKI_DESK_WIKIS_JSON",
        json.dumps([{"id": "s_wiki", "name": "S", "root_path": str(wiki_root)}]),
    )
    settings = Settings(data_dir=data_dir)
    app = create_app(settings)
    wiki = app.state.store.get_wiki("s_wiki")
    snap = app.state.index_mgr.get_snapshot(wiki)

    raw_zg = """#1 research/腾讯资本开支.md:4-6
heading: GPU 采购
heading_level: 2
scope: 腾讯资本开支专题::GPU 采购
  4: ## GPU 采购
  5: 算力预付余额达 3233 亿元。
"""
    parsed = parse_zg_output(raw_zg, snap)
    assert len(parsed) == 1
    assert parsed[0]["rel_path"] == "research/腾讯资本开支.md"
    assert parsed[0]["heading"] == "GPU 采购"
    assert "3233" in parsed[0]["snippet"]
    assert parsed[0]["engine"] == "zg"


@pytest.mark.asyncio
async def test_build_wiki_qa_context_includes_schema_and_citations(tmp_path: Path, monkeypatch) -> None:
    wiki_root = _seed_search_wiki(tmp_path / "wiki")
    data_dir = tmp_path / "state"
    monkeypatch.setenv("WIKI_DESK_DATA_DIR", str(data_dir))
    monkeypatch.setenv(
        "WIKI_DESK_WIKIS_JSON",
        json.dumps([{"id": "s_wiki", "name": "S", "root_path": str(wiki_root)}]),
    )
    settings = Settings(data_dir=data_dir)
    app = create_app(settings)
    wiki = app.state.store.get_wiki("s_wiki")
    snap = app.state.index_mgr.get_snapshot(wiki)

    sys_inst, prompt, citations = await build_wiki_qa_context(
        settings,
        wiki,
        snap,
        question="算力预付对腾讯有什么影响",
        page_path="entities/腾讯控股.md",
        quote="AI 资本开支增加",
        include_current_page=True,
    )
    assert "SCHEMA 摘要" in sys_inst
    assert "当前正在精读的页面" in prompt
    assert "AI 资本开支增加" in prompt
    assert any(c["rel_path"] == "research/腾讯资本开支.md" for c in citations)
