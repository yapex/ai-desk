"""Tests for ask-ai-inline compatible Inbox endpoints (/api/docs, /d/{doc_id}, assets, retention)."""

from __future__ import annotations

import base64
import json
import subprocess
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from wiki_desk.config import Settings
from wiki_desk.server import create_app


def _make_client(tmp_path: Path, monkeypatch, *, retention: int = 50) -> TestClient:
    data_dir = tmp_path / "state"
    monkeypatch.setenv("WIKI_DESK_DATA_DIR", str(data_dir))
    monkeypatch.setenv("WIKI_DESK_WIKIS_JSON", "[]")
    settings = Settings(data_dir=data_dir, inbox_retention_limit=retention)
    app = create_app(settings)
    return TestClient(app)


def test_submit_markdown_idempotent_and_assets(tmp_path: Path, monkeypatch) -> None:
    client = _make_client(tmp_path, monkeypatch)

    png_b64 = base64.b64encode(b"\x89PNG\r\n\x1a\nDEMO").decode("ascii")
    r1 = client.post(
        "/api/docs",
        json={
            "content": "---\ntitle: 腾讯 3R 测试报告\n---\n# 腾讯 3R 测试报告\n\n![chart](assets/chart.png)\n",
            "format": "markdown",
            "source_key": "report://tx-3r",
            "source_hint": "raw/reports/tx-3r.md",
            "assets": {"assets/chart.png": f"data:image/png;base64,{png_b64}"},
        },
    )
    assert r1.status_code == 200
    d1 = r1.json()
    doc_id = d1["doc_id"]
    assert d1["title"] == "腾讯 3R 测试报告"
    assert d1["format"] == "markdown"
    assert d1["url_path"] == f"/d/{doc_id}"
    assert d1["raw_url"] == f"/d/{doc_id}/raw"

    # Idempotent update preserves doc_id
    r2 = client.post(
        "/api/docs",
        json={
            "content": "# 腾讯 3R 测试报告 v2\n更新内容。",
            "format": "markdown",
            "source_key": "report://tx-3r",
        },
    )
    assert r2.status_code == 200
    assert r2.json()["doc_id"] == doc_id
    assert r2.json()["title"] == "腾讯 3R 测试报告 v2"

    # Fetch detail with include_content & raw html
    detail = client.get(f"/api/docs/{doc_id}", params={"include_content": "true"})
    assert detail.status_code == 200
    assert "更新内容" in detail.json()["markdown_content"]

    raw_html = client.get(f"/d/{doc_id}/raw")
    assert raw_html.status_code == 200
    assert "更新内容" in raw_html.text

    # Re-submit with asset and check asset serving
    client.post(
        "/api/docs",
        json={
            "content": "# 图表报告",
            "source_key": "report://tx-3r",
            "assets": {"chart.png": png_b64},
        },
    )
    asset_resp = client.get(f"/d/{doc_id}/assets/chart.png")
    assert asset_resp.status_code == 200
    assert asset_resp.content.startswith(b"\x89PNG")


def test_inbox_security_and_retention(tmp_path: Path, monkeypatch) -> None:
    client = _make_client(tmp_path, monkeypatch, retention=2)

    # Blocked extension / traversal -> 403
    bad_ext = client.post(
        "/api/docs",
        json={
            "content": "# Test",
            "assets": {"evil.exe": base64.b64encode(b"MZ").decode("ascii")},
        },
    )
    assert bad_ext.status_code == 403

    bad_path = client.post(
        "/api/docs",
        json={
            "content": "# Test",
            "assets": {"../escape.png": base64.b64encode(b"PNG").decode("ascii")},
        },
    )
    assert bad_path.status_code == 403

    # Pinned doc survives retention overflow
    d_pin = client.post("/api/docs", json={"content": "# Pinned", "title": "Pinned"}).json()
    client.patch(f"/api/docs/{d_pin['doc_id']}", json={"pinned": True})

    d_old = client.post("/api/docs", json={"content": "# Old", "title": "Old"}).json()
    d_mid = client.post("/api/docs", json={"content": "# Mid", "title": "Mid"}).json()
    d_new = client.post("/api/docs", json={"content": "# New", "title": "New"}).json()

    listed = client.get("/api/docs").json()["documents"]
    listed_ids = {d["doc_id"] for d in listed}
    assert d_pin["doc_id"] in listed_ids
    assert d_mid["doc_id"] in listed_ids
    assert d_new["doc_id"] in listed_ids
    assert d_old["doc_id"] not in listed_ids


def _build_temp_git_wiki(root: Path) -> Path:
    (root / "entities").mkdir(parents=True)
    (root / "wiki" / "research").mkdir(parents=True)
    (root / "raw" / "other").mkdir(parents=True)
    (root / "index.md").write_text("# Index\n\n- [[腾讯控股]]\n", encoding="utf-8")
    (root / "wiki" / "log.md").write_text("# Log\n", encoding="utf-8")
    (root / "entities" / "腾讯控股.md").write_text(
        "---\ntitle: 腾讯控股\ncreated: 2026-08-30\nupdated: 2026-12-09\ntype: entity\ntags: [company]\nsources: []\n---\n\n# 腾讯控股\n\n核心判断：视频号广告高速增长，资本开支在峰值区间。\n",
        encoding="utf-8",
    )
    for args in (
        ["git", "-C", str(root), "init"],
        ["git", "-C", str(root), "config", "user.name", "Wiki Desk Test"],
        ["git", "-C", str(root), "config", "user.email", "test@wiki-desk.local"],
        ["git", "-C", str(root), "add", "."],
        ["git", "-C", str(root), "commit", "-m", "init inbox ingest test repo"],
    ):
        subprocess.run(args, check=True, capture_output=True, text=True)
    return root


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


def test_inbox_review_status_filter_and_patch(tmp_path: Path, monkeypatch) -> None:
    client = _make_client(tmp_path, monkeypatch)
    d1 = client.post("/api/docs", json={"content": "# 稿件一\n内容A", "title": "稿件一"}).json()
    d2 = client.post("/api/docs", json={"content": "# 稿件二\n内容B", "title": "稿件二"}).json()
    assert d1["review_status"] == "pending"
    assert d2["review_status"] == "pending"

    list_all = client.get("/api/docs").json()
    assert list_all["counts"] == {"all": 2, "pending": 2, "ingested": 0, "rejected": 0}

    p_rej = client.patch(f"/api/docs/{d1['doc_id']}", json={"review_status": "rejected"})
    assert p_rej.status_code == 200
    assert p_rej.json()["review_status"] == "rejected"

    list_pending = client.get("/api/docs", params={"status": "pending"}).json()
    assert len(list_pending["documents"]) == 1
    assert list_pending["documents"][0]["doc_id"] == d2["doc_id"]
    assert list_pending["counts"] == {"all": 2, "pending": 1, "ingested": 0, "rejected": 1}

    list_rej = client.get("/api/docs", params={"status": "rejected"}).json()
    assert len(list_rej["documents"]) == 1
    assert list_rej["documents"][0]["doc_id"] == d1["doc_id"]

    bad = client.patch(f"/api/docs/{d2['doc_id']}", json={"review_status": "bogus"})
    assert bad.status_code == 400


def test_inbox_ingest_draft_apply_and_revert_resets_status(tmp_path: Path, monkeypatch) -> None:
    wiki_root = _build_temp_git_wiki(tmp_path / "wiki")
    data_dir = tmp_path / "state"
    monkeypatch.setenv("WIKI_DESK_DATA_DIR", str(data_dir))
    monkeypatch.setenv(
        "WIKI_DESK_WIKIS_JSON",
        json.dumps([{"id": "w1", "name": "Temp Wiki", "root_path": str(wiki_root)}]),
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/chat/completions"):
            payload = {
                "title": "腾讯三季报精读",
                "intent": "raw",
                "page_type": "report",
                "category": "精读",
                "company": "腾讯控股",
                "target_name": "腾讯三季报精读",
                "tags": ["company"],
                "sources": ["收件箱:doc"],
                "summary": "收件箱精读入库快照",
                "markdown": "# 腾讯三季报精读\n\n印证 [[腾讯控股]] 广告增长判断。",
            }
            sse = (
                f"data: {json.dumps({'choices': [{'delta': {'content': json.dumps(payload, ensure_ascii=False)}}]}, ensure_ascii=False)}\n\n"
                "data: [DONE]\n\n"
            )
            return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
        return httpx.Response(404)

    app = create_app(
        Settings(data_dir=data_dir, writeback_trigger_hooks=False),
        llm_transport=httpx.MockTransport(handler),
    )
    client = TestClient(app)
    client.put(
        "/api/settings",
        json={"default_profile_id": "builtin-magpie", "task_routes": {"writeback": "builtin-magpie"}},
    )

    submitted = client.post(
        "/api/docs",
        json={
            "title": "腾讯三季报点评草稿",
            "content": "# 腾讯三季报点评草稿\n\n广告同比 +20%，游戏保持韧性。",
            "source_hint": "agent/post-task",
            "ingest_meta": {"suggested_wiki": "w1"},
        },
    ).json()
    doc_id = submitted["doc_id"]
    assert submitted["ingest_meta"] == {"suggested_wiki": "w1"}
    assert submitted["review_status"] == "pending"

    draft_resp = client.post(
        f"/api/docs/{doc_id}/ingest/draft",
        json={"wiki_id": "w1", "intent": "raw", "category": "精读"},
    )
    assert draft_resp.status_code == 200
    draft_data = draft_resp.json()
    assert draft_data["draft"]["title"] == "腾讯三季报精读"
    assert draft_data["draft"]["preview_rel_path"]

    apply_resp = client.post(
        f"/api/docs/{doc_id}/ingest/apply",
        json={
            "wiki_id": "w1",
            "intent": draft_data["draft"]["intent"],
            "title": draft_data["draft"]["title"],
            "markdown": draft_data["draft"]["markdown"],
            "page_type": draft_data["draft"]["page_type"],
            "category": draft_data["draft"]["category"],
            "tags": draft_data["draft"]["tags"],
            "sources": draft_data["draft"]["sources"],
        },
    )
    assert apply_resp.status_code == 200
    applied = apply_resp.json()
    run = applied["run"]
    doc_after = applied["doc"]
    assert run["status"] == "committed"
    assert doc_after["review_status"] == "ingested"
    assert doc_after["ingested_wiki_id"] == "w1"
    assert doc_after["ingested_run_id"] == run["id"]
    assert len(doc_after["ingested_paths"]) >= 1
    assert any((wiki_root / p).is_file() for p in doc_after["ingested_paths"] if not p.endswith("log.md"))

    listed_ingested = client.get("/api/docs", params={"status": "ingested"}).json()
    assert [d["doc_id"] for d in listed_ingested["documents"]] == [doc_id]
    assert listed_ingested["counts"]["ingested"] == 1

    # Revert writeback run -> must reset inbox doc back to pending
    rev = client.post(f"/api/writeback/runs/{run['id']}/revert")
    assert rev.status_code == 200
    assert rev.json()["status"] == "reverted"

    doc_reverted = client.get(f"/api/docs/{doc_id}").json()
    assert doc_reverted["review_status"] == "pending"
    assert doc_reverted["ingested_run_id"] == ""
    assert doc_reverted["ingested_paths"] == []


def test_inbox_qa_with_wiki_context_cross_check(tmp_path: Path, monkeypatch) -> None:
    wiki_root = _build_temp_git_wiki(tmp_path / "wiki")
    data_dir = tmp_path / "state"
    monkeypatch.setenv("WIKI_DESK_DATA_DIR", str(data_dir))
    monkeypatch.setenv(
        "WIKI_DESK_WIKIS_JSON",
        json.dumps([{"id": "w1", "name": "Temp Wiki", "root_path": str(wiki_root)}]),
    )
    seen_prompts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/chat/completions"):
            body = json.loads(request.content.decode("utf-8"))
            seen_prompts.append(body["messages"][-1]["content"])
            sse = (
                'data: {"choices":[{"delta":{"content":"对照 [[entities/腾讯控股.md]]，未发现冲突，建议入库。"}}]}\n\n'
                "data: [DONE]\n\n"
            )
            return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
        return httpx.Response(404)

    app = create_app(
        Settings(data_dir=data_dir),
        llm_transport=httpx.MockTransport(handler),
    )
    client = TestClient(app)
    client.put(
        "/api/settings",
        json={"default_profile_id": "builtin-magpie", "task_routes": {"qa": "builtin-magpie"}},
    )

    doc = client.post(
        "/api/docs",
        json={
            "title": "腾讯电话会摘要",
            "content": "# 腾讯电话会摘要\n\n腾讯控股视频号广告维持高景气，资本开支稳步推进。",
        },
    ).json()

    ask_with_wiki = client.post(
        "/api/qa/ask",
        json={
            "scope_type": "inbox",
            "scope_id": doc["doc_id"],
            "wiki_id": "w1",
            "quote": "视频号广告维持高景气",
            "question": "与 Wiki 里腾讯控股的判断有冲突吗？",
        },
    )
    assert ask_with_wiki.status_code == 200
    evs = _parse_sse(ask_with_wiki.text)
    meta = next(p for name, p in evs if name == "meta")
    assert any(c["rel_path"] == "entities/腾讯控股.md" for c in meta["citations"])
    assert "视频号广告" in seen_prompts[-1]
    assert "资本开支在峰值区间" in seen_prompts[-1]

    # Without wiki_id -> still works as standalone inbox Q&A
    ask_plain = client.post(
        "/api/qa/ask",
        json={
            "scope_type": "inbox",
            "scope_id": doc["doc_id"],
            "question": "总结关键点",
        },
    )
    assert ask_plain.status_code == 200
    evs2 = _parse_sse(ask_plain.text)
    meta2 = next(p for name, p in evs2 if name == "meta")
    assert meta2["citations"] == []

