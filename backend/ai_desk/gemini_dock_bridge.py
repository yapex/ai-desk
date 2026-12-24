"""Async HTTP gateway client to local GeminiDock v2.0 daemon (`geminidockd`)."""

from __future__ import annotations

import json
from typing import Any

import httpx

from .config import (
    DEFAULT_GEMINI_DOCK_APP_ID,
    DEFAULT_GEMINI_DOCK_LANE,
    DEFAULT_GEMINI_DOCK_URL,
    Settings,
    map_container_to_host_path,
)

DEFAULT_GEMINI_DOCK_MODEL = "gemini-app-current"

_EXIT_MESSAGES: dict[int, str] = {
    2: "GeminiDock 请求参数或模型校验不匹配",
    10: "缺少 macOS 辅助功能权限（请打开「系统设置 → 隐私与安全性 → 设备控制与数据访问」勾选 GeminiDock.app 与 gemini-ax-helper）",
    11: "本机 /Applications/Gemini.app 未运行或无法访问主窗口",
    12: "Gemini.app 无法新建或切换到任务（Task）模式对话",
    13: "工作目录未在 Gemini.app 关联或当前无空闲会话槽位",
    14: "向 Gemini.app 写入或发送任务提示词失败",
    15: "gemini-ax-helper 辅助程序执行异常",
    16: "Gemini.app 提前停止且未写出末行 DONE 标记",
    17: "Gemini.app 停在「需要注意」确认卡（等待超时）",
    18: "GeminiDock 目标复用会话当前繁忙或不可用",
    19: "Gemini.app 侧边栏会话失联",
    124: "Gemini.app 生成结果超时，请稍后重试",
}


class GeminiDockError(Exception):
    pass


class GeminiDockCancelConflictError(GeminiDockError):
    def __init__(self, message: str, status_code: int = 409) -> None:
        super().__init__(message)
        self.status_code = status_code


def resolve_gemini_dock_url(settings: Settings, override: str | None = None) -> str:
    raw = (override or "").strip()
    lower = raw.lower()
    if lower.startswith("http://") or lower.startswith("https://"):
        return raw.rstrip("/")
    configured = (getattr(settings, "gemini_dock_url", "") or DEFAULT_GEMINI_DOCK_URL).strip()
    return configured.rstrip("/") or DEFAULT_GEMINI_DOCK_URL


def _safe_parse_json(resp: httpx.Response) -> dict[str, Any] | None:
    try:
        parsed = resp.json()
    except (ValueError, json.JSONDecodeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _format_dock_error(status_code: int, payload: dict[str, Any] | None, raw_text: str) -> str:
    rc_raw = payload.get("exit_code") if isinstance(payload, dict) else None
    try:
        rc = int(rc_raw) if rc_raw is not None else None
    except (TypeError, ValueError):
        rc = None

    err_msg = str((payload or {}).get("error") or "").strip()
    if not err_msg and rc is not None:
        err_msg = _EXIT_MESSAGES.get(rc, "")
    if not err_msg:
        tail = (raw_text or "").strip()[-240:]
        err_msg = tail or f"GeminiDock 控制面请求失败（HTTP {status_code}）"

    if rc is not None and str(rc) not in err_msg:
        return f"{err_msg}（exit_code={rc}）"
    return err_msg


def _build_dock_client(
    url: str,
    timeout: httpx.Timeout,
    transport: httpx.AsyncBaseTransport | None,
) -> httpx.AsyncClient:
    kwargs: dict[str, Any] = {
        "base_url": url,
        "trust_env": False,
        "timeout": timeout,
    }
    if transport is not None:
        kwargs["transport"] = transport
    return httpx.AsyncClient(**kwargs)


async def detect_gemini_dock_model(
    settings: Settings,
    *,
    base_url: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    url = resolve_gemini_dock_url(settings, base_url)
    timeout = httpx.Timeout(20.0, connect=5.0)
    try:
        async with _build_dock_client(url, timeout, transport) as client:
            resp = await client.get("/v1/health")
    except httpx.ConnectError as exc:
        return {
            "ok": False,
            "model": "",
            "raw_desc": "",
            "error": f"无法连接本机 geminidockd 控制面（{url}）：{exc}",
        }
    except httpx.TimeoutException:
        return {
            "ok": False,
            "model": "",
            "raw_desc": "",
            "error": f"连接 geminidockd 健康检查超时（{url}）",
        }

    data = _safe_parse_json(resp)
    if resp.status_code != 200 or not data or data.get("ok") is False:
        return {
            "ok": False,
            "model": "",
            "raw_desc": "",
            "error": _format_dock_error(resp.status_code, data, resp.text),
        }

    model = str(data.get("model") or "").strip()
    return {
        "ok": bool(model),
        "model": model,
        "raw_desc": model,
        "error": "" if model else "未检测到当前模型名称",
    }


async def check_gemini_dock_health(
    settings: Settings,
    *,
    base_url: str | None = None,
    work_dir: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    url = resolve_gemini_dock_url(settings, base_url or work_dir)
    timeout = httpx.Timeout(20.0, connect=5.0)
    try:
        async with _build_dock_client(url, timeout, transport) as client:
            resp = await client.get("/v1/health")
    except httpx.ConnectError as exc:
        raise GeminiDockError(
            f"无法连接本机 geminidockd 控制面（{url}），请确认 GeminiDock 常驻服务已启动"
        ) from exc
    except httpx.TimeoutException as exc:
        raise GeminiDockError(f"连接 geminidockd 健康检查超时（{url}）") from exc

    data = _safe_parse_json(resp)
    if resp.status_code != 200 or not data or data.get("ok") is False:
        raise GeminiDockError(_format_dock_error(resp.status_code, data, resp.text))

    daemon_info = data.get("daemon") if isinstance(data.get("daemon"), dict) else {}
    daemon_ver = str(daemon_info.get("version") or "2.0").strip()
    model = str(data.get("model") or "").strip()
    return {
        "ok": True,
        "model": model or DEFAULT_GEMINI_DOCK_MODEL,
        "daemon_url": url,
        "mount_dir": str(data.get("mount_dir") or ""),
        "pool": data.get("pool") if isinstance(data.get("pool"), dict) else {},
        "scheduler": data.get("scheduler") if isinstance(data.get("scheduler"), dict) else {},
        "reply_preview": f"GeminiDock v{daemon_ver} 就绪（模型：{model or '当前所选'}）",
    }


async def ask_via_gemini_dock(
    settings: Settings,
    *,
    system_instruction: str,
    prompt: str,
    title: str = "",
    history: list[dict[str, str]] | None = None,
    model: str = "",
    base_url: str | None = None,
    timeout_min: float | None = None,
    isolation: str = "lane_reusable",
    allow_web: bool = False,
    conv_id: str = "",
    mode: str = "ask",
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    url = resolve_gemini_dock_url(settings, base_url)
    t_min = float(timeout_min if timeout_min is not None else settings.gemini_dock_timeout_min)

    raw_model = (model or "").strip()
    req_model = "" if raw_model in ("", DEFAULT_GEMINI_DOCK_MODEL) else raw_model

    clean_history: list[dict[str, str]] = []
    if history:
        for turn in history:
            if not isinstance(turn, dict):
                continue
            role = str(turn.get("role") or "").strip()
            content = str(turn.get("content") or "").strip()
            if role in ("user", "assistant") and content:
                clean_history.append({"role": role, "content": content})

    payload: dict[str, Any] = {
        "app_id": DEFAULT_GEMINI_DOCK_APP_ID,
        "lane": DEFAULT_GEMINI_DOCK_LANE,
        "isolation": isolation,
        "priority": 0,
        "system": (system_instruction or "").strip(),
        "prompt": (prompt or "").strip(),
        "history": clean_history,
        "model": req_model,
        "require_model": False,
        "allow_model_switch": bool(req_model),
        "allow_web": bool(allow_web),
        "mode": (mode or "ask").strip() or "ask",
        "timeout_min": t_min,
        "max_turns": 8,
        "reserve_sec": float(settings.gemini_dock_reserve_sec),
        "title": (title or DEFAULT_GEMINI_DOCK_APP_ID).strip()[:80],
    }
    if conv_id and conv_id.strip():
        payload["conv_id"] = conv_id.strip()

    timeout = httpx.Timeout(t_min * 60.0 + 60.0, connect=10.0)
    try:
        async with _build_dock_client(url, timeout, transport) as client:
            resp = await client.post("/v1/prompts/run", json=payload)
    except httpx.ConnectError as exc:
        raise GeminiDockError(
            f"无法连接本机 geminidockd 控制面（{url}），请确认 GeminiDock 常驻服务已启动"
        ) from exc
    except httpx.TimeoutException as exc:
        raise GeminiDockError(f"GeminiDock 请求超时（{t_min:.0f} 分钟）") from exc

    data = _safe_parse_json(resp)
    if resp.status_code != 200 or not data or data.get("ok") is False:
        raise GeminiDockError(_format_dock_error(resp.status_code, data, resp.text))

    reply = str(data.get("reply") or "").strip()
    if not reply:
        raise GeminiDockError("GeminiDock 返回的 reply 为空")

    resp_model = str(data.get("model") or req_model or DEFAULT_GEMINI_DOCK_MODEL).strip()
    return {
        "ok": True,
        "reply": reply,
        "model": resp_model,
        "job_id": str(data.get("job_id") or ""),
        "conv_id": str(data.get("conv_id") or ""),
        "reused_slot": bool(data.get("reused_slot", False)),
        "lane": str(data.get("lane") or DEFAULT_GEMINI_DOCK_LANE),
    }


async def enqueue_gemini_dock_job(
    settings: Settings,
    *,
    system_instruction: str,
    prompt: str,
    title: str = "",
    history: list[dict[str, str]] | None = None,
    model: str = "",
    base_url: str | None = None,
    timeout_min: float | None = None,
    isolation: str = "ephemeral_clean",
    allow_web: bool = False,
    conv_id: str = "",
    mode: str = "ask",
    priority: int = 0,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    url = resolve_gemini_dock_url(settings, base_url)
    t_min = float(timeout_min if timeout_min is not None else settings.gemini_dock_timeout_min)
    raw_model = (model or "").strip()
    req_model = "" if raw_model in ("", DEFAULT_GEMINI_DOCK_MODEL) else raw_model

    clean_history: list[dict[str, str]] = []
    if history:
        for turn in history:
            if not isinstance(turn, dict):
                continue
            role = str(turn.get("role") or "").strip()
            content = str(turn.get("content") or "").strip()
            if role in ("user", "assistant") and content:
                clean_history.append({"role": role, "content": content})

    job_payload: dict[str, Any] = {
        "app_id": DEFAULT_GEMINI_DOCK_APP_ID,
        "lane": DEFAULT_GEMINI_DOCK_LANE,
        "isolation": isolation,
        "system": (system_instruction or "").strip(),
        "prompt": (prompt or "").strip(),
        "history": clean_history,
        "model": req_model,
        "require_model": False,
        "allow_model_switch": bool(req_model),
        "allow_web": bool(allow_web),
        "mode": (mode or "ask").strip() or "ask",
        "timeout_min": t_min,
        "max_turns": 8,
        "reserve_sec": float(settings.gemini_dock_reserve_sec),
        "title": (title or DEFAULT_GEMINI_DOCK_APP_ID).strip()[:80],
    }
    if conv_id and conv_id.strip():
        job_payload["conv_id"] = conv_id.strip()

    body = {
        "task_type": "prompt.oneshot",
        "priority": int(priority),
        "label": (title or DEFAULT_GEMINI_DOCK_APP_ID).strip()[:80],
        "payload": job_payload,
    }
    timeout = httpx.Timeout(20.0, connect=8.0)
    try:
        async with _build_dock_client(url, timeout, transport) as client:
            resp = await client.post("/v1/jobs", json=body)
    except httpx.ConnectError as exc:
        raise GeminiDockError(
            f"无法连接本机 geminidockd 控制面（{url}），请确认 GeminiDock 常驻服务已启动"
        ) from exc
    except httpx.TimeoutException as exc:
        raise GeminiDockError(f"向 GeminiDock 提交异步任务超时（{url}）") from exc

    data = _safe_parse_json(resp)
    if resp.status_code not in (200, 202) or not data or data.get("ok") is False:
        raise GeminiDockError(_format_dock_error(resp.status_code, data, resp.text))

    job = data.get("job") if isinstance(data.get("job"), dict) else {}
    job_id = str(job.get("job_id") or data.get("job_id") or "").strip()
    if not job_id:
        raise GeminiDockError("GeminiDock 未返回异步 job_id")
    return {
        "ok": True,
        "job_id": job_id,
        "status": str(job.get("status") or "queued").strip().lower(),
        "job": job,
    }


async def get_gemini_dock_job(
    settings: Settings,
    job_id: str,
    *,
    base_url: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    jid = (job_id or "").strip()
    if not jid:
        raise GeminiDockError("缺少 job_id")
    url = resolve_gemini_dock_url(settings, base_url)
    timeout = httpx.Timeout(15.0, connect=5.0)
    try:
        async with _build_dock_client(url, timeout, transport) as client:
            resp = await client.get(f"/v1/jobs/{jid}")
    except httpx.ConnectError as exc:
        raise GeminiDockError(f"无法连接 geminidockd 控制面（{url}）") from exc
    except httpx.TimeoutException as exc:
        raise GeminiDockError(f"查询 geminidockd 任务状态超时（{jid}）") from exc

    data = _safe_parse_json(resp)
    if resp.status_code != 200 or not data or data.get("ok") is False:
        raise GeminiDockError(_format_dock_error(resp.status_code, data, resp.text))

    job = data.get("job") if isinstance(data.get("job"), dict) else {}
    status = str(job.get("status") or "unknown").strip().lower()
    progress = job.get("progress") if isinstance(job.get("progress"), dict) else {}
    stage = str(progress.get("stage") or status or "running").strip().lower()
    result = job.get("result") if isinstance(job.get("result"), dict) else {}
    exit_code = result.get("exit_code")
    err_msg = str(job.get("error") or result.get("error") or "").strip()
    if not err_msg and exit_code not in (None, 0):
        try:
            err_msg = _EXIT_MESSAGES.get(int(exit_code), "")
        except (TypeError, ValueError):
            pass
    return {
        "ok": True,
        "job_id": jid,
        "status": status,
        "stage": stage,
        "error": err_msg,
        "exit_code": exit_code,
        "result": result,
        "started_at": job.get("started_at"),
        "finished_at": job.get("finished_at"),
        "progress": progress,
    }


async def cancel_gemini_dock_job(
    settings: Settings,
    job_id: str,
    *,
    base_url: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    jid = (job_id or "").strip()
    if not jid:
        raise GeminiDockError("缺少 job_id")
    url = resolve_gemini_dock_url(settings, base_url)
    timeout = httpx.Timeout(15.0, connect=5.0)
    try:
        async with _build_dock_client(url, timeout, transport) as client:
            resp = await client.post(f"/v1/jobs/{jid}/cancel", json={})
    except httpx.ConnectError as exc:
        raise GeminiDockError(f"无法连接 geminidockd 控制面（{url}）") from exc
    except httpx.TimeoutException as exc:
        raise GeminiDockError(f"取消 geminidockd 任务超时（{jid}）") from exc

    data = _safe_parse_json(resp)
    if resp.status_code == 409:
        raise GeminiDockCancelConflictError(
            _format_dock_error(resp.status_code, data, resp.text),
            status_code=409,
        )
    if resp.status_code != 200 or not data or data.get("ok") is False:
        raise GeminiDockError(_format_dock_error(resp.status_code, data, resp.text))
    return data


async def get_gemini_dock_scheduler_snapshot(
    settings: Settings,
    *,
    base_url: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any] | None:
    url = resolve_gemini_dock_url(settings, base_url)
    timeout = httpx.Timeout(3.0, connect=2.0)
    try:
        async with _build_dock_client(url, timeout, transport) as client:
            resp = await client.get("/v1/health?quick=1")
        if resp.status_code != 200:
            return None
        data = _safe_parse_json(resp)
        if not data or data.get("ok") is False:
            return None
        sched = data.get("scheduler")
        return sched if isinstance(sched, dict) else None
    except Exception:
        return None


async def enqueue_invest_workup_job(
    settings: Settings,
    *,
    symbol: str,
    company_name: str = "",
    period: str = "",
    focus: str = "",
    rings: list[str] | None = None,
    bundle_path: str = "",
    manifest_path: str = "",
    ir_root: str = "",
    db_root: str = "",
    peers: list[str] | None = None,
    case_id: str = "",
    as_of: str = "",
    no_prior_context: bool = False,
    rehearsal_prior: str = "",
    work_data_root: str = "",
    archive_root: str = "",
    export_audit_dir: str = "",
    save_db: bool | None = None,
    prepare_materials: bool = True,
    fast: bool = True,
    dry_run: bool = False,
    submit_companion: bool = True,
    base_url: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Submit a 3-ring or subset-ring `invest.workup` job to GeminiDock daemon (P1 standard lane)."""
    sym = (symbol or "").strip()
    if not sym:
        raise GeminiDockError("缺少标的 symbol")
    url = resolve_gemini_dock_url(settings, base_url)
    ring_label = "三件套" if (not rings or len(rings) >= 3) else "/".join(rings)
    label = f"{company_name or sym} {period or '最新'} {ring_label}".strip()[:80]
    clean_as_of = (as_of or "").strip()
    isolated = bool(clean_as_of) or bool(no_prior_context)
    eff_submit_companion = False if (isolated or dry_run) else bool(submit_companion)
    payload: dict[str, Any] = {
        "symbol": sym,
        "company_name": (company_name or "").strip(),
        "period": (period or "").strip(),
        "focus": (focus or "").strip(),
        "fast": bool(fast),
        "prepare_materials": bool(prepare_materials),
        "auto_archive": True,
        "render_html": True,
        "submit_companion": eff_submit_companion,
    }
    if isolated:
        payload["no_prior_context"] = True
        payload["save_db"] = False
    elif dry_run:
        payload["save_db"] = False
    elif save_db is not None:
        payload["save_db"] = bool(save_db)
    if dry_run:
        payload["dry_run"] = True
    if clean_as_of:
        payload["as_of"] = clean_as_of
    if case_id and case_id.strip():
        payload["case_id"] = case_id.strip()
    if rings:
        payload["rings"] = list(rings)
    if bundle_path and bundle_path.strip():
        payload["bundle_path"] = map_container_to_host_path(bundle_path.strip())
    if manifest_path and manifest_path.strip():
        payload["manifest_path"] = map_container_to_host_path(manifest_path.strip())
    if ir_root and ir_root.strip():
        payload["ir_root"] = map_container_to_host_path(ir_root.strip())
    if db_root and db_root.strip():
        payload["db_root"] = map_container_to_host_path(db_root.strip())
    if peers:
        clean_peers = [map_container_to_host_path(str(p).strip()) for p in peers if str(p).strip()]
        if clean_peers:
            payload["peers"] = clean_peers
    if rehearsal_prior and rehearsal_prior.strip():
        payload["rehearsal_prior"] = map_container_to_host_path(rehearsal_prior.strip())
    if work_data_root and work_data_root.strip():
        payload["work_data_root"] = map_container_to_host_path(work_data_root.strip())
    if archive_root and archive_root.strip():
        payload["archive_root"] = map_container_to_host_path(archive_root.strip())
    if export_audit_dir and export_audit_dir.strip():
        payload["export_audit_dir"] = map_container_to_host_path(export_audit_dir.strip())
    body = {
        "task_type": "invest.workup",
        "priority": 1,
        "label": label,
        "payload": payload,
    }
    timeout = httpx.Timeout(25.0, connect=8.0)
    try:
        async with _build_dock_client(url, timeout, transport) as client:
            resp = await client.post("/v1/jobs", json=body)
    except httpx.ConnectError as exc:
        raise GeminiDockError(f"无法连接本机 geminidockd 控制面（{url}）：{exc}") from exc
    except httpx.TimeoutException as exc:
        raise GeminiDockError(f"向 GeminiDock 提交三件套任务超时（{url}）") from exc

    data = _safe_parse_json(resp)
    if resp.status_code not in (200, 202) or not data or data.get("ok") is False:
        raise GeminiDockError(_format_dock_error(resp.status_code, data, resp.text))
    job = data.get("job") if isinstance(data.get("job"), dict) else {}
    job_id = str(job.get("job_id") or data.get("job_id") or "").strip()
    if not job_id:
        raise GeminiDockError("GeminiDock 未返回 invest.workup job_id")
    return {
        "ok": True,
        "job_id": job_id,
        "status": str(job.get("status") or "queued").strip().lower(),
        "job": job,
    }


async def retry_gemini_dock_job(
    settings: Settings,
    job_id: str,
    *,
    base_url: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    jid = (job_id or "").strip()
    if not jid:
        raise GeminiDockError("缺少 job_id")
    url = resolve_gemini_dock_url(settings, base_url)
    timeout = httpx.Timeout(15.0, connect=5.0)
    try:
        async with _build_dock_client(url, timeout, transport) as client:
            resp = await client.post(f"/v1/jobs/{jid}/retry", json={})
    except httpx.ConnectError as exc:
        raise GeminiDockError(f"无法连接 geminidockd 控制面（{url}）") from exc
    except httpx.TimeoutException as exc:
        raise GeminiDockError(f"重试 geminidockd 任务超时（{jid}）") from exc

    data = _safe_parse_json(resp)
    if resp.status_code not in (200, 202) or not data or data.get("ok") is False:
        raise GeminiDockError(_format_dock_error(resp.status_code, data, resp.text))
    return data
