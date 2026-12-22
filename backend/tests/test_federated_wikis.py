"""Tests for Phase F1 multi-wiki federation: migration, CRUD sanitization, search, and RAG Q&A."""

from __future__ import annotations

import json
import shutil
import sqlite3
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from wiki_desk.config import Settings
from wiki_desk.db import DeskStore, SCHEMA_SQL
from wiki_desk.migrations import apply_schema_migrations
from wiki_desk.server import create_app


def _parse_sse(raw_text: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    for frame in raw_text.split("\n\n"):
        if not frame.strip():
            continue
        ev_name = "message"
        data_lines: list[str] = []
        for ln in frame.splitlines():
            if ln.startswith("event:"):
                ev_name = ln[6:].strip()
            elif ln.startswith("data:"):
                data_lines.append(ln[5:].strip())
        if data_lines:
            events.append((ev_name, json.loads("\n".join(data_lines))))
    return events


def _seed_two_wikis(tmp_path: Path, monkeypatch) -> tuple[Path, Path, Path]:
    primary = tmp_path / "primary_wiki"
    (primary / "entities").mkdir(parents=True)
    (primary / "research").mkdir(parents=True)
    (primary / "index.md").write_text("# 主库首页\n[[entities/苹果]]\n", encoding="utf-8")
    (primary / "SCHEMA.md").write_text("# 主库 SCHEMA\n活页保持精简。\n", encoding="utf-8")
    (primary / "entities" / "苹果.md").write_text(
        "---\ntitle: 苹果\ntype: entity\ntags: [company]\n---\n"
        "# 苹果（主库判定）\nFY26Q3 主库关注毛利率拐点与服务增速放缓风险。\n",
        encoding="utf-8",
    )
    (primary / "research" / "苹果估值追踪.md").write_text(
        "---\ntitle: 苹果估值追踪\ntype: research\n---\n"
        "# 苹果估值追踪\n主库独立计算的苹果买入区间与回购效率。\n",
        encoding="utf-8",
    )

    ref = tmp_path / "ref_wiki"
    (ref / "wiki" / "companies").mkdir(parents=True)
    (ref / "wiki" / "research").mkdir(parents=True)
    (ref / "index.md").write_text("# 巴菲特参考库\n", encoding="utf-8")
    (ref / "wiki" / "companies" / "苹果.md").write_text(
        "---\ntitle: 苹果（巴菲特案例）\ntype: company\n---\n"
        "# 苹果（巴菲特案例）\n巴菲特将苹果视为高粘性消费品生态而非科技股。\n",
        encoding="utf-8",
    )
    (ref / "wiki" / "research" / "苹果建减仓复盘.md").write_text(
        "---\ntitle: 苹果建减仓复盘\ntype: research\n---\n"
        "# 苹果建减仓复盘\n2016Q1 建仓苹果，2024 年因高估值与税率大幅减仓。\n",
        encoding="utf-8",
    )
    (ref / "wiki" / "research" / "苹果股东信摘录.md").write_text(
        "---\ntitle: 苹果股东信摘录\ntype: research\n---\n"
        "# 苹果股东信摘录\n苹果回购提升每股内在价值。\n",
        encoding="utf-8",
    )

    data_dir = tmp_path / "state"
    monkeypatch.setenv("WIKI_DESK_DATA_DIR", str(data_dir))
    monkeypatch.setenv(
        "WIKI_DESK_WIKIS_JSON",
        json.dumps(
            [
                {"id": "primary", "name": "主投研库", "root_path": str(primary)},
                {"id": "buffett_ref", "name": "巴菲特参考库", "root_path": str(ref)},
            ]
        ),
    )
    return primary, ref, data_dir


def test_migration_v6_adds_linked_wiki_ids_and_autolinks_yapex_buffett(tmp_path: Path) -> None:
    data_dir = tmp_path / "state"
    data_dir.mkdir(parents=True)
    db_path = data_dir / "wiki_desk.sqlite"

    # Build a legacy schema stopped at migration 5 (no linked_wiki_ids_json column).
    con = sqlite3.connect(str(db_path))
    try:
        con.executescript(
            """
            CREATE TABLE wiki_profiles (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                root_path TEXT NOT NULL,
                entry_page TEXT NOT NULL DEFAULT 'index.md',
                schema_page TEXT NOT NULL DEFAULT 'SCHEMA.md',
                agents_page TEXT NOT NULL DEFAULT '',
                log_page TEXT NOT NULL DEFAULT 'log.md',
                pinned_pages_json TEXT NOT NULL DEFAULT '[]',
                include_top_json TEXT NOT NULL DEFAULT '[]',
                sort_order INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE settings_kv (
                key TEXT PRIMARY KEY,
                value_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE schema_migrations (
                version INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                applied_at TEXT NOT NULL
            );
            """
        )
        for ver in range(1, 6):
            con.execute(
                "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
                (ver, f"legacy_v{ver}", "2026-12-20T00:00:00Z"),
            )
        yapex_dir = tmp_path / "yapex_ob"
        wb_dir = tmp_path / "warren_buffett_wiki"
        yapex_dir.mkdir()
        wb_dir.mkdir()
        con.execute(
            """
            INSERT INTO wiki_profiles (
                id, name, root_path, sort_order, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            ("yapex_ob", "Yapex OB", str(yapex_dir), 0, "2026-12-20T00:00:00Z", "2026-12-20T00:00:00Z"),
        )
        con.execute(
            """
            INSERT INTO wiki_profiles (
                id, name, root_path, sort_order, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                "warren_buffett_wiki",
                "Buffett Wiki",
                str(wb_dir),
                1,
                "2026-12-20T00:00:00Z",
                "2026-12-20T00:00:00Z",
            ),
        )
        con.execute(
            "INSERT INTO settings_kv (key, value_json, updated_at) VALUES ('wikis_seeded', 'true', '2026-12-20T00:00:00Z')"
        )
        con.commit()
    finally:
        con.close()

    store = DeskStore(Settings(data_dir=data_dir))
    assert store.get_wiki("yapex_ob")["linked_wiki_ids"] == ["warren_buffett_wiki"]
    assert store.get_wiki("warren_buffett_wiki")["linked_wiki_ids"] == []

    # User clears the link explicitly; re-initializing DeskStore must not re-enable it.
    store.upsert_wiki(
        wiki_id="yapex_ob",
        name="Yapex OB",
        root_path=str(tmp_path / "yapex_ob"),
        linked_wiki_ids=[],
    )
    store2 = DeskStore(Settings(data_dir=data_dir))
    assert store2.get_wiki("yapex_ob")["linked_wiki_ids"] == []
    # Also confirm fresh SCHEMA_SQL already includes linked_wiki_ids_json.
    assert "linked_wiki_ids_json" in SCHEMA_SQL
    assert callable(apply_schema_migrations)


def test_wiki_crud_linked_wiki_ids_sanitization_and_delete_cleanup(tmp_path: Path, monkeypatch) -> None:
    _, _, data_dir = _seed_two_wikis(tmp_path, monkeypatch)
    app = create_app(Settings(data_dir=data_dir))
    client = TestClient(app)

    patch_r = client.patch(
        "/api/wikis/primary",
        json={"linked_wiki_ids": ["primary", "buffett_ref", "buffett_ref", "nonexistent_wiki"]},
    )
    assert patch_r.status_code == 200
    assert patch_r.json()["linked_wiki_ids"] == ["buffett_ref"]

    del_r = client.delete("/api/wikis/buffett_ref")
    assert del_r.status_code == 200

    list_r = client.get("/api/wikis")
    assert list_r.status_code == 200
    primary_row = next(w for w in list_r.json()["wikis"] if w["id"] == "primary")
    assert primary_row["linked_wiki_ids"] == []


def test_search_federated_off_vs_on_and_limit(tmp_path: Path, monkeypatch) -> None:
    _, _, data_dir = _seed_two_wikis(tmp_path, monkeypatch)
    app = create_app(Settings(data_dir=data_dir))
    client = TestClient(app)

    assert (
        client.patch("/api/wikis/primary", json={"linked_wiki_ids": ["buffett_ref"]}).status_code
        == 200
    )

    default_r = client.get("/api/wikis/primary/search", params={"q": "苹果"})
    assert default_r.status_code == 200
    default_body = default_r.json()
    assert default_body["federated_results"] == []
    assert all(not h["rel_path"].startswith("wiki/") for h in default_body["page_hits"])

    off_r = client.get("/api/wikis/primary/search", params={"q": "苹果", "federated": "false"})
    assert off_r.status_code == 200
    assert off_r.json()["federated_results"] == []

    on_r = client.get(
        "/api/wikis/primary/search",
        params={"q": "苹果", "federated": "true", "linked_limit": 2},
    )
    assert on_r.status_code == 200
    on_body = on_r.json()
    assert len(on_body["page_hits"]) >= 1
    assert all(not h["rel_path"].startswith("wiki/") for h in on_body["page_hits"])
    fed = on_body["federated_results"]
    assert len(fed) == 1
    grp = fed[0]
    assert grp["wiki_id"] == "buffett_ref"
    assert grp["wiki_name"] == "巴菲特参考库"
    assert grp["engine"] in ("lexical", "zg")
    assert isinstance(grp["elapsed_ms"], int)
    assert 1 <= len(grp["page_hits"]) <= 2
    assert 1 <= len(grp["content_hits"]) <= 2


def test_search_federated_tolerates_missing_ref_dir(tmp_path: Path, monkeypatch) -> None:
    _, ref_dir, data_dir = _seed_two_wikis(tmp_path, monkeypatch)
    app = create_app(Settings(data_dir=data_dir))
    client = TestClient(app)

    assert (
        client.patch("/api/wikis/primary", json={"linked_wiki_ids": ["buffett_ref"]}).status_code
        == 200
    )
    shutil.rmtree(ref_dir)

    resp = client.get("/api/wikis/primary/search", params={"q": "苹果", "federated": "true"})
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["page_hits"]) >= 1
    assert body["federated_results"] == []


def test_qa_ask_federated_overview_and_qa_prompt_and_citations(tmp_path: Path, monkeypatch) -> None:
    _, _, data_dir = _seed_two_wikis(tmp_path, monkeypatch)
    captured: list[dict[str, str]] = []

    async def fake_gd_ask(**kwargs: Any) -> dict[str, Any]:
        captured.append(
            {
                "system_instruction": str(kwargs.get("system_instruction") or ""),
                "prompt": str(kwargs.get("prompt") or ""),
            }
        )
        return {"reply": "测试回复：已区分主库与参考库。", "conv_id": "conv-fed"}

    app = create_app(Settings(data_dir=data_dir), gemini_dock_ask_fn=fake_gd_ask)
    client = TestClient(app)
    assert (
        client.patch("/api/wikis/primary", json={"linked_wiki_ids": ["buffett_ref"]}).status_code
        == 200
    )

    for mode in ("overview", "qa"):
        captured.clear()
        r = client.post(
            "/api/qa/ask",
            json={
                "scope_type": "wiki",
                "scope_id": "primary",
                "page_path": "entities/苹果.md",
                "question": "巴菲特怎么看待苹果的消费品生态和回购",
                "profile_id": "builtin-gemini-dock",
                "mode": mode,
                "federated": True,
            },
        )
        assert r.status_code == 200
        events = _parse_sse(r.text)
        done_ev = next(data for ev, data in events if ev == "done")
        tid = done_ev["thread_id"]

        assert len(captured) == 1
        sys_inst = captured[0]["system_instruction"]
        prompt = captured[0]["prompt"]
        assert "[[wiki:buffett_ref/" in sys_inst
        assert "主库" in sys_inst and "参照" in sys_inst
        assert "【挂载参考库对照片段" in prompt
        assert "[[wiki:buffett_ref/" in prompt

        th_r = client.get(f"/api/qa/threads/{tid}")
        assert th_r.status_code == 200
        asst = next(m for m in th_r.json()["messages"] if m["role"] == "assistant")
        cits = asst["citations"]
        assert any(c.get("kind") != "cross_wiki" for c in cits)
        cross_cits = [c for c in cits if c.get("kind") == "cross_wiki"]
        assert len(cross_cits) >= 1
        assert all(c["wiki_id"] == "buffett_ref" and c["wiki_name"] == "巴菲特参考库" for c in cross_cits)
        assert asst["meta"]["federated_wikis"] == [{"id": "buffett_ref", "name": "巴菲特参考库"}]

    # Federated off: prompt & citations must exclude reference wiki.
    captured.clear()
    off_r = client.post(
        "/api/qa/ask",
        json={
            "scope_type": "wiki",
            "scope_id": "primary",
            "page_path": "entities/苹果.md",
            "question": "苹果的估值与毛利率",
            "profile_id": "builtin-gemini-dock",
            "mode": "qa",
            "federated": False,
        },
    )
    assert off_r.status_code == 200
    off_done = next(data for ev, data in _parse_sse(off_r.text) if ev == "done")
    assert "【挂载参考库对照片段" not in captured[0]["prompt"]
    assert "buffett_ref" not in captured[0]["prompt"]
    off_th = client.get(f"/api/qa/threads/{off_done['thread_id']}").json()
    off_asst = next(m for m in off_th["messages"] if m["role"] == "assistant")
    assert not any(c.get("kind") == "cross_wiki" for c in off_asst["citations"])
    assert "federated_wikis" not in (off_asst.get("meta") or {})


def test_search_and_qa_federated_with_no_linked_wikis(tmp_path: Path, monkeypatch) -> None:
    _, _, data_dir = _seed_two_wikis(tmp_path, monkeypatch)

    async def fake_gd_ask(**kwargs: Any) -> dict[str, Any]:
        return {"reply": "仅主库回复。"}

    app = create_app(Settings(data_dir=data_dir), gemini_dock_ask_fn=fake_gd_ask)
    client = TestClient(app)

    s_r = client.get("/api/wikis/primary/search", params={"q": "苹果", "federated": "true"})
    assert s_r.status_code == 200
    assert s_r.json()["federated_results"] == []

    q_r = client.post(
        "/api/qa/ask",
        json={
            "scope_type": "wiki",
            "scope_id": "primary",
            "page_path": "entities/苹果.md",
            "question": "苹果毛利率",
            "profile_id": "builtin-gemini-dock",
            "mode": "qa",
            "federated": True,
        },
    )
    assert q_r.status_code == 200
    done = next(data for ev, data in _parse_sse(q_r.text) if ev == "done")
    asst = next(m for m in client.get(f"/api/qa/threads/{done['thread_id']}").json()["messages"] if m["role"] == "assistant")
    assert not any(c.get("kind") == "cross_wiki" for c in asst["citations"])
    assert "federated_wikis" not in (asst.get("meta") or {})
