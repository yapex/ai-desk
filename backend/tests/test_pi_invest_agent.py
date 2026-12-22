"""Tests for M2: isolated Pi invest agent CLI construction, JSON stream parsing, and heartbeat watchdog."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

from ai_desk.config import Settings
from ai_desk.pi_invest_agent import build_pi_command, run_l0_report_gate, run_pi_json_turn


def test_build_pi_command_enforces_skill_and_tool_isolation(tmp_path: Path) -> None:
    skills_root = tmp_path / "skills"
    (skills_root / "invest-shared").mkdir(parents=True)
    (skills_root / "earnings-teardown").mkdir(parents=True)
    cfg = Settings(data_dir=tmp_path / "state", invest_skills_dir=skills_root, pi_bin="/usr/bin/pi")

    cmd = build_pi_command(
        cfg,
        prompt="拆解腾讯",
        session_id="s-123",
        provider="magpie",
        model="group/senior",
        skills=("invest-shared", "earnings-teardown", "nonexistent-skill"),
        read_only_tools=True,
    )
    assert "--no-mcp" in cmd
    assert "--no-extensions" in cmd
    assert "--no-context-files" in cmd
    assert "--no-skills" in cmd
    assert cmd.count("--skill") == 2
    assert "--mode" in cmd and cmd[cmd.index("--mode") + 1] == "json"
    assert "--provider" in cmd and cmd[cmd.index("--provider") + 1] == "magpie"
    assert "--model" in cmd and cmd[cmd.index("--model") + 1] == "group/senior"
    assert "--tools" in cmd and "read,bash,grep,find,ls" in cmd


@pytest.mark.asyncio
async def test_run_pi_json_turn_streams_deltas_and_tool_traces(tmp_path: Path) -> None:
    fake_pi = tmp_path / "fake_pi.py"
    fake_pi.write_text(
        f"""#!{sys.executable}
import json, sys
print(json.dumps({{"type":"tool_execution_start","toolName":"bash","args":{{"command":"uv run calc_verify.py"}}}}), flush=True)
print(json.dumps({{"type":"message_update","assistantMessageEvent":{{"type":"text_delta","delta":"结论："}}}}), flush=True)
print(json.dumps({{"type":"message_update","assistantMessageEvent":{{"type":"text_delta","delta":"毛利率扩张。"}}}}), flush=True)
""",
        encoding="utf-8",
    )
    fake_pi.chmod(0o755)
    cfg = Settings(data_dir=tmp_path / "state", pi_bin=str(fake_pi))

    deltas: list[str] = []
    traces: list[str] = []

    async def on_delta(d: str) -> None:
        deltas.append(d)

    async def on_trace(t: str) -> None:
        traces.append(t)

    res = await run_pi_json_turn(
        cfg,
        prompt="test",
        cwd=tmp_path / "work",
        provider="magpie",
        model="group/senior",
        on_text_delta=on_delta,
        on_tool_trace=on_trace,
    )
    assert res["ok"] is True
    assert "".join(deltas) == "结论：毛利率扩张。"
    assert res["reply"] == "结论：毛利率扩张。"
    assert any("calc_verify.py" in t for t in traces)


@pytest.mark.asyncio
async def test_run_pi_json_turn_heartbeat_timeout_terminates_cleanly(tmp_path: Path) -> None:
    hung_pi = tmp_path / "hung_pi.py"
    hung_pi.write_text(
        f"""#!{sys.executable}
import time
time.sleep(30)
""",
        encoding="utf-8",
    )
    hung_pi.chmod(0o755)
    cfg = Settings(data_dir=tmp_path / "state", pi_bin=str(hung_pi))

    res = await run_pi_json_turn(
        cfg,
        prompt="hang",
        cwd=tmp_path / "work",
        provider="magpie",
        model="group/senior",
        heartbeat_timeout_sec=0.3,
    )
    assert res["ok"] is False
    assert "心跳超时" in res["error"]


@pytest.mark.asyncio
async def test_run_l0_report_gate_fallback_check(tmp_path: Path) -> None:
    cfg = Settings(data_dir=tmp_path / "state", invest_skills_dir=tmp_path / "empty-skills")
    rep = tmp_path / "report.md"
    rep.write_text("# 腾讯 2026Q3 财报拆解\n" + "内容扎实。" * 10, encoding="utf-8")
    res = await run_l0_report_gate(cfg, "teardown", rep)
    assert res["passed"] is True
    assert res["exit_code"] == 0

    missing = await run_l0_report_gate(cfg, "teardown", tmp_path / "missing.md")
    assert missing["passed"] is False
