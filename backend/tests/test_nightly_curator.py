"""Tests for M4: nightly QA session curator, idempotency, auto_apply + revert, and formal report publish gate."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ai_desk.config import Settings
from ai_desk.db import DeskStore
from ai_desk.inbox_store import InboxStore
from ai_desk.nightly_curator import run_nightly_curation
from ai_desk.server import create_app
from ai_desk.wiki_index import WikiIndexManager
from ai_desk.writeback import revert_writeback_run


def _init_git_wiki(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "index.md").write_text("# 首页\n", encoding="utf-8")
    (root / "SCHEMA.md").write_text("# Schema\n", encoding="utf-8")
    (root / "wiki" / "research").mkdir(parents=True, exist_ok=True)
    (root / "wiki" / "log.md").write_text("# Log\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.email", "test@ai-desk.local"], check=True)
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(root), "commit", "-qm", "init"], check=True)


def _seed_thread(store: DeskStore, title: str, user_txt: str, asst_txt: str, turns: int = 2) -> str:
    t = store.create_qa_thread(scope_type="wiki", scope_id="test_wiki", title=title)
    for i in range(turns):
        store.append_qa_message(thread_id=t["id"], role="user", content=f"{user_txt} (#{i+1})")
        store.append_qa_message(thread_id=t["id"], role="assistant", content=f"{asst_txt} (#{i+1})", status="done")
    return t["id"]


@pytest.mark.asyncio
async def test_curator_filters_short_chats_and_is_idempotent_in_inbox_review(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    wiki_root = tmp_path / "wiki"
    _init_git_wiki(wiki_root)
    monkeypatch.setenv(
        "AI_DESK_WIKIS_JSON",
        json.dumps([{"id": "test_wiki", "name": "Test Wiki", "root_path": str(wiki_root), "log_page": "wiki/log.md"}]),
    )
    cfg = Settings(data_dir=tmp_path / "state", writeback_trigger_hooks=False)
    store = DeskStore(cfg)
    inbox = InboxStore(cfg)
    idx = WikiIndexManager()
    store.save_curator_prefs({"mode": "inbox_review", "target_wiki_id": "test_wiki", "min_messages": 2})

    _seed_thread(store, "寒暄", "你好", "你好！", turns=2)
    deep_tid = _seed_thread(
        store,
        "腾讯CapEx讨论",
        "腾讯资本开支上升算好坏CapEx？",
        "结论：属于增厚型资本开支，需连续跟踪两期广告与云业务边际回报率（ROI）并对照自由现金流转化率。" * 3,
        turns=2,
    )

    async def fake_llm(_thread: dict, _tr: str) -> dict:
        return {
            "worthy": True,
            "title": "腾讯增厚型资本开支判据",
            "intent": "new_topic",
            "page_type": "concept",
            "tags": ["capex"],
            "summary": "区分增厚型与防守型资本开支",
            "markdown": "# 腾讯增厚型资本开支判据\n\n关注增量 ROI 是否高于资本成本。",
        }

    r1 = await run_nightly_curation(cfg, store, inbox, idx, trigger="cron", llm_fn=fake_llm)
    assert r1["scanned_threads"] == 2
    assert r1["extracted_count"] == 1
    actions = {it["thread_id"]: it["action"] for it in r1["items"]}
    assert actions[deep_tid] == "queued_inbox"
    assert any(a == "skipped_short" for a in actions.values())

    docs = inbox.list_recent(limit=20)
    assert len(docs) == 1
    assert docs[0]["source_hint"] == "夜间自动沉淀"

    # Re-running MUST be strictly idempotent
    r2 = await run_nightly_curation(cfg, store, inbox, idx, trigger="cron", llm_fn=fake_llm)
    assert r2["scanned_threads"] == 0
    assert r2["extracted_count"] == 0


@pytest.mark.asyncio
async def test_curator_auto_apply_commits_and_supports_git_revert(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    wiki_root = tmp_path / "buffett_like"
    _init_git_wiki(wiki_root)
    monkeypatch.setenv(
        "AI_DESK_WIKIS_JSON",
        json.dumps([{"id": "warren_buffett_wiki", "name": "Buffett", "root_path": str(wiki_root), "log_page": "wiki/log.md"}]),
    )
    cfg = Settings(data_dir=tmp_path / "state", writeback_trigger_hooks=False)
    store = DeskStore(cfg)
    inbox = InboxStore(cfg)
    idx = WikiIndexManager()
    store.save_curator_prefs({"mode": "auto_apply", "target_wiki_id": "warren_buffett_wiki", "min_messages": 2})

    _seed_thread(
        store,
        "护城河定价权",
        "什么样的公司拥有持续提价权？",
        "消费者心智垄断与高转换成本结合，能在通胀周期里不流失销量地提价，且资本支出需求极低。" * 4,
        turns=2,
    )

    async def fake_llm(_t: dict, _tr: str) -> dict:
        return {
            "worthy": True,
            "title": "持续提价权判定",
            "intent": "new_topic",
            "page_type": "concept",
            "tags": ["pricing-power"],
            "summary": "提价权三要件",
            "markdown": "消费者心智与转换成本构成提价权核心。",
        }

    rec = await run_nightly_curation(cfg, store, inbox, idx, trigger="manual", llm_fn=fake_llm)
    assert rec["extracted_count"] == 1
    wb_id = rec["items"][0]["writeback_run_id"]
    assert wb_id
    target_paths = rec["items"][0]["target_paths"]
    assert any((wiki_root / p).is_file() for p in target_paths)

    reverted = await revert_writeback_run(cfg, store, idx, run_id=wb_id)
    assert reverted["status"] == "reverted"


def test_publish_research_run_enforces_l0_gate_and_curator_http_endpoints(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    wiki_root = tmp_path / "wiki"
    _init_git_wiki(wiki_root)
    arch_dir = tmp_path / "archive"
    arch_dir.mkdir()

    fail_dir = arch_dir / "FAIL_2026Q3__test"
    (fail_dir / "reports").mkdir(parents=True)
    (fail_dir / "run_manifest.json").write_text(
        json.dumps({"symbol": "TEST", "company_name": "测试公司", "period": "2026Q3", "l0_passed": False}, ensure_ascii=False),
        encoding="utf-8",
    )
    (fail_dir / "reports" / "03_teardown_TEST.md").write_text("# 拆解\n待修正。", encoding="utf-8")

    ok_dir = arch_dir / "SPGI_2026Q3__ok"
    (ok_dir / "reports").mkdir(parents=True)
    (ok_dir / "run_manifest.json").write_text(
        json.dumps({"symbol": "SPGI", "company_name": "标普全球", "period": "2026Q3", "l0_passed": True}, ensure_ascii=False),
        encoding="utf-8",
    )
    (ok_dir / "reports" / "01_3r_SPGI.md").write_text("# 3R\n双寡头护城河。", encoding="utf-8")
    (ok_dir / "reports" / "03_teardown_SPGI.md").write_text("# 拆解\n评级营收稳增。", encoding="utf-8")

    monkeypatch.setenv(
        "AI_DESK_WIKIS_JSON",
        json.dumps([{"id": "warren_buffett_wiki", "name": "Buffett", "root_path": str(wiki_root), "log_page": "wiki/log.md"}]),
    )
    cfg = Settings(data_dir=tmp_path / "state", gemini_dock_archive_dir=arch_dir, writeback_trigger_hooks=False)
    client = TestClient(create_app(cfg))

    # 1) L0 fail blocks publish unless force=true
    r_block = client.post("/api/research/runs/FAIL_2026Q3__test/publish", json={"wiki_id": "warren_buffett_wiki"})
    assert r_block.status_code == 400

    # 2) L0 pass publishes cleanly
    r_ok = client.post("/api/research/runs/SPGI_2026Q3__ok/publish", json={"wiki_id": "warren_buffett_wiki"})
    assert r_ok.status_code == 200
    assert len(r_ok.json()["runs"]) == 2

    # 3) Curator endpoints
    st = client.get("/api/curator/status")
    assert st.status_code == 200
    assert st.json()["prefs"]["mode"] == "inbox_review"

    upd = client.put("/api/curator/prefs", json={"mode": "auto_apply", "min_messages": 3})
    assert upd.status_code == 200
    assert upd.json()["prefs"]["mode"] == "auto_apply"
    assert upd.json()["prefs"]["min_messages"] == 3

    rr = client.post("/api/curator/run", json={})
    assert rr.status_code == 200
    assert rr.json()["run"]["status"] == "done"


def test_publish_research_run_yapex_ob_writes_raw_reports_without_collision(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_wiki_py = Path.home() / ".gemini" / "config" / "skills" / "ob-wiki" / "scripts" / "wiki.py"
    if not real_wiki_py.is_file():
        pytest.skip("ob-wiki wiki.py not present")

    vault = tmp_path / "yapex_ob"
    vault.mkdir(parents=True)
    (vault / "index.md").write_text("# 首页\n", encoding="utf-8")
    (vault / "SCHEMA.md").write_text("# Schema\n", encoding="utf-8")
    (vault / "AGENTS.md").write_text("使用 ob-wiki skill 的 wiki.py 写入\n", encoding="utf-8")
    (vault / "log.md").write_text("# Log\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(vault), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(vault), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(vault), "config", "user.email", "test@ai-desk.local"], check=True)
    subprocess.run(["git", "-C", str(vault), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(vault), "commit", "-qm", "init"], check=True)

    arch_dir = tmp_path / "archive"
    for rid, sym, name in (
        ("SPGI_2026Q3__a", "SPGI", "标普全球"),
        ("MSFT_2026Q3__b", "MSFT", "微软"),
    ):
        rd = arch_dir / rid / "reports"
        rd.mkdir(parents=True)
        (arch_dir / rid / "run_manifest.json").write_text(
            json.dumps({"symbol": sym, "company_name": name, "period": "2026Q3", "l0_passed": True}, ensure_ascii=False),
            encoding="utf-8",
        )
        (rd / f"01_3r_{sym}.md").write_text(f"# {name} 3R\n护城河强。", encoding="utf-8")

    monkeypatch.setenv(
        "AI_DESK_WIKIS_JSON",
        json.dumps([{"id": "yapex_ob", "name": "yapex_ob", "root_path": str(vault), "log_page": "log.md"}]),
    )
    cfg = Settings(
        data_dir=tmp_path / "state",
        gemini_dock_archive_dir=arch_dir,
        ob_wiki_scripts_dir=real_wiki_py.parent,
        writeback_trigger_hooks=False,
    )
    client = TestClient(create_app(cfg))

    r1 = client.post("/api/research/runs/SPGI_2026Q3__a/publish", json={"wiki_id": "yapex_ob"})
    assert r1.status_code == 200, r1.text
    r2 = client.post("/api/research/runs/MSFT_2026Q3__b/publish", json={"wiki_id": "yapex_ob"})
    assert r2.status_code == 200, r2.text

    p1 = r1.json()["runs"][0]["target_paths"]
    p2 = r2.json()["runs"][0]["target_paths"]
    assert any(p.startswith("raw/reports/标普全球/") and p.endswith(".md") for p in p1), p1
    assert any(p.startswith("raw/reports/微软/") and p.endswith(".md") for p in p2), p2
    assert len(list((vault / "raw" / "reports").rglob("*.md"))) == 2
    assert not (vault / "research").exists()


@pytest.mark.asyncio
async def test_curator_llm_failure_does_not_mark_curated_and_sql_does_not_starve_old_threads(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import httpx

    wiki_root = tmp_path / "wiki"
    _init_git_wiki(wiki_root)
    monkeypatch.setenv(
        "AI_DESK_WIKIS_JSON",
        json.dumps([{"id": "test_wiki", "name": "Test Wiki", "root_path": str(wiki_root), "log_page": "wiki/log.md"}]),
    )
    cfg = Settings(data_dir=tmp_path / "state", writeback_trigger_hooks=False)
    store = DeskStore(cfg)
    inbox = InboxStore(cfg)
    idx = WikiIndexManager()
    store.save_curator_prefs({"mode": "auto_apply", "target_wiki_id": "test_wiki", "min_messages": 2})

    # Seed 1 older multi-turn deep thread + 35 newer 1-turn threads
    deep_tid = _seed_thread(
        store,
        "老的深度研究",
        "为什么 FICO 分数有极强定价权？",
        "因为银行监管模型深度嵌入了 FICO 评分，且它在房贷总成本中占比极低，提价弹性极低。" * 4,
        turns=2,
    )
    for i in range(35):
        _seed_thread(store, f"单轮-{i}", "问个短问题", "这是单轮回复。" * 10, turns=1)

    uncurated = store.list_uncurated_qa_threads(min_messages=2, limit=30)
    assert [t["id"] for t in uncurated] == [deep_tid]

    # Force writeback LLM profile to fail HTTP 500; curator must NOT auto-apply raw fallback or mark curated
    store.save_llm_config(
        profiles=[
            {
                "id": "broken-http",
                "name": "Broken",
                "protocol": "openai_compatible",
                "base_url": "http://127.0.0.1:1/v1",
                "model": "broken",
                "requires_api_key": False,
            }
        ],
        default_profile_id="broken-http",
        task_routes={"writeback": "broken-http"},
    )
    rec = await run_nightly_curation(cfg, store, inbox, idx, trigger="manual")
    assert rec["extracted_count"] == 0
    assert rec["items"][0]["action"] == "error"
    # Thread remains uncurated for retry
    still_pending = store.list_uncurated_qa_threads(min_messages=2, limit=30)
    assert [t["id"] for t in still_pending] == [deep_tid]
    assert inbox.list_recent(limit=10) == []
    assert not any((wiki_root / "wiki" / "research").glob("*.md"))
    _ = httpx
