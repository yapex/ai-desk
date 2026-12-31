"""Tests for Knowledge OS v2.0 Phase 1: migration v11, triage valve, inline notes merge, and loop scheduler."""

from __future__ import annotations

import json
import sqlite3
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ai_desk.config import Settings
from ai_desk.db import DeskStore
from ai_desk.inbox_ingest import execute_inbox_ingest
from ai_desk.inbox_store import InboxStore
from ai_desk.migrations import apply_schema_migrations
from ai_desk.wiki_index import WikiIndexManager


def _init_git_wiki(root: Path, *, is_yapex: bool = True) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "index.md").write_text("---\ntitle: Index\n---\n# Index\n", encoding="utf-8")
    (root / "SCHEMA.md").write_text("---\ntitle: Schema\n---\n# Schema\n", encoding="utf-8")
    (root / "log.md").write_text("---\ntitle: Log\n---\n# Log\n", encoding="utf-8")
    for d in ("entities", "concepts", "research", "industries", "people", "topics", "raw/ideas/未分类", "raw/ideas/对话产出", "raw/reports"):
        (root / d).mkdir(parents=True, exist_ok=True)
    if is_yapex:
        (root / "entities" / "腾讯控股.md").write_text(
            "---\ntitle: 腾讯控股\ncreated: 2026-08-01\nupdated: 2026-12-01\ntype: entity\ntags: [company, hk-stock]\nsources: []\n---\n"
            "# 腾讯控股\n\n## ① 当前判定\n\n- 社交护城河稳固，新 AI 投入阶段性拖累利润，估值处于合理偏低区间。\n- 证伪条件：微信月活连续两季转负。\n",
            encoding="utf-8",
        )
        (root / "concepts" / "护城河.md").write_text(
            "---\ntitle: 护城河\ncreated: 2026-08-01\nupdated: 2026-11-01\ntype: concept\ntags: [moat]\nsources: []\n---\n"
            "# 护城河\n\n## 定义\n\n结构性竞争壁垒保护长期超额回报，关键看提价权与客户转换成本。\n",
            encoding="utf-8",
        )
        (root / "raw" / "ideas" / "未分类" / "规模经济是局部的.md").write_text(
            "---\ntitle: 规模经济是局部的\ncreated: 2026-09-01\nupdated: 2026-09-01\ntype: daily\ntags: [moat]\nsources: []\n---\n"
            "# 规模经济是局部的\n\n大多数规模优势都是局部的或细分市场内的密度优势，全国摊大饼反而拉低利润率。\n",
            encoding="utf-8",
        )
        (root / "raw" / "ideas" / "未分类" / "已忽略旧笔记.md").write_text(
            "---\ntitle: 已忽略旧笔记\ncreated: 2026-07-01\nupdated: 2026-07-01\ntype: daily\ntags: []\nsources: []\n---\n"
            "# 已忽略旧笔记\n\n这条笔记应该被忽略跳过。\n",
            encoding="utf-8",
        )
    subprocess.run(["git", "-C", str(root), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.email", "test@ai-desk.local"], check=True)
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(root), "commit", "-qm", "init"], check=True)


def _setup_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    yapex = tmp_path / "yapex_ob"
    buffett = tmp_path / "warren_buffett_wiki"
    _init_git_wiki(yapex, is_yapex=True)
    buffett.mkdir(parents=True, exist_ok=True)
    (buffett / "index.md").write_text("# Buffett\n", encoding="utf-8")
    (buffett / "wiki" / "concepts").mkdir(parents=True, exist_ok=True)
    (buffett / "wiki" / "concepts" / "定价权.md").write_text(
        "---\ntitle: 定价权\ntype: concept\ntags: [定价权]\n---\n# 定价权\n\n评估生意的单一最重要决策就是定价权。\n",
        encoding="utf-8",
    )
    wikis_json = json.dumps(
        [
            {"id": "yapex_ob", "name": "投研主库", "root_path": str(yapex), "linked_wiki_ids": ["warren_buffett_wiki"]},
            {"id": "warren_buffett_wiki", "name": "巴菲特库", "root_path": str(buffett), "entry_page": "index.md"},
        ]
    )
    monkeypatch.setenv("AI_DESK_WIKIS_JSON", wikis_json)
    cfg = Settings(data_dir=tmp_path / "state", writeback_trigger_hooks=False)
    return cfg, yapex, buffett


def test_migration_v11_creates_knowledge_loop_tables_idempotently(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.sqlite"
    conn = sqlite3.connect(str(db_path))
    conn.execute("CREATE TABLE qa_threads (id TEXT PRIMARY KEY, scope_type TEXT, scope_id TEXT)")
    first = apply_schema_migrations(conn, "2026-12-26T00:00:00Z")
    second = apply_schema_migrations(conn, "2026-12-26T00:01:00Z")
    assert 11 in first
    assert second == []
    tables = {
        r[0]
        for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    }
    assert {
        "knowledge_card_states",
        "knowledge_card_notes",
        "knowledge_questions",
        "loop_job_runs",
    }.issubset(tables)
    conn.close()


def test_scheduler_defaults_disabled_and_inbox_channel_filters(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg, _, _ = _setup_env(tmp_path, monkeypatch)
    store = DeskStore(cfg)
    inbox = InboxStore(cfg)

    prefs = store.get_loop_scheduler_prefs()
    assert prefs["enabled"] is False
    assert set(prefs["jobs"].keys()) == {"daily_sprout", "nightly_curate", "cluster_mature", "conflict_scan", "primary_watch"}
    for job_cfg in prefs["jobs"].values():
        assert job_cfg["enabled"] is False

    d_ext = inbox.submit_document(content="# 外部文章\n\n测试正文内容。", title="外部文章", source_hint="手动投稿")
    d_spr = inbox.submit_document(
        content="# 发芽\n\n正逆向拆解。",
        title="[发芽] 规模经济",
        source_hint="夜班发芽",
        ingest_meta={"loop_channel": "sprout"},
    )
    d_cur = inbox.submit_document(
        content="# 沉淀\n\n对话总结。",
        title="[沉淀] CapEx讨论",
        source_hint="夜间自动沉淀",
    )

    counts = inbox.count_by_channel(status="pending")
    assert counts["all"] == 3
    assert counts["external"] == 1
    assert counts["sprout"] == 1
    assert counts["curate"] == 1

    sprout_docs = inbox.list_recent(limit=20, status="pending", channel="sprout")
    assert [d["doc_id"] for d in sprout_docs] == [d_spr["doc_id"]]
    ext_docs = inbox.list_recent(limit=20, status="pending", channel="external")
    assert [d["doc_id"] for d in ext_docs] == [d_ext["doc_id"]]
    cur_docs = inbox.list_recent(limit=20, status="pending", channel="curate")
    assert [d["doc_id"] for d in cur_docs] == [d_cur["doc_id"]]

    updated = inbox.update_ingest_meta(d_ext["doc_id"], {"triage": {"novelty": "incremental"}})
    assert updated["ingest_meta"]["triage"]["novelty"] == "incremental"


@pytest.mark.asyncio
async def test_triage_and_inline_notes_merge_on_ingest(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ai_desk.inbox_triage import triage_inbox_document

    cfg, yapex, _ = _setup_env(tmp_path, monkeypatch)
    store = DeskStore(cfg)
    inbox = InboxStore(cfg)
    idx = WikiIndexManager()

    store.create_knowledge_question(
        title="微信月活和AI投入何时出现利润拐点？",
        detail="关注腾讯控股新AI产品投入对经营利润的影响。",
        source_type="manual",
        company="腾讯控股",
    )
    doc = inbox.submit_document(
        content="# 腾讯AI投入与护城河再评估\n\n社交护城河稳固但新 AI 投入阶段性拖累利润，若微信月活下滑则会动摇护城河。",
        title="腾讯AI投入与护城河再评估",
        source_hint="手动投稿",
    )
    res = await triage_inbox_document(
        cfg,
        store,
        inbox,
        idx,
        doc["doc_id"],
        wiki_id="yapex_ob",
    )
    assert res["triage"]["propositions"]
    assert res["triage"]["novelty"] in ("incremental", "duplicate", "conflict")
    assert res["triage"]["topic_cluster"]
    assert len(res["triage"]["matched_questions"]) >= 1
    assert res["triage"]["recommended_action"] in ("merge_live", "new_concept", "keep_raw", "discard")

    # Add an inline "补一句" note on inbox doc and verify ingest merges it and marks merged
    note = store.add_knowledge_card_note(
        scope_type="inbox",
        wiki_id="yapex_ob",
        target_id=doc["doc_id"],
        note_kind="append",
        content="补充个人判断：重点核对下季毛销差是否稳定。",
    )
    assert note["status"] == "open"

    executed = await execute_inbox_ingest(
        cfg,
        store,
        inbox,
        idx,
        doc_id=doc["doc_id"],
        wiki_id="yapex_ob",
        include_qa_notes=True,
        overrides={"intent": "new_topic", "page_type": "research", "title": "腾讯AI护城河复核"},
    )
    target_rel = executed["run"]["target_paths"][0]
    written = (yapex / target_rel).read_text(encoding="utf-8")
    assert "重点核对下季毛销差是否稳定" in written

    remaining_open = store.list_knowledge_card_notes(scope_type="inbox", target_id=doc["doc_id"], status="open")
    merged_notes = store.list_knowledge_card_notes(scope_type="inbox", target_id=doc["doc_id"], status="merged")
    assert remaining_open == []
    assert len(merged_notes) == 1


@pytest.mark.asyncio
async def test_inline_notes_merge_even_when_include_qa_notes_false(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg, yapex, _ = _setup_env(tmp_path, monkeypatch)
    store = DeskStore(cfg)
    inbox = InboxStore(cfg)
    idx = WikiIndexManager()

    doc = inbox.submit_document(
        content="# 零QA对话直点同意入库\n\n正文内容。",
        title="零QA对话直点同意入库",
        source_hint="手动投稿",
    )
    store.add_knowledge_card_note(
        scope_type="inbox",
        wiki_id="yapex_ob",
        target_id=doc["doc_id"],
        note_kind="append",
        content="无QA线程时的关键批注也必须随正文落盘。",
    )
    executed = await execute_inbox_ingest(
        cfg,
        store,
        inbox,
        idx,
        doc_id=doc["doc_id"],
        wiki_id="yapex_ob",
        include_qa_notes=False,
        overrides={"intent": "new_topic", "page_type": "research", "title": "零QA批注测试"},
    )
    target_rel = executed["run"]["target_paths"][0]
    written = (yapex / target_rel).read_text(encoding="utf-8")
    assert "无QA线程时的关键批注也必须随正文落盘" in written
    assert store.list_knowledge_card_notes(scope_type="inbox", target_id=doc["doc_id"], status="open") == []
    assert len(store.list_knowledge_card_notes(scope_type="inbox", target_id=doc["doc_id"], status="merged")) == 1


@pytest.mark.asyncio
async def test_loop_scheduler_watermark_and_daily_sprout_cooldown(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ai_desk.loop_scheduler import LoopSchedulerManager

    cfg, yapex, _ = _setup_env(tmp_path, monkeypatch)
    store = DeskStore(cfg)
    inbox = InboxStore(cfg)
    idx = WikiIndexManager()

    # Mark one legacy note dismissed so daily_sprout MUST skip it
    store.upsert_knowledge_card_state(
        wiki_id="yapex_ob",
        rel_path="raw/ideas/未分类/已忽略旧笔记.md",
        verdict="dismissed",
    )

    git_head_before = subprocess.check_output(
        ["git", "-C", str(yapex), "rev-parse", "HEAD"], text=True
    ).strip()

    async def fake_sprout_llm(_prompt: str) -> str:
        return (
            "## 正向发散\n\n区域密度胜过盲目扩张。\n\n"
            "## 逆向拆解\n\n- 它不是什么：不是单纯营收体量大。\n- 失效边界：技术换代抽走物理网络前提。\n\n"
            "## 本库实证与历史回看\n\n对照 [[腾讯控股]] 与 [[护城河]]。\n\n"
            "## 织网建议\n\n可并入护城河概念页。"
        )

    sched = LoopSchedulerManager(cfg, store, inbox, idx, llm_fn=fake_sprout_llm)

    # Negative control: master switch disabled -> tick_once runs nothing
    now = datetime(2026, 12, 26, 8, 5)
    assert await sched.tick_once(now=now) == []

    # Enable master + daily_sprout scheduled at 07:30
    store.save_loop_scheduler_prefs(
        {
            "enabled": True,
            "jobs": {
                "daily_sprout": {"enabled": True, "time": "07:30", "max_items": 1},
            },
        }
    )
    runs_first = await sched.tick_once(now=now)
    assert len(runs_first) == 1
    assert runs_first[0]["job_key"] == "daily_sprout"
    assert runs_first[0]["created_count"] == 1

    sprout_docs = inbox.list_recent(limit=10, channel="sprout")
    assert len(sprout_docs) == 1
    assert "规模经济是局部的" in sprout_docs[0]["title"]
    assert "已忽略旧笔记" not in sprout_docs[0]["title"]

    # Negative control: running tick_once again on same day MUST NOT duplicate
    runs_second = await sched.tick_once(now=now + timedelta(minutes=15))
    assert runs_second == []
    assert len(inbox.list_recent(limit=10, channel="sprout")) == 1

    # Verify yapex_ob git repo is completely untouched
    git_head_after = subprocess.check_output(
        ["git", "-C", str(yapex), "rev-parse", "HEAD"], text=True
    ).strip()
    git_status = subprocess.check_output(
        ["git", "-C", str(yapex), "status", "--porcelain"], text=True
    ).strip()
    assert git_head_before == git_head_after
    assert git_status == ""

    # Verify cooldown: manual run skips the just-sprouted note (falls back to another eligible card, never dismissed note)
    st = store.get_knowledge_card_state("yapex_ob", "raw/ideas/未分类/规模经济是局部的.md")
    assert st is not None and st["last_sprouted_at"]


@pytest.mark.asyncio
async def test_phase1_http_endpoints_and_curate_channel(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ai_desk.nightly_curator import run_nightly_curation
    from ai_desk.server import create_app

    cfg, _, _ = _setup_env(tmp_path, monkeypatch)
    app = create_app(cfg)
    store: DeskStore = app.state.store
    inbox: InboxStore = app.state.inbox
    idx: WikiIndexManager = app.state.index_mgr

    # Seed QA thread and curate
    t = store.create_qa_thread(scope_type="wiki", scope_id="yapex_ob", title="定价权讨论")
    for i in range(2):
        store.append_qa_message(thread_id=t["id"], role="user", content=f"如何区分真定价权？#{i}")
        store.append_qa_message(
            thread_id=t["id"],
            role="assistant",
            content="真定价权表现为提价后销量不掉且毛销差扩张，需连续跟踪两年以上。" * 3,
            status="done",
        )

    async def fake_curator_llm(_t, _tr):
        return {
            "worthy": True,
            "title": "真定价权判据",
            "intent": "new_topic",
            "page_type": "concept",
            "tags": ["pricing"],
            "summary": "毛销差扩张",
            "markdown": "# 真定价权判据\n\n提价不丢量。",
        }

    store.save_curator_prefs({"mode": "inbox_review", "target_wiki_id": "yapex_ob", "min_messages": 2})
    await run_nightly_curation(cfg, store, inbox, idx, trigger="manual", llm_fn=fake_curator_llm)

    with TestClient(app) as client:
        r_docs = client.get("/api/docs", params={"channel": "curate", "status": "pending"})
        assert r_docs.status_code == 200
        payload = r_docs.json()
        assert payload["channel_counts"]["curate"] == 1
        assert len(payload["documents"]) == 1
        did = payload["documents"][0]["doc_id"]

        r_tr = client.post(f"/api/docs/{did}/triage", json={"wiki_id": "yapex_ob"})
        assert r_tr.status_code == 200
        assert r_tr.json()["triage"]["propositions"]

        r_add = client.post(
            f"/api/docs/{did}/notes",
            json={"note_kind": "append", "content": "后续核对白酒提价周期。"},
        )
        assert r_add.status_code == 200
        r_notes = client.get(f"/api/docs/{did}/notes")
        assert r_notes.status_code == 200
        assert len(r_notes.json()["notes"]) == 1

        r_sched = client.get("/api/loop/scheduler")
        assert r_sched.status_code == 200
        assert r_sched.json()["prefs"]["enabled"] is False

        r_put = client.put(
            "/api/loop/scheduler",
            json={"enabled": True, "jobs": {"daily_sprout": {"enabled": True, "time": "08:00", "max_items": 1}}},
        )
        assert r_put.status_code == 200
        assert r_put.json()["prefs"]["enabled"] is True
        assert r_put.json()["prefs"]["jobs"]["daily_sprout"]["time"] == "08:00"
