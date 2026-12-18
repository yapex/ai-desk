"""Tests for multi-backend LLM routing, loopback trust_env=False bypass, SSE Q&A, and thread isolation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from wiki_desk.config import Settings
from wiki_desk.llm import _build_client_kwargs, is_loopback_url
from wiki_desk.server import create_app
from wiki_desk import t3_bridge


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

    async def fake_t3(**kwargs):
        return {
            "ok": True,
            "thread_id": "t3_mock_1",
            "thread_link": "t3://thread/t3_mock_1",
            "reply": "来自 T3 的回复",
        }

    async def fake_gd(**kwargs):
        return {"ok": True, "reply": "来自 GeminiDock 的回复", "model": "gemini-app-current"}

    app = create_app(
        Settings(data_dir=data_dir),
        t3_ask_fn=fake_t3,
        gemini_dock_ask_fn=fake_gd,
    )
    client = TestClient(app)

    # Default is builtin-t3
    r_t3 = client.post(
        "/api/qa/ask",
        json={"scope_type": "wiki", "scope_id": "w1", "question": "测试 T3"},
    )
    evs_t3 = _parse_sse(r_t3.text)
    done_t3 = next(p for n, p in evs_t3 if n == "done")
    assert done_t3["message"]["content"] == "来自 T3 的回复"
    assert done_t3["t3_thread_id"] == "t3_mock_1"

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

