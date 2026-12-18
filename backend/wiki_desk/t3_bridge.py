"""Bridge to local t3 CLI for isolated Wiki companion Q&A."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any

from .config import Settings, filter_supported_options

THREAD_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9:_./-]{0,199}$")
SAFE_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_./:-]{0,127}$")
SAFE_OPT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


class T3BridgeError(Exception):
    pass


def _is_missing_project_error(stderr: str, stdout: str) -> bool:
    combined = f"{stderr}\n{stdout}".lower()
    return "no t3 code project matches" in combined


async def ensure_t3_project(settings: Settings) -> None:
    """Register settings.t3_project in T3 Code if not yet added (idempotent)."""
    raw = (settings.t3_project or "").strip()
    if not raw:
        raise T3BridgeError("未配置 T3 工作目录 (t3_project)")
    room = Path(raw).expanduser().resolve()
    room.mkdir(parents=True, exist_ok=True)
    rc, stdout, stderr = await _run_t3(
        settings.t3_bin,
        ["project", "add", "--title", "Wiki Desk 伴读", str(room)],
        timeout=20.0,
    )
    if rc == 0:
        return
    combined = f"{stderr}\n{stdout}".lower()
    if "projectalreadyexistserror" in combined or "already exists" in combined:
        return
    raise T3BridgeError(stderr.strip() or stdout.strip() or f"t3 project add failed ({rc})")


async def _run_t3(
    t3_bin: str,
    args: list[str],
    *,
    stdin_text: str | None = None,
    timeout: float = 120.0,
) -> tuple[int, str, str]:
    try:
        proc = await asyncio.create_subprocess_exec(
            t3_bin,
            *args,
            stdin=asyncio.subprocess.PIPE if stdin_text is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except OSError as exc:
        raise T3BridgeError(f"无法启动本机 t3 CLI ({t3_bin}): {exc}") from exc

    stdin_bytes = stdin_text.encode("utf-8") if stdin_text is not None else None
    try:
        out_b, err_b = await asyncio.wait_for(proc.communicate(input=stdin_bytes), timeout=timeout)
    except asyncio.TimeoutError as exc:
        proc.kill()
        await proc.wait()
        raise T3BridgeError(f"T3 回复超时 ({timeout:.0f}s)") from exc

    return (
        proc.returncode or 0,
        out_b.decode("utf-8", errors="replace"),
        err_b.decode("utf-8", errors="replace"),
    )


def _extract_text(value: Any) -> str | None:
    if isinstance(value, str):
        s = value.strip()
        return s if s else None
    if isinstance(value, dict):
        for key in ("text", "content", "reply", "message"):
            inner = value.get(key)
            if isinstance(inner, str) and inner.strip():
                return inner.strip()
    return None


def _extract_thread_meta(payload: Any) -> tuple[str | None, str | None]:
    if not isinstance(payload, dict):
        return None, None
    tid = payload.get("threadId") or payload.get("id")
    link = payload.get("link")
    t_obj = payload.get("thread")
    if isinstance(t_obj, dict):
        tid = tid or t_obj.get("threadId") or t_obj.get("id")
        link = link or t_obj.get("link")
    return (
        tid.strip() if isinstance(tid, str) and tid.strip() else None,
        link.strip() if isinstance(link, str) and link.strip() else None,
    )


def _extract_reply(payload: Any) -> tuple[str | None, str | None]:
    if not isinstance(payload, dict):
        return None, None
    err_msg: str | None = None
    err_val = payload.get("error")
    if isinstance(err_val, str) and err_val.strip():
        err_msg = err_val.strip()
    elif isinstance(err_val, dict):
        err_msg = _extract_text(err_val) or json.dumps(err_val, ensure_ascii=False)

    for key in ("reply", "text", "message", "assistantMessage", "output"):
        txt = _extract_text(payload.get(key))
        if txt:
            return txt, err_msg

    messages = payload.get("messages")
    if isinstance(messages, list):
        for msg in reversed(messages):
            if not isinstance(msg, dict):
                continue
            role = msg.get("role")
            if role == "user":
                break
            if role == "assistant":
                txt = _extract_text(msg)
                if txt:
                    return txt, err_msg
    return None, err_msg


async def fetch_latest_t3_reply(settings: Settings, thread_id: str) -> dict[str, Any]:
    tid = thread_id.strip()
    if not THREAD_ID_RE.match(tid):
        raise T3BridgeError("无效的 thread_id")
    rc, stdout, stderr = await _run_t3(
        settings.t3_bin,
        ["thread", "show", "--json", "--messages", "12", tid],
        timeout=20.0,
    )
    if rc != 0:
        raise T3BridgeError(stderr.strip() or stdout.strip() or f"t3 thread show failed ({rc})")
    payload = json.loads(stdout)
    _, link = _extract_thread_meta(payload)
    reply, err_msg = _extract_reply(payload)
    t_obj = payload.get("thread") if isinstance(payload.get("thread"), dict) else {}
    raw_status = str(t_obj.get("status") or payload.get("status") or "").strip().lower()
    active_run_id = t_obj.get("activeRunId") or payload.get("activeRunId")
    if active_run_id or raw_status in ("running", "pending", "in_progress"):
        status = "running"
    elif raw_status in ("error", "failed") or (err_msg and not reply):
        status = "error"
    elif raw_status in ("completed", "done") or reply:
        status = "completed"
    else:
        status = "running"
    return {
        "thread_id": tid,
        "thread_link": link,
        "reply": reply or "",
        "error": err_msg,
        "status": status,
    }


async def ask_via_t3(
    settings: Settings,
    *,
    prompt: str,
    title: str,
    existing_thread_id: str | None = None,
    fallback_prompt: str | None = None,
    provider: str | None = None,
    model: str | None = None,
    options: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Synchronous-wait T3 Code turn isolated in settings.t3_project; self-heals deleted threads and unregistered projects."""
    p = (provider or settings.t3_provider or "").strip()
    m = (model or settings.t3_model or "").strip()
    filtered_opts = filter_supported_options(settings.t3_model_catalog, p, m, options)

    if existing_thread_id and THREAD_ID_RE.match(existing_thread_id.strip()):
        tid = existing_thread_id.strip()
        try:
            rc, stdout, stderr = await _run_t3(
                settings.t3_bin,
                ["thread", "send", "--wait", "--json", tid, "-"],
                stdin_text=prompt,
                timeout=settings.t3_timeout_sec,
            )
            if rc in (0, 2):
                payload = json.loads(stdout) if stdout.strip().startswith("{") else {}
                _, link = _extract_thread_meta(payload)
                reply, err_msg = _extract_reply(payload)
                if not reply and not err_msg:
                    shown = await fetch_latest_t3_reply(settings, tid)
                    reply = shown.get("reply") or ""
                    link = link or shown.get("thread_link")
                if reply:
                    return {
                        "ok": True,
                        "status": "completed",
                        "thread_id": tid,
                        "thread_link": link,
                        "reply": reply,
                        "provider": p,
                        "model": m,
                    }
        except (T3BridgeError, json.JSONDecodeError):
            pass

    args = ["thread", "start", "--wait", "--json"]
    clean_title = title.replace("\n", " ").replace("\r", " ").strip()[:100]
    if clean_title:
        args.extend(["--title", clean_title])
    if p and m and SAFE_SLUG_RE.match(p) and SAFE_SLUG_RE.match(m):
        args.extend(["--provider", p, "--model", m])
        for k, v in filtered_opts.items():
            if SAFE_OPT_RE.match(k) and SAFE_OPT_RE.match(v):
                args.extend(["--option", f"{k}={v}"])
    args.extend([settings.t3_project, "-"])

    start_prompt = (fallback_prompt or prompt) if existing_thread_id else prompt
    rc, stdout, stderr = await _run_t3(
        settings.t3_bin,
        args,
        stdin_text=start_prompt,
        timeout=settings.t3_timeout_sec,
    )
    if rc not in (0, 2) and _is_missing_project_error(stderr, stdout):
        await ensure_t3_project(settings)
        rc, stdout, stderr = await _run_t3(
            settings.t3_bin,
            args,
            stdin_text=start_prompt,
            timeout=settings.t3_timeout_sec,
        )
    if rc not in (0, 2):
        raise T3BridgeError(stderr.strip() or stdout.strip() or f"t3 thread start failed ({rc})")

    try:
        payload = json.loads(stdout)
    except json.JSONDecodeError as exc:
        raise T3BridgeError(f"t3 返回非 JSON: {stdout[:200]}") from exc

    tid, link = _extract_thread_meta(payload)
    if not tid:
        raise T3BridgeError("t3 未返回 threadId")
    reply, err_msg = _extract_reply(payload)
    if err_msg and not reply:
        raise T3BridgeError(err_msg)
    if not reply:
        shown = await fetch_latest_t3_reply(settings, tid)
        reply = shown.get("reply") or ""
        link = link or shown.get("thread_link")
    return {
        "ok": True,
        "status": "completed",
        "thread_id": tid,
        "thread_link": link,
        "reply": reply,
        "provider": p,
        "model": m,
    }
