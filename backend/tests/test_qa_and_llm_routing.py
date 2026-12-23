"""Tests for multi-backend LLM routing, loopback trust_env=False bypass, SSE Q&A, and thread isolation."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from ai_desk.config import Settings
from ai_desk.db import DeskStore
from ai_desk.llm import _build_client_kwargs, is_loopback_url
from ai_desk.server import create_app
from ai_desk import t3_bridge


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


def test_loopback_proxy_bypass_helper() -> None:
    assert is_loopback_url("http://127.0.0.1:3425/v1") is True
    assert is_loopback_url("http://localhost:8790/v1/health") is True
    assert is_loopback_url("https://api.openai.com/v1") is False

    kw_local = _build_client_kwargs(30.0, None, url="http://127.0.0.1:3425/v1")
    assert kw_local.get("trust_env") is False
    kw_remote = _build_client_kwargs(30.0, None, url="https://api.openai.com/v1")
    assert "trust_env" not in kw_remote


def test_sse_qa_openai_stream_and_wiki_isolation(tmp_path: Path, monkeypatch) -> None:
    w1 = tmp_path / "w1"
    w2 = tmp_path / "w2"
    w1.mkdir()
    w2.mkdir()
    (w1 / "index.md").write_text("# Wiki One\n这是第一座库的内容。\n", encoding="utf-8")
    (w2 / "index.md").write_text("# Wiki Two\n这是第二座库的内容。\n", encoding="utf-8")

    data_dir = tmp_path / "state"
    monkeypatch.setenv("WIKI_DESK_DATA_DIR", str(data_dir))
    monkeypatch.setenv(
        "WIKI_DESK_WIKIS_JSON",
        json.dumps(
            [
                {"id": "w1", "name": "W1", "root_path": str(w1)},
                {"id": "w2", "name": "W2", "root_path": str(w2)},
            ]
        ),
    )

    seen_bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/chat/completions"):
            payload = json.loads(request.content.decode("utf-8"))
            seen_bodies.append(payload)
            sse = (
                'data: {"choices":[{"delta":{"content":"第一段结论"}}]}\n\n'
                'data: {"choices":[{"delta":{"content":"，参考 [[index]]。"}}]}\n\n'
                "data: [DONE]\n\n"
            )
            return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    app = create_app(Settings(data_dir=data_dir), llm_transport=transport)
    client = TestClient(app)

    # Set default backend to builtin-magpie (openai_compatible loopback)
    cfg_resp = client.put(
        "/api/settings",
        json={"default_profile_id": "builtin-magpie", "task_routes": {"qa": "builtin-magpie"}},
    )
    assert cfg_resp.status_code == 200

    # Test connectivity
    test_res = client.post("/api/llm/test", json={"profile_id": "builtin-magpie"})
    assert test_res.status_code == 200
    assert test_res.json()["ok"] is True

    # Stream Q&A on w1
    ask_resp = client.post(
        "/api/qa/ask",
        json={
            "scope_type": "wiki",
            "scope_id": "w1",
            "page_path": "index.md",
            "quote": "第一座库的内容",
            "question": "总结重点",
        },
    )
    assert ask_resp.status_code == 200
    events = _parse_sse(ask_resp.text)
    ev_names = [e[0] for e in events]
    assert "meta" in ev_names
    assert "delta" in ev_names
    assert "done" in ev_names

    done_payload = next(p for name, p in events if name == "done")
    tid = done_payload["thread_id"]
    assert "第一段结论，参考 [[index]]。" in done_payload["message"]["content"]

    # Thread appears in w1, NOT in w2
    assert len(client.get("/api/qa/threads", params={"scope_type": "wiki", "scope_id": "w1"}).json()["threads"]) == 1
    assert len(client.get("/api/qa/threads", params={"scope_type": "wiki", "scope_id": "w2"}).json()["threads"]) == 0

    # Second turn reuses history
    ask2 = client.post(
        "/api/qa/ask",
        json={
            "scope_type": "wiki",
            "scope_id": "w1",
            "page_path": "index.md",
            "thread_id": tid,
            "question": "继续展开",
        },
    )
    assert ask2.status_code == 200
    assert len(seen_bodies[-1]["messages"]) >= 4


def test_t3_and_gemini_dock_qa_routing(tmp_path: Path, monkeypatch) -> None:
    w1 = tmp_path / "w1"
    w1.mkdir()
    (w1 / "index.md").write_text("# Index\n内容。", encoding="utf-8")

    data_dir = tmp_path / "state"
    monkeypatch.setenv("WIKI_DESK_DATA_DIR", str(data_dir))
    monkeypatch.setenv(
        "WIKI_DESK_WIKIS_JSON",
        json.dumps([{"id": "w1", "name": "W1", "root_path": str(w1)}]),
    )

    async def fake_pi(**kwargs):
        return {
            "ok": True,
            "session_id": "pi_mock_1",
            "reply": "来自 Pi Agent 的回复",
            "provider": "google-ai-ultra",
            "model": "gemini-helium",
        }

    async def fake_gd(**kwargs):
        return {"ok": True, "reply": "来自 GeminiDock 的回复", "model": "gemini-app-current"}

    app = create_app(
        Settings(data_dir=data_dir),
        pi_ask_fn=fake_pi,
        gemini_dock_ask_fn=fake_gd,
    )
    client = TestClient(app)

    # Default is builtin-pi
    r_pi = client.post(
        "/api/qa/ask",
        json={"scope_type": "wiki", "scope_id": "w1", "question": "测试 Pi Agent"},
    )
    evs_pi = _parse_sse(r_pi.text)
    done_pi = next(p for n, p in evs_pi if n == "done")
    assert done_pi["message"]["content"] == "来自 Pi Agent 的回复"
    assert done_pi["t3_thread_id"] == "pi_mock_1"

    # Switch to builtin-gemini-dock
    r_gd = client.post(
        "/api/qa/ask",
        json={
            "scope_type": "wiki",
            "scope_id": "w1",
            "profile_id": "builtin-gemini-dock",
            "question": "测试 GeminiDock",
        },
    )
    evs_gd = _parse_sse(r_gd.text)
    done_gd = next(p for n, p in evs_gd if n == "done")
    assert done_gd["message"]["content"] == "来自 GeminiDock 的回复"


def test_settings_creates_env_t3_project_dir(tmp_path: Path, monkeypatch) -> None:
    data_dir = tmp_path / "state"
    custom_room = data_dir / "t3-desk-room"
    monkeypatch.setenv("WIKI_DESK_T3_PROJECT", str(custom_room))

    cfg = Settings(data_dir=data_dir)
    assert Path(cfg.t3_project) == custom_room.resolve()
    assert Path(cfg.t3_project).is_dir() is True


def test_list_models_returns_http_error_on_llm_api_error(tmp_path: Path, monkeypatch) -> None:
    data_dir = tmp_path / "state"
    monkeypatch.setenv("WIKI_DESK_DATA_DIR", str(data_dir))
    monkeypatch.setenv("WIKI_DESK_WIKIS_JSON", "[]")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(401, json={"error": {"message": "bad key"}})
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    app = create_app(Settings(data_dir=data_dir), llm_transport=transport)
    client = TestClient(app, raise_server_exceptions=False)

    resp = client.post(
        "/api/llm/models",
        json={
            "protocol": "openai_compatible",
            "base_url": "http://127.0.0.1:9999/v1",
            "api_key": "bad",
        },
    )
    assert resp.status_code == 401


async def test_ask_via_t3_auto_registers_missing_project(tmp_path: Path, monkeypatch) -> None:
    room = tmp_path / "state" / "t3-desk-room"
    cfg = Settings(data_dir=tmp_path / "state", t3_project=str(room))
    calls: list[list[str]] = []

    async def fake_run_t3(t3_bin: str, args: list[str], *, stdin_text: str | None = None, timeout: float = 120.0):
        calls.append(list(args))
        if args[:2] == ["thread", "start"] and len(calls) == 1:
            return (
                1,
                "",
                f"No T3 Code project matches '{room.resolve()}'. Pass a project id or a path inside a project.",
            )
        if args[:2] == ["project", "add"]:
            return (0, f"Added project p_1 (Wiki Desk 伴读) at {room.resolve()}.", "")
        if args[:2] == ["thread", "start"]:
            return (0, json.dumps({"threadId": "thr_auto_1", "link": "t3://thr_auto_1", "reply": "已回答"}), "")
        raise AssertionError(f"Unexpected t3 call: {args}")

    monkeypatch.setattr(t3_bridge, "_run_t3", fake_run_t3)
    res = await t3_bridge.ask_via_t3(cfg, prompt="你好", title="测试自动注册")
    assert res["ok"] is True
    assert res["thread_id"] == "thr_auto_1"
    assert res["reply"] == "已回答"
    assert [c[:2] for c in calls] == [["thread", "start"], ["project", "add"], ["thread", "start"]]
    assert str(room.resolve()) in calls[1]


async def test_ask_via_t3_tolerates_project_already_exists_race(tmp_path: Path, monkeypatch) -> None:
    room = tmp_path / "state" / "t3-desk-room"
    cfg = Settings(data_dir=tmp_path / "state", t3_project=str(room))
    calls: list[list[str]] = []

    async def fake_run_t3(t3_bin: str, args: list[str], *, stdin_text: str | None = None, timeout: float = 120.0):
        calls.append(list(args))
        if args[:2] == ["thread", "start"] and len(calls) == 1:
            return (1, "", f"No T3 Code project matches '{room.resolve()}'.")
        if args[:2] == ["project", "add"]:
            return (1, "", f"ProjectAlreadyExistsError: An active project already exists for '{room.resolve()}'.")
        if args[:2] == ["thread", "start"]:
            return (0, json.dumps({"threadId": "thr_auto_2", "reply": "ok"}), "")
        raise AssertionError(f"Unexpected t3 call: {args}")

    monkeypatch.setattr(t3_bridge, "_run_t3", fake_run_t3)
    res = await t3_bridge.ask_via_t3(cfg, prompt="你好", title="并发测试")
    assert res["thread_id"] == "thr_auto_2"
    assert res["reply"] == "ok"


async def test_ask_via_t3_raises_when_project_add_fails(tmp_path: Path, monkeypatch) -> None:
    room = tmp_path / "state" / "t3-desk-room"
    cfg = Settings(data_dir=tmp_path / "state", t3_project=str(room))

    async def fake_run_t3(t3_bin: str, args: list[str], *, stdin_text: str | None = None, timeout: float = 120.0):
        if args[:2] == ["thread", "start"]:
            return (1, "", f"No T3 Code project matches '{room.resolve()}'.")
        if args[:2] == ["project", "add"]:
            return (1, "", "T3 server not reachable")
        raise AssertionError(f"Unexpected t3 call: {args}")

    monkeypatch.setattr(t3_bridge, "_run_t3", fake_run_t3)
    try:
        await t3_bridge.ask_via_t3(cfg, prompt="你好", title="失败测试")
        raise AssertionError("Expected T3BridgeError")
    except t3_bridge.T3BridgeError as exc:
        assert "T3 server not reachable" in str(exc)


async def test_fetch_latest_t3_reply_ignores_prior_assistant_when_latest_user_unanswered(
    tmp_path: Path, monkeypatch
) -> None:
    cfg = Settings(data_dir=tmp_path / "state")

    async def fake_run_t3(t3_bin: str, args: list[str], *, stdin_text: str | None = None, timeout: float = 20.0):
        payload = {
            "thread": {
                "threadId": "thr_1",
                "status": "running",
                "activeRunId": "run:2",
                "link": "t3://thr_1",
            },
            "messages": [
                {"role": "user", "text": "Q1"},
                {"role": "assistant", "text": "A1"},
                {"role": "user", "text": "Q2"},
            ],
            "error": None,
        }
        return (0, json.dumps(payload), "")

    monkeypatch.setattr(t3_bridge, "_run_t3", fake_run_t3)
    res = await t3_bridge.fetch_latest_t3_reply(cfg, "thr_1")
    assert res["status"] == "running"
    assert res["reply"] == ""


def test_get_qa_thread_recovers_completed_t3_reply_for_unanswered_turn(
    tmp_path: Path, monkeypatch
) -> None:
    data_dir = tmp_path / "state"
    monkeypatch.setenv("WIKI_DESK_DATA_DIR", str(data_dir))
    monkeypatch.setenv("WIKI_DESK_WIKIS_JSON", "[]")
    cfg = Settings(data_dir=data_dir)

    store = DeskStore(cfg)
    th = store.create_qa_thread(scope_type="inbox", scope_id="doc_1", title="测试恢复")
    store.update_qa_thread(th["id"], t3_thread_id="t3_thr_recover")
    store.append_qa_message(thread_id=th["id"], role="user", content="Q1")
    store.append_qa_message(thread_id=th["id"], role="assistant", content="A1", status="done")
    store.append_qa_message(thread_id=th["id"], role="user", content="Q2")

    show_calls = 0

    async def fake_t3_show(settings: Settings, thread_id: str) -> dict[str, Any]:
        nonlocal show_calls
        show_calls += 1
        assert thread_id == "t3_thr_recover"
        return {
            "thread_id": thread_id,
            "thread_link": "t3://t3_thr_recover",
            "reply": "恢复后的完整答案 Q2",
            "status": "completed",
        }

    app = create_app(cfg, t3_show_fn=fake_t3_show)
    client = TestClient(app)

    r1 = client.get(f"/api/qa/threads/{th['id']}")
    assert r1.status_code == 200
    msgs = r1.json()["messages"]
    assert len(msgs) == 4
    assert msgs[-1]["role"] == "assistant"
    assert msgs[-1]["status"] == "done"
    assert msgs[-1]["content"] == "恢复后的完整答案 Q2"
    assert show_calls == 1

    # Second fetch should read persisted DB without calling t3_show_fn again
    r2 = client.get(f"/api/qa/threads/{th['id']}")
    assert r2.status_code == 200
    assert len(r2.json()["messages"]) == 4
    assert show_calls == 1


async def test_qa_ask_persists_reply_after_sse_client_disconnects(
    tmp_path: Path, monkeypatch
) -> None:
    w1 = tmp_path / "w1"
    w1.mkdir()
    (w1 / "index.md").write_text("# Index\n内容。", encoding="utf-8")
    data_dir = tmp_path / "state"
    monkeypatch.setenv("WIKI_DESK_DATA_DIR", str(data_dir))
    monkeypatch.setenv(
        "WIKI_DESK_WIKIS_JSON",
        json.dumps([{"id": "w1", "name": "W1", "root_path": str(w1)}]),
    )

    started = asyncio.Event()
    release = asyncio.Event()

    async def slow_t3(**kwargs):
        started.set()
        await release.wait()
        return {
            "ok": True,
            "session_id": "pi_bg_1",
            "thread_id": "t3_bg_1",
            "thread_link": "t3://t3_bg_1",
            "reply": "断线后依然落库的回复",
        }

    app = create_app(Settings(data_dir=data_dir), pi_ask_fn=slow_t3)
    body_bytes = json.dumps(
        {"scope_type": "wiki", "scope_id": "w1", "question": "测试刷新断线"}
    ).encode("utf-8")
    disconnect_ev = asyncio.Event()
    meta_seen = asyncio.Event()
    captured_tid = ""
    sent_body_parts: list[bytes] = []
    req_sent = False

    async def receive():
        nonlocal req_sent
        if not req_sent:
            req_sent = True
            return {"type": "http.request", "body": body_bytes, "more_body": False}
        await disconnect_ev.wait()
        return {"type": "http.disconnect"}

    async def send(message: dict[str, Any]):
        nonlocal captured_tid
        if message["type"] == "http.response.body":
            chunk = message.get("body", b"")
            if chunk:
                sent_body_parts.append(chunk)
                text = b"".join(sent_body_parts).decode("utf-8", errors="ignore")
                for frame in text.split("\n\n"):
                    for ln in frame.splitlines():
                        if ln.startswith("data:") and not captured_tid:
                            captured_tid = json.loads(ln[5:].strip()).get("thread_id", "")
                            if captured_tid:
                                meta_seen.set()
                                disconnect_ev.set()

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/qa/ask",
        "raw_path": b"/api/qa/ask",
        "query_string": b"",
        "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body_bytes)).encode())],
        "client": ("127.0.0.1", 12345),
        "server": ("test", 80),
    }

    try:
        asgi_task = asyncio.create_task(app(scope, receive, send))
        await asyncio.wait_for(started.wait(), timeout=2.0)
        await asyncio.wait_for(meta_seen.wait(), timeout=2.0)
        await asyncio.wait_for(asgi_task, timeout=2.0)
        assert captured_tid

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
            mid = await ac.get(f"/api/qa/threads/{captured_tid}")
            assert mid.status_code == 200
            mid_msgs = mid.json()["messages"]
            assert len(mid_msgs) == 2
            assert mid_msgs[-1]["role"] == "assistant"
            assert mid_msgs[-1]["status"] == "running"

            release.set()
            fin_msgs: list[dict[str, Any]] = []
            for _ in range(30):
                fin = await ac.get(f"/api/qa/threads/{captured_tid}")
                fin_msgs = fin.json()["messages"]
                if fin_msgs[-1]["status"] == "done":
                    break
                await asyncio.sleep(0.05)
            assert fin_msgs[-1]["status"] == "done"
            assert fin_msgs[-1]["content"] == "断线后依然落库的回复"
    finally:
        disconnect_ev.set()
        release.set()

