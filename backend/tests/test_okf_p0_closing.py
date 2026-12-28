"""Tests for P0 OKF metadata closing: RAG prompt injection, workup/yapex_ob write loop, and inbox apply."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ai_desk.config import Settings
from ai_desk.db import DeskStore
from ai_desk.inbox_store import InboxStore
from ai_desk.ingest.executor import execute_inbox_ingest
from ai_desk.rag_context import build_inbox_qa_context, build_wiki_qa_context
from ai_desk.server import create_app
from ai_desk.wiki_engine import init_llm_wiki
from ai_desk.wiki_index import WikiIndexManager
from ai_desk.wiki_metadata import format_okf_prompt_annotation
from ai_desk.writeback import _apply_yapex_ob_write


def test_format_okf_prompt_annotation_and_rag_context_injection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("WIKI_DESK_WIKIS_JSON", "[]")
    monkeypatch.setenv("AI_DESK_WIKIS_JSON", "[]")
    monkeypatch.setenv("AI_DESK_AUTO_INIT_PLAYGROUND", "0")
    # Unset or unverified-only metadata yields empty string (zero manual-review noise)
    assert (
        format_okf_prompt_annotation(
            {
                "trust_tier": "unverified",
                "has_trust_metadata": False,
                "verified_stale_after_edit": False,
                "stale_state": "unset",
                "stale_after": "",
                "latest_verified_at": "",
            }
        )
        == ""
    )
    assert (
        format_okf_prompt_annotation(
            {
                "trust_tier": "unverified",
                "has_trust_metadata": True,
                "verified_stale_after_edit": True,
                "stale_state": "unset",
                "stale_after": "",
                "latest_verified_at": "2026-12-01T09:00:00Z",
            }
        )
        == ""
    )

    note_machine = format_okf_prompt_annotation(
        {
            "trust_tier": "machine-confirmed",
            "has_trust_metadata": True,
            "verified_stale_after_edit": False,
            "stale_state": "unset",
            "stale_after": "",
            "latest_verified_at": "2026-12-20T09:00:00Z",
        }
    )
    assert "经程序门禁自动核验" in note_machine

    note_stale = format_okf_prompt_annotation(
        {
            "trust_tier": "unverified",
            "has_trust_metadata": True,
            "verified_stale_after_edit": True,
            "stale_state": "stale",
            "stale_after": "2026-11-02",
            "latest_verified_at": "2026-10-01T09:00:00Z",
        }
    )
    assert "已于 2026-11-02 到期" in note_stale
    assert "人工复核" not in note_stale

    note_bad = format_okf_prompt_annotation(
        {
            "trust_tier": "unverified",
            "has_trust_metadata": False,
            "verified_stale_after_edit": False,
            "stale_state": "malformed",
            "stale_after": "bad-date",
            "latest_verified_at": "",
        }
    )
    assert "到期日期异常" in note_bad

    # Build a tiny vault: plain page, post-edit unverified (fresh) page, and stale page
    vault = tmp_path / "rag_vault"
    init_llm_wiki(vault, title="RAG OKF", init_git=False, today_iso="2026-12-20")
    (vault / "entities" / "普通页.md").write_text(
        "---\ntitle: 普通页\ntype: entity\nupdated: 2026-12-01\ntags: [company]\nsources: [manual]\n---\n"
        "# 普通页\n稳定经营说明。\n",
        encoding="utf-8",
    )
    (vault / "entities" / "改后未过期页.md").write_text(
        "---\n"
        "title: 改后未过期页\n"
        "type: entity\n"
        "updated: 2026-12-20\n"
        "tags: [company]\n"
        "sources: [manual]\n"
        'generated: { by: "ai-desk/wiki-engine", at: "2026-12-20T09:00:00Z" }\n'
        "verified:\n"
        '  - { by: "process:invest-workup-l0", at: "2026-12-01T09:00:00Z" }\n'
        'stale_after: "2027-06-30"\n'
        "---\n"
        "# 改后未过期页\n常规更新说明。\n",
        encoding="utf-8",
    )
    (vault / "entities" / "过期页.md").write_text(
        "---\n"
        "title: 过期页\n"
        "type: entity\n"
        "updated: 2026-12-20\n"
        "tags: [company]\n"
        "sources: [manual]\n"
        'generated: { by: "ai-desk/wiki-engine", at: "2026-12-20T09:00:00Z" }\n'
        "verified:\n"
        '  - { by: "process:invest-workup-l0", at: "2026-12-01T09:00:00Z" }\n'
        'stale_after: "2026-11-02"\n'
        "---\n"
        "# 过期页\n宁德时代动力电池出货跟踪。\n",
        encoding="utf-8",
    )

    cfg = Settings(data_dir=tmp_path / "state")
    store = DeskStore(cfg)
    wiki = store.upsert_wiki(wiki_id="rag_wiki", name="RAG Wiki", root_path=str(vault))
    idx_mgr = WikiIndexManager()
    snap = idx_mgr.get_snapshot(wiki, force=True)

    import asyncio

    # Plain legacy page without stale citations injects no noise warning
    sys_plain, prompt_plain, _ = asyncio.run(
        build_wiki_qa_context(
            cfg,
            wiki,
            snap,
            question="普通页说了什么",
            page_path="entities/普通页.md",
            include_current_page=True,
        )
    )
    assert "不得当作最新定稿" not in sys_plain
    assert "状态：" not in prompt_plain

    # Post-edit unverified page that is NOT stale does NOT trigger risk rule
    sys_fresh_edit, prompt_fresh_edit, _ = asyncio.run(
        build_wiki_qa_context(
            cfg,
            wiki,
            snap,
            question="常规更新",
            page_path="entities/改后未过期页.md",
            include_current_page=True,
        )
    )
    assert "不得当作最新定稿" not in sys_fresh_edit
    assert "状态：" not in prompt_fresh_edit

    # Active stale page injects status line and risk disclosure rule
    sys_stale, prompt_stale, _ = asyncio.run(
        build_wiki_qa_context(
            cfg,
            wiki,
            snap,
            question="动力电池出货如何",
            page_path="entities/过期页.md",
            include_current_page=True,
        )
    )
    assert "状态：" in prompt_stale
    assert "已于 2026-11-02 到期" in prompt_stale
    assert "人工复核" not in prompt_stale
    assert "不得当作最新定稿" in sys_stale

    # When querying plain page while citing stale page, citation line carries okf_note and rule triggers
    sys_cit, prompt_cit, pub_cit2 = asyncio.run(
        build_wiki_qa_context(
            cfg,
            wiki,
            snap,
            question="宁德时代动力电池",
            page_path="entities/普通页.md",
            include_current_page=True,
        )
    )
    assert "已于 2026-11-02 到期" in prompt_cit
    assert "不得当作最新定稿" in sys_cit
    assert any(c.get("is_stale") for c in pub_cit2)

    # Inbox Q&A context also annotates wiki_citations with okf_note and triggers disclosure rule
    sys_inbox, prompt_inbox = build_inbox_qa_context(
        {"title": "新报告"},
        "报告正文。",
        question="对照过期页看风险",
        wiki_name="RAG Wiki",
        wiki_citations=[
            {
                "rel_path": "entities/过期页.md",
                "title": "过期页",
                "heading": "",
                "snippet": "旧结论。",
                "okf_note": note_stale,
                "is_stale": True,
                "verified_stale_after_edit": True,
            }
        ],
    )
    assert "已于 2026-11-02 到期" in prompt_inbox
    assert "不得当作最新定稿" in sys_inbox


@pytest.mark.asyncio
async def test_workup_ingest_auto_populates_description_and_stale_after(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("WIKI_DESK_WIKIS_JSON", "[]")
    monkeypatch.setenv("AI_DESK_WIKIS_JSON", "[]")
    monkeypatch.setenv("AI_DESK_AUTO_INIT_PLAYGROUND", "0")
    vault = tmp_path / "workup_vault"
    init_llm_wiki(vault, title="Workup Vault", init_git=True, today_iso="2026-12-28")

    # Build a fake workup archive matching locate_workup_sources
    arch = tmp_path / "archive" / "09992.HK_2026H1"
    rep_dir = arch / "reports"
    rep_dir.mkdir(parents=True)
    (rep_dir / "01_3r_09992.HK_2026H1.md").write_text("# 泡泡玛特 3R\n结论：好生意，关注估值。\n", encoding="utf-8")
    (rep_dir / "02_risk_scan_09992.HK_2026H1.md").write_text("# 泡泡玛特 排雷\n结论：绿灯 5/100。\n", encoding="utf-8")
    (rep_dir / "03_teardown_09992.HK_2026H1.md").write_text("# 泡泡玛特 2026H1 财报拆解\n核心结论：直营单店高增。\n", encoding="utf-8")
    (arch / "run_manifest.json").write_text(
        json.dumps(
            {
                "run_id": "09992.HK_2026H1",
                "symbol": "09992.HK",
                "company_dir": "hk09992",
                "company_name": "泡泡玛特",
                "period": "2026H1",
                "as_of": "2026-12-28",
                "currency": "CNY",
                "l0_passed": True,
                "source_case_dir": str(arch),
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    cfg = Settings(
        data_dir=tmp_path / "state",
        gemini_dock_archive_dir=tmp_path / "archive",
        legacy_ob_wiki_enabled=False,
    )
    store = DeskStore(cfg)
    store.upsert_wiki(wiki_id="yapex_ob", name="Workup OB", root_path=str(vault))
    store.upsert_tracked_company(
        canonical_code="hk09992",
        symbol="09992.HK",
        name="泡泡玛特",
        market="HK",
        tier="持仓",
        next_period="FY2026",
        next_report_date="2027-03-25",
    )
    inbox = InboxStore(cfg)
    idx_mgr = WikiIndexManager()

    doc = inbox.submit_document(
        content="# 泡泡玛特 2026H1 三环汇总\n",
        format="markdown",
        title="泡泡玛特 2026H1 三环研究",
        source_key="geminidock://run/09992.HK_2026H1",
        companion_backend="geminidock",
        geminidock_meta={
            "task_type": "invest.workup",
            "run_id": "09992.HK_2026H1",
            "case_dir": str(arch),
            "symbol": "09992.HK",
            "company_name": "泡泡玛特",
            "period": "2026H1",
            "as_of": "2026-12-28",
        },
    )

    res = await execute_inbox_ingest(
        cfg,
        store,
        inbox,
        idx_mgr,
        doc_id=doc["doc_id"],
        wiki_id="yapex_ob",
    )
    assert res["run"]["status"] == "committed"
    ent_file = vault / "entities" / "泡泡玛特.md"
    assert ent_file.is_file()
    ent_txt = ent_file.read_text(encoding="utf-8")
    assert "description:" in ent_txt
    assert "generated:" in ent_txt
    assert 'stale_after: "2027-03-25"' in ent_txt
    assert 'by: "process:invest-workup-l0"' in ent_txt
    from ai_desk.wiki_index import parse_frontmatter
    from ai_desk.wiki_metadata import extract_okf_metadata

    fm_first, _ = parse_frontmatter(ent_txt)
    assert extract_okf_metadata(fm_first)["trust_tier"] == "machine-confirmed"

    # Now simulate oversized entity page (append_allowed=False) with l0_passed=False -> no new process attestation
    (arch / "run_manifest.json").write_text(
        json.dumps(
            {
                "run_id": "09992.HK_2026H1",
                "symbol": "09992.HK",
                "company_dir": "hk09992",
                "company_name": "泡泡玛特",
                "period": "2026H1",
                "as_of": "2026-12-28",
                "currency": "CNY",
                "l0_passed": False,
                "source_case_dir": str(arch),
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    filler = "\n".join(f"- 历史行 {i}" for i in range(215))
    ent_file.write_text(
        "---\n"
        "title: 泡泡玛特\n"
        "created: 2026-10-01\n"
        "updated: 2026-12-01\n"
        "type: entity\n"
        "tags: [company, hk-stock]\n"
        "sources: [raw/reports/泡泡玛特/]\n"
        'generated: { by: "ai-desk/workup", at: "2026-12-01T00:00:00Z" }\n'
        "---\n"
        "# 泡泡玛特\n"
        + filler
        + "\n",
        encoding="utf-8",
    )
    idx_mgr.invalidate("yapex_ob")
    doc2 = inbox.submit_document(
        content="# 泡泡玛特 2026H1 三环汇总 v2\n",
        format="markdown",
        title="泡泡玛特 2026H1 三环研究 v2",
        source_key="geminidock://run/09992.HK_2026H1_v2",
        companion_backend="geminidock",
        geminidock_meta={
            "task_type": "invest.workup",
            "run_id": "09992.HK_2026H1",
            "case_dir": str(arch),
            "symbol": "09992.HK",
            "company_name": "泡泡玛特",
            "period": "2026H1",
            "as_of": "2026-12-28",
        },
    )
    await execute_inbox_ingest(
        cfg,
        store,
        inbox,
        idx_mgr,
        doc_id=doc2["doc_id"],
        wiki_id="yapex_ob",
    )
    ent_after = ent_file.read_text(encoding="utf-8")
    assert "sources: [raw/reports/泡泡玛特/]" in ent_after
    assert 'stale_after: "2027-03-25"' in ent_after
    assert "process:invest-workup-l0" not in ent_after

    fm_after, _ = parse_frontmatter(ent_after)
    meta_after = extract_okf_metadata(fm_after)
    assert meta_after["trust_tier"] == "unverified"


@pytest.mark.asyncio
async def test_yapex_ob_adapter_and_inbox_apply_preserve_inline_sources(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    vault = tmp_path / "ob_vault"
    (vault / "entities").mkdir(parents=True)
    (vault / "index.md").write_text("# Index\n\n## Entities\n", encoding="utf-8")
    (vault / "log.md").write_text("# Log\n", encoding="utf-8")

    # Stub ob-wiki scripts/wiki.py that writes inline sources without OKF fields
    scripts_dir = tmp_path / "ob_scripts"
    scripts_dir.mkdir()
    (scripts_dir / "wiki.py").write_text(
        "import sys\n"
        "from pathlib import Path\n"
        "args = sys.argv[1:]\n"
        "name = args[args.index('--name') + 1]\n"
        "meta = args[args.index('--meta') + 1]\n"
        "body = sys.stdin.read()\n"
        "dst = Path.cwd() / 'entities' / f'{name}.md'\n"
        "dst.parent.mkdir(parents=True, exist_ok=True)\n"
        "src_val = meta.split('=', 1)[1]\n"
        "dst.write_text(\n"
        "    f'---\\ntitle: {name}\\ncreated: 2026-12-28\\nupdated: 2026-12-28\\ntype: entity\\ntags: [company]\\nsources: {src_val}\\n---\\n' + body,\n"
        "    encoding='utf-8',\n"
        ")\n"
        "print(str(dst))\n",
        encoding="utf-8",
    )

    cfg = Settings(
        data_dir=tmp_path / "state",
        ob_wiki_scripts_dir=scripts_dir,
        legacy_ob_wiki_enabled=True,
    )
    touched = await _apply_yapex_ob_write(
        cfg,
        vault,
        intent="new_topic",
        title="测试公司",
        page_type="entity",
        category="",
        company="测试公司",
        target_name="测试公司",
        tags=["company"],
        sources=["raw/reports/测试公司/", "会话:ai-desk"],
        summary="核心业务简述",
        description="高毛利订阅模式样本",
        stale_after="2027-04-30",
        markdown="# 测试公司\n\n正文。\n",
    )
    assert "entities/测试公司.md" in touched
    disk_txt = (vault / "entities" / "测试公司.md").read_text(encoding="utf-8")
    assert "sources: [raw/reports/测试公司/, 会话:ai-desk]" in disk_txt
    assert "description: 高毛利订阅模式样本" in disk_txt
    assert "generated:" in disk_txt
    assert 'stale_after: "2027-04-30"' in disk_txt

    # Test POST /api/docs/{doc_id}/ingest/apply passes description & stale_after through
    data_dir = tmp_path / "api_state"
    api_vault = tmp_path / "api_native_vault"
    init_llm_wiki(api_vault, title="API Native", init_git=True, today_iso="2026-12-28")
    monkeypatch.setenv("WIKI_DESK_DATA_DIR", str(data_dir))
    monkeypatch.setenv("AI_DESK_LEGACY_OB_WIKI", "0")
    monkeypatch.setenv(
        "WIKI_DESK_WIKIS_JSON",
        json.dumps([
            {
                "id": "native_v",
                "name": "Native V",
                "root_path": str(api_vault),
                "entry_page": "index.md",
                "schema_page": "SCHEMA.md",
                "log_page": "log.md",
            }
        ]),
    )
    app = create_app(Settings(data_dir=data_dir, legacy_ob_wiki_enabled=False))
    client = TestClient(app)
    sub = client.post(
        "/api/docs",
        json={
            "title": "定价权观察",
            "content": "# 定价权观察\n提价不丢量。\n",
            "format": "markdown",
            "auto_format": False,
        },
    )
    assert sub.status_code in (200, 201), sub.text
    doc_id = sub.json()["doc_id"]

    apply_resp = client.post(
        f"/api/docs/{doc_id}/ingest/apply",
        json={
            "wiki_id": "native_v",
            "intent": "new_topic",
            "title": "定价权观察",
            "page_type": "concept",
            "target_name": "定价权观察",
            "description": "提价能力与客户留存检验",
            "stale_after": "2027-05-01",
            "markdown": "# 定价权观察\n提价不丢量。\n",
        },
    )
    assert apply_resp.status_code == 200, apply_resp.text
    pg = client.get("/api/wikis/native_v/page", params={"path": "concepts/定价权观察.md"}).json()
    assert pg["description"] == "提价能力与客户留存检验"
    assert pg["stale_after"] == "2027-05-01"
    assert pg["has_trust_metadata"] is True
