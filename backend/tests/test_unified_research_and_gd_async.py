"""Tests for 5-slot LLM routing, overview gap detection, web research guard, GD async queue, and whole-thread writeback."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from wiki_desk.config import Settings
from wiki_desk.db import DeskStore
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


def _seed_wiki(tmp_path: Path, monkeypatch) -> tuple[Path, Path]:
    w1 = tmp_path / "buffett"
    w1.mkdir()
    (w1 / "index.md").write_text("# 巴菲特 Wiki\n收录股东信与护城河案例。\n", encoding="utf-8")
    (w1 / "SCHEMA.md").write_text("# SCHEMA\n活页放在 wiki/research/。\n", encoding="utf-8")
    (w1 / "wiki" / "concepts").mkdir(parents=True)
    (w1 / "wiki" / "concepts" / "消费品护城河.md").write_text(
        "---\ntitle: 消费品护城河\ntype: concept\n---\n苹果是高粘性消费生态。\n",
        encoding="utf-8",
    )
    data_dir = tmp_path / "state"
    monkeypatch.setenv("WIKI_DESK_DATA_DIR", str(data_dir))
    monkeypatch.setenv(
        "WIKI_DESK_WIKIS_JSON",
        json.dumps([{"id": "buffett", "name": "巴菲特 Wiki", "root_path": str(w1)}]),
    )
    return w1, data_dir


def test_five_slot_default_routing_and_legacy_backfill(tmp_path: Path, monkeypatch) -> None:
    _, data_dir = _seed_wiki(tmp_path, monkeypatch)
    cfg = Settings(data_dir=data_dir)
    app = create_app(cfg)
    client = TestClient(app)

    r = client.get("/api/config")
    assert r.status_code == 200
    routes = r.json()["task_routes"]
    assert routes["overview"] == "builtin-magpie-flash"
    assert routes["research"] == "builtin-gemini-dock"
    assert routes["annotate"] == "builtin-magpie-flash"

    # Update all 5 slots and verify persistence
    put_r = client.put(
        "/api/settings",
        json={
            "task_routes": {
                "overview": "builtin-magpie",
                "qa": "builtin-t3",
                "research": "builtin-t3",
                "writeback": "builtin-t3",
                "annotate": "builtin-magpie-flash",
            }
        },
    )
    assert put_r.status_code == 200
    assert put_r.json()["task_routes"] == {
        "overview": "builtin-magpie",
        "qa": "builtin-t3",
        "research": "builtin-t3",
        "writeback": "builtin-t3",
        "annotate": "builtin-magpie-flash",
    }

    # Simulate legacy saved ai_config lacking overview/research keys
    store = DeskStore(cfg)
    saved = store.get_setting("ai_config", {}) or {}
    saved["task_routes"] = {
        "qa": "builtin-magpie",
        "writeback": "builtin-t3",
        "annotate": "builtin-magpie-flash",
    }
    store.set_setting("ai_config", saved)
    reloaded = store.get_runtime_ai_config()["task_routes"]
    assert reloaded["qa"] == "builtin-magpie"
    assert reloaded["writeback"] == "builtin-t3"
    assert reloaded["annotate"] == "builtin-magpie-flash"
    assert reloaded["overview"] == "builtin-magpie-flash"
    assert reloaded["research"] == "builtin-gemini-dock"


def test_schema_migrations_v4_and_v5_idempotent(tmp_path: Path) -> None:
    db_file = tmp_path / "legacy.sqlite"
    conn = sqlite3.connect(str(db_file))
    conn.executescript(
        """
        CREATE TABLE qa_threads (
            id TEXT PRIMARY KEY,
            scope_type TEXT NOT NULL,
            scope_id TEXT NOT NULL,
            page_path TEXT NOT NULL DEFAULT '',
            title TEXT NOT NULL,
            backend_id TEXT NOT NULL DEFAULT '',
            t3_thread_id TEXT,
            t3_thread_link TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE qa_messages (
            id TEXT PRIMARY KEY,
            thread_id TEXT NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL DEFAULT '',
            quote TEXT NOT NULL DEFAULT '',
            page_path TEXT NOT NULL DEFAULT '',
            citations_json TEXT NOT NULL DEFAULT '[]',
            model_label TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'done',
            created_at TEXT NOT NULL
        );
        """
    )
    first = apply_schema_migrations(conn, "2026-12-21T00:00:00Z")
    second = apply_schema_migrations(conn, "2026-12-21T00:01:00Z")
    assert 4 in first
    assert 5 in first
    assert second == []

    msg_cols = {r[1] for r in conn.execute("PRAGMA table_info(qa_messages)").fetchall()}
    thr_cols = {r[1] for r in conn.execute("PRAGMA table_info(qa_threads)").fetchall()}
    assert {"mode", "meta_json"}.issubset(msg_cols)
    assert "gd_conv_id" in thr_cols
    conn.close()


def test_overview_mode_routes_to_fast_slot_and_detects_gap(tmp_path: Path, monkeypatch) -> None:
    _, data_dir = _seed_wiki(tmp_path, monkeypatch)
    seen_models: list[str] = []
    replies = iter(
        [
            "【库内已有整合】仅提及苹果生态。\n【知识缺口】缺少 2017–2025 历次加减仓股数与估值背景。",
            "【库内已有整合】详见 [[消费品护城河]]。\n【知识缺口】库内已完整覆盖。",
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/chat/completions"):
            body = json.loads(request.content.decode("utf-8"))
            seen_models.append(body.get("model", ""))
            txt = next(replies)
            sse = f'data: {json.dumps({"choices": [{"delta": {"content": txt}}]})}\n\ndata: [DONE]\n\n'
            return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
        return httpx.Response(404)

    app = create_app(Settings(data_dir=data_dir), llm_transport=httpx.MockTransport(handler))
    client = TestClient(app)

    r1 = client.post(
        "/api/qa/ask",
        json={"scope_type": "wiki", "scope_id": "buffett", "question": "复现巴菲特苹果操作", "mode": "overview"},
    )
    assert r1.status_code == 200
    evs1 = _parse_sse(r1.text)
    done1 = next(p for n, p in evs1 if n == "done")
    assert seen_models[0] == "tokenhub/hy4-flash"
    assert done1["message"]["mode"] == "overview"
    assert done1["message"]["meta"]["has_gap"] is True

    # Ensure second call with explicit "库内已完整覆盖" returns has_gap=False
    r2 = client.post(
        "/api/qa/ask",
        json={"scope_type": "wiki", "scope_id": "buffett", "question": "苹果护城河", "mode": "overview"},
    )
    evs2 = _parse_sse(r2.text)
    done2 = next(p for n, p in evs2 if n == "done")
    assert done2["message"]["meta"]["has_gap"] is False


def test_research_mode_rejects_non_web_backend_with_400(tmp_path: Path, monkeypatch) -> None:
    _, data_dir = _seed_wiki(tmp_path, monkeypatch)
    called = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(500)

    app = create_app(Settings(data_dir=data_dir), llm_transport=httpx.MockTransport(handler))
    client = TestClient(app)

    client.put("/api/settings", json={"task_routes": {"research": "builtin-magpie"}})
    resp = client.post(
        "/api/qa/ask",
        json={"scope_type": "wiki", "scope_id": "buffett", "question": "查苹果 13F 减持", "mode": "research"},
    )
    assert resp.status_code == 400
    assert "联网" in resp.json()["detail"]
    assert called is False


def test_gemini_research_mode_enables_google_search_tool(tmp_path: Path, monkeypatch) -> None:
    _, data_dir = _seed_wiki(tmp_path, monkeypatch)
    seen_bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if "streamGenerateContent" in request.url.path:
            seen_bodies.append(json.loads(request.content.decode("utf-8")))
            payload = {"candidates": [{"content": {"parts": [{"text": "【外网查证】2024 年减持至 3 亿股。"}]}}]}
            return httpx.Response(200, text=f"data: {json.dumps(payload)}\n\n", headers={"content-type": "text/event-stream"})
        return httpx.Response(404)

    app = create_app(Settings(data_dir=data_dir), llm_transport=httpx.MockTransport(handler))
    client = TestClient(app)
    cfg = client.get("/api/config").json()
    profiles = cfg["llm_profiles"]
    for p in profiles:
        if p["id"] == "builtin-gemini":
            p["api_key"] = "AIzaMockKey123456"
    client.put(
        "/api/settings",
        json={
            "llm_profiles": profiles,
            "task_routes": {"research": "builtin-gemini", "qa": "builtin-gemini"},
        },
    )

    r_res = client.post(
        "/api/qa/ask",
        json={"scope_type": "wiki", "scope_id": "buffett", "question": "查苹果 13F", "mode": "research"},
    )
    assert r_res.status_code == 200
    assert seen_bodies[0].get("tools") == [{"google_search": {}}]

    r_qa = client.post(
        "/api/qa/ask",
        json={"scope_type": "wiki", "scope_id": "buffett", "question": "总结消费品护城河", "mode": "qa"},
    )
    assert r_qa.status_code == 200
    assert "tools" not in seen_bodies[1]


def test_gemini_dock_async_queue_sse_recovery_and_cancel(tmp_path: Path, monkeypatch) -> None:
    _, data_dir = _seed_wiki(tmp_path, monkeypatch)
    enqueued_bodies: list[dict[str, Any]] = []
    poll_count = 0
    cancel_mode = {"conflict": False}

    def gd_handler(request: httpx.Request) -> httpx.Response:
        nonlocal poll_count
        path = request.url.path
        if request.method == "POST" and path == "/v1/jobs":
            enqueued_bodies.append(json.loads(request.content.decode("utf-8")))
            return httpx.Response(202, json={"ok": True, "job": {"job_id": "gd_job_1", "status": "queued"}})
        if request.method == "GET" and path == "/v1/health":
            return httpx.Response(
                200,
                json={"ok": True, "scheduler": {"waiting_count": 1, "active_total": 2, "total_slots": 2}},
            )
        if request.method == "GET" and path == "/v1/jobs/gd_job_1":
            poll_count += 1
            if poll_count == 1:
                return httpx.Response(200, json={"ok": True, "job": {"job_id": "gd_job_1", "status": "queued", "progress": {"stage": "queued"}}})
            if poll_count == 2:
                return httpx.Response(200, json={"ok": True, "job": {"job_id": "gd_job_1", "status": "running", "progress": {"stage": "running"}}})
            return httpx.Response(
                200,
                json={
                    "ok": True,
                    "job": {
                        "job_id": "gd_job_1",
                        "status": "done",
                        "progress": {"stage": "done"},
                        "result": {
                            "ok": True,
                            "reply": "【外网查证】SEC 13F 显示 2016 Q1 首建仓苹果。",
                            "conv_id": "sidebar.conversation.c_apple",
                            "model": "Neon",
                        },
                    },
                },
            )
        if request.method == "GET" and path == "/v1/jobs/gd_job_recover_1":
            if cancel_mode.get("recover_done"):
                return httpx.Response(
                    200,
                    json={
                        "ok": True,
                        "job": {
                            "job_id": "gd_job_recover_1",
                            "status": "done",
                            "result": {"ok": True, "reply": "重启续接回收的答案", "conv_id": "c_rec_1", "model": "Neon"},
                        },
                    },
                )
            return httpx.Response(200, json={"ok": True, "job": {"job_id": "gd_job_recover_1", "status": "running", "progress": {"stage": "running"}}})
        if request.method == "POST" and path == "/v1/jobs/gd_job_cancel_ok/cancel":
            return httpx.Response(200, json={"ok": True, "job": {"job_id": "gd_job_cancel_ok", "status": "cancelled"}})
        if request.method == "POST" and path == "/v1/jobs/gd_job_cancel_409/cancel":
            return httpx.Response(409, json={"ok": False, "error": "任务正在运行中，不可取消"})
        return httpx.Response(404)

    cfg = Settings(data_dir=data_dir)
    app = create_app(
        cfg,
        gemini_dock_transport=httpx.MockTransport(gd_handler),
        gd_poll_interval_sec=0.01,
    )
    client = TestClient(app)

    # 1. Full async SSE stream
    resp = client.post(
        "/api/qa/ask",
        json={"scope_type": "wiki", "scope_id": "buffett", "question": "复现苹果操作", "mode": "research"},
    )
    assert resp.status_code == 200
    assert len(enqueued_bodies) == 1
    assert enqueued_bodies[0]["task_type"] == "prompt.oneshot"
    assert enqueued_bodies[0]["priority"] == 0
    assert enqueued_bodies[0]["payload"]["allow_web"] is True

    evs = _parse_sse(resp.text)
    statuses = [p for n, p in evs if n == "status"]
    assert any(s["stage"] == "queued" and s.get("queue_waiting") == 1 for s in statuses)
    assert any(s["stage"] == "running" for s in statuses)
    done = next(p for n, p in evs if n == "done")
    assert "SEC 13F" in done["message"]["content"]
    assert done["message"]["mode"] == "research"
    assert done["message"]["meta"]["gd_job_id"] == "gd_job_1"

    thr = client.get(f"/api/qa/threads/{done['thread_id']}").json()
    assert thr["gd_conv_id"] == "sidebar.conversation.c_apple"

    # 2. Restart / reconnect recovery via /api/qa/active and /api/qa/threads/{id}
    store = DeskStore(cfg)
    t_rec = store.create_qa_thread(scope_type="wiki", scope_id="buffett", title="重启续接研究")
    m_rec = store.append_qa_message(
        thread_id=t_rec["id"],
        role="assistant",
        content="",
        mode="research",
        status="running",
        meta={"gd_job_id": "gd_job_recover_1", "stage": "running", "protocol": "gemini_dock"},
    )
    active = client.get("/api/qa/active").json()["tasks"]
    assert any(t["message_id"] == m_rec["id"] and t["status"] == "running" for t in active)

    cancel_mode["recover_done"] = True
    rec_thr = client.get(f"/api/qa/threads/{t_rec['id']}").json()
    assert rec_thr["messages"][-1]["status"] == "done"
    assert rec_thr["messages"][-1]["content"] == "重启续接回收的答案"

    # 3. Cancel queued job (200) and conflict negative control (409)
    m_c_ok = store.append_qa_message(
        thread_id=t_rec["id"],
        role="assistant",
        content="",
        mode="research",
        status="running",
        meta={"gd_job_id": "gd_job_cancel_ok", "stage": "queued", "protocol": "gemini_dock"},
    )
    r_ok = client.post(f"/api/qa/messages/{m_c_ok['id']}/cancel")
    assert r_ok.status_code == 200
    assert r_ok.json()["status"] == "cancelled"

    m_c_409 = store.append_qa_message(
        thread_id=t_rec["id"],
        role="assistant",
        content="",
        mode="research",
        status="running",
        meta={"gd_job_id": "gd_job_cancel_409", "stage": "running", "protocol": "gemini_dock"},
    )
    r_409 = client.post(f"/api/qa/messages/{m_c_409['id']}/cancel")
    assert r_409.status_code == 409
    assert store.get_qa_message(m_c_409["id"])["status"] == "running"


def test_writeback_draft_compiles_whole_research_thread(tmp_path: Path, monkeypatch) -> None:
    _, data_dir = _seed_wiki(tmp_path, monkeypatch)
    cfg = Settings(data_dir=data_dir)
    store = DeskStore(cfg)

    th = store.create_qa_thread(scope_type="wiki", scope_id="buffett", title="巴菲特苹果操作复现")
    store.append_qa_message(thread_id=th["id"], role="user", content="巴菲特何时开始买苹果？", mode="overview")
    store.append_qa_message(
        thread_id=th["id"],
        role="assistant",
        content="【库内已有整合】仅记录 2016 起步。",
        mode="overview",
        citations=[{"rel_path": "wiki/concepts/消费品护城河.md", "title": "消费品护城河", "snippet": "生态锁定"}],
        status="done",
    )
    store.append_qa_message(thread_id=th["id"], role="user", content="补齐 2016–2025 完整操作", mode="research")
    store.append_qa_message(
        thread_id=th["id"],
        role="assistant",
        content="【外网查证】2016–2018 建仓，2024 减持约 2/3 至 3 亿股（SEC 13F）。",
        mode="research",
        status="done",
    )
    store.append_qa_message(thread_id=th["id"], role="user", content="2024 减持税务背景？", mode="qa")
    store.append_qa_message(
        thread_id=th["id"],
        role="assistant",
        content="巴菲特提到 21% 税率处于历史低位。",
        mode="qa",
        status="done",
    )

    captured_prompts: list[str] = []

    async def fake_t3(**kwargs):
        captured_prompts.append(kwargs["prompt"])
        return {
            "ok": True,
            "thread_id": "t3_wb_1",
            "reply": json.dumps(
                {
                    "title": "巴菲特苹果操作复现",
                    "intent": "new_topic",
                    "page_type": "research",
                    "category": "对话产出",
                    "company": "Apple",
                    "target_name": "巴菲特苹果操作复现",
                    "tags": ["apple", "13f"],
                    "sources": ["会话:wiki-desk", "SEC 13F"],
                    "summary": "复现 2016–2025 买卖背景",
                    "markdown": "## 时间轴\n关联 [[消费品护城河]]。\n",
                },
                ensure_ascii=False,
            ),
        }

    app = create_app(cfg, t3_ask_fn=fake_t3)
    client = TestClient(app)
    client.put("/api/settings", json={"task_routes": {"writeback": "builtin-t3"}})

    resp = client.post(
        "/api/writeback/draft",
        json={"wiki_id": "buffett", "intent": "new_topic", "thread_id": th["id"], "content": ""},
    )
    assert resp.status_code == 200
    assert len(captured_prompts) == 1
    p_txt = captured_prompts[0]
    assert "巴菲特何时开始买苹果" in p_txt
    assert "外网查证" in p_txt
    assert "2024 减持约 2/3" in p_txt
    assert "21% 税率" in p_txt
    assert resp.json()["draft"]["title"] == "巴菲特苹果操作复现"

    # Negative control: neither content nor thread_id -> 400
    bad = client.post("/api/writeback/draft", json={"wiki_id": "buffett", "intent": "new_topic", "content": ""})
    assert bad.status_code == 400


def test_quick_save_whole_thread_synthesizes_and_commits_to_wiki(tmp_path: Path, monkeypatch) -> None:
    import subprocess

    wiki_root, data_dir = _seed_wiki(tmp_path, monkeypatch)
    (wiki_root / "wiki" / "research").mkdir(parents=True, exist_ok=True)
    (wiki_root / "wiki" / "log.md").write_text("# Log\n", encoding="utf-8")
    subprocess.run(["git", "init"], cwd=wiki_root, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=wiki_root, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=wiki_root, check=True)
    subprocess.run(["git", "add", "."], cwd=wiki_root, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=wiki_root, check=True, capture_output=True)

    cfg = Settings(data_dir=data_dir)
    store = DeskStore(cfg)
    th = store.create_qa_thread(scope_type="wiki", scope_id="buffett", title="苹果2016建仓复盘")
    store.append_qa_message(thread_id=th["id"], role="user", content="苹果 2016 年情况如何？", mode="overview")
    store.append_qa_message(
        thread_id=th["id"],
        role="assistant",
        content="【库内已有整合】仅有初步线索。",
        mode="overview",
        status="done",
    )
    store.append_qa_message(thread_id=th["id"], role="user", content="结合一手财报再核实", mode="qa")
    store.append_qa_message(
        thread_id=th["id"],
        role="assistant",
        content="L1 财报显示 FY2016 营收 215,639 百万 USD。",
        mode="qa",
        status="done",
        meta={"ir_codes": ["usAAPL"]},
        citations=[
            {
                "rel_path": "usAAPL/AAPL_Apple_2016_an.txt",
                "title": "AAPL_Apple_2016_an",
                "snippet": "Total net sales were $215,639 million.",
                "kind": "filing",
                "tier": "L1",
            }
        ],
    )
    store.append_qa_message(thread_id=th["id"], role="user", content="总结核心逻辑", mode="qa")
    store.append_qa_message(
        thread_id=th["id"],
        role="assistant",
        content="从科技股重定义为消费品生态，详见 [[消费品护城河]]。",
        mode="qa",
        status="done",
    )

    captured_prompts: list[str] = []

    async def fake_t3(**kwargs: Any) -> dict[str, Any]:
        captured_prompts.append(str(kwargs.get("prompt") or ""))
        return {
            "thread_id": "t3-wb-2",
            "reply": json.dumps(
                {
                    "title": "苹果2016建仓复盘",
                    "intent": "new_topic",
                    "page_type": "research",
                    "category": "对话产出",
                    "company": "苹果",
                    "target_name": "苹果2016建仓复盘",
                    "tags": ["apple", "research"],
                    "sources": ["会话:wiki-desk", "usAAPL/AAPL_Apple_2016_an.txt"],
                    "summary": "汇总三轮问答与 FY2016 一手数据",
                    "markdown": "## 核心结论\n- FY2016 营收 215,639 百万 USD，已核实。\n- 关联 [[消费品护城河]]。\n",
                },
                ensure_ascii=False,
            ),
        }

    app = create_app(cfg, t3_ask_fn=fake_t3)
    client = TestClient(app)
    client.put("/api/settings", json={"task_routes": {"writeback": "builtin-t3"}})

    bad = client.post(
        "/api/writeback/thread-quick-save",
        json={"wiki_id": "buffett", "thread_id": "missing-thread"},
    )
    assert bad.status_code == 400

    resp = client.post(
        "/api/writeback/thread-quick-save",
        json={"wiki_id": "buffett", "thread_id": th["id"]},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert len(captured_prompts) == 1
    assert "usAAPL" in captured_prompts[0]
    assert "filing:usAAPL/AAPL_Apple_2016_an.txt" in captured_prompts[0]
    run = body["run"]
    assert run["status"] == "committed"
    assert run["commit_after"]
    saved_paths = [p for p in run["target_paths"] if p.endswith(".md") and "log.md" not in p and "index.md" not in p]
    assert saved_paths
    disk_file = wiki_root / saved_paths[0]
    assert disk_file.is_file()
    assert "215,639 百万 USD" in disk_file.read_text(encoding="utf-8")

    runs_resp = client.get("/api/writeback/runs", params={"wiki_id": "buffett"})
    assert runs_resp.status_code == 200
    assert any(r["id"] == run["id"] for r in runs_resp.json()["runs"])


def test_writeback_draft_whole_thread_fallback_preserves_compiled_content(tmp_path: Path, monkeypatch) -> None:
    _, data_dir = _seed_wiki(tmp_path, monkeypatch)
    cfg = Settings(data_dir=data_dir)
    store = DeskStore(cfg)
    th = store.create_qa_thread(scope_type="wiki", scope_id="buffett", title="可口可乐定价权研究")
    store.append_qa_message(thread_id=th["id"], role="user", content="提价能力如何？", mode="qa")
    store.append_qa_message(
        thread_id=th["id"],
        role="assistant",
        content="喜诗糖果与可口可乐均具强定价权。",
        mode="qa",
        status="done",
    )

    async def fake_non_json(**_kwargs: Any) -> dict[str, Any]:
        return {"thread_id": "t3-wb-bad", "reply": "总结失败时的非 JSON 输出"}

    app = create_app(cfg, t3_ask_fn=fake_non_json)
    client = TestClient(app)
    client.put("/api/settings", json={"task_routes": {"writeback": "builtin-t3"}})

    resp = client.post(
        "/api/writeback/draft",
        json={"wiki_id": "buffett", "intent": "new_topic", "thread_id": th["id"], "content": ""},
    )
    assert resp.status_code == 200
    draft = resp.json()["draft"]
    assert draft["title"] == "可口可乐定价权研究"
    assert "喜诗糖果与可口可乐均具强定价权" in draft["markdown"]

