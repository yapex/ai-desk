"""Tests for Phase F2: page cross-wiki links, writeback normalization, filing & inbox federated QA."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from wiki_desk.config import Settings
from wiki_desk.server import create_app
from wiki_desk.writeback import generate_writeback_draft, normalize_markdown_external_refs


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


def _seed_f2_env(tmp_path: Path, monkeypatch) -> tuple[Path, Path, Path, Path, Path]:
    primary = tmp_path / "primary_wiki"
    (primary / "entities").mkdir(parents=True)
    (primary / "research").mkdir(parents=True)
    (primary / "index.md").write_text("# 主库首页\n[[entities/苹果]]\n[[entities/腾讯控股]]\n", encoding="utf-8")
    (primary / "SCHEMA.md").write_text("# 主库 SCHEMA\n活页简洁。\n", encoding="utf-8")
    (primary / "entities" / "苹果.md").write_text(
        "---\ntitle: 苹果（AAPL）\ntype: entity\ntags: [company]\n---\n"
        "# 苹果\nFY26Q3 主库关注毛利率拐点与服务增速放缓。\n",
        encoding="utf-8",
    )
    (primary / "entities" / "腾讯控股.md").write_text(
        "---\ntitle: 腾讯控股\ntype: entity\ntags: [company]\n---\n"
        "# 腾讯控股\n微信社交生态稳固，资本开支提升。\n",
        encoding="utf-8",
    )

    ref = tmp_path / "ref_wiki"
    (ref / "wiki" / "companies").mkdir(parents=True)
    (ref / "wiki" / "research").mkdir(parents=True)
    (ref / "index.md").write_text("# 巴菲特参考库\n", encoding="utf-8")
    (ref / "wiki" / "companies" / "苹果.md").write_text(
        "---\ntitle: 苹果\ntype: company\n---\n"
        "# 苹果\n巴菲特将其视为消费品生态而非科技股。\n",
        encoding="utf-8",
    )
    (ref / "wiki" / "research" / "苹果建减仓复盘.md").write_text(
        "---\ntitle: 苹果建减仓复盘\ntype: research\n---\n"
        "# 苹果建减仓复盘\n2016Q1 建仓 [[苹果]]，2024 年因高估值与税率大幅减仓。\n",
        encoding="utf-8",
    )

    other = tmp_path / "other_wiki"
    (other / "notes").mkdir(parents=True)
    (other / "index.md").write_text("# 第三库\n", encoding="utf-8")
    (other / "notes" / "苹果笔记.md").write_text(
        "---\ntitle: 苹果\ntype: note\n---\n"
        "# 苹果\n未挂载库的同名笔记，不应误匹配。\n",
        encoding="utf-8",
    )
    (other / "notes" / "显式引用页.md").write_text(
        "---\ntitle: 显式引用页\ntype: note\n---\n"
        "# 显式引用页\n这里显式引用了 [[wiki:primary/entities/苹果.md|苹果主库判定]]。\n",
        encoding="utf-8",
    )

    ir_dir = tmp_path / "ir_materials"
    (ir_dir / "usAAPL").mkdir(parents=True)
    (ir_dir / "usAAPL" / "2026_10K.md").write_text(
        "# Apple Inc. FY2026 10-K\nServices revenue grew steadily with 75% gross margin and strong buybacks.\n",
        encoding="utf-8",
    )

    data_dir = tmp_path / "state"
    monkeypatch.setenv("WIKI_DESK_DATA_DIR", str(data_dir))
    monkeypatch.setenv("WIKI_DESK_IR_MATERIALS_DIR", str(ir_dir))
    monkeypatch.setenv(
        "WIKI_DESK_WIKIS_JSON",
        json.dumps(
            [
                {"id": "primary", "name": "主投研库", "root_path": str(primary)},
                {"id": "buffett_ref", "name": "巴菲特参考库", "root_path": str(ref)},
                {"id": "other_wiki", "name": "未挂载第三库", "root_path": str(other)},
            ]
        ),
    )
    return primary, ref, other, ir_dir, data_dir


def test_page_cross_wiki_links_explicit_same_entity_and_related_research(tmp_path: Path, monkeypatch) -> None:
    _, _, _, ir_dir, data_dir = _seed_f2_env(tmp_path, monkeypatch)
    app = create_app(Settings(data_dir=data_dir, ir_materials_dir=ir_dir))
    client = TestClient(app)

    assert (
        client.patch("/api/wikis/primary", json={"linked_wiki_ids": ["buffett_ref"]}).status_code
        == 200
    )

    r_apple = client.get("/api/wikis/primary/page", params={"path": "entities/苹果.md"})
    assert r_apple.status_code == 200
    links = r_apple.json()["cross_wiki_links"]
    keys = {(item["wiki_id"], item["rel_path"], item["match_kind"]) for item in links}
    assert ("other_wiki", "notes/显式引用页.md", "explicit_backlink") in keys
    assert ("buffett_ref", "wiki/companies/苹果.md", "same_entity") in keys
    assert ("buffett_ref", "wiki/research/苹果建减仓复盘.md", "related_research") in keys
    assert not any(
        item["wiki_id"] == "other_wiki" and item["rel_path"] == "notes/苹果笔记.md"
        for item in links
    )

    r_tencent = client.get("/api/wikis/primary/page", params={"path": "entities/腾讯控股.md"})
    assert r_tencent.status_code == 200
    assert r_tencent.json()["cross_wiki_links"] == []


@pytest.mark.asyncio
async def test_writeback_draft_and_apply_cross_wiki_link_normalization(tmp_path: Path, monkeypatch) -> None:
    primary, ref, _, ir_dir, data_dir = _seed_f2_env(tmp_path, monkeypatch)
    captured: list[str] = []

    async def fake_gd_ask(**kwargs: Any) -> dict[str, Any]:
        captured.append(str(kwargs.get("prompt") or ""))
        return {
            "reply": json.dumps(
                {
                    "title": "跨库测试沉淀",
                    "intent": "new_topic",
                    "page_type": "research",
                    "category": "对话产出",
                    "company": "苹果",
                    "target_name": "跨库测试沉淀",
                    "tags": ["methodology"],
                    "sources": ["会话:wiki-desk"],
                    "summary": "跨库引用规约测试",
                    "markdown": "对比 [[wiki:primary/entities/苹果.md|苹果主库]] 与 [[wiki:buffett_ref/wiki/companies/苹果.md|苹果案例]]。",
                },
                ensure_ascii=False,
            )
        }

    settings = Settings(data_dir=data_dir, ir_materials_dir=ir_dir)
    app = create_app(settings, gemini_dock_ask_fn=fake_gd_ask)
    store = app.state.store
    index_mgr = app.state.index_mgr
    store.upsert_wiki(
        wiki_id="primary",
        name="主投研库",
        root_path=str(primary),
        linked_wiki_ids=["buffett_ref"],
    )

    # Unit check on self-wiki normalization
    cleaned_primary = normalize_markdown_external_refs(
        "看 [[wiki:primary/entities/苹果.md|苹果]] 和 [[wiki:buffett_ref/wiki/companies/苹果.md|案例]]",
        current_root=primary,
        current_wiki_id="primary",
    )
    assert "[[entities/苹果.md|苹果]]" in cleaned_primary
    assert "[[wiki:buffett_ref/wiki/companies/苹果.md|案例]]" in cleaned_primary

    cleaned_ref = normalize_markdown_external_refs(
        "看 [[wiki:primary/entities/苹果.md|苹果]] 和 [[wiki:buffett_ref/wiki/companies/苹果.md|案例]]",
        current_root=ref,
        current_wiki_id="buffett_ref",
    )
    assert "[[wiki:primary/entities/苹果.md|苹果]]" in cleaned_ref
    assert "[[wiki/companies/苹果.md|案例]]" in cleaned_ref

    # Create a thread scoped to primary with both primary & cross_wiki citations
    th = store.create_qa_thread(
        scope_type="wiki",
        scope_id="primary",
        page_path="entities/苹果.md",
        title="苹果跨库对比",
    )
    store.append_qa_message(thread_id=th["id"], role="user", content="对比两库苹果判断")
    store.append_qa_message(
        thread_id=th["id"],
        role="assistant",
        content="主库看毛利率，参考库看消费品生态。",
        citations=[
            {"rel_path": "entities/苹果.md", "title": "苹果", "snippet": "主库判定"},
            {
                "kind": "cross_wiki",
                "wiki_id": "buffett_ref",
                "wiki_name": "巴菲特参考库",
                "rel_path": "wiki/companies/苹果.md",
                "title": "苹果",
                "snippet": "巴菲特案例",
            },
        ],
    )

    # Draft into primary -> cross_wiki stays [[wiki:buffett_ref/...]], self link normalized
    captured.clear()
    res_primary = await generate_writeback_draft(
        settings,
        store,
        index_mgr,
        wiki_id="primary",
        intent="new_topic",
        thread_id=th["id"],
        profile_id="builtin-gemini-dock",
        gemini_dock_ask_fn=fake_gd_ask,
    )
    assert "[[wiki:buffett_ref/wiki/companies/苹果.md|苹果]]" in captured[0]
    assert "[[entities/苹果.md|苹果主库]]" in res_primary["draft"]["markdown"]
    assert "[[wiki:buffett_ref/wiki/companies/苹果.md|苹果案例]]" in res_primary["draft"]["markdown"]

    # Draft into buffett_ref -> primary citation becomes [[wiki:primary/...]], buffett_ref becomes local
    captured.clear()
    res_ref = await generate_writeback_draft(
        settings,
        store,
        index_mgr,
        wiki_id="buffett_ref",
        intent="new_topic",
        thread_id=th["id"],
        profile_id="builtin-gemini-dock",
        gemini_dock_ask_fn=fake_gd_ask,
    )
    assert "[[wiki:primary/entities/苹果.md|苹果]]" in captured[0]
    assert "[[wiki/companies/苹果.md|苹果]]" in captured[0]
    assert "[[wiki:primary/entities/苹果.md|苹果主库]]" in res_ref["draft"]["markdown"]
    assert "[[wiki/companies/苹果.md|苹果案例]]" in res_ref["draft"]["markdown"]


def test_filing_qa_federated_on_and_off(tmp_path: Path, monkeypatch) -> None:
    _, _, _, ir_dir, data_dir = _seed_f2_env(tmp_path, monkeypatch)
    captured: list[dict[str, str]] = []

    async def fake_gd_ask(**kwargs: Any) -> dict[str, Any]:
        captured.append(
            {
                "system_instruction": str(kwargs.get("system_instruction") or ""),
                "prompt": str(kwargs.get("prompt") or ""),
            }
        )
        return {"reply": "财报对账回复。"}

    app = create_app(
        Settings(data_dir=data_dir, ir_materials_dir=ir_dir),
        gemini_dock_ask_fn=fake_gd_ask,
    )
    client = TestClient(app)
    assert (
        client.patch("/api/wikis/primary", json={"linked_wiki_ids": ["buffett_ref"]}).status_code
        == 200
    )

    # Federated ON
    captured.clear()
    on_r = client.post(
        "/api/qa/ask",
        json={
            "scope_type": "filing",
            "scope_id": "primary",
            "filing_path": "usAAPL/2026_10K.md",
            "entity_path": "entities/苹果.md",
            "question": "巴菲特怎么看待苹果的回购与服务毛利率",
            "profile_id": "builtin-gemini-dock",
            "mode": "qa",
            "federated": True,
        },
    )
    assert on_r.status_code == 200
    on_done = next(data for ev, data in _parse_sse(on_r.text) if ev == "done")
    assert "[[wiki:buffett_ref/" in captured[0]["system_instruction"]
    assert "【挂载参考库对照片段" in captured[0]["prompt"]
    asst_on = next(
        m for m in client.get(f"/api/qa/threads/{on_done['thread_id']}").json()["messages"] if m["role"] == "assistant"
    )
    assert any(c.get("kind") == "cross_wiki" and c.get("wiki_id") == "buffett_ref" for c in asst_on["citations"])
    assert asst_on["meta"]["federated_wikis"] == [{"id": "buffett_ref", "name": "巴菲特参考库"}]

    # Federated OFF
    captured.clear()
    off_r = client.post(
        "/api/qa/ask",
        json={
            "scope_type": "filing",
            "scope_id": "primary",
            "filing_path": "usAAPL/2026_10K.md",
            "entity_path": "entities/苹果.md",
            "question": "核对苹果 FY2026 服务毛利率",
            "profile_id": "builtin-gemini-dock",
            "mode": "qa",
            "federated": False,
        },
    )
    assert off_r.status_code == 200
    off_done = next(data for ev, data in _parse_sse(off_r.text) if ev == "done")
    assert "【挂载参考库对照片段" not in captured[0]["prompt"]
    asst_off = next(
        m for m in client.get(f"/api/qa/threads/{off_done['thread_id']}").json()["messages"] if m["role"] == "assistant"
    )
    assert not any(c.get("kind") == "cross_wiki" for c in asst_off["citations"])
    assert "federated_wikis" not in (asst_off.get("meta") or {})


def test_inbox_qa_federated_on_and_off(tmp_path: Path, monkeypatch) -> None:
    _, _, _, ir_dir, data_dir = _seed_f2_env(tmp_path, monkeypatch)
    captured: list[dict[str, str]] = []

    async def fake_gd_ask(**kwargs: Any) -> dict[str, Any]:
        captured.append(
            {
                "system_instruction": str(kwargs.get("system_instruction") or ""),
                "prompt": str(kwargs.get("prompt") or ""),
            }
        )
        return {"reply": "收件箱对账回复。"}

    app = create_app(
        Settings(data_dir=data_dir, ir_materials_dir=ir_dir),
        gemini_dock_ask_fn=fake_gd_ask,
    )
    client = TestClient(app)
    assert (
        client.patch("/api/wikis/primary", json={"linked_wiki_ids": ["buffett_ref"]}).status_code
        == 200
    )

    doc_r = client.post(
        "/api/docs",
        json={
            "title": "巴菲特买入苹果复盘",
            "format": "markdown",
            "content": "# 巴菲特买入苹果复盘\n苹果是高粘性消费生态，2016Q1 开始建仓，2024 年减仓。\n",
        },
    )
    assert doc_r.status_code in (200, 201)
    doc_id = doc_r.json()["doc_id"]

    # Federated ON
    captured.clear()
    on_r = client.post(
        "/api/qa/ask",
        json={
            "scope_type": "inbox",
            "scope_id": doc_id,
            "wiki_id": "primary",
            "question": "对照主库与巴菲特库核实这篇文章",
            "profile_id": "builtin-gemini-dock",
            "mode": "qa",
            "federated": True,
        },
    )
    assert on_r.status_code == 200
    on_done = next(data for ev, data in _parse_sse(on_r.text) if ev == "done")
    assert "[[wiki:buffett_ref/" in captured[0]["system_instruction"]
    assert "【挂载参考库对照片段" in captured[0]["prompt"]
    assert "主投研库" in captured[0]["prompt"]
    asst_on = next(
        m for m in client.get(f"/api/qa/threads/{on_done['thread_id']}").json()["messages"] if m["role"] == "assistant"
    )
    assert any(c.get("kind") == "cross_wiki" and c.get("wiki_id") == "buffett_ref" for c in asst_on["citations"])
    assert asst_on["meta"]["federated_wikis"] == [{"id": "buffett_ref", "name": "巴菲特参考库"}]

    # Federated OFF
    captured.clear()
    off_r = client.post(
        "/api/qa/ask",
        json={
            "scope_type": "inbox",
            "scope_id": doc_id,
            "wiki_id": "primary",
            "question": "对照主库核实这篇文章",
            "profile_id": "builtin-gemini-dock",
            "mode": "qa",
            "federated": False,
        },
    )
    assert off_r.status_code == 200
    off_done = next(data for ev, data in _parse_sse(off_r.text) if ev == "done")
    assert "【挂载参考库对照片段" not in captured[0]["prompt"]
    asst_off = next(
        m for m in client.get(f"/api/qa/threads/{off_done['thread_id']}").json()["messages"] if m["role"] == "assistant"
    )
    assert not any(c.get("kind") == "cross_wiki" for c in asst_off["citations"])
    assert "federated_wikis" not in (asst_off.get("meta") or {})
