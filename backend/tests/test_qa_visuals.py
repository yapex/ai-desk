"""Tests for capturing, snapshotting, backfilling, and serving T3 html_render visuals."""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from ai_desk.config import Settings
from ai_desk.db import DeskStore
from ai_desk.server import create_app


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


def _iso_from_ts(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _setup_env(tmp_path: Path, monkeypatch) -> tuple[Path, Path, Settings]:
    wiki_dir = tmp_path / "wiki"
    wiki_dir.mkdir()
    (wiki_dir / "index.md").write_text("# Test Wiki\n苹果案例测试。\n", encoding="utf-8")
    data_dir = tmp_path / "state"
    att_dir = tmp_path / "t3_att"
    att_dir.mkdir()
    monkeypatch.setenv("WIKI_DESK_DATA_DIR", str(data_dir))
    monkeypatch.setenv("WIKI_DESK_T3_ATTACHMENTS_DIR", str(att_dir))
    monkeypatch.setenv(
        "WIKI_DESK_WIKIS_JSON",
        json.dumps([{"id": "w1", "name": "W1", "root_path": str(wiki_dir)}]),
    )
    cfg = Settings(data_dir=data_dir, t3_attachments_dir=att_dir)
    return data_dir, att_dir, cfg


def test_live_t3_capture_serving_multiturn_and_png_exclusion(tmp_path: Path, monkeypatch) -> None:
    _data_dir, att_dir, cfg = _setup_env(tmp_path, monkeypatch)
    t3_tid = "mcp:11111111-2222-3333-4444-555555555555"
    prefix = "mcp-11111111-2222-3333-4444-555555555555"
    html_sample = (
        "<!DOCTYPE html><html><head><title>巴菲特 &amp; 苹果对照图</title></head>"
        "<body><svg></svg><script>console.log('ok')</script></body></html>"
    )
    call_count = 0

    async def fake_t3(**kwargs) -> dict[str, Any]:
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            (att_dir / f"{prefix}-aaaa-html.html").write_text(html_sample, encoding="utf-8")
            (att_dir / f"{prefix}-upload.png").write_bytes(b"\x89PNG\r\n\x1a\n")
            return {
                "ok": True,
                "status": "completed",
                "thread_id": t3_tid,
                "thread_link": "t3://thread/1",
                "reply": "第一轮已生成图表。",
            }
        return {
            "ok": True,
            "status": "completed",
            "thread_id": t3_tid,
            "thread_link": "t3://thread/1",
            "reply": "第二轮纯文字追问。",
        }

    DeskStore(cfg).save_llm_config(
        profiles=[
            {
                "id": "legacy-t3",
                "name": "Legacy T3",
                "protocol": "t3",
                "provider": "antigravity",
                "model": "gemini-4-hydrogen",
                "requires_api_key": False,
            }
        ],
        default_profile_id="legacy-t3",
        task_routes={"qa": "legacy-t3"},
    )
    app = create_app(cfg, t3_ask_fn=fake_t3)
    client = TestClient(app)

    # Turn 1 captures the HTML chart and ignores the PNG upload.
    r1 = client.post(
        "/api/qa/ask",
        json={"scope_type": "wiki", "scope_id": "w1", "question": "画个图表", "mode": "qa"},
    )
    assert r1.status_code == 200
    evs1 = _parse_sse(r1.text)
    done1 = next(p for n, p in evs1 if n == "done")
    visuals1 = done1["message"]["meta"].get("visuals") or []
    assert len(visuals1) == 1
    vis = visuals1[0]
    assert vis["kind"] == "html"
    assert vis["title"] == "巴菲特 & 苹果对照图"
    assert vis["url"].startswith("/api/qa/visuals/vis_")
    assert vis["source_name"] == f"{prefix}-aaaa-html.html"
    assert "png" not in json.dumps(visuals1).lower()

    # Serve endpoint returns snapshot with nosniff.
    vr = client.get(vis["url"])
    assert vr.status_code == 200
    assert "text/html" in vr.headers.get("content-type", "")
    assert vr.headers.get("x-content-type-options") == "nosniff"
    assert vr.text == html_sample

    # Invalid / traversal / missing visual IDs are rejected safely.
    assert client.get("/api/qa/visuals/vis_nonexistent00").status_code == 404
    assert client.get("/api/qa/visuals/..%2Fsecret").status_code in (400, 404)
    assert client.get("/api/qa/visuals/bad!id").status_code == 400

    # Turn 2 creates no new HTML file, so it must NOT re-attach Turn 1's chart.
    tid = done1["thread_id"]
    r2 = client.post(
        "/api/qa/ask",
        json={
            "scope_type": "wiki",
            "scope_id": "w1",
            "thread_id": tid,
            "question": "继续追问",
            "mode": "qa",
        },
    )
    assert r2.status_code == 200
    done2 = next(p for n, p in _parse_sse(r2.text) if n == "done")
    assert not (done2["message"]["meta"].get("visuals"))

    # Thread GET remains idempotent with no duplicate visuals.
    t_resp = client.get(f"/api/qa/threads/{tid}")
    assert t_resp.status_code == 200
    a_msgs = [m for m in t_resp.json()["messages"] if m["role"] == "assistant"]
    assert len(a_msgs) == 2
    assert len(a_msgs[0]["meta"]["visuals"]) == 1
    assert not (a_msgs[1]["meta"].get("visuals"))


def test_retroactive_backfill_idempotency_and_time_window_isolation(tmp_path: Path, monkeypatch) -> None:
    data_dir, att_dir, cfg = _setup_env(tmp_path, monkeypatch)
    t3_tid = "mcp:99999999-8888-7777-6666-555555555555"
    prefix = "mcp-99999999-8888-7777-6666-555555555555"

    base_ts = time.time() - 1200.0
    t1_start = base_ts
    t1_end = base_ts + 40.0
    t2_start = base_ts + 200.0
    t2_end = base_ts + 260.0

    store = DeskStore(cfg)
    th = store.create_qa_thread(
        scope_type="wiki",
        scope_id="w1",
        page_path="index.md",
        title="苹果回溯测试",
        backend_id="builtin-t3",
    )
    store.update_qa_thread(th["id"], t3_thread_id=t3_tid)

    store.append_qa_message(thread_id=th["id"], role="user", content="第一轮文字问题")
    m1 = store.append_qa_message(
        thread_id=th["id"],
        role="assistant",
        content="第一轮文字答案",
        status="done",
        meta={"protocol": "t3", "started_at": _iso_from_ts(t1_start), "finished_at": _iso_from_ts(t1_end)},
    )
    store.append_qa_message(thread_id=th["id"], role="user", content="第二轮要图表")
    m2 = store.append_qa_message(
        thread_id=th["id"],
        role="assistant",
        content="第二轮图表答案",
        status="done",
        meta={"protocol": "t3", "started_at": _iso_from_ts(t2_start), "finished_at": _iso_from_ts(t2_end)},
    )

    chart_path = att_dir / f"{prefix}-bbbb-html.html"
    chart_path.write_text("<html><head><title>第二轮专属图表</title></head><body>ok</body></html>", encoding="utf-8")
    os.utime(chart_path, (t2_end - 8.0, t2_end - 8.0))

    async def fake_t3_show(settings: Settings, thread_id: str) -> dict[str, Any]:
        return {"status": "completed", "reply": ""}

    app = create_app(cfg, t3_show_fn=fake_t3_show)
    client = TestClient(app)

    g1 = client.get(f"/api/qa/threads/{th['id']}")
    assert g1.status_code == 200
    msgs1 = {m["id"]: m for m in g1.json()["messages"]}
    assert not (msgs1[m1["id"]]["meta"].get("visuals"))
    vis2 = msgs1[m2["id"]]["meta"].get("visuals") or []
    assert len(vis2) == 1
    assert vis2[0]["title"] == "第二轮专属图表"

    # Second GET must be idempotent (still exactly 1 visual, only on Turn 2).
    g2 = client.get(f"/api/qa/threads/{th['id']}")
    assert g2.status_code == 200
    msgs2 = {m["id"]: m for m in g2.json()["messages"]}
    assert not (msgs2[m1["id"]]["meta"].get("visuals"))
    assert len(msgs2[m2["id"]]["meta"]["visuals"]) == 1

    # Persisted snapshot serves cleanly.
    vr = client.get(vis2[0]["url"])
    assert vr.status_code == 200
    assert "第二轮专属图表" in vr.text
