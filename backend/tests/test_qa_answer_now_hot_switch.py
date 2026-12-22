"""Tests for M3: four-source research QA context and live answer-now hot switch."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import pytest

from ai_desk.config import Settings
from ai_desk.db import DeskStore
from ai_desk.rag_context import build_research_qa_context
from ai_desk.server import create_app


@pytest.mark.asyncio
async def test_build_research_qa_context_fuses_four_sources(tmp_path: Path) -> None:
    ir_dir = tmp_path / "ir"
    co_dir = ir_dir / "hk00700"
    co_dir.mkdir(parents=True)
    (co_dir / "2026Q3_report.md").write_text("Tencent 2026Q3 CapEx 171B CNY.", encoding="utf-8")

    cfg = Settings(
        data_dir=tmp_path / "state",
        ir_materials_dir=ir_dir,
        invest_db_dir=tmp_path / "invest-db",
    )
    sys_ins, prompt, cits = await build_research_qa_context(
        cfg,
        run_id="run-1",
        company_name="腾讯控股",
        symbol="00700.HK",
        period="2026Q3",
        reports=[
            {"key": "3r", "label": "3R 分析", "filename": "3R分析报告.md", "content": "护城河双飞轮扎实。"},
            {"key": "teardown", "label": "财报拆解", "filename": "财报拆解报告.md", "content": "CapEx 171亿CNY。"},
        ],
        question="高资本开支如何影响估值？ CapEx",
        quote="CapEx 171亿CNY",
    )
    assert "腾讯控股" in sys_ins
    assert "本次投研报告" in prompt
    assert "护城河双飞轮" in prompt
    assert "CapEx 171亿CNY" in prompt
    assert "一手原件" in prompt
    assert len(cits) == 3


def test_qa_answer_now_hot_switches_deep_turn_to_fast_stream(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AI_DESK_WIKIS_JSON", "[]")
    arch_dir = tmp_path / "archive"
    arch_dir.mkdir()
    rdir = arch_dir / "00700.HK_2026Q3__test"
    (rdir / "reports").mkdir(parents=True)
    (rdir / "reports" / "03_teardown_00700.md").write_text("# 拆解\n单季毛利率扩张。", encoding="utf-8")

    cfg = Settings(
        data_dir=tmp_path / "state",
        gemini_dock_archive_dir=arch_dir,
        ir_materials_dir=tmp_path / "ir",
        invest_db_dir=tmp_path / "invest-db",
    )
    store = DeskStore(cfg)
    store.save_llm_config(
        profiles=[
            {
                "id": "fast-mock",
                "name": "Fast Mock",
                "protocol": "openai_compatible",
                "base_url": "http://127.0.0.1:19999/v1",
                "model": "mock-fast",
                "requires_api_key": False,
            }
        ],
        default_profile_id="fast-mock",
        task_routes={"overview": "fast-mock", "qa": "fast-mock"},
    )

    def fast_sse_handler(_req: httpx.Request) -> httpx.Response:
        sse = (
            'data: {"choices":[{"delta":{"content":"⚡立刻回答："}}]}\n\n'
            'data: {"choices":[{"delta":{"content":"结论前置。"}}]}\n\n'
            "data: [DONE]\n\n"
        )
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=sse.encode("utf-8"))

    deep_was_cancelled = {"flag": False}

    async def slow_deep_runner(*, answer_now_event: asyncio.Event, on_tool_trace, **_kwargs):
        await on_tool_trace("bash: uv run dcf_scenario.py --wacc 0.10")
        try:
            await asyncio.wait_for(answer_now_event.wait(), timeout=5.0)
            deep_was_cancelled["flag"] = True
            return {"ok": False, "cancelled": True, "reply": ""}
        except asyncio.TimeoutError:
            return {"ok": True, "cancelled": False, "reply": "深度慢答"}

    app = create_app(
        cfg,
        llm_transport=httpx.MockTransport(fast_sse_handler),
        qa_deep_runner=slow_deep_runner,
    )

    async def _run() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
            ask_task = asyncio.create_task(
                ac.post(
                    "/api/qa/ask",
                    json={
                        "scope_type": "research",
                        "scope_id": "00700.HK_2026Q3__test",
                        "question": "把折现率改10%重算",
                        "mode": "qa",
                    },
                )
            )
            msg_id = ""
            for _ in range(40):
                active = (await ac.get("/api/qa/active")).json().get("tasks") or []
                if active:
                    msg_id = active[0]["message_id"]
                    break
                await asyncio.sleep(0.02)
            assert msg_id, "Expected running QA task"

            # Wait briefly so tool trace registers before triggering hot switch
            await asyncio.sleep(0.05)
            sw = await ac.post(f"/api/qa/messages/{msg_id}/answer-now")
            assert sw.status_code == 200
            assert sw.json()["switching"] is True

            resp = await ask_task
            assert resp.status_code == 200
            events: list[tuple[str, dict]] = []
            cur_ev = ""
            for line in resp.text.splitlines():
                if line.startswith("event:"):
                    cur_ev = line[6:].strip()
                elif line.startswith("data:"):
                    events.append((cur_ev, json.loads(line[5:].strip())))

            assert deep_was_cancelled["flag"] is True
            deltas = "".join(p.get("text", "") for e, p in events if e == "delta")
            assert "⚡立刻回答：结论前置。" in deltas
            done_events = [p for e, p in events if e == "done"]
            assert len(done_events) == 1
            assert done_events[0]["message"]["meta"]["answered_fast_override"] is True
            assert any("dcf_scenario.py" in t for t in done_events[0]["message"]["meta"].get("tool_trace", []))

    asyncio.run(_run())
