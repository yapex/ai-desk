"""Tests for M2: isolated Pi invest agent CLI construction, JSON stream parsing, and heartbeat watchdog."""

from __future__ import annotations

import asyncio
import json
import os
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


def test_build_pi_command_symlinks_auth_and_only_allowlists_magpie_ext(tmp_path: Path) -> None:
    fake_pi_home = tmp_path / "pi-home"
    (fake_pi_home / "extensions").mkdir(parents=True)
    (fake_pi_home / "auth.json").write_text('{"google-ai-ultra":{"type":"oauth"}}', encoding="utf-8")
    (fake_pi_home / "models.json").write_text("{}", encoding="utf-8")
    (fake_pi_home / "settings.json").write_text("{}", encoding="utf-8")
    (fake_pi_home / "extensions" / "magpie.ts").write_text("// magpie", encoding="utf-8")
    (fake_pi_home / "extensions" / "hippocamp.ts").write_text("// should not load", encoding="utf-8")

    cfg = Settings(
        data_dir=tmp_path / "state",
        pi_auth_file=fake_pi_home / "auth.json",
        pi_bin="/usr/bin/pi",
    )
    agent_dir = cfg.pi_invest_agent_dir
    assert agent_dir is not None

    cmd_google = build_pi_command(
        cfg,
        prompt="hi",
        session_id="s-g",
        provider="google-ai-ultra",
        model="gemini-4-neon",
    )
    assert (agent_dir / "auth.json").is_symlink()
    assert (agent_dir / "models.json").is_symlink()
    assert not (agent_dir / "settings.json").exists()
    assert not (agent_dir / "extensions").exists()
    assert "-e" not in cmd_google

    cmd_magpie = build_pi_command(
        cfg,
        prompt="hi",
        session_id="s-m",
        provider="magpie",
        model="group/senior",
    )
    assert "-e" in cmd_magpie
    ext_arg = cmd_magpie[cmd_magpie.index("-e") + 1]
    assert ext_arg.endswith("magpie.ts")
    assert "hippocamp.ts" not in " ".join(cmd_magpie)


@pytest.mark.asyncio
async def test_run_l0_report_gate_uses_named_md_flag_for_3r_and_transcripts_dir_for_teardown(
    tmp_path: Path,
) -> None:
    skills_root = tmp_path / "skills"
    s3r = skills_root / "3r-framework" / "scripts"
    std = skills_root / "earnings-teardown" / "scripts"
    s3r.mkdir(parents=True)
    std.mkdir(parents=True)
    captured_args = tmp_path / "captured.json"
    stub_py = (
        "import json, pathlib, sys\n"
        f"pathlib.Path({str(captured_args)!r}).write_text(json.dumps(sys.argv[1:]), encoding='utf-8')\n"
        "print('OK')\n"
    )
    (s3r / "lint_report.py").write_text(stub_py, encoding="utf-8")
    (std / "accept_report.py").write_text(stub_py, encoding="utf-8")

    ir_root = tmp_path / "ir"
    tr_dir = ir_root / "hk00700" / "transcripts"
    tr_dir.mkdir(parents=True)

    fake_uv = tmp_path / "fake_uv.sh"
    fake_uv.write_text(f"#!/usr/bin/env bash\nshift 2\nexec {sys.executable} \"$@\"\n", encoding="utf-8")
    fake_uv.chmod(0o755)

    cfg = Settings(
        data_dir=tmp_path / "state",
        invest_skills_dir=skills_root,
        ir_materials_dir=ir_root,
        uv_bin=str(fake_uv),
    )
    rep = tmp_path / "report.md"
    rep.write_text("# report", encoding="utf-8")

    g_3r = await run_l0_report_gate(cfg, "3r", rep)
    assert g_3r["passed"] is True
    args_3r = json.loads(captured_args.read_text(encoding="utf-8"))
    assert args_3r == ["--md", str(rep), "--mode", "local"]

    g_td = await run_l0_report_gate(cfg, "teardown", rep, canonical_code="hk00700")
    assert g_td["passed"] is True
    args_td = json.loads(captured_args.read_text(encoding="utf-8"))
    assert "--md" in args_td and str(rep) in args_td
    assert "--transcripts-dir" in args_td and str(tr_dir) in args_td


@pytest.mark.asyncio
async def test_run_pi_json_turn_heartbeat_timeout_kills_grandchild(tmp_path: Path) -> None:
    child_pid_file = tmp_path / "pi_child.pid"
    hung_pi = tmp_path / "hung_pi_child.sh"
    hung_pi.write_text(
        f"""#!/bin/sh
/bin/sleep 60 &
echo "$!" > '{child_pid_file}'
echo '{{"type": "tool_execution_start", "toolName": "bash", "args": {{"command": "sleep 60"}}}}'
exec /bin/sleep 60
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
        heartbeat_timeout_sec=4.5,
    )
    assert res["ok"] is False
    assert "心跳超时" in res["error"]
    assert child_pid_file.is_file(), "grandchild pid file was not written before timeout"
    child_pid = int(child_pid_file.read_text(encoding="utf-8").strip())
    await asyncio.sleep(0.2)
    with pytest.raises(ProcessLookupError):
        os.kill(child_pid, 0)


@pytest.mark.asyncio
async def test_run_pi_json_turn_handles_large_json_line_over_64k(tmp_path: Path) -> None:
    events_file = tmp_path / "big_events.jsonl"
    big_ev = json.dumps({"type": "tool_execution_end", "result": "x" * 220_000})
    delta_ev = json.dumps(
        {
            "type": "message_update",
            "assistantMessageEvent": {"type": "text_delta", "delta": "大行事件后正常完成"},
        },
        ensure_ascii=False,
    )
    events_file.write_text(f"{big_ev}\n{delta_ev}\n", encoding="utf-8")

    fake_pi = tmp_path / "big_pi.sh"
    fake_pi.write_text(f"#!/bin/sh\nexec /bin/cat '{events_file}'\n", encoding="utf-8")
    fake_pi.chmod(0o755)
    cfg = Settings(data_dir=tmp_path / "state", pi_bin=str(fake_pi))

    res = await run_pi_json_turn(
        cfg,
        prompt="big line",
        cwd=tmp_path / "work",
        provider="magpie",
        model="group/senior",
        heartbeat_timeout_sec=5.0,
    )
    assert res["ok"] is True
    assert res["reply"] == "大行事件后正常完成"


def test_build_pi_command_defaults_to_helium_xhigh_thinking(tmp_path: Path) -> None:
    cfg = Settings(data_dir=tmp_path / "state", pi_bin="/usr/bin/pi")
    cmd = build_pi_command(
        cfg,
        prompt="prepare data",
        session_id="s-h",
        provider=cfg.pi_provider,
        model=cfg.pi_model,
    )
    assert cfg.pi_model == "gemini-helium"
    assert cfg.pi_thinking == "xhigh"
    assert "--model" in cmd and cmd[cmd.index("--model") + 1] == "gemini-helium"
    assert "--thinking" in cmd and cmd[cmd.index("--thinking") + 1] == "xhigh"


@pytest.mark.asyncio
async def test_run_pi_json_turn_surfaces_stop_reason_error_even_on_rc_zero(tmp_path: Path) -> None:
    err_msg = "OAuth refresh failed for google-ai-ultra: Your Google AI Ultra plan sign-in is no longer valid. Run /login to sign in again."
    fake_pi = tmp_path / "fake_pi_oauth_err.py"
    fake_pi.write_text(
        f"""#!{sys.executable}
import json
msg = {{"role": "assistant", "content": [], "stopReason": "error", "errorMessage": {err_msg!r}}}
for ev in [
    {{"type": "message_start", "message": msg}},
    {{"type": "message_end", "message": msg}},
    {{"type": "turn_end", "message": msg, "toolResults": []}},
    {{"type": "agent_end", "messages": [msg], "willRetry": False}},
    {{"type": "agent_settled", "aborted": False}},
]:
    print(json.dumps(ev), flush=True)
""",
        encoding="utf-8",
    )
    fake_pi.chmod(0o755)
    cfg = Settings(data_dir=tmp_path / "state", pi_bin=str(fake_pi))

    async def ok_runner(_bin: str, _prov: str) -> tuple[int, str, str]:
        return 0, json.dumps({"status": "ready", "provider": "google-ai-ultra", "authType": "oauth"}), ""

    res = await run_pi_json_turn(
        cfg,
        prompt="test",
        cwd=tmp_path / "work",
        provider="google-ai-ultra",
        model="gemini-helium",
        allow_fallback=False,
        check_runner_fn=ok_runner,
    )
    assert res["ok"] is False
    assert res["auth_error"] is True
    assert "OAuth refresh failed" in res["error"]


@pytest.mark.asyncio
async def test_run_pi_json_turn_auto_falls_back_on_runtime_oauth_error(tmp_path: Path) -> None:
    err_msg = "OAuth refresh failed for google-ai-ultra: Your Google AI Ultra plan sign-in is no longer valid. Run /login to sign in again."
    fake_pi = tmp_path / "fake_pi_fb.py"
    fake_pi.write_text(
        f"""#!{sys.executable}
import json, sys
args = sys.argv[1:]
prov = args[args.index("--provider") + 1] if "--provider" in args else ""
if prov == "google-ai-ultra":
    msg = {{"role": "assistant", "content": [], "stopReason": "error", "errorMessage": {err_msg!r}}}
    print(json.dumps({{"type": "message_end", "message": msg}}), flush=True)
    print(json.dumps({{"type": "agent_end", "messages": [msg], "willRetry": False}}), flush=True)
else:
    print(json.dumps({{"type": "message_update", "assistantMessageEvent": {{"type": "text_delta", "delta": "备用路由回复成功"}}}}, ensure_ascii=False), flush=True)
    print(json.dumps({{"type": "agent_settled", "aborted": False}}), flush=True)
""",
        encoding="utf-8",
    )
    fake_pi.chmod(0o755)
    cfg = Settings(data_dir=tmp_path / "state", pi_bin=str(fake_pi))

    async def ok_runner(_bin: str, _prov: str) -> tuple[int, str, str]:
        return 0, json.dumps({"status": "ready", "provider": "google-ai-ultra", "authType": "oauth"}), ""

    traces: list[str] = []

    async def on_trace(line: str) -> None:
        traces.append(line)

    res = await run_pi_json_turn(
        cfg,
        prompt="test",
        cwd=tmp_path / "work",
        provider="google-ai-ultra",
        model="gemini-helium",
        allow_fallback=True,
        on_tool_trace=on_trace,
        check_runner_fn=ok_runner,
    )
    assert res["ok"] is True
    assert res["used_fallback"] is True
    assert res["provider"] == cfg.pi_fallback_provider
    assert res["model"] == cfg.pi_fallback_model
    assert res["reply"] == "备用路由回复成功"
    assert "OAuth refresh failed" in res["fallback_reason"]
    assert any("备用路由" in t for t in traces)
