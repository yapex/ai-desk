"""Tests for Knowledge OS v2.0 Phase 2: card projections, clusters, outlet score, RAG usage, promote notes, and cluster maturation."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from ai_desk.config import Settings
from ai_desk.db import DeskStore
from ai_desk.inbox_store import InboxStore
from ai_desk.server import create_app
from ai_desk.wiki_index import WikiIndexManager


def _init_phase2_wikis(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    yapex = tmp_path / "yapex_ob"
    buffett = tmp_path / "warren_buffett_wiki"
    for d in (
        "entities",
        "concepts",
        "research",
        "topics",
        "people",
        "industries",
        "raw/ideas/未分类",
        "raw/reports/腾讯控股",
        "_archive",
    ):
        (yapex / d).mkdir(parents=True, exist_ok=True)
    (yapex / "index.md").write_text("---\ntitle: Index\n---\n# Index\n", encoding="utf-8")
    (yapex / "SCHEMA.md").write_text("---\ntitle: Schema\n---\n# Schema\n", encoding="utf-8")
    (yapex / "log.md").write_text("---\ntitle: Log\n---\n# Log\n", encoding="utf-8")
    (yapex / "追踪台账.md").write_text("# 追踪台账\n", encoding="utf-8")
    (yapex / "定时任务台账.md").write_text("# 定时任务台账\n", encoding="utf-8")

    (yapex / "entities" / "腾讯控股.md").write_text(
        "---\ntitle: 腾讯控股\nupdated: 2026-12-20\ntype: entity\ntags: [company, hk-stock]\nsources: []\n---\n"
        "# 腾讯控股\n\n## ① 当前判定\n\n- 社交护城河稳固，新 AI 拖累阶段性扩大，买入区间合理。\n- 链向 [[护城河基础]]。\n",
        encoding="utf-8",
    )
    (yapex / "concepts" / "护城河基础.md").write_text(
        "---\ntitle: 护城河基础\nupdated: 2026-11-01\ntype: concept\ntags: [moat]\nsources: []\n---\n"
        "# 护城河基础\n\n## 定义\n\n结构性竞争壁垒护住超额回报。\n",
        encoding="utf-8",
    )
    (yapex / "raw" / "reports" / "腾讯控股" / "腾讯控股-3R分析.md").write_text(
        "# 腾讯控股 3R 分析\n长篇报告不应该进入卡片流。\n",
        encoding="utf-8",
    )
    (yapex / "_archive" / "旧页面.md").write_text("# 旧页面\n归档不应该出现。\n", encoding="utf-8")
    (yapex / "concepts" / "方法_归档_20261001.md").write_text("# 归档副本\n不应出现。\n", encoding="utf-8")

    # 3 unclassified sparks about 定价权与毛销差 (eligible for cluster_mature)
    for idx, (fname, body) in enumerate(
        [
            ("提价不丢量.md", "#books/定价权 #domain/商业\n真正的定价权是提价后销量不掉且毛销差扩张。"),
            ("毛销差剪刀差.md", "连续两年毛利率升而销售费用率降，说明品牌议价权稳固。"),
            ("提价周期复盘.md", "渠道库存高位强行提价只会压坏动销，属于伪定价权。"),
        ],
        start=1,
    ):
        (yapex / "raw" / "ideas" / "未分类" / fname).write_text(
            f"---\ntitle: 定价权笔记{idx}\nupdated: 2026-12-0{idx}\ntype: daily\ntags: [pricing]\n---\n{body}\n",
            encoding="utf-8",
        )

    # Only 2 sparks about 资本配置与回购 (MUST NOT trigger cluster_mature)
    for idx, fname in enumerate(["回购观察1.md", "回购观察2.md"], start=1):
        (yapex / "raw" / "ideas" / "未分类" / fname).write_text(
            f"---\ntitle: 回购笔记{idx}\nupdated: 2026-12-1{idx}\ntype: daily\ntags: [capex]\n---\n回购在低估值下显著增厚每股内在价值。\n",
            encoding="utf-8",
        )

    subprocess.run(["git", "-C", str(yapex), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(yapex), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(yapex), "config", "user.email", "test@ai-desk.local"], check=True)
    subprocess.run(["git", "-C", str(yapex), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(yapex), "commit", "-qm", "init"], check=True)

    (buffett / "wiki" / "concepts").mkdir(parents=True, exist_ok=True)
    (buffett / "index.md").write_text("# Buffett\n", encoding="utf-8")
    (buffett / "wiki" / "concepts" / "定价权.md").write_text(
        "---\ntitle: 定价权\ntype: concept\ntags: [定价权]\n---\n# 定价权\n\n评估生意的单一最重要决策就是定价权。\n",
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


def test_cards_projection_filters_noise_and_state_does_not_dirty_git(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg, yapex, _ = _init_phase2_wikis(tmp_path, monkeypatch)
    app = create_app(cfg)

    with TestClient(app) as client:
        r = client.get("/api/wiki/yapex_ob/cards", params={"include_linked": True})
        assert r.status_code == 200
        data = r.json()
        paths = {c["rel_path"] for c in data["cards"]}

        # Must exclude meta, archive, long reports
        assert "index.md" not in paths
        assert "log.md" not in paths
        assert "SCHEMA.md" not in paths
        assert "追踪台账.md" not in paths
        assert "定时任务台账.md" not in paths
        assert "_archive/旧页面.md" not in paths
        assert "concepts/方法_归档_20261001.md" not in paths
        assert "raw/reports/腾讯控股/腾讯控股-3R分析.md" not in paths

        # Must include core cards & linked Buffett card
        assert "entities/腾讯控股.md" in paths
        assert "concepts/护城河基础.md" in paths
        assert "raw/ideas/未分类/提价不丢量.md" in paths
        assert any(c["wiki_id"] == "warren_buffett_wiki" and c["rel_path"] == "wiki/concepts/定价权.md" for c in data["cards"])

        by_path = {(c["wiki_id"], c["rel_path"]): c for c in data["cards"]}
        t_card = by_path[("yapex_ob", "entities/腾讯控股.md")]
        assert t_card["kind"] == "entity_verdict"
        assert "社交护城河稳固" in t_card["summary"]

        p_card = by_path[("yapex_ob", "raw/ideas/未分类/提价不丢量.md")]
        assert p_card["kind"] == "unmined_spark"
        assert p_card["is_unclassified"] is True
        assert "#books/" not in p_card["summary"]
        assert "定价权" in p_card["summary"]

        # Verify cluster counts exist
        cluster_map = {cl["name"]: cl["count"] for cl in data["clusters"]}
        assert cluster_map.get("定价权与毛销差", 0) >= 3

        # Patch state (useful + manual use) and check outlet_score = 3*manual + 2*rag + backlinks
        r_st = client.patch(
            "/api/wiki/yapex_ob/cards/state",
            json={
                "rel_path": "concepts/护城河基础.md",
                "verdict": "useful",
                "increment_manual_use": True,
                "used_target": "腾讯控股",
            },
        )
        assert r_st.status_code == 200
        assert r_st.json()["state"]["manual_use_count"] == 1
        assert "腾讯控股" in r_st.json()["state"]["used_targets"]

        r2 = client.get("/api/wiki/yapex_ob/cards", params={"kind": "concept", "include_linked": False})
        moat_card = r2.json()["cards"][0]
        assert moat_card["outlet_score"] >= 4  # 3*1 manual + >=1 backlink from 腾讯控股
        assert "腾讯控股" in moat_card["applicable_targets"]

        # Related cards lookup
        r_rel = client.get("/api/wiki/yapex_ob/cards/related", params={"rel_path": "entities/腾讯控股.md"})
        assert r_rel.status_code == 200
        assert any(it["rel_path"] == "concepts/护城河基础.md" for it in r_rel.json()["related"])

        # Add wiki card note and promote to inbox
        r_n = client.post(
            "/api/wiki/yapex_ob/cards/notes",
            json={"rel_path": "concepts/护城河基础.md", "note_kind": "append", "content": "补充：转换成本要看迁移风险。"},
        )
        assert r_n.status_code == 200
        r_p = client.post(
            "/api/wiki/yapex_ob/cards/promote-notes",
            json={"rel_path": "concepts/护城河基础.md"},
        )
        assert r_p.status_code == 200
        assert r_p.json()["doc"]["ingest_meta"]["origin_rel_path"] == "concepts/护城河基础.md"
        r_open = client.get("/api/wiki/yapex_ob/cards/notes", params={"rel_path": "concepts/护城河基础.md", "status": "open"})
        assert r_open.json()["notes"] == []

    # Git repo MUST remain completely clean
    git_status = subprocess.check_output(
        ["git", "-C", str(yapex), "status", "--porcelain"], text=True
    ).strip()
    assert git_status == ""


def test_qa_ask_increments_rag_hit_outlet_count(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg, _, _ = _init_phase2_wikis(tmp_path, monkeypatch)

    def llm_handler(_req: httpx.Request) -> httpx.Response:
        body = (
            'data: {"choices":[{"delta":{"content":"腾讯护城河稳固。"}}]}\n\n'
            "data: [DONE]\n\n"
        )
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body.encode("utf-8"))

    app = create_app(cfg, llm_transport=httpx.MockTransport(llm_handler))
    store: DeskStore = app.state.store

    with TestClient(app) as client:
        r_cfg = client.put(
            "/api/settings",
            json={
                "llm_profiles": [
                    {
                        "id": "mock-openai",
                        "name": "Mock",
                        "protocol": "openai_compatible",
                        "model": "gpt-test",
                        "base_url": "https://mock.local/v1",
                        "api_key": "sk-test",
                        "requires_api_key": True,
                    }
                ],
                "default_profile_id": "mock-openai",
                "task_routes": {"qa": "mock-openai", "overview": "mock-openai", "writeback": "mock-openai", "annotate": "mock-openai"},
            },
        )
        assert r_cfg.status_code == 200

        r = client.post(
            "/api/qa/ask",
            json={
                "scope_type": "wiki",
                "scope_id": "yapex_ob",
                "question": "护城河基础和腾讯控股有什么关系？",
                "mode": "qa",
                "include_current_page": False,
                "federated": False,
            },
        )
        assert r.status_code == 200
        _ = r.text

        st = store.get_knowledge_card_state("yapex_ob", "concepts/护城河基础.md")
        st_t = store.get_knowledge_card_state("yapex_ob", "entities/腾讯控股.md")
        assert (st and st["rag_hit_count"] >= 1) or (st_t and st_t["rag_hit_count"] >= 1)


@pytest.mark.asyncio
async def test_cluster_mature_triggers_at_3_and_skips_under_3_or_dismissed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ai_desk.loop_scheduler import LoopSchedulerManager

    cfg, _, _ = _init_phase2_wikis(tmp_path, monkeypatch)
    store = DeskStore(cfg)
    inbox = InboxStore(cfg)
    idx = WikiIndexManager()

    sched = LoopSchedulerManager(cfg, store, inbox, idx)
    run_ok = await sched.run_job("cluster_mature", trigger="manual")
    assert run_ok["status"] == "done"
    assert run_ok["created_count"] == 1
    mature_docs = inbox.list_recent(limit=10, channel="mature")
    assert len(mature_docs) == 1
    assert "定价权与毛销差" in mature_docs[0]["title"]
    assert mature_docs[0]["ingest_meta"]["page_type"] == "concept"
    assert mature_docs[0]["ingest_meta"]["intent"] in ("new_topic", "update_live")
    # Auto-triage must already be populated by loop scheduler
    assert mature_docs[0]["ingest_meta"].get("triage", {}).get("propositions")
    # Cluster with only 2 cards MUST NOT mature
    assert not any("资本配置与回购" in d["title"] for d in mature_docs)

    # Ingesting mature draft without overrides MUST land cleanly at concepts/定价权与毛销差.md (no [催熟] prefix)
    from ai_desk.inbox_ingest import execute_inbox_ingest

    executed = await execute_inbox_ingest(
        cfg,
        store,
        inbox,
        idx,
        doc_id=mature_docs[0]["doc_id"],
        wiki_id="yapex_ob",
        include_qa_notes=False,
    )
    target_paths = executed["run"]["target_paths"]
    assert "concepts/定价权与毛销差.md" in target_paths, f"Unexpected target_paths: {target_paths}"
    assert not any("[催熟]" in p for p in target_paths)

    # Negative control: dismiss 1 of the 3 定价权 sparks in a fresh inbox -> must NOT mature
    store.upsert_knowledge_card_state(
        wiki_id="yapex_ob",
        rel_path="raw/ideas/未分类/提价周期复盘.md",
        verdict="dismissed",
    )
    run_neg = await sched.run_job("cluster_mature", trigger="manual")
    assert run_neg["status"] == "done"
    assert run_neg["created_count"] == 0
