"""Tests for Knowledge OS v2.0 Phase 3: question tank, counter-argument, conflict scan, radar, archive guardrails, and loop CLI."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ai_desk.cli_client import run_service_cli
from ai_desk.config import Settings
from ai_desk.db import DeskStore
from ai_desk.inbox_store import InboxStore
from ai_desk.server import create_app
from ai_desk.wiki_index import WikiIndexManager


def _init_phase3_wikis(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    yapex = tmp_path / "yapex_ob"
    buffett = tmp_path / "warren_buffett_wiki"
    for d in ("entities", "concepts", "research", "raw/ideas/未分类", "raw/daily/2026-09-01", "raw/reports"):
        (yapex / d).mkdir(parents=True, exist_ok=True)
    (yapex / "index.md").write_text("---\ntitle: Index\n---\n# Index\n", encoding="utf-8")
    (yapex / "SCHEMA.md").write_text("---\ntitle: Schema\n---\n# Schema\n", encoding="utf-8")
    (yapex / "log.md").write_text("---\ntitle: Log\n---\n# Log\n", encoding="utf-8")

    (yapex / "entities" / "腾讯控股.md").write_text(
        "---\ntitle: 腾讯控股\nupdated: 2026-12-20\ntype: entity\ntags: [company]\nsources: []\n---\n"
        "# 腾讯控股\n\n## ① 当前判定\n\n- 社交护城河稳固，本土游戏保持增长，微信月活稳定。\n"
        "- 未答之问：新 AI 产品亏损何时收窄？\n"
        "- 待查：2027 年资本开支指引是否低于 2000 亿？\n",
        encoding="utf-8",
    )
    (yapex / "research" / "腾讯资本开支.md").write_text(
        "---\ntitle: 腾讯资本开支\nupdated: 2026-12-21\ntype: research\ntags: [capex]\nsources: []\n---\n"
        "# 腾讯资本开支\n\nCONFLICT: 管理层 Q2 称一次性 lump sum vs Q3 称围绕峰值波动。\n",
        encoding="utf-8",
    )
    (yapex / "raw" / "ideas" / "未分类" / "腾讯AI风险反证.md").write_text(
        "---\ntitle: 腾讯AI风险反证\nupdated: 2026-12-25\ntype: daily\ntags: [moat]\nsources: []\n---\n"
        "# 腾讯AI风险反证\n\n新材料指出腾讯控股社交护城河面对 AI 入口存在下滑风险，微信月活增速下降且利润承压冲突旧判断。\n",
        encoding="utf-8",
    )
    (yapex / "raw" / "daily" / "2026-09-01" / "旧随手记.md").write_text(
        "---\ntitle: 旧随手记\nupdated: 2026-09-01\ntype: daily\ntags: []\nsources: []\n---\n"
        "# 旧随手记\n\n一条待清理的历史碎片。\n",
        encoding="utf-8",
    )

    subprocess.run(["git", "-C", str(yapex), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(yapex), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(yapex), "config", "user.email", "test@ai-desk.local"], check=True)
    subprocess.run(["git", "-C", str(yapex), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(yapex), "commit", "-qm", "init"], check=True)

    (buffett / "wiki" / "concepts").mkdir(parents=True, exist_ok=True)
    (buffett / "index.md").write_text("# Buffett\n", encoding="utf-8")
    (buffett / "wiki" / "concepts" / "资本配置.md").write_text(
        "---\ntitle: 资本配置\ntype: concept\ntags: [资本配置]\n---\n# 资本配置\n\n回购只有在低于内在价值时才创造价值。\n",
        encoding="utf-8",
    )

    monkeypatch.setenv(
        "AI_DESK_WIKIS_JSON",
        json.dumps(
            [
                {"id": "yapex_ob", "name": "投研主库", "root_path": str(yapex), "linked_wiki_ids": ["warren_buffett_wiki"]},
                {"id": "warren_buffett_wiki", "name": "巴菲特库", "root_path": str(buffett), "entry_page": "index.md"},
            ]
        ),
    )
    cfg = Settings(data_dir=tmp_path / "state", writeback_trigger_hooks=False)
    return cfg, yapex, buffett


def test_questions_crud_auto_extract_and_counter_argument(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg, _, _ = _init_phase3_wikis(tmp_path, monkeypatch)
    app = create_app(cfg)

    with TestClient(app) as client:
        # Manual create / list / patch
        r_c = client.post(
            "/api/loop/questions",
            json={"title": "提价权在存量博弈期是否减弱？", "company": "贵州茅台", "topic_cluster": "定价权与毛销差"},
        )
        assert r_c.status_code == 200
        qid = r_c.json()["question"]["id"]

        r_p = client.patch(f"/api/loop/questions/{qid}", json={"status": "answered", "answer_note": "看批价与动销"})
        assert r_p.status_code == 200
        assert r_p.json()["question"]["status"] == "answered"

        # Auto-extract from wiki entities/ & research/ (deduplicated)
        r_ex1 = client.post("/api/loop/questions/extract", json={"wiki_id": "yapex_ob"})
        assert r_ex1.status_code == 200
        assert r_ex1.json()["created_count"] >= 2
        r_ex2 = client.post("/api/loop/questions/extract", json={"wiki_id": "yapex_ob"})
        assert r_ex2.json()["created_count"] == 0

        r_list = client.get("/api/loop/questions", params={"status": "open"})
        assert r_list.status_code == 200
        titles = " ".join(q["title"] for q in r_list.json()["questions"])
        assert "新 AI 产品亏损" in titles or "CONFLICT" in titles or "资本开支" in titles

        # Counter-argument endpoint
        r_cnt = client.post(
            "/api/loop/counter",
            json={
                "scope_type": "wiki",
                "wiki_id": "yapex_ob",
                "target_id": "entities/腾讯控股.md",
                "quote": "社交护城河稳固",
            },
        )
        assert r_cnt.status_code == 200
        cnt_body = r_cnt.json()
        assert cnt_body["note"]["note_kind"] == "counter"
        assert "反面判例" in cnt_body["note"]["content"]
        assert "失效边界" in cnt_body["note"]["content"]
        assert cnt_body["suggested_question"]


@pytest.mark.asyncio
async def test_conflict_scan_radar_and_archive_spark_guardrails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ai_desk.loop_scheduler import LoopSchedulerManager

    cfg, yapex, _ = _init_phase3_wikis(tmp_path, monkeypatch)
    app = create_app(cfg)
    store: DeskStore = app.state.store
    inbox: InboxStore = app.state.inbox
    idx: WikiIndexManager = app.state.index_mgr

    sched = LoopSchedulerManager(cfg, store, inbox, idx)
    rec = await sched.run_job("conflict_scan", trigger="manual")
    assert rec["status"] == "done"
    assert rec["created_count"] >= 1
    conflict_docs = inbox.list_recent(limit=10, channel="conflict")
    assert len(conflict_docs) >= 1
    assert "冲突裁决" in conflict_docs[0]["title"]
    assert len(store.list_knowledge_questions(status="open")) >= 1

    with TestClient(app) as client:
        # Radar integration
        r_rad = client.get("/api/desk/radar")
        assert r_rad.status_code == 200
        kloop = r_rad.json().get("knowledge_loop")
        assert isinstance(kloop, dict)
        assert "open_questions" in kloop
        assert "daily_cards" in kloop
        assert "inbox_channel_counts" in kloop
        assert kloop["unclassified_spark_count"] >= 1

        # Negative controls on archive-spark: MUST REJECT non-spark paths and traversal
        for bad_path in ("entities/腾讯控股.md", "research/腾讯资本开支.md", "../escape.md", "index.md"):
            r_bad = client.post(
                "/api/wiki/yapex_ob/cards/archive-spark",
                json={"rel_path": bad_path},
            )
            assert r_bad.status_code in (400, 403), f"Expected reject for {bad_path}, got {r_bad.status_code}"
        assert (yapex / "entities" / "腾讯控股.md").is_file()

        # Positive archive-spark on raw/ideas/未分类/
        r_ok = client.post(
            "/api/wiki/yapex_ob/cards/archive-spark",
            json={"rel_path": "raw/ideas/未分类/腾讯AI风险反证.md"},
        )
        assert r_ok.status_code == 200
        archived_rel = r_ok.json()["archived_path"]
        assert archived_rel.startswith("_archive/raw_ideas/")
        assert not (yapex / "raw" / "ideas" / "未分类" / "腾讯AI风险反证.md").exists()
        assert (yapex / archived_rel).is_file()
        st = store.get_knowledge_card_state("yapex_ob", "raw/ideas/未分类/腾讯AI风险反证.md")
        assert st is not None and st["verdict"] == "dismissed"

        # CLI `ai-desk loop {status|run|questions}` contract via TestClient as http_client
        assert run_service_cli(["loop", "status", "--json"], http_client=client) == 0
        assert run_service_cli(["loop", "questions", "--json"], http_client=client) == 0
        assert run_service_cli(["loop", "run", "daily_sprout", "--json"], http_client=client) == 0
