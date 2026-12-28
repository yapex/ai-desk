"""Tests for replacing T3 Code with dedicated isolated Pi Agent across AI Desk."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ai_desk.config import Settings
from ai_desk.db import DeskStore
from ai_desk.llm import complete_llm_prompt
from ai_desk.server import create_app


def _make_cfg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.setenv("AI_DESK_WIKIS_JSON", "[]")
    return Settings(
        data_dir=tmp_path / "state",
        pi_auth_file=tmp_path / "pi-agent" / "auth.json",
        invest_skills_dir=tmp_path / "invest-skills",
    )


def test_default_profile_is_builtin_pi_not_t3(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = _make_cfg(tmp_path, monkeypatch)
    with TestClient(create_app(cfg)) as client:
        r = client.get("/api/config")
        assert r.status_code == 200
        body = r.json()
        assert body["default_profile_id"] == "builtin-pi"
        ids = [p["id"] for p in body["llm_profiles"]]
        assert "builtin-pi" in ids
        assert "builtin-t3" not in ids
        tpl_ids = [t["id"] for t in body["llm_provider_templates"]]
        assert tpl_ids[0] == "pi"
        assert "t3" not in tpl_ids
        assert body["pi_agent_config"]["provider"] == "google-ai-ultra"
        assert body["pi_agent_config"]["model"] == "gemini-helium"
        assert body["active_qa_profile_needs_key"] is False
        assert any(c["provider"] == "google-ai-ultra" for c in body["pi_model_catalog"])
        assert len(body["pi_available_skills"]) >= 5


def test_legacy_builtin_t3_migrates_seamlessly_to_builtin_pi(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = _make_cfg(tmp_path, monkeypatch)
    store = DeskStore(cfg)
    store.set_setting(
        "ai_config",
        {
            "ai_mode": "t3",
            "default_profile_id": "builtin-t3",
            "llm_profiles": [
                {
                    "id": "builtin-t3",
                    "name": "T3 Code（本机免配）",
                    "protocol": "t3",
                    "template_id": "t3",
                    "provider": "antigravity",
                    "model": "gemini-4-hydrogen",
                    "base_url": "",
                    "api_key": "",
                    "requires_api_key": False,
                    "reasoning_effort": "",
                    "t3_options": {},
                },
                {
                    "id": "builtin-magpie-flash",
                    "name": "Magpie Flash",
                    "protocol": "openai_compatible",
                    "template_id": "magpie",
                    "provider": "",
                    "model": "tokenhub/hy4-flash",
                    "base_url": "http://127.0.0.1:3425/v1",
                    "api_key": "",
                    "requires_api_key": False,
                    "reasoning_effort": "none",
                    "t3_options": {},
                },
            ],
            "task_routes": {
                "overview": "builtin-magpie-flash",
                "qa": "builtin-t3",
                "research": "builtin-t3",
                "writeback": "builtin-t3",
                "annotate": "builtin-magpie-flash",
            },
        },
    )

    rt = store.get_runtime_ai_config()
    assert rt["default_profile_id"] == "builtin-pi"
    assert [p["id"] for p in rt["llm_profiles"]] == ["builtin-pi", "builtin-magpie-flash"]
    assert rt["llm_profiles"][0]["protocol"] == "pi"
    assert rt["task_routes"]["qa"] == "builtin-pi"
    assert rt["task_routes"]["research"] == "builtin-pi"
    assert rt["task_routes"]["writeback"] == "builtin-pi"
    assert rt["task_routes"]["overview"] == "builtin-magpie-flash"


def test_pi_config_bidirectional_sync_and_llm_endpoints(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = _make_cfg(tmp_path, monkeypatch)
    seen_calls: list[dict[str, Any]] = []

    async def fake_pi(**kwargs: Any) -> dict[str, Any]:
        seen_calls.append(kwargs)
        return {
            "reply": "OK",
            "session_id": "pi-test-1",
            "provider": kwargs.get("provider", "google-ai-ultra"),
            "model": kwargs.get("model", "gemini-4-neon"),
            "used_fallback": False,
            "cancelled": False,
        }

    with TestClient(create_app(cfg, pi_ask_fn=fake_pi)) as client:
        # Update via pi_agent_config -> syncs builtin-pi
        r_upd = client.put(
            "/api/settings",
            json={
                "pi_agent_config": {
                    "provider": "magpie",
                    "model": "group/senior",
                    "thinking": "high",
                    "auto_fallback": False,
                    "read_only_tools_for_qa": False,
                    "heartbeat_timeout_sec": 120,
                    "skills": ["invest-shared", "earnings-teardown"],
                }
            },
        )
        assert r_upd.status_code == 200
        body = r_upd.json()
        assert body["pi_agent_config"]["provider"] == "magpie"
        assert body["pi_agent_config"]["model"] == "group/senior"
        assert body["pi_agent_config"]["thinking"] == "high"
        assert body["pi_agent_config"]["skills"] == ["invest-shared", "earnings-teardown"]
        bp = next(p for p in body["llm_profiles"] if p["id"] == "builtin-pi")
        assert bp["provider"] == "magpie"
        assert bp["model"] == "group/senior"
        assert bp["reasoning_effort"] == "high"

        # Test connection endpoint for protocol="pi"
        r_test = client.post("/api/llm/test", json={"profile_id": "builtin-pi"})
        assert r_test.status_code == 200
        assert r_test.json()["ok"] is True
        assert r_test.json()["reply_preview"] == "OK"
        assert seen_calls[-1]["provider"] == "magpie"
        assert seen_calls[-1]["model"] == "group/senior"

        # List models endpoint for protocol="pi"
        r_models = client.post(
            "/api/llm/models",
            json={"profile_id": "builtin-pi", "protocol": "pi", "provider": "google-ai-ultra"},
        )
        assert r_models.status_code == 200
        mids = [m["id"] for m in r_models.json()["models"]]
        assert "gemini-helium" in mids


def test_complete_llm_prompt_supports_pi_protocol(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = _make_cfg(tmp_path, monkeypatch)

    async def fake_pi(**kwargs: Any) -> dict[str, Any]:
        return {"reply": "PI_COMPLETE_OK", "used_fallback": False}

    res = asyncio.run(
        complete_llm_prompt(
            cfg,
            {"protocol": "pi", "provider": "google-ai-ultra", "model": "gemini-helium", "reasoning_effort": "low"},
            system_instruction="sys",
            prompt="hello",
            pi_ask_fn=fake_pi,
        )
    )
    assert res == "PI_COMPLETE_OK"


def test_qa_stream_uses_pi_and_emits_deltas_and_traces(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    wiki_dir = tmp_path / "wiki"
    wiki_dir.mkdir()
    (wiki_dir / "index.md").write_text("# 首页\n测试知识库。", encoding="utf-8")
    monkeypatch.setenv(
        "AI_DESK_WIKIS_JSON",
        json.dumps([{"id": "demo", "name": "Demo", "root_path": str(wiki_dir), "entry_page": "index.md"}]),
    )
    cfg = Settings(
        data_dir=tmp_path / "state",
        pi_auth_file=tmp_path / "pi-agent" / "auth.json",
        invest_skills_dir=tmp_path / "invest-skills",
    )

    async def fake_pi(**kwargs: Any) -> dict[str, Any]:
        on_trace = kwargs.get("on_tool_trace")
        on_delta = kwargs.get("on_text_delta")
        if on_trace:
            await on_trace("read: index.md")
        if on_delta:
            await on_delta("来自专属 Pi Agent 的回答。")
        return {
            "reply": "来自专属 Pi Agent 的回答。",
            "session_id": kwargs.get("session_id") or "pi-qa-demo",
            "provider": kwargs.get("provider") or "google-ai-ultra",
            "model": kwargs.get("model") or "gemini-helium",
            "used_fallback": False,
            "cancelled": False,
        }

    with TestClient(create_app(cfg, pi_ask_fn=fake_pi)) as client:
        with client.stream(
            "POST",
            "/api/qa/ask",
            json={
                "wiki_id": "demo",
                "scope_type": "wiki",
                "scope_id": "demo",
                "question": "帮我总结首页内容",
                "mode": "qa",
            },
        ) as resp:
            assert resp.status_code == 200
            raw = resp.read().decode("utf-8")
        assert "来自专属 Pi Agent 的回答。" in raw
        assert "read: index.md" in raw


def test_qa_stream_surfaces_pi_auth_error_and_marks_auth_expired_meta(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    wiki_dir = tmp_path / "wiki"
    wiki_dir.mkdir()
    (wiki_dir / "index.md").write_text("# 首页\n测试知识库。", encoding="utf-8")
    monkeypatch.setenv(
        "AI_DESK_WIKIS_JSON",
        json.dumps([{"id": "demo", "name": "Demo", "root_path": str(wiki_dir), "entry_page": "index.md"}]),
    )
    cfg = Settings(
        data_dir=tmp_path / "state",
        pi_auth_file=tmp_path / "pi-agent" / "auth.json",
        invest_skills_dir=tmp_path / "invest-skills",
    )

    from ai_desk.pi_invest_agent import PiBridgeError

    async def failing_pi(**_kwargs: Any) -> dict[str, Any]:
        raise PiBridgeError("Google AI Ultra 授权已失效：OAuth refresh failed for google-ai-ultra")

    with TestClient(create_app(cfg, pi_ask_fn=failing_pi)) as client:
        with client.stream(
            "POST",
            "/api/qa/ask",
            json={
                "wiki_id": "demo",
                "scope_type": "wiki",
                "scope_id": "demo",
                "question": "分众三件套",
                "mode": "qa",
            },
        ) as resp:
            assert resp.status_code == 200
            raw = resp.read().decode("utf-8")
        assert "OAuth refresh failed" in raw
        assert "模型未返回任何正文内容" not in raw
        threads = client.get("/api/qa/threads", params={"scope_type": "wiki", "scope_id": "demo"}).json()["threads"]
        tid = threads[0]["id"]
        msgs = client.get(f"/api/qa/threads/{tid}").json()["messages"]
        err_msg = next(m for m in msgs if m["role"] == "assistant")
        assert err_msg["status"] == "error"
        assert err_msg["meta"]["auth_expired"] is True
        assert err_msg["meta"]["error_code"] == "pi_auth_expired"


def test_qa_stream_labels_fallback_model_when_pi_used_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    wiki_dir = tmp_path / "wiki"
    wiki_dir.mkdir()
    (wiki_dir / "index.md").write_text("# 首页\n测试知识库。", encoding="utf-8")
    monkeypatch.setenv(
        "AI_DESK_WIKIS_JSON",
        json.dumps([{"id": "demo", "name": "Demo", "root_path": str(wiki_dir), "entry_page": "index.md"}]),
    )
    cfg = Settings(
        data_dir=tmp_path / "state",
        pi_auth_file=tmp_path / "pi-agent" / "auth.json",
        invest_skills_dir=tmp_path / "invest-skills",
    )

    async def fallback_pi(**kwargs: Any) -> dict[str, Any]:
        return {
            "reply": "备用回复",
            "session_id": kwargs.get("session_id") or "pi-qa-fb",
            "provider": "magpie",
            "model": "google/models/gemini-4-helium",
            "used_fallback": True,
            "fallback_reason": "OAuth expired",
            "cancelled": False,
        }

    with TestClient(create_app(cfg, pi_ask_fn=fallback_pi)) as client:
        with client.stream(
            "POST",
            "/api/qa/ask",
            json={
                "wiki_id": "demo",
                "scope_type": "wiki",
                "scope_id": "demo",
                "question": "测试备用路由",
                "mode": "qa",
            },
        ) as resp:
            assert resp.status_code == 200
            _ = resp.read()
        threads = client.get("/api/qa/threads", params={"scope_type": "wiki", "scope_id": "demo"}).json()["threads"]
        tid = threads[0]["id"]
        msgs = client.get(f"/api/qa/threads/{tid}").json()["messages"]
        asst = next(m for m in msgs if m["role"] == "assistant")
        assert asst["status"] == "done"
        assert "magpie/google/models/gemini-4-helium" in asst["model_label"]
        assert "备用路由" in asst["model_label"]
        assert asst["meta"]["used_fallback"] is True
