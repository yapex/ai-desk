"""Multi-protocol async LLM client (Gemini, OpenAI-compatible, Anthropic, GeminiDock, T3) with loopback proxy bypass."""

from __future__ import annotations

import asyncio
import json
import os
import time
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Awaitable, Callable
from urllib.parse import urlparse
from weakref import WeakKeyDictionary

import httpx

from .config import LLM_REASONING_EFFORTS, Settings, filter_supported_options
from .gemini_dock_bridge import (
    DEFAULT_GEMINI_DOCK_MODEL,
    ask_via_gemini_dock,
    check_gemini_dock_health,
    detect_gemini_dock_model,
)
from .pi_invest_agent import PiBridgeError, ask_via_pi, list_pi_cli_models
from .t3_bridge import T3BridgeError, ask_via_t3


class LLMAPIError(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


class GeminiAPIError(LLMAPIError):
    pass


_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "host.docker.internal"})
_CLIENT_POOL: WeakKeyDictionary[asyncio.AbstractEventLoop, dict[bool, httpx.AsyncClient]] = (
    WeakKeyDictionary()
)


def is_loopback_url(url: str) -> bool:
    raw = (url or "").strip()
    if not raw:
        return False
    try:
        host = (urlparse(raw).hostname or "").strip().lower()
    except ValueError:
        return False
    if host in _LOOPBACK_HOSTS:
        return True
    extra_raw = os.environ.get("AI_DESK_NO_PROXY_HOSTS", "").strip()
    if extra_raw:
        extra_hosts = {h.strip().lower() for h in extra_raw.split(",") if h.strip()}
        if host in extra_hosts:
            return True
    return False


def _build_client_kwargs(
    timeout: float,
    transport: httpx.AsyncBaseTransport | None,
    *,
    url: str = "",
) -> dict[str, Any]:
    kwargs: dict[str, Any] = {"timeout": httpx.Timeout(timeout, connect=15.0)}
    if is_loopback_url(url):
        kwargs["trust_env"] = False
    if transport is not None:
        kwargs["transport"] = transport
    return kwargs


@asynccontextmanager
async def _http_client(
    timeout: float,
    transport: httpx.AsyncBaseTransport | None,
    *,
    url: str = "",
) -> AsyncIterator[httpx.AsyncClient]:
    """Reuse keep-alive AsyncClient per loop; always disable proxy env (`trust_env=False`) for loopback."""
    if transport is not None:
        async with httpx.AsyncClient(**_build_client_kwargs(timeout, transport, url=url)) as client:
            yield client
        return

    is_loopback = is_loopback_url(url)
    loop = asyncio.get_running_loop()
    per_loop = _CLIENT_POOL.get(loop)
    if per_loop is None:
        per_loop = {}
        _CLIENT_POOL[loop] = per_loop

    client = per_loop.get(is_loopback)
    if client is None or client.is_closed:
        client = httpx.AsyncClient(
            trust_env=not is_loopback,
            limits=httpx.Limits(
                max_connections=20,
                max_keepalive_connections=10,
                keepalive_expiry=60.0,
            ),
        )
        per_loop[is_loopback] = client
    yield client


async def close_pooled_clients() -> None:
    """Close pooled httpx AsyncClients bound to the current event loop."""
    loop = asyncio.get_running_loop()
    per_loop = _CLIENT_POOL.pop(loop, None)
    if not per_loop:
        return
    for client in per_loop.values():
        if not client.is_closed:
            try:
                await client.aclose()
            except Exception:
                pass


def _parse_http_error(provider_label: str, status_code: int, raw_err: str) -> str:
    msg = raw_err[:400]
    try:
        parsed = json.loads(raw_err)
        if isinstance(parsed, dict):
            err_obj = parsed.get("error")
            if isinstance(err_obj, dict) and err_obj.get("message"):
                msg = str(err_obj["message"])
            elif isinstance(parsed.get("message"), str) and parsed["message"]:
                msg = parsed["message"]
    except json.JSONDecodeError:
        pass
    if status_code in (401, 403):
        return f"{provider_label} API Key 无效或无权限：{msg}"
    if status_code == 404:
        return f"{provider_label} 接口地址或模型不存在：{msg}"
    if status_code == 429:
        return f"{provider_label} 触发限流/配额不足：{msg}"
    return f"{provider_label} 请求失败 ({status_code})：{msg}"


def _extract_text_from_chunk(payload: dict[str, Any]) -> str:
    candidates = payload.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        return ""
    first = candidates[0]
    if not isinstance(first, dict):
        return ""
    content = first.get("content")
    if not isinstance(content, dict):
        return ""
    parts = content.get("parts")
    if not isinstance(parts, list):
        return ""
    out: list[str] = []
    for part in parts:
        if isinstance(part, dict):
            if part.get("thought"):
                continue
            txt = part.get("text")
            if isinstance(txt, str) and txt:
                out.append(txt)
    return "".join(out)


def _extract_openai_text(payload: dict[str, Any]) -> str:
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        return ""
    first = choices[0]
    if not isinstance(first, dict):
        return ""
    delta = first.get("delta")
    if isinstance(delta, dict):
        content = delta.get("content")
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts = [
                str(p.get("text") or "")
                for p in content
                if isinstance(p, dict) and isinstance(p.get("text"), str)
            ]
            return "".join(parts)
    message = first.get("message")
    if isinstance(message, dict) and isinstance(message.get("content"), str):
        return message["content"]
    return ""


async def stream_gemini_reply(
    *,
    api_key: str,
    model: str,
    base_url: str,
    system_instruction: str,
    history: list[dict[str, str]],
    temperature: float = 0.4,
    max_tokens: int | None = None,
    timeout: float = 90.0,
    enable_web_search: bool = False,
    transport: httpx.AsyncBaseTransport | None = None,
) -> AsyncIterator[str]:
    key = (api_key or "").strip()
    if not key:
        raise GeminiAPIError(400, "尚未配置 Gemini API Key，请先在「设置」中填写。")

    model_clean = (model or "gemini-2.5-flash").strip().removeprefix("models/")
    base = (base_url or "https://generativelanguage.googleapis.com/v1beta").strip().rstrip("/")
    url = f"{base}/models/{model_clean}:streamGenerateContent?alt=sse"

    contents: list[dict[str, Any]] = []
    for msg in history:
        role = "model" if msg.get("role") == "assistant" else "user"
        text = (msg.get("content") or "").strip()
        if text:
            contents.append({"role": role, "parts": [{"text": text}]})

    gen_cfg: dict[str, Any] = {"temperature": temperature}
    if max_tokens is not None:
        gen_cfg["maxOutputTokens"] = max_tokens

    body: dict[str, Any] = {
        "systemInstruction": {"parts": [{"text": system_instruction}]},
        "contents": contents,
        "generationConfig": gen_cfg,
    }
    if enable_web_search:
        body["tools"] = [{"google_search": {}}]

    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": key,
    }

    req_timeout = httpx.Timeout(timeout, connect=15.0)
    async with _http_client(timeout, transport, url=url) as client:
        async with client.stream("POST", url, headers=headers, json=body, timeout=req_timeout) as resp:
            if resp.status_code >= 400:
                raw_err = (await resp.aread()).decode("utf-8", errors="replace")
                raise GeminiAPIError(
                    resp.status_code,
                    _parse_http_error("Gemini", resp.status_code, raw_err),
                )

            async for line in resp.aiter_lines():
                stripped = line.strip()
                if not stripped or not stripped.startswith("data:"):
                    continue
                data_str = stripped[5:].strip()
                if not data_str or data_str == "[DONE]":
                    continue
                try:
                    payload = json.loads(data_str)
                except json.JSONDecodeError:
                    continue
                delta = _extract_text_from_chunk(payload)
                if delta:
                    yield delta


def _openai_chat_url(base_url: str) -> str:
    base = (base_url or "https://api.openai.com/v1").strip().rstrip("/")
    if base.endswith("/chat/completions"):
        return base
    return f"{base}/chat/completions"


async def stream_openai_compatible_reply(
    *,
    api_key: str,
    model: str,
    base_url: str,
    system_instruction: str,
    history: list[dict[str, str]],
    requires_api_key: bool = False,
    reasoning_effort: str = "",
    temperature: float = 0.4,
    max_tokens: int | None = None,
    timeout: float = 90.0,
    transport: httpx.AsyncBaseTransport | None = None,
) -> AsyncIterator[str]:
    key = (api_key or "").strip()
    if requires_api_key and not key:
        raise LLMAPIError(400, "尚未配置 API Key，请先在「设置」中填写。")
    if not (base_url or "").strip():
        raise LLMAPIError(400, "尚未配置接口地址 Base URL，请先在「设置」中填写。")
    model_clean = (model or "").strip()
    if not model_clean:
        raise LLMAPIError(400, "尚未填写模型名称，请先在「设置」中指定 Model ID。")

    url = _openai_chat_url(base_url)
    messages: list[dict[str, str]] = []
    if system_instruction.strip():
        messages.append({"role": "system", "content": system_instruction.strip()})
    for msg in history:
        role = "assistant" if msg.get("role") == "assistant" else "user"
        text = (msg.get("content") or "").strip()
        if text:
            messages.append({"role": role, "content": text})

    body: dict[str, Any] = {
        "model": model_clean,
        "messages": messages,
        "temperature": temperature,
        "stream": True,
    }
    effort_clean = (reasoning_effort or "").strip().lower()
    if effort_clean and effort_clean in LLM_REASONING_EFFORTS:
        body["reasoning_effort"] = effort_clean
    if max_tokens is not None:
        body["max_tokens"] = max_tokens

    headers: dict[str, str] = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"

    req_timeout = httpx.Timeout(timeout, connect=15.0)
    async with _http_client(timeout, transport, url=url) as client:
        async with client.stream("POST", url, headers=headers, json=body, timeout=req_timeout) as resp:
            if resp.status_code >= 400:
                raw_err = (await resp.aread()).decode("utf-8", errors="replace")
                raise LLMAPIError(
                    resp.status_code,
                    _parse_http_error("OpenAI 兼容接口", resp.status_code, raw_err),
                )

            ct = (resp.headers.get("content-type") or "").lower()
            if "application/json" in ct:
                raw_body = (await resp.aread()).decode("utf-8", errors="replace")
                try:
                    parsed = json.loads(raw_body)
                except json.JSONDecodeError as exc:
                    raise LLMAPIError(502, "接口返回了无法解析的 JSON") from exc
                txt = _extract_openai_text(parsed)
                if txt:
                    yield txt
                return

            async for line in resp.aiter_lines():
                stripped = line.strip()
                if not stripped or not stripped.startswith("data:"):
                    continue
                data_str = stripped[5:].strip()
                if not data_str or data_str == "[DONE]":
                    continue
                try:
                    payload = json.loads(data_str)
                except json.JSONDecodeError:
                    continue
                if isinstance(payload, dict) and isinstance(payload.get("error"), dict):
                    err_msg = str(payload["error"].get("message") or "流式响应中断")
                    raise LLMAPIError(502, f"OpenAI 兼容接口返回错误：{err_msg}")
                delta = _extract_openai_text(payload) if isinstance(payload, dict) else ""
                if delta:
                    yield delta


def _anthropic_messages_url(base_url: str) -> str:
    base = (base_url or "https://api.anthropic.com").strip().rstrip("/")
    if base.endswith("/messages"):
        return base
    if base.endswith("/v1"):
        return f"{base}/messages"
    return f"{base}/v1/messages"


def _normalize_anthropic_messages(history: list[dict[str, str]]) -> list[dict[str, str]]:
    merged: list[dict[str, str]] = []
    for msg in history:
        role = "assistant" if msg.get("role") == "assistant" else "user"
        text = (msg.get("content") or "").strip()
        if not text:
            continue
        if merged and merged[-1]["role"] == role:
            merged[-1]["content"] = f"{merged[-1]['content']}\n\n{text}"
        else:
            merged.append({"role": role, "content": text})
    if not merged:
        return [{"role": "user", "content": "请回答。"}]
    if merged[0]["role"] != "user":
        merged.insert(0, {"role": "user", "content": "请继续。"})
    return merged


async def stream_anthropic_reply(
    *,
    api_key: str,
    model: str,
    base_url: str,
    system_instruction: str,
    history: list[dict[str, str]],
    temperature: float = 0.4,
    max_tokens: int | None = None,
    timeout: float = 90.0,
    transport: httpx.AsyncBaseTransport | None = None,
) -> AsyncIterator[str]:
    key = (api_key or "").strip()
    if not key:
        raise LLMAPIError(400, "尚未配置 Anthropic API Key，请先在「设置」中填写。")
    model_clean = (model or "claude-sonnet-4-20250514").strip()
    url = _anthropic_messages_url(base_url)

    body: dict[str, Any] = {
        "model": model_clean,
        "max_tokens": max_tokens or 4096,
        "temperature": temperature,
        "messages": _normalize_anthropic_messages(history),
        "stream": True,
    }
    if system_instruction.strip():
        body["system"] = system_instruction.strip()

    headers = {
        "Content-Type": "application/json",
        "x-api-key": key,
        "anthropic-version": "2023-06-01",
    }

    req_timeout = httpx.Timeout(timeout, connect=15.0)
    async with _http_client(timeout, transport, url=url) as client:
        async with client.stream("POST", url, headers=headers, json=body, timeout=req_timeout) as resp:
            if resp.status_code >= 400:
                raw_err = (await resp.aread()).decode("utf-8", errors="replace")
                raise LLMAPIError(
                    resp.status_code,
                    _parse_http_error("Anthropic", resp.status_code, raw_err),
                )

            ct = (resp.headers.get("content-type") or "").lower()
            if "application/json" in ct:
                raw_body = (await resp.aread()).decode("utf-8", errors="replace")
                try:
                    parsed = json.loads(raw_body)
                except json.JSONDecodeError as exc:
                    raise LLMAPIError(502, "Anthropic 返回了无法解析的 JSON") from exc
                for blk in parsed.get("content") or []:
                    if isinstance(blk, dict) and blk.get("type") == "text" and blk.get("text"):
                        yield str(blk["text"])
                return

            async for line in resp.aiter_lines():
                stripped = line.strip()
                if not stripped or not stripped.startswith("data:"):
                    continue
                data_str = stripped[5:].strip()
                if not data_str or data_str == "[DONE]":
                    continue
                try:
                    payload = json.loads(data_str)
                except json.JSONDecodeError:
                    continue
                if not isinstance(payload, dict):
                    continue
                ev_type = payload.get("type")
                if ev_type == "error":
                    err = payload.get("error") if isinstance(payload.get("error"), dict) else {}
                    raise LLMAPIError(502, f"Anthropic 错误：{err.get('message') or '流式响应失败'}")
                if ev_type == "content_block_delta":
                    delta = payload.get("delta")
                    if isinstance(delta, dict) and delta.get("type") == "text_delta":
                        txt = delta.get("text")
                        if isinstance(txt, str) and txt:
                            yield txt


async def stream_llm_reply(
    *,
    profile: dict[str, Any],
    system_instruction: str,
    history: list[dict[str, str]],
    model_override: str | None = None,
    temperature: float = 0.4,
    max_tokens: int | None = None,
    timeout: float = 90.0,
    enable_web_search: bool = False,
    transport: httpx.AsyncBaseTransport | None = None,
) -> AsyncIterator[str]:
    protocol = (profile.get("protocol") or "gemini").strip()
    model = (model_override or profile.get("model") or "").strip()
    api_key = (profile.get("api_key") or "").strip()
    base_url = (profile.get("base_url") or "").strip()
    requires_api_key = bool(profile.get("requires_api_key", protocol != "openai_compatible"))

    if protocol == "gemini":
        async for delta in stream_gemini_reply(
            api_key=api_key,
            model=model or "gemini-2.5-flash",
            base_url=base_url or "https://generativelanguage.googleapis.com/v1beta",
            system_instruction=system_instruction,
            history=history,
            temperature=temperature,
            max_tokens=max_tokens,
            timeout=timeout,
            enable_web_search=enable_web_search,
            transport=transport,
        ):
            yield delta
        return

    if protocol == "openai_compatible":
        reasoning_effort = str(profile.get("reasoning_effort") or "").strip().lower()
        async for delta in stream_openai_compatible_reply(
            api_key=api_key,
            model=model,
            base_url=base_url,
            system_instruction=system_instruction,
            history=history,
            requires_api_key=requires_api_key,
            reasoning_effort=reasoning_effort,
            temperature=temperature,
            max_tokens=max_tokens,
            timeout=timeout,
            transport=transport,
        ):
            yield delta
        return

    if protocol == "anthropic":
        async for delta in stream_anthropic_reply(
            api_key=api_key,
            model=model or "claude-sonnet-4-20250514",
            base_url=base_url or "https://api.anthropic.com",
            system_instruction=system_instruction,
            history=history,
            temperature=temperature,
            max_tokens=max_tokens,
            timeout=timeout,
            transport=transport,
        ):
            yield delta
        return

    raise LLMAPIError(400, f"不支持的后端协议：{protocol}")


async def test_llm_profile(
    cfg: Settings,
    profile: dict[str, Any],
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    t3_ask_fn: Callable[..., Awaitable[dict[str, Any]]] | None = None,
    pi_ask_fn: Callable[..., Awaitable[dict[str, Any]]] | None = None,
    gemini_dock_check_fn: Callable[..., Awaitable[dict[str, Any]]] | None = None,
    store: Any | None = None,
) -> dict[str, Any]:
    protocol = (profile.get("protocol") or "pi").strip()
    model = (
        profile.get("model")
        or (cfg.pi_model if protocol == "pi" else (cfg.t3_model if protocol == "t3" else ""))
    ).strip()
    t0 = time.monotonic()

    try:
        if protocol == "pi":
            provider = (profile.get("provider") or cfg.pi_provider).strip()
            if pi_ask_fn is not None:
                res = await pi_ask_fn(
                    settings=cfg,
                    prompt="Reply with OK only.",
                    title="AI Desk Pi 连接测试",
                    provider=provider,
                    model=model,
                    thinking="off",
                    no_tools=True,
                    no_session=True,
                    allow_fallback=True,
                )
            else:
                res = await ask_via_pi(
                    cfg,
                    prompt="Reply with OK only.",
                    store=store,
                    provider=provider,
                    model=model,
                    thinking="off",
                    api_key=str(profile.get("api_key") or ""),
                    base_url=str(profile.get("base_url") or ""),
                    no_tools=True,
                    no_session=True,
                    include_invest_redlines=False,
                    allow_fallback=True,
                    heartbeat_timeout_sec=45.0,
                )
            reply = (res.get("reply") or "").strip()
            if not reply:
                raise PiBridgeError("Pi Agent 未返回内容")
            used_fb = bool(res.get("used_fallback", False))
            latency_ms = max(0, int((time.monotonic() - t0) * 1000))
            return {
                "ok": True,
                "latency_ms": latency_ms,
                "protocol": protocol,
                "model": str(res.get("model") or model),
                "reply_preview": (f"{reply[:100]}（已自动切备用路由）" if used_fb else reply[:120]),
                "error": None,
            }
        if protocol == "gemini_dock":
            dock_url = (profile.get("base_url") or "").strip() or None
            if gemini_dock_check_fn is not None:
                res = await gemini_dock_check_fn(settings=cfg, work_dir=dock_url)
            else:
                res = await check_gemini_dock_health(cfg, base_url=dock_url, transport=transport)
            detected_model = str(res.get("model") or model or DEFAULT_GEMINI_DOCK_MODEL).strip()
            latency_ms = max(0, int((time.monotonic() - t0) * 1000))
            return {
                "ok": bool(res.get("ok", True)),
                "latency_ms": latency_ms,
                "protocol": protocol,
                "model": detected_model,
                "reply_preview": str(res.get("reply_preview") or f"Gemini.app 就绪（模型：{detected_model}）")[:120],
                "error": res.get("error"),
            }
        if protocol == "t3":
            provider = (profile.get("provider") or cfg.t3_provider).strip()
            options = filter_supported_options(
                cfg.t3_model_catalog,
                provider,
                model,
                profile.get("t3_options") if isinstance(profile.get("t3_options"), dict) else {},
            )
            if t3_ask_fn is not None:
                res = await t3_ask_fn(
                    settings=cfg,
                    prompt="Reply with OK only.",
                    title="AI 案头连接测试",
                    existing_thread_id=None,
                    provider=provider,
                    model=model,
                    options=options,
                )
            else:
                res = await ask_via_t3(
                    cfg,
                    prompt="Reply with OK only.",
                    title="AI 案头连接测试",
                    existing_thread_id=None,
                    provider=provider,
                    model=model,
                    options=options,
                )
            reply = (res.get("reply") or "").strip()
            if not reply:
                raise T3BridgeError("T3 未返回内容")
        else:
            acc: list[str] = []
            async for delta in stream_llm_reply(
                profile=profile,
                system_instruction="You are verifying API connectivity.",
                history=[{"role": "user", "content": "Reply with OK only."}],
                temperature=0.0,
                max_tokens=32,
                timeout=30.0,
                transport=transport,
            ):
                acc.append(delta)
            reply = "".join(acc).strip()
            if not reply:
                raise LLMAPIError(502, "模型返回内容为空")

        latency_ms = max(0, int((time.monotonic() - t0) * 1000))
        return {
            "ok": True,
            "latency_ms": latency_ms,
            "protocol": protocol,
            "model": model,
            "reply_preview": reply[:120],
            "error": None,
        }
    except Exception as exc:
        latency_ms = max(0, int((time.monotonic() - t0) * 1000))
        return {
            "ok": False,
            "latency_ms": latency_ms,
            "protocol": protocol,
            "model": model,
            "reply_preview": "",
            "error": str(exc),
        }


async def list_remote_models(
    cfg: Settings,
    profile: dict[str, Any],
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[dict[str, str]]:
    protocol = (profile.get("protocol") or "t3").strip()
    api_key = (profile.get("api_key") or "").strip()
    base_url = (profile.get("base_url") or "").strip().rstrip("/")

    if protocol == "gemini_dock":
        det = await detect_gemini_dock_model(cfg, base_url=base_url or None, transport=transport)
        out: list[dict[str, str]] = []
        detected = str(det.get("model") or "").strip()
        if det.get("ok") and detected:
            out.append({"id": detected, "label": f"当前 Gemini.app 模型 ({detected})"})
        out.append({"id": DEFAULT_GEMINI_DOCK_MODEL, "label": "跟随 Gemini.app 当前所选模型"})
        return out

    if protocol == "pi":
        return await list_pi_cli_models(cfg, provider=(profile.get("provider") or "").strip())

    if protocol == "t3":
        provider = (profile.get("provider") or cfg.t3_provider).strip()
        for prov in cfg.t3_model_catalog:
            if prov.get("provider") == provider:
                return [
                    {"id": str(m["id"]), "label": str(m.get("label") or m["id"])}
                    for m in prov.get("models") or []
                    if isinstance(m, dict) and m.get("id")
                ]
        return []

    if protocol == "openai_compatible":
        if not base_url:
            raise LLMAPIError(400, "请先填写 Base URL 再拉取模型列表。")
        root = base_url[: -len("/chat/completions")] if base_url.endswith("/chat/completions") else base_url
        url = f"{root}/models"
        headers: dict[str, str] = {}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        async with _http_client(20.0, transport, url=url) as client:
            resp = await client.get(url, headers=headers, timeout=httpx.Timeout(20.0, connect=15.0))
        if resp.status_code >= 400:
            raise LLMAPIError(
                resp.status_code,
                _parse_http_error("OpenAI 兼容接口", resp.status_code, resp.text),
            )
        data = resp.json()
        rows = data.get("data") if isinstance(data, dict) else data
        if not isinstance(rows, list):
            return []
        out = []
        for row in rows:
            if isinstance(row, dict) and row.get("id"):
                mid = str(row["id"])
                out.append({"id": mid, "label": str(row.get("name") or mid)})
        return out

    if protocol == "anthropic":
        if not api_key:
            raise LLMAPIError(400, "请先填写 Anthropic API Key 再拉取模型列表。")
        root = base_url or "https://api.anthropic.com"
        url = f"{root}/models" if root.endswith("/v1") else f"{root}/v1/models"
        headers = {
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
        }
        async with _http_client(20.0, transport, url=url) as client:
            resp = await client.get(url, headers=headers, timeout=httpx.Timeout(20.0, connect=15.0))
        if resp.status_code >= 400:
            raise LLMAPIError(
                resp.status_code,
                _parse_http_error("Anthropic", resp.status_code, resp.text),
            )
        data = resp.json()
        rows = data.get("data") if isinstance(data, dict) else []
        if not isinstance(rows, list):
            return []
        return [
            {"id": str(row["id"]), "label": str(row.get("display_name") or row["id"])}
            for row in rows
            if isinstance(row, dict) and row.get("id")
        ]

    if protocol == "gemini":
        if not api_key:
            raise LLMAPIError(400, "请先填写 Gemini API Key 再拉取模型列表。")
        root = base_url or "https://generativelanguage.googleapis.com/v1beta"
        url = f"{root}/models"
        headers = {"x-goog-api-key": api_key}
        async with _http_client(20.0, transport, url=url) as client:
            resp = await client.get(url, headers=headers, timeout=httpx.Timeout(20.0, connect=15.0))
        if resp.status_code >= 400:
            raise LLMAPIError(
                resp.status_code,
                _parse_http_error("Gemini", resp.status_code, resp.text),
            )
        data = resp.json()
        rows = data.get("models") if isinstance(data, dict) else []
        if not isinstance(rows, list):
            return []
        out = []
        for row in rows:
            if not isinstance(row, dict) or not row.get("name"):
                continue
            methods = row.get("supportedGenerationMethods") or []
            if methods and "generateContent" not in methods:
                continue
            mid = str(row["name"]).removeprefix("models/")
            out.append({"id": mid, "label": str(row.get("displayName") or mid)})
        return out

    raise LLMAPIError(400, f"不支持的协议：{protocol}")


async def complete_llm_prompt(
    cfg: Settings,
    profile: dict[str, Any],
    *,
    system_instruction: str,
    prompt: str,
    title: str = "AI Desk",
    model_override: str | None = None,
    temperature: float = 0.2,
    max_tokens: int = 4096,
    timeout: float = 120.0,
    enable_web_search: bool = False,
    transport: httpx.AsyncBaseTransport | None = None,
    t3_ask_fn: Callable[..., Awaitable[dict[str, Any]]] | None = None,
    pi_ask_fn: Callable[..., Awaitable[dict[str, Any]]] | None = None,
    gemini_dock_ask_fn: Callable[..., Awaitable[dict[str, Any]]] | None = None,
    store: Any | None = None,
) -> str:
    """Invoke any configured LLM backend (pi / gemini_dock / streaming HTTP / legacy t3) and return the full reply text."""
    protocol = (profile.get("protocol") or "pi").strip()
    eff_model = (model_override or profile.get("model") or "").strip()

    if protocol == "pi":
        if enable_web_search:
            raise LLMAPIError(
                400,
                "Pi 协议在 complete_llm_prompt 下禁用工具（no_tools=True），不支持联网搜索，禁止静默降级",
            )
        provider = (profile.get("provider") or cfg.pi_provider).strip()
        model = eff_model or cfg.pi_model
        thinking = str(profile.get("reasoning_effort") or "low").strip()
        if pi_ask_fn is not None:
            res = await pi_ask_fn(
                settings=cfg,
                system_instruction=system_instruction,
                prompt=prompt,
                title=title,
                provider=provider,
                model=model,
                thinking=thinking,
                no_tools=True,
                no_session=True,
                allow_fallback=True,
            )
        else:
            res = await ask_via_pi(
                cfg,
                prompt=prompt,
                system_instruction=system_instruction,
                store=store,
                provider=provider,
                model=model,
                thinking=thinking,
                api_key=str(profile.get("api_key") or ""),
                base_url=str(profile.get("base_url") or ""),
                no_tools=True,
                no_session=True,
                include_invest_redlines=False,
                allow_fallback=True,
                heartbeat_timeout_sec=min(float(timeout), 90.0),
            )
        reply = str(res.get("reply") or "").strip()
        if not reply:
            raise PiBridgeError("Pi Agent 未返回内容")
        return reply

    if protocol == "t3":
        provider = (profile.get("provider") or cfg.t3_provider).strip()
        model = eff_model or cfg.t3_model
        options = filter_supported_options(
            cfg.t3_model_catalog,
            provider,
            model,
            profile.get("t3_options") if isinstance(profile.get("t3_options"), dict) else {},
        )
        full_prompt = f"{system_instruction}\n\n{prompt}" if system_instruction.strip() else prompt
        if t3_ask_fn is not None:
            res = await t3_ask_fn(
                settings=cfg,
                prompt=full_prompt,
                title=title,
                existing_thread_id=None,
                provider=provider,
                model=model,
                options=options,
            )
        else:
            res = await ask_via_t3(
                cfg,
                prompt=full_prompt,
                title=title,
                existing_thread_id=None,
                provider=provider,
                model=model,
                options=options,
            )
        reply = str(res.get("reply") or "").strip()
        if not reply:
            raise T3BridgeError("T3 未返回内容")
        return reply

    if protocol == "gemini_dock":
        dock_url = (profile.get("base_url") or "").strip() or None
        eff_timeout_min = max(0.5, float(timeout) / 60.0)
        if gemini_dock_ask_fn is not None:
            res = await gemini_dock_ask_fn(
                settings=cfg,
                system_instruction=system_instruction,
                prompt=prompt,
                title=title,
                history=[],
                model=eff_model or DEFAULT_GEMINI_DOCK_MODEL,
                base_url=dock_url,
                timeout_min=eff_timeout_min,
                allow_web=bool(enable_web_search),
            )
        else:
            res = await ask_via_gemini_dock(
                cfg,
                system_instruction=system_instruction,
                prompt=prompt,
                title=title,
                history=[],
                model=eff_model or DEFAULT_GEMINI_DOCK_MODEL,
                base_url=dock_url,
                timeout_min=eff_timeout_min,
                allow_web=bool(enable_web_search),
                transport=transport,
            )
        reply = str(res.get("reply") or "").strip()
        if not reply:
            raise LLMAPIError(502, "GeminiDock 未返回正文内容")
        return reply

    parts: list[str] = []
    async for delta in stream_llm_reply(
        profile=profile,
        system_instruction=system_instruction,
        history=[{"role": "user", "content": prompt}],
        model_override=eff_model or None,
        temperature=temperature,
        max_tokens=max_tokens,
        timeout=timeout,
        enable_web_search=enable_web_search,
        transport=transport,
    ):
        parts.append(delta)
    reply = "".join(parts).strip()
    if not reply:
        raise LLMAPIError(502, "模型未返回正文内容")
    return reply


def extract_json_from_llm(raw_text: str) -> Any:
    """Strip optional markdown code fences and parse the first balanced JSON object/array."""
    text = (raw_text or "").strip()
    if not text:
        raise ValueError("LLM 返回为空")

    # Strip ```json ... ``` or ``` ... ``` fences if present
    if text.startswith("```"):
        lines = text.splitlines()
        if len(lines) >= 2 and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()

    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    decoder = json.JSONDecoder()
    for idx, ch in enumerate(text):
        if ch in ("{", "["):
            try:
                obj, _ = decoder.raw_decode(text[idx:])
                return obj
            except json.JSONDecodeError:
                continue
    raise ValueError(f"无法从模型输出中解析有效 JSON：{text[:180]}")
