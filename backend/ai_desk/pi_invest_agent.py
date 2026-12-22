"""Isolated Pi invest agent runner with skill allowlist, JSON event streaming, heartbeat watchdog, and L0 gate."""

from __future__ import annotations

import asyncio
import json
import os
import signal
import time
import uuid
from pathlib import Path
from typing import Any, Awaitable, Callable

from .config import DEFAULT_INVEST_SKILLS, Settings
from .pi_auth import ensure_pi_route_ready

STEP_SKILL_MAP: dict[str, tuple[str, ...]] = {
    "prep": ("invest-shared", "data-pipeline"),
    "3r": ("invest-shared", "3r-framework"),
    "risk": ("invest-shared", "risk-scan"),
    "teardown": ("invest-shared", "earnings-teardown"),
    "l2_blind": ("invest-shared", "3r-framework", "risk-scan", "earnings-teardown"),
    "qa": DEFAULT_INVEST_SKILLS,
}

STEP_REPORT_FILENAME: dict[str, str] = {
    "3r": "3R分析报告.md",
    "risk": "排雷报告.md",
    "teardown": "财报拆解报告.md",
    "l2_blind": "L2盲审报告.md",
}

ISOLATED_SYSTEM_REDLINES = (
    "你是 AI Desk 的专属隔离投研 Agent。严格遵守：\n"
    "1. 严禁直接修改、创建或删除 yapex_ob 或 warren_buffett_wiki 下的任何文件；所有报告产出只能写入指定的临时工作目录。\n"
    "2. 严禁给出 BUY/SELL/买入/卖出/持有 等买卖结论，只给客观判据、区间与可观察证伪条件。\n"
    "3. 每个数字必须可回源到 bundle.json 或财报原文（缺失写未见，严禁凭记忆编数）。\n"
    "4. 输出纯 Markdown 报告，禁止生成或寻找 HTML 模板。"
)


def _prepare_isolated_agent_dir(
    settings: Settings,
    agent_dir: Path,
    provider: str,
) -> list[str]:
    """Symlink only read-only auth/model catalogs into the isolated agent dir.

    Never links settings.json, sessions/, hippocamp.ts, or orca-*.ts.
    Returns extra CLI args (e.g. `-e .../magpie.ts` when provider == 'magpie').
    """
    agent_dir.mkdir(parents=True, exist_ok=True)
    base_pi_dir = settings.pi_auth_file.parent
    extra_args: list[str] = []
    if not base_pi_dir.is_dir():
        return extra_args

    for fname in ("auth.json", "models.json", "models-store.json"):
        src = base_pi_dir / fname
        if not src.is_file():
            continue
        dest = agent_dir / fname
        try:
            if dest.is_symlink():
                try:
                    cur_target = dest.resolve(strict=False)
                except OSError:
                    cur_target = None
                if cur_target != src.resolve(strict=False):
                    dest.unlink()
            if not dest.exists() and not dest.is_symlink():
                dest.symlink_to(src.resolve())
        except OSError:
            continue

    if (provider or "").strip() == "magpie":
        magpie_ext = base_pi_dir / "extensions" / "magpie.ts"
        if magpie_ext.is_file():
            extra_args.extend(["-e", str(magpie_ext.resolve())])
    return extra_args


def build_pi_command(
    settings: Settings,
    *,
    prompt: str,
    session_id: str,
    provider: str,
    model: str,
    thinking: str | None = None,
    skills: tuple[str, ...] = DEFAULT_INVEST_SKILLS,
    read_only_tools: bool = False,
) -> list[str]:
    """Build strictly isolated Pi CLI invocation using explicit allowlists."""
    agent_dir = Path(settings.pi_invest_agent_dir or (settings.data_dir / "pi-invest-agent"))
    sessions_dir = agent_dir / "sessions"
    extra_ext_args = _prepare_isolated_agent_dir(settings, agent_dir, provider)
    sessions_dir.mkdir(parents=True, exist_ok=True)

    cmd = [
        settings.pi_bin,
        "--agent-dir",
        str(agent_dir),
        "--session-dir",
        str(sessions_dir),
        "--session-id",
        session_id,
        "--no-mcp",
        "--no-extensions",
        *extra_ext_args,
        "--no-context-files",
        "--no-skills",
    ]
    for skill_name in skills:
        skill_dir = settings.invest_skills_dir / skill_name
        if skill_dir.is_dir():
            cmd.extend(["--skill", str(skill_dir)])

    if read_only_tools:
        cmd.extend(["--tools", "read,bash,grep,find,ls"])
    cmd.extend(["--provider", provider, "--model", model])
    eff_thinking = (thinking if thinking is not None else settings.pi_thinking).strip()
    if eff_thinking and eff_thinking.lower() != "off":
        cmd.extend(["--thinking", eff_thinking])
    cmd.extend(["--append-system-prompt", ISOLATED_SYSTEM_REDLINES])
    cmd.extend(["--mode", "json", "-p", prompt])
    return cmd


def _extract_pi_event_text(ev: dict[str, Any]) -> tuple[str, str]:
    """Extract (text_delta, tool_trace_line) from a Pi JSON event line."""
    etype = str(ev.get("type") or "").lower()
    if etype in ("message_update", "text_delta", "assistant_delta"):
        ae = ev.get("assistantMessageEvent") if isinstance(ev.get("assistantMessageEvent"), dict) else {}
        if ae.get("type") == "text_delta" and isinstance(ae.get("delta"), str):
            return ae["delta"], ""
        if isinstance(ev.get("delta"), str):
            return ev["delta"], ""
        if isinstance(ev.get("text"), str):
            return ev["text"], ""
    if etype in ("tool_execution_start", "tool_start", "tool_call"):
        tname = str(ev.get("toolName") or ev.get("name") or "tool")
        args = ev.get("args") or ev.get("input") or ""
        if isinstance(args, dict):
            brief = str(args.get("command") or args.get("path") or args.get("pattern") or "")[:120]
        else:
            brief = str(args)[:120]
        return "", f"{tname}: {brief}".strip(": ")
    if etype in ("message_end", "turn_end", "result"):
        msg = ev.get("message") if isinstance(ev.get("message"), dict) else {}
        content = msg.get("content")
        if isinstance(content, list):
            parts = [
                str(b.get("text") or "")
                for b in content
                if isinstance(b, dict) and b.get("type") == "text" and b.get("text")
            ]
            if parts:
                return "", ""  # text deltas already accumulated; avoid duplicating
        if isinstance(ev.get("reply"), str) and ev["reply"].strip():
            return ev["reply"], ""
    return "", ""


async def _terminate_proc(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is not None:
        return
    pgid: int | None = None
    try:
        pgid = os.getpgid(proc.pid)
    except (ProcessLookupError, PermissionError, OSError):
        pgid = None

    try:
        if pgid is not None and pgid > 0:
            os.killpg(pgid, signal.SIGTERM)
        else:
            proc.terminate()
    except (ProcessLookupError, PermissionError):
        try:
            proc.terminate()
        except ProcessLookupError:
            return

    try:
        await asyncio.wait_for(proc.wait(), timeout=3.0)
        return
    except asyncio.TimeoutError:
        pass

    try:
        if pgid is not None and pgid > 0:
            os.killpg(pgid, signal.SIGKILL)
        else:
            proc.kill()
    except (ProcessLookupError, PermissionError):
        try:
            proc.kill()
        except ProcessLookupError:
            return
    try:
        await asyncio.wait_for(proc.wait(), timeout=3.0)
    except asyncio.TimeoutError:
        pass


async def _read_stdout_line(
    stream: asyncio.StreamReader,
    buf: bytearray,
    timeout: float,
) -> bytes | None:
    """Read one newline-delimited record without StreamReader's 64 KiB readline limit."""
    nl = buf.find(b"\n")
    if nl >= 0:
        line = bytes(buf[: nl + 1])
        del buf[: nl + 1]
        return line
    deadline = time.monotonic() + max(0.01, float(timeout))
    while True:
        rem = deadline - time.monotonic()
        if rem <= 0:
            return None
        try:
            chunk = await asyncio.wait_for(stream.read(65536), timeout=rem)
        except asyncio.TimeoutError:
            return None
        if not chunk:
            if buf:
                line = bytes(buf)
                buf.clear()
                return line
            return b""
        buf.extend(chunk)
        nl = buf.find(b"\n")
        if nl >= 0:
            line = bytes(buf[: nl + 1])
            del buf[: nl + 1]
            return line


async def run_pi_json_turn(
    settings: Settings,
    *,
    prompt: str,
    cwd: Path,
    store: Any | None = None,
    session_id: str | None = None,
    provider: str | None = None,
    model: str | None = None,
    thinking: str | None = None,
    skills: tuple[str, ...] = DEFAULT_INVEST_SKILLS,
    read_only_tools: bool = False,
    allow_fallback: bool = False,
    heartbeat_timeout_sec: float | None = None,
    on_text_delta: Callable[[str], Awaitable[None]] | None = None,
    on_tool_trace: Callable[[str], Awaitable[None]] | None = None,
    on_proc_started: Callable[[asyncio.subprocess.Process], None] | None = None,
    check_runner_fn: Callable[[str, str], Awaitable[tuple[int, str, str]]] | None = None,
    cancel_event: asyncio.Event | None = None,
) -> dict[str, Any]:
    """Run an isolated Pi agent turn with OAuth fail-fast gate and heartbeat watchdog."""
    route = await ensure_pi_route_ready(
        settings,
        store,
        provider=provider,
        model=model,
        allow_fallback=allow_fallback,
        check_runner_fn=check_runner_fn,
    )
    eff_provider = route["provider"]
    eff_model = route["model"]
    sid = session_id or f"pi-{uuid.uuid4().hex[:10]}"
    cmd = build_pi_command(
        settings,
        prompt=prompt,
        session_id=sid,
        provider=eff_provider,
        model=eff_model,
        thinking=thinking,
        skills=skills,
        read_only_tools=read_only_tools,
    )
    hb_timeout = float(
        heartbeat_timeout_sec if heartbeat_timeout_sec is not None else settings.pi_heartbeat_timeout_sec
    )
    cwd.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["NO_COLOR"] = "1"

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(cwd),
            env=env,
            start_new_session=True,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except OSError as exc:
        raise RuntimeError(f"无法启动 pi CLI ({settings.pi_bin}): {exc}") from exc

    if on_proc_started is not None:
        on_proc_started(proc)

    text_parts: list[str] = []
    tool_traces: list[str] = []
    stdout_buf = bytearray()
    last_heartbeat = time.monotonic()

    try:
        assert proc.stdout is not None
        while True:
            if cancel_event is not None and cancel_event.is_set():
                await _terminate_proc(proc)
                return {
                    "ok": False,
                    "cancelled": True,
                    "session_id": sid,
                    "provider": eff_provider,
                    "model": eff_model,
                    "used_fallback": route["used_fallback"],
                    "reply": "".join(text_parts).strip(),
                    "tool_traces": tool_traces,
                    "error": "cancelled",
                }
            wait_slice = min(1.0, max(0.05, hb_timeout - (time.monotonic() - last_heartbeat)))
            if time.monotonic() - last_heartbeat >= hb_timeout:
                await _terminate_proc(proc)
                return {
                    "ok": False,
                    "cancelled": False,
                    "session_id": sid,
                    "provider": eff_provider,
                    "model": eff_model,
                    "used_fallback": route["used_fallback"],
                    "reply": "".join(text_parts).strip(),
                    "tool_traces": tool_traces,
                    "error": f"Pi Agent 心跳超时（{hb_timeout:.0f}s 无输出，已终止防止假死）",
                }
            line_b = await _read_stdout_line(proc.stdout, stdout_buf, wait_slice)
            if line_b is None:
                continue
            if not line_b:
                break
            last_heartbeat = time.monotonic()
            raw_line = line_b.decode("utf-8", errors="replace").strip()
            if not raw_line:
                continue
            if raw_line.startswith("{"):
                try:
                    ev = json.loads(raw_line)
                except json.JSONDecodeError:
                    continue
                if isinstance(ev, dict):
                    delta, trace = _extract_pi_event_text(ev)
                    if delta:
                        text_parts.append(delta)
                        if on_text_delta is not None:
                            await on_text_delta(delta)
                    if trace:
                        tool_traces.append(trace)
                        if on_tool_trace is not None:
                            await on_tool_trace(trace)
            else:
                text_parts.append(raw_line + "\n")
                if on_text_delta is not None:
                    await on_text_delta(raw_line + "\n")

        stderr_b = await proc.stderr.read() if proc.stderr is not None else b""
        rc = await proc.wait()
        stderr_txt = stderr_b.decode("utf-8", errors="replace").strip()
        if rc != 0:
            return {
                "ok": False,
                "cancelled": False,
                "session_id": sid,
                "provider": eff_provider,
                "model": eff_model,
                "used_fallback": route["used_fallback"],
                "reply": "".join(text_parts).strip(),
                "tool_traces": tool_traces,
                "error": (stderr_txt or f"Pi Agent 退出码 {rc}")[:400],
            }
        return {
            "ok": True,
            "cancelled": False,
            "session_id": sid,
            "provider": eff_provider,
            "model": eff_model,
            "used_fallback": route["used_fallback"],
            "reply": "".join(text_parts).strip(),
            "tool_traces": tool_traces,
            "error": "",
        }
    except asyncio.CancelledError:
        await _terminate_proc(proc)
        raise
    except Exception:
        await _terminate_proc(proc)
        raise


async def run_l0_report_gate(
    settings: Settings,
    step_key: str,
    report_path: Path,
    *,
    canonical_code: str = "",
) -> dict[str, Any]:
    """Programmatically run skill L0 gate scripts (accept_report / lint_report / check_report)."""
    if not report_path.is_file():
        return {"passed": False, "exit_code": 2, "engine": "file_check", "output": "未生成报告文件"}

    candidates: list[tuple[str, Path, list[str]]] = []
    if step_key == "teardown":
        s_dir = settings.invest_skills_dir / "earnings-teardown" / "scripts"
        if (s_dir / "accept_report.py").is_file():
            args = ["--md", str(report_path)]
            code_clean = (canonical_code or "").strip()
            if code_clean:
                tr_dir = settings.ir_materials_dir / code_clean / "transcripts"
                if tr_dir.is_dir():
                    args.extend(["--transcripts-dir", str(tr_dir)])
            candidates.append(("accept_report.py", s_dir / "accept_report.py", args))
    elif step_key == "risk":
        s_dir = settings.invest_skills_dir / "risk-scan" / "scripts"
        if (s_dir / "check_report.py").is_file():
            candidates.append(("check_report.py", s_dir / "check_report.py", [str(report_path)]))
    elif step_key == "3r":
        s_dir = settings.invest_skills_dir / "3r-framework" / "scripts"
        if (s_dir / "lint_report.py").is_file():
            candidates.append(
                (
                    "lint_report.py",
                    s_dir / "lint_report.py",
                    ["--md", str(report_path), "--mode", "local"],
                )
            )

    if not candidates:
        size = report_path.stat().st_size
        passed = size >= 40
        return {
            "passed": passed,
            "exit_code": 0 if passed else 1,
            "engine": "basic_markdown_check",
            "output": f"报告已落盘 ({size} bytes)，未发现对应外部 L0 脚本。",
        }

    name, script, extra_args = candidates[0]
    proc: asyncio.subprocess.Process | None = None
    try:
        proc = await asyncio.create_subprocess_exec(
            settings.uv_bin,
            "run",
            "python",
            str(script),
            *extra_args,
            start_new_session=True,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        out_b, _ = await asyncio.wait_for(proc.communicate(), timeout=60.0)
        rc = proc.returncode or 0
        out = out_b.decode("utf-8", errors="replace").strip()[-1200:]
        return {
            "passed": rc == 0,
            "exit_code": rc,
            "engine": name,
            "output": out,
        }
    except asyncio.CancelledError:
        if proc is not None:
            await _terminate_proc(proc)
        raise
    except (OSError, asyncio.TimeoutError) as exc:
        if proc is not None:
            await _terminate_proc(proc)
        return {
            "passed": False,
            "exit_code": 124,
            "engine": name,
            "output": f"L0 门禁执行异常：{exc}",
        }
