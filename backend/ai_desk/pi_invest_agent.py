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

from .config import (
    DEFAULT_INVEST_SKILLS,
    DEFAULT_PI_API_STYLE,
    PI_PROVIDER_ENV_KEYS,
    Settings,
    load_pi_model_catalog,
)
from .pi_auth import ensure_pi_route_ready, resolve_pi_fallback_route, resolve_pi_provider_api_key


_PI_AUTH_ERROR_MARKERS = (
    "oauth refresh failed",
    "sign-in is no longer valid",
    "invalid_grant",
    "invalid_state",
    "run /login",
    "unauthorized",
    "token expired",
    "授权已失效",
    "授权已过期",
)


def is_pi_auth_error(err_text: str) -> bool:
    """Return True if an error string indicates expired/invalid Pi OAuth credentials."""
    low = (err_text or "").lower()
    return any(marker in low for marker in _PI_AUTH_ERROR_MARKERS)


class PiBridgeError(RuntimeError):
    """Raised when an isolated Pi Agent turn fails or cannot start."""

    def __init__(self, message: str, *, auth_error: bool = False) -> None:
        super().__init__(message)
        self.message = message
        self.auth_error = auth_error

STEP_SKILL_MAP: dict[str, tuple[str, ...]] = {
    "prep": ("invest-shared", "data-pipeline"),
    "3r": ("invest-shared", "3r-framework"),
    "risk": ("invest-shared", "risk-scan"),
    "teardown": ("invest-shared", "earnings-teardown"),
    "l2_blind": ("invest-shared", "3r-framework", "risk-scan", "earnings-teardown"),
    "qa": (*DEFAULT_INVEST_SKILLS, "portfolio-tracker", "llm-wiki"),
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


def _write_isolated_models_json(
    agent_dir: Path,
    base_pi_dir: Path,
    *,
    provider: str,
    model: str,
    base_url: str,
    api_key: str,
    api_style: str,
) -> None:
    """Merge host models.json (read-only) with an isolated custom provider override inside agent_dir."""
    dest = agent_dir / "models.json"
    merged: dict[str, Any] = {"providers": {}}
    host_models = base_pi_dir / "models.json"
    if host_models.is_file():
        try:
            raw = json.loads(host_models.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                merged = dict(raw)
                if not isinstance(merged.get("providers"), dict):
                    merged["providers"] = {}
                else:
                    merged["providers"] = dict(merged["providers"])
        except (OSError, json.JSONDecodeError):
            merged = {"providers": {}}

    prov_entry: dict[str, Any] = {
        "baseUrl": base_url.rstrip("/"),
        "api": (api_style or DEFAULT_PI_API_STYLE).strip() or DEFAULT_PI_API_STYLE,
        "apiKey": api_key.strip() if api_key.strip() else "no-key",
        "models": [{"id": model, "name": model}] if model else [],
    }
    merged["providers"][provider] = prov_entry

    if dest.is_symlink():
        try:
            dest.unlink()
        except OSError:
            pass
    dest.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        dest.chmod(0o600)
    except OSError:
        pass


def _prepare_isolated_agent_dir(
    settings: Settings,
    agent_dir: Path,
    provider: str,
    *,
    model: str = "",
    base_url: str = "",
    api_key: str = "",
    api_style: str = DEFAULT_PI_API_STYLE,
) -> list[str]:
    """Symlink only read-only auth/model catalogs into the isolated agent dir.

    Never links settings.json, sessions/, hippocamp.ts, or orca-*.ts.
    When custom base_url is configured, writes an isolated models.json inside agent_dir
    without mutating host ~/.pi/agent/models.json.
    Returns extra CLI args (e.g. `-e .../magpie.ts` when provider == 'magpie').
    """
    agent_dir.mkdir(parents=True, exist_ok=True)
    base_pi_dir = settings.pi_auth_file.parent
    extra_args: list[str] = []

    clean_base_url = (base_url or "").strip().rstrip("/")
    symlink_names = ("auth.json", "models-store.json") if clean_base_url else ("auth.json", "models.json", "models-store.json")

    if base_pi_dir.is_dir():
        for fname in symlink_names:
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
                elif dest.exists() and fname == "models.json":
                    dest.unlink()
                if not dest.exists() and not dest.is_symlink():
                    dest.symlink_to(src.resolve())
            except OSError:
                continue

        if (provider or "").strip() == "magpie":
            magpie_ext = base_pi_dir / "extensions" / "magpie.ts"
            if magpie_ext.is_file():
                extra_args.extend(["-e", str(magpie_ext.resolve())])

    if clean_base_url and (provider or "").strip():
        _write_isolated_models_json(
            agent_dir,
            base_pi_dir,
            provider=provider.strip(),
            model=(model or "").strip(),
            base_url=clean_base_url,
            api_key=api_key,
            api_style=api_style,
        )
    return extra_args


def build_pi_env(
    settings: Settings,
    *,
    store: Any | None = None,
    provider: str,
    api_key: str = "",
    extra_env: dict[str, str] | None = None,
) -> dict[str, str]:
    """Build subprocess env for isolated Pi CLI, injecting provider API key via env (never CLI args)."""
    env = dict(os.environ)
    env["NO_COLOR"] = "1"
    if extra_env:
        for k, v in extra_env.items():
            if k and v is not None and str(v) != "":
                env[str(k)] = str(v)
    resolved_key = resolve_pi_provider_api_key(
        settings,
        store=store,
        provider=provider,
        explicit_api_key=api_key,
    )
    if resolved_key:
        for env_name in PI_PROVIDER_ENV_KEYS.get(provider, ()):
            env[env_name] = resolved_key
    return env


def build_pi_command(
    settings: Settings,
    *,
    prompt: str,
    session_id: str,
    provider: str,
    model: str,
    thinking: str | None = None,
    base_url: str = "",
    api_key: str = "",
    api_style: str = DEFAULT_PI_API_STYLE,
    skills: tuple[str, ...] = DEFAULT_INVEST_SKILLS,
    read_only_tools: bool = False,
    no_tools: bool = False,
    no_session: bool = False,
    system_prompt: str = "",
    include_invest_redlines: bool = True,
) -> list[str]:
    """Build strictly isolated Pi CLI invocation using explicit allowlists."""
    agent_dir = Path(settings.pi_invest_agent_dir or (settings.data_dir / "pi-invest-agent"))
    extra_ext_args = _prepare_isolated_agent_dir(
        settings,
        agent_dir,
        provider,
        model=model,
        base_url=base_url,
        api_key=api_key,
        api_style=api_style,
    )

    cmd = [
        settings.pi_bin,
        "--agent-dir",
        str(agent_dir),
    ]
    if no_session:
        cmd.append("--no-session")
    else:
        sessions_dir = agent_dir / "sessions"
        sessions_dir.mkdir(parents=True, exist_ok=True)
        cmd.extend(["--session-dir", str(sessions_dir), "--session-id", session_id])

    cmd.extend([
        "--no-mcp",
        "--no-extensions",
        *extra_ext_args,
        "--no-context-files",
        "--no-skills",
    ])
    for skill_name in skills:
        skill_dir = settings.invest_skills_dir / skill_name
        if not skill_dir.is_dir():
            skill_dir = settings.builtin_skills_dir / skill_name
        if skill_dir.is_dir():
            cmd.extend(["--skill", str(skill_dir)])

    if no_tools:
        cmd.append("--no-tools")
    elif read_only_tools:
        cmd.extend(["--tools", "read,bash,grep,find,ls"])
    cmd.extend(["--provider", provider, "--model", model])
    eff_thinking = (thinking if thinking is not None else settings.pi_thinking).strip().lower()
    if eff_thinking:
        cmd.extend(["--thinking", eff_thinking])
    if include_invest_redlines:
        cmd.extend(["--append-system-prompt", ISOLATED_SYSTEM_REDLINES])
    if system_prompt.strip():
        cmd.extend(["--append-system-prompt", system_prompt.strip()])
    cmd.extend(["--mode", "json", "-p", "--", prompt])
    return cmd


def _extract_pi_event_error(ev: dict[str, Any]) -> str:
    """Extract error message from a Pi JSON event line (including stopReason == 'error')."""
    etype = str(ev.get("type") or "").lower()
    if etype in ("error", "agent_error", "turn_error"):
        return str(ev.get("errorMessage") or ev.get("error") or ev.get("message") or "").strip()
    if etype in ("message_start", "message_end", "turn_end", "result"):
        msg = ev.get("message") if isinstance(ev.get("message"), dict) else {}
        if str(msg.get("stopReason") or "").lower() == "error" or msg.get("errorMessage"):
            return str(msg.get("errorMessage") or msg.get("error") or "Pi 模型调用出错").strip()
    if etype == "agent_end":
        msgs = ev.get("messages")
        if isinstance(msgs, list):
            for msg in reversed(msgs):
                if isinstance(msg, dict) and str(msg.get("role") or "").lower() == "assistant":
                    if str(msg.get("stopReason") or "").lower() == "error" or msg.get("errorMessage"):
                        return str(msg.get("errorMessage") or msg.get("error") or "Pi 模型调用出错").strip()
                    break
    return ""


def _is_assistant_success_event(ev: dict[str, Any]) -> bool:
    etype = str(ev.get("type") or "").lower()
    if etype not in ("message_end", "turn_end"):
        return False
    msg = ev.get("message") if isinstance(ev.get("message"), dict) else {}
    if str(msg.get("role") or "").lower() != "assistant":
        return False
    stop_reason = str(msg.get("stopReason") or "").lower()
    return bool(stop_reason and stop_reason != "error" and not msg.get("errorMessage"))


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


async def _exec_pi_subprocess(
    settings: Settings,
    *,
    prompt: str,
    cwd: Path,
    store: Any | None,
    session_id: str,
    provider: str,
    model: str,
    thinking: str | None,
    base_url: str,
    api_key: str,
    api_style: str,
    skills: tuple[str, ...],
    read_only_tools: bool,
    no_tools: bool,
    no_session: bool,
    system_prompt: str,
    include_invest_redlines: bool,
    used_fallback: bool,
    fallback_reason: str,
    hb_timeout: float,
    on_text_delta: Callable[[str], Awaitable[None]] | None,
    on_tool_trace: Callable[[str], Awaitable[None]] | None,
    on_proc_started: Callable[[asyncio.subprocess.Process], None] | None,
    cancel_event: asyncio.Event | None,
    extra_env: dict[str, str] | None = None,
) -> dict[str, Any]:
    cmd = build_pi_command(
        settings,
        prompt=prompt,
        session_id=session_id,
        provider=provider,
        model=model,
        thinking=thinking,
        base_url=base_url,
        api_key=api_key,
        api_style=api_style,
        skills=skills,
        read_only_tools=read_only_tools,
        no_tools=no_tools,
        no_session=no_session,
        system_prompt=system_prompt,
        include_invest_redlines=include_invest_redlines,
    )
    cwd.mkdir(parents=True, exist_ok=True)
    env = build_pi_env(
        settings,
        store=store,
        provider=provider,
        api_key=api_key,
        extra_env=extra_env,
    )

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
    last_stream_error = ""

    try:
        assert proc.stdout is not None
        while True:
            if cancel_event is not None and cancel_event.is_set():
                await _terminate_proc(proc)
                return {
                    "ok": False,
                    "cancelled": True,
                    "session_id": session_id,
                    "provider": provider,
                    "model": model,
                    "used_fallback": used_fallback,
                    "fallback_reason": fallback_reason,
                    "auth_error": False,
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
                    "session_id": session_id,
                    "provider": provider,
                    "model": model,
                    "used_fallback": used_fallback,
                    "fallback_reason": fallback_reason,
                    "auth_error": False,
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
                    ev_err = _extract_pi_event_error(ev)
                    if ev_err:
                        last_stream_error = ev_err
                    elif _is_assistant_success_event(ev):
                        last_stream_error = ""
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
            err_raw = (last_stream_error or stderr_txt or f"Pi Agent 退出码 {rc}")[:400]
            return {
                "ok": False,
                "cancelled": False,
                "session_id": session_id,
                "provider": provider,
                "model": model,
                "used_fallback": used_fallback,
                "fallback_reason": fallback_reason,
                "auth_error": is_pi_auth_error(last_stream_error or stderr_txt),
                "reply": "".join(text_parts).strip(),
                "tool_traces": tool_traces,
                "error": err_raw,
            }
        if last_stream_error:
            return {
                "ok": False,
                "cancelled": False,
                "session_id": session_id,
                "provider": provider,
                "model": model,
                "used_fallback": used_fallback,
                "fallback_reason": fallback_reason,
                "auth_error": is_pi_auth_error(last_stream_error),
                "reply": "".join(text_parts).strip(),
                "tool_traces": tool_traces,
                "error": last_stream_error[:400],
            }
        return {
            "ok": True,
            "cancelled": False,
            "session_id": session_id,
            "provider": provider,
            "model": model,
            "used_fallback": used_fallback,
            "fallback_reason": fallback_reason,
            "auth_error": False,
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
    api_key: str = "",
    base_url: str = "",
    api_style: str = "",
    skills: tuple[str, ...] = DEFAULT_INVEST_SKILLS,
    read_only_tools: bool = False,
    no_tools: bool = False,
    no_session: bool = False,
    system_prompt: str = "",
    include_invest_redlines: bool = True,
    allow_fallback: bool = False,
    heartbeat_timeout_sec: float | None = None,
    on_text_delta: Callable[[str], Awaitable[None]] | None = None,
    on_tool_trace: Callable[[str], Awaitable[None]] | None = None,
    on_proc_started: Callable[[asyncio.subprocess.Process], None] | None = None,
    check_runner_fn: Callable[[str, str], Awaitable[tuple[int, str, str]]] | None = None,
    cancel_event: asyncio.Event | None = None,
    extra_env: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Run an isolated Pi agent turn with OAuth fail-fast gate, runtime error surfacing, and heartbeat watchdog."""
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
    used_fb = bool(route.get("used_fallback", False))
    fb_reason = str(route.get("fallback_reason") or "")

    pi_cfg: dict[str, Any] = {}
    if store is not None and hasattr(store, "get_pi_agent_config"):
        try:
            raw_cfg = store.get_pi_agent_config()
            if isinstance(raw_cfg, dict):
                pi_cfg = raw_cfg
        except Exception:
            pi_cfg = {}

    eff_api_key = resolve_pi_provider_api_key(
        settings,
        store=store,
        provider=eff_provider,
        explicit_api_key=api_key,
    )
    eff_base_url = (base_url or "").strip()
    if not eff_base_url:
        saved_prov = str(pi_cfg.get("provider") or "").strip()
        if not saved_prov or saved_prov == eff_provider:
            eff_base_url = str(pi_cfg.get("base_url") or settings.pi_base_url or "").strip()
    if not eff_base_url and eff_provider == "ollama":
        eff_base_url = settings.ollama_base_url
    eff_api_style = (api_style or str(pi_cfg.get("api_style") or settings.pi_api_style or DEFAULT_PI_API_STYLE)).strip()

    sid = session_id or f"pi-{uuid.uuid4().hex[:10]}"
    hb_timeout = float(
        heartbeat_timeout_sec if heartbeat_timeout_sec is not None else settings.pi_heartbeat_timeout_sec
    )
    res = await _exec_pi_subprocess(
        settings,
        prompt=prompt,
        cwd=cwd,
        store=store,
        session_id=sid,
        provider=eff_provider,
        model=eff_model,
        thinking=thinking,
        base_url=eff_base_url,
        api_key=eff_api_key,
        api_style=eff_api_style,
        skills=skills,
        read_only_tools=read_only_tools,
        no_tools=no_tools,
        no_session=no_session,
        system_prompt=system_prompt,
        include_invest_redlines=include_invest_redlines,
        used_fallback=used_fb,
        fallback_reason=fb_reason,
        hb_timeout=hb_timeout,
        on_text_delta=on_text_delta,
        on_tool_trace=on_tool_trace,
        on_proc_started=on_proc_started,
        cancel_event=cancel_event,
        extra_env=extra_env,
    )

    if (
        not res["ok"]
        and not res["cancelled"]
        and not used_fb
        and allow_fallback
        and not res["reply"]
        and (res.get("auth_error") or eff_provider == "google-ai-ultra")
    ):
        primary_err = str(res.get("error") or "")
        fb_provider, fb_model = resolve_pi_fallback_route(settings, store=store, pi_cfg=pi_cfg)
        if fb_provider and fb_model and (fb_provider, fb_model) != (eff_provider, eff_model):
            switch_trace = f"主路由 {eff_provider}/{eff_model} 失败，已自动切换备用路由 {fb_provider}/{fb_model}"
            if on_tool_trace is not None:
                await on_tool_trace(switch_trace)
            fb_api_key = resolve_pi_provider_api_key(settings, store=store, provider=fb_provider)
            fb_base_url = settings.ollama_base_url if fb_provider == "ollama" else ""
            fb_sid = f"{sid}-fb"
            fb_res = await _exec_pi_subprocess(
                settings,
                prompt=prompt,
                cwd=cwd,
                store=store,
                session_id=fb_sid,
                provider=fb_provider,
                model=fb_model,
                thinking=thinking,
                base_url=fb_base_url,
                api_key=fb_api_key,
                api_style=eff_api_style,
                skills=skills,
                read_only_tools=read_only_tools,
                no_tools=no_tools,
                no_session=no_session,
                system_prompt=system_prompt,
                include_invest_redlines=include_invest_redlines,
                used_fallback=True,
                fallback_reason=primary_err,
                hb_timeout=hb_timeout,
                on_text_delta=on_text_delta,
                on_tool_trace=on_tool_trace,
                on_proc_started=on_proc_started,
                cancel_event=cancel_event,
                extra_env=extra_env,
            )
            fb_res["tool_traces"] = [*res["tool_traces"], switch_trace, *fb_res["tool_traces"]]
            if fb_res["ok"]:
                return fb_res
            formatted_primary = (
                f"Google AI Ultra 授权已失效，请重新登录后重试（{primary_err}）"
                if res.get("auth_error") and "授权已失效" not in primary_err
                else primary_err
            )
            return {
                **fb_res,
                "auth_error": bool(res.get("auth_error")),
                "error": f"{formatted_primary}；备用路由 {fb_provider}/{fb_model} 亦失败：{fb_res['error']}"[:400],
            }

    if not res["ok"] and not res["cancelled"] and res.get("auth_error"):
        raw_err = str(res.get("error") or "")
        if "授权已失效" not in raw_err:
            res["error"] = f"Google AI Ultra 授权已失效，请重新登录后重试（{raw_err}）"[:400]
    return res


async def run_l0_report_gate(
    settings: Settings,
    step_key: str,
    report_path: Path,
    *,
    canonical_code: str = "",
    extra_env: dict[str, str] | None = None,
    full_log_path: Path | None = None,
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
    gate_env = dict(os.environ)
    if extra_env:
        for k, v in extra_env.items():
            if k and v is not None and str(v) != "":
                gate_env[str(k)] = str(v)
    try:
        proc = await asyncio.create_subprocess_exec(
            settings.uv_bin,
            "run",
            "python",
            str(script),
            *extra_args,
            env=gate_env,
            start_new_session=True,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        out_b, _ = await asyncio.wait_for(proc.communicate(), timeout=60.0)
        rc = proc.returncode or 0
        full_out = out_b.decode("utf-8", errors="replace")
        if full_log_path is not None:
            try:
                full_log_path.parent.mkdir(parents=True, exist_ok=True)
                full_log_path.write_text(full_out, encoding="utf-8")
            except OSError:
                pass
        out = full_out.strip()[-1200:]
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


async def ask_via_pi(
    settings: Settings,
    *,
    prompt: str,
    system_instruction: str = "",
    store: Any | None = None,
    session_id: str | None = None,
    provider: str | None = None,
    model: str | None = None,
    thinking: str | None = None,
    api_key: str = "",
    base_url: str = "",
    api_style: str = "",
    skills: tuple[str, ...] | None = None,
    read_only_tools: bool = False,
    no_tools: bool = False,
    no_session: bool = False,
    include_invest_redlines: bool = True,
    allow_fallback: bool | None = None,
    heartbeat_timeout_sec: float | None = None,
    on_text_delta: Callable[[str], Awaitable[None]] | None = None,
    on_tool_trace: Callable[[str], Awaitable[None]] | None = None,
    on_proc_started: Callable[[asyncio.subprocess.Process], None] | None = None,
    check_runner_fn: Callable[[str, str], Awaitable[tuple[int, str, str]]] | None = None,
    cancel_event: asyncio.Event | None = None,
    extra_env: dict[str, str] | None = None,
) -> dict[str, Any]:
    """High-level bridge invoking the isolated Pi Agent with saved config defaults."""
    pi_cfg: dict[str, Any] = {}
    if store is not None and hasattr(store, "get_pi_agent_config"):
        try:
            raw_cfg = store.get_pi_agent_config()
            if isinstance(raw_cfg, dict):
                pi_cfg = raw_cfg
        except Exception:
            pi_cfg = {}

    eff_provider = (provider or pi_cfg.get("provider") or settings.pi_provider).strip()
    eff_model = (model or pi_cfg.get("model") or settings.pi_model).strip()
    eff_thinking = (
        thinking if thinking is not None and thinking.strip() != "" else str(pi_cfg.get("thinking") or settings.pi_thinking)
    ).strip()
    eff_allow_fallback = (
        bool(allow_fallback)
        if allow_fallback is not None
        else bool(pi_cfg.get("auto_fallback", True))
    )
    eff_skills: tuple[str, ...] = (
        skills
        if skills is not None
        else tuple(str(s).strip() for s in (pi_cfg.get("skills") or DEFAULT_INVEST_SKILLS) if str(s).strip())
    )
    eff_hb = (
        float(heartbeat_timeout_sec)
        if heartbeat_timeout_sec is not None
        else float(pi_cfg.get("heartbeat_timeout_sec") or settings.pi_heartbeat_timeout_sec)
    )
    agent_dir = Path(settings.pi_invest_agent_dir or (settings.data_dir / "pi-invest-agent"))
    cwd = agent_dir / "workspace"
    res = await run_pi_json_turn(
        settings,
        prompt=prompt,
        cwd=cwd,
        store=store,
        session_id=session_id,
        provider=eff_provider,
        model=eff_model,
        thinking=eff_thinking,
        api_key=api_key,
        base_url=base_url,
        api_style=api_style,
        skills=eff_skills,
        read_only_tools=read_only_tools,
        no_tools=no_tools,
        no_session=no_session,
        system_prompt=system_instruction,
        include_invest_redlines=include_invest_redlines,
        allow_fallback=eff_allow_fallback,
        heartbeat_timeout_sec=eff_hb,
        on_text_delta=on_text_delta,
        on_tool_trace=on_tool_trace,
        on_proc_started=on_proc_started,
        check_runner_fn=check_runner_fn,
        cancel_event=cancel_event,
    )
    if not res.get("ok") and not res.get("cancelled"):
        raise PiBridgeError(
            str(res.get("error") or "Pi Agent 执行失败"),
            auth_error=bool(res.get("auth_error", False)),
        )
    return {
        "reply": str(res.get("reply") or ""),
        "session_id": str(res.get("session_id") or session_id or ""),
        "provider": str(res.get("provider") or eff_provider),
        "model": str(res.get("model") or eff_model),
        "used_fallback": bool(res.get("used_fallback", False)),
        "fallback_reason": str(res.get("fallback_reason") or ""),
        "tool_traces": list(res.get("tool_traces") or []),
        "cancelled": bool(res.get("cancelled", False)),
    }


async def list_pi_cli_models(
    settings: Settings,
    *,
    provider: str = "",
) -> list[dict[str, str]]:
    """Query `pi --list-models` (with fast catalog fallback in pytest or on CLI error)."""
    filt = (provider or "").strip()
    if "PYTEST_CURRENT_TEST" not in os.environ:
        proc: asyncio.subprocess.Process | None = None
        try:
            proc = await asyncio.create_subprocess_exec(
                settings.pi_bin,
                "--list-models",
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            out_b, _ = await asyncio.wait_for(proc.communicate(), timeout=5.0)
            if proc.returncode == 0 and out_b:
                parsed: list[dict[str, str]] = []
                for idx, raw_ln in enumerate(out_b.decode("utf-8", errors="replace").splitlines()):
                    ln = raw_ln.strip()
                    if not ln or (idx == 0 and ln.lower().startswith("provider")):
                        continue
                    cols = ln.split()
                    if len(cols) < 2:
                        continue
                    pname, mid = cols[0], cols[1]
                    if filt and pname != filt:
                        continue
                    lbl = mid if filt else f"{pname}/{mid}"
                    parsed.append({"id": mid, "label": lbl})
                if parsed:
                    return parsed
        except (OSError, asyncio.TimeoutError):
            if proc is not None and proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass

    catalog = load_pi_model_catalog(settings.pi_auth_file)
    out: list[dict[str, str]] = []
    for entry in catalog:
        pname = str(entry.get("provider") or "")
        if filt and pname != filt:
            continue
        for m in entry.get("models") or []:
            if isinstance(m, dict) and m.get("id"):
                mid = str(m["id"])
                lbl = str(m.get("label") or mid)
                out.append({"id": mid, "label": lbl if filt else f"{pname}/{lbl}"})
    return out
