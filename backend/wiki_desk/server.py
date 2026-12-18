"""FastAPI server and CLI entry point for wiki-desk (AI 案头)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Awaitable, Callable

import httpx
import uvicorn
from fastapi import FastAPI, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .config import (
    GEMINI_MODEL_OPTIONS,
    LLM_PROVIDER_TEMPLATES,
    Settings,
    filter_supported_options,
)
from .db import DeskStore
from .gemini_dock_bridge import DEFAULT_GEMINI_DOCK_MODEL, GeminiDockError, ask_via_gemini_dock
from .inbox_store import (
    AccessDeniedError,
    DocumentNotFoundError,
    InboxStore,
    InvalidDocumentError,
    PayloadTooLargeError,
)
from .llm import LLMAPIError, list_remote_models, stream_llm_reply, test_llm_profile
from .rag_context import WIKI_PRESETS, build_inbox_qa_context, build_wiki_qa_context, resolve_question
from .search import search_wiki
from .t3_bridge import T3BridgeError, ask_via_t3
from .wiki_index import (
    ALLOWED_ASSET_EXTS,
    WikiIndexManager,
    WikiPageNotFoundError,
    WikiSecurityError,
    build_tree_nodes,
    preprocess_markdown_for_client,
    resolve_safe_relpath,
)

_NO_STORE_HEADERS = {
    "Cache-Control": "no-store, no-cache, must-revalidate",
    "Pragma": "no-cache",
}


class LLMProfileInput(BaseModel):
    id: str
    name: str
    protocol: str
    template_id: str = ""
    provider: str = ""
    model: str = ""
    base_url: str = ""
    api_key: str | None = None
    clear_api_key: bool = False
    requires_api_key: bool = True
    reasoning_effort: str = ""
    t3_options: dict[str, str] = Field(default_factory=dict)


class UpdateSettingsRequest(BaseModel):
    llm_profiles: list[LLMProfileInput] | None = None
    default_profile_id: str | None = None
    task_routes: dict[str, str | None] | None = None
    reader_prefs: dict[str, Any] | None = None


class TestLLMProfileRequest(BaseModel):
    profile_id: str | None = None
    protocol: str | None = None
    provider: str | None = None
    model: str | None = None
    base_url: str | None = None
    api_key: str | None = None
    clear_api_key: bool = False
    requires_api_key: bool | None = None
    reasoning_effort: str | None = None
    t3_options: dict[str, str] | None = None


class ListLLMModelsRequest(BaseModel):
    profile_id: str | None = None
    protocol: str | None = None
    provider: str | None = None
    base_url: str | None = None
    api_key: str | None = None
    clear_api_key: bool = False


class CreateWikiRequest(BaseModel):
    id: str | None = None
    name: str
    root_path: str
    entry_page: str = "index.md"
    schema_page: str = "SCHEMA.md"
    agents_page: str = ""
    log_page: str = "log.md"
    pinned_pages: list[str] | None = None
    include_top: list[str] | None = None


class UpdateWikiRequest(BaseModel):
    name: str | None = None
    root_path: str | None = None
    entry_page: str | None = None
    schema_page: str | None = None
    agents_page: str | None = None
    log_page: str | None = None
    pinned_pages: list[str] | None = None
    include_top: list[str] | None = None


class AskQARequest(BaseModel):
    scope_type: str = "wiki"
    scope_id: str
    page_path: str = ""
    quote: str = ""
    question: str | None = None
    preset: str | None = None
    include_current_page: bool = True
    thread_id: str | None = None
    profile_id: str | None = None
    model: str | None = None


class SubmitDocRequest(BaseModel):
    content: str
    format: str = "auto"
    title: str | None = None
    source_key: str | None = None
    source_hint: str | None = None
    assets: dict[str, str] | None = None
    reset_thread: bool = False
    companion_backend: str | None = None
    geminidock_meta: dict[str, Any] | None = None


class UpdateDocRequest(BaseModel):
    pinned: bool | None = None
    title: str | None = None
    thread_id: str | None = None
    thread_link: str | None = None


def _sse_event(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def create_app(
    settings: Settings | None = None,
    *,
    llm_transport: httpx.AsyncBaseTransport | None = None,
    t3_ask_fn: Callable[..., Awaitable[dict[str, Any]]] | None = None,
    gemini_dock_ask_fn: Callable[..., Awaitable[dict[str, Any]]] | None = None,
    gemini_dock_check_fn: Callable[..., Awaitable[dict[str, Any]]] | None = None,
) -> FastAPI:
    cfg = settings or Settings()
    store = DeskStore(cfg)
    inbox = InboxStore(cfg)
    index_mgr = WikiIndexManager()

    app = FastAPI(title="wiki-desk", docs_url="/api/docs-swagger", redoc_url=None)
    app.state.settings = cfg
    app.state.store = store
    app.state.inbox = inbox
    app.state.index_mgr = index_mgr

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(WikiSecurityError)
    @app.exception_handler(AccessDeniedError)
    async def _handle_denied(_: Request, exc: Exception) -> JSONResponse:
        return JSONResponse({"error": "access_denied", "detail": str(exc)}, status_code=403)

    @app.exception_handler(WikiPageNotFoundError)
    @app.exception_handler(DocumentNotFoundError)
    async def _handle_not_found(_: Request, exc: Exception) -> JSONResponse:
        return JSONResponse({"error": "not_found", "detail": str(exc)}, status_code=404)

    @app.exception_handler(PayloadTooLargeError)
    async def _handle_too_large(_: Request, exc: PayloadTooLargeError) -> JSONResponse:
        return JSONResponse({"error": "payload_too_large", "detail": str(exc)}, status_code=413)

    @app.exception_handler(InvalidDocumentError)
    @app.exception_handler(ValueError)
    async def _handle_bad_request(_: Request, exc: ValueError) -> JSONResponse:
        return JSONResponse({"error": "bad_request", "detail": str(exc)}, status_code=400)

    @app.middleware("http")
    async def _cache_control_mw(request: Request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/api/"):
            response.headers.update(_NO_STORE_HEADERS)
        return response

    def _require_wiki(wiki_id: str) -> dict[str, Any]:
        wiki = store.get_wiki(wiki_id)
        if not wiki:
            raise WikiPageNotFoundError(f"未找到挂载的 Wiki：{wiki_id}")
        return wiki

    # ---------- Health & Settings ----------

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        wikis = store.list_wikis()
        return {
            "status": "ok",
            "service": "wiki-desk",
            "version": "0.1.0",
            "wiki_count": len(wikis),
        }

    @app.get("/api/config")
    @app.get("/api/settings")
    async def get_settings() -> dict[str, Any]:
        pub = store.get_public_settings()
        pub.update(
            {
                "llm_provider_templates": LLM_PROVIDER_TEMPLATES,
                "gemini_model_options": GEMINI_MODEL_OPTIONS,
                "t3_model_catalog": cfg.t3_model_catalog,
                "wiki_presets": [
                    {"id": k, "label": v["label"], "prompt": v["prompt"]}
                    for k, v in WIKI_PRESETS.items()
                ],
                "inbox_history_limit": cfg.inbox_history_limit,
                "inbox_retention_limit": cfg.inbox_retention_limit,
            }
        )
        return pub

    @app.put("/api/settings")
    async def update_settings(req: UpdateSettingsRequest) -> dict[str, Any]:
        if req.llm_profiles is not None or req.default_profile_id is not None or req.task_routes is not None:
            raw_profiles = [p.model_dump() for p in req.llm_profiles] if req.llm_profiles is not None else None
            store.save_llm_config(
                profiles=raw_profiles,
                default_profile_id=req.default_profile_id,
                task_routes=req.task_routes,
            )
        if req.reader_prefs is not None:
            store.save_reader_prefs(req.reader_prefs)
        return await get_settings()

    def _resolve_transient_profile(req: TestLLMProfileRequest | ListLLMModelsRequest) -> dict[str, Any]:
        stored = store.get_profile_by_id(req.profile_id) if req.profile_id else None
        protocol = ((req.protocol or "") or (stored["protocol"] if stored else "t3")).strip()
        clear_key = bool(getattr(req, "clear_api_key", False))
        raw_key = (req.api_key or "").strip()
        if clear_key or protocol in ("t3", "gemini_dock"):
            effective_key = ""
        elif raw_key:
            effective_key = raw_key
        else:
            effective_key = (stored.get("api_key") or "") if stored else ""

        req_requires_key = getattr(req, "requires_api_key", None)
        eff_requires_key = (
            req_requires_key
            if req_requires_key is not None
            else (stored.get("requires_api_key", protocol != "openai_compatible") if stored else protocol != "openai_compatible")
        )
        req_model = getattr(req, "model", None)
        req_effort = getattr(req, "reasoning_effort", None)
        req_t3_opts = getattr(req, "t3_options", None)

        return {
            "id": req.profile_id or "transient",
            "protocol": protocol,
            "provider": ((req.provider or "") or (stored.get("provider") if stored else "") or cfg.t3_provider).strip(),
            "model": ((req_model or "") or (stored.get("model") if stored else "")).strip(),
            "base_url": ((req.base_url or "") or (stored.get("base_url") if stored else "")).strip(),
            "api_key": effective_key,
            "requires_api_key": eff_requires_key,
            "reasoning_effort": (
                (req_effort if req_effort is not None else (stored.get("reasoning_effort") if stored else ""))
                or ""
            ).strip(),
            "t3_options": (
                req_t3_opts
                if req_t3_opts is not None
                else ((stored.get("t3_options") if stored else {}) or {})
            ),
        }

    @app.post("/api/llm/test")
    async def test_llm(req: TestLLMProfileRequest) -> dict[str, Any]:
        profile = _resolve_transient_profile(req)
        return await test_llm_profile(
            cfg,
            profile,
            transport=llm_transport,
            t3_ask_fn=t3_ask_fn,
            gemini_dock_check_fn=gemini_dock_check_fn,
        )

    @app.post("/api/llm/models")
    async def list_models(req: ListLLMModelsRequest) -> dict[str, Any]:
        profile = _resolve_transient_profile(req)
        try:
            models = await list_remote_models(cfg, profile, transport=llm_transport)
        except LLMAPIError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
        return {"models": models}

    # ---------- Multi-Wiki Profiles & Browsing ----------

    @app.get("/api/wikis")
    async def list_wikis() -> dict[str, Any]:
        wikis = store.list_wikis()
        enriched: list[dict[str, Any]] = []
        for w in wikis:
            item = dict(w)
            if w["exists"]:
                try:
                    snap = index_mgr.get_snapshot(w)
                    item["page_count"] = len(snap.pages)
                except WikiPageNotFoundError:
                    item["page_count"] = 0
            else:
                item["page_count"] = 0
            enriched.append(item)
        return {"wikis": enriched}

    @app.post("/api/wikis")
    async def create_wiki(req: CreateWikiRequest) -> dict[str, Any]:
        created = store.upsert_wiki(
            wiki_id=req.id,
            name=req.name,
            root_path=req.root_path,
            entry_page=req.entry_page,
            schema_page=req.schema_page,
            agents_page=req.agents_page,
            log_page=req.log_page,
            pinned_pages=req.pinned_pages,
            include_top=req.include_top,
        )
        index_mgr.invalidate(created["id"])
        snap = index_mgr.get_snapshot(created, force=True)
        created["page_count"] = len(snap.pages)
        return created

    @app.patch("/api/wikis/{wiki_id}")
    async def update_wiki(wiki_id: str, req: UpdateWikiRequest) -> dict[str, Any]:
        existing = _require_wiki(wiki_id)
        updated = store.upsert_wiki(
            wiki_id=existing["id"],
            name=req.name if req.name is not None else existing["name"],
            root_path=req.root_path if req.root_path is not None else existing["root_path"],
            entry_page=req.entry_page if req.entry_page is not None else existing["entry_page"],
            schema_page=req.schema_page if req.schema_page is not None else existing["schema_page"],
            agents_page=req.agents_page if req.agents_page is not None else existing["agents_page"],
            log_page=req.log_page if req.log_page is not None else existing["log_page"],
            pinned_pages=req.pinned_pages if req.pinned_pages is not None else existing["pinned_pages"],
            include_top=req.include_top if req.include_top is not None else existing["include_top"],
            sort_order=existing["sort_order"],
        )
        index_mgr.invalidate(updated["id"])
        return updated

    @app.delete("/api/wikis/{wiki_id}")
    async def delete_wiki(wiki_id: str) -> dict[str, Any]:
        ok = store.delete_wiki(wiki_id)
        if not ok:
            raise WikiPageNotFoundError(f"未找到挂载的 Wiki：{wiki_id}")
        index_mgr.invalidate(wiki_id)
        return {"ok": True, "deleted_id": wiki_id}

    @app.get("/api/wikis/{wiki_id}/tree")
    async def get_wiki_tree(wiki_id: str, refresh: bool = Query(default=False)) -> dict[str, Any]:
        wiki = _require_wiki(wiki_id)
        snap = index_mgr.get_snapshot(wiki, force=refresh)
        tree = build_tree_nodes(snap)

        pins: list[dict[str, Any]] = []
        for p in wiki.get("pinned_pages") or []:
            rec = snap.pages.get(p)
            if rec:
                pins.append(
                    {
                        "path": rec.rel_path,
                        "title": rec.title,
                        "page_type": rec.page_type,
                    }
                )
        return {
            "wiki": wiki,
            "total_pages": len(snap.pages),
            "pinned_pages": pins,
            "tree": tree,
        }

    @app.get("/api/wikis/{wiki_id}/page")
    async def get_wiki_page(
        wiki_id: str,
        path: str = Query(default=""),
    ) -> dict[str, Any]:
        wiki = _require_wiki(wiki_id)
        snap = index_mgr.get_snapshot(wiki)
        req_path = (path or "").strip() or (wiki.get("entry_page") or "index.md")
        # Validate containment even if path isn't indexed directly
        resolved_fs = resolve_safe_relpath(snap.root_path, req_path)
        rel_path = resolved_fs.relative_to(snap.root_path).as_posix()

        page = snap.pages.get(rel_path)
        if page is None:
            # Try case-insensitive lookup or refresh once
            snap = index_mgr.get_snapshot(wiki, force=True)
            page = snap.pages.get(rel_path) or snap.pages.get(snap.lower_path_index.get(rel_path.lower(), ""))
        if page is None:
            raise WikiPageNotFoundError(f"页面不存在：{req_path}")

        processed = preprocess_markdown_for_client(snap, page)
        related_resolved = [
            {
                "name": item,
                "resolved_path": snap.resolve_target(item, page.rel_path),
            }
            for item in page.related_to
        ]
        return {
            "wiki_id": wiki_id,
            "rel_path": page.rel_path,
            "stem": page.stem,
            "title": page.title,
            "page_type": page.page_type,
            "tags": page.tags,
            "created": page.created,
            "updated": page.updated,
            "sources": page.sources,
            "related_to": related_resolved,
            "frontmatter": page.frontmatter,
            "headings": page.headings,
            "processed_markdown": processed,
            "raw_markdown": page.raw_markdown,
            "outlinks": snap.resolved_outlinks.get(page.rel_path, []),
            "backlinks": snap.backlinks.get(page.rel_path, []),
            "is_archived": page.is_archived,
            "is_raw": page.is_raw,
        }

    @app.get("/api/wikis/{wiki_id}/resolve")
    async def resolve_wiki_link(
        wiki_id: str,
        target: str = Query(..., min_length=1),
        from_path: str = Query(default=""),
    ) -> dict[str, Any]:
        wiki = _require_wiki(wiki_id)
        snap = index_mgr.get_snapshot(wiki)
        resolved = snap.resolve_target(target, from_path)
        return {
            "target": target,
            "resolved_path": resolved,
            "exists": resolved is not None,
        }

    @app.get("/api/wikis/{wiki_id}/asset")
    async def get_wiki_asset(wiki_id: str, path: str = Query(..., min_length=1)) -> FileResponse:
        wiki = _require_wiki(wiki_id)
        root_resolved = Path(wiki["root_path"]).expanduser().resolve()
        candidate = resolve_safe_relpath(root_resolved, path)
        if candidate.suffix.lower() not in ALLOWED_ASSET_EXTS:
            raise WikiSecurityError(f"不允许读取该扩展名资源：{candidate.suffix}")
        if not candidate.is_file():
            raise WikiPageNotFoundError(f"资源不存在：{path}")
        return FileResponse(path=str(candidate))

    @app.get("/api/wikis/{wiki_id}/search")
    async def search_wiki_endpoint(
        wiki_id: str,
        q: str = Query(default=""),
        mode: str = Query(default="auto"),
        limit: int = Query(default=15, ge=1, le=50),
    ) -> dict[str, Any]:
        wiki = _require_wiki(wiki_id)
        snap = index_mgr.get_snapshot(wiki)
        return await search_wiki(cfg, wiki, snap, q, mode=mode, limit=limit)

    # ---------- Q&A Threads & SSE Ask ----------

    @app.get("/api/qa/threads")
    async def list_qa_threads(
        scope_type: str = Query(default="wiki"),
        scope_id: str = Query(default=""),
        page_path: str | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=200),
    ) -> dict[str, Any]:
        threads = store.list_qa_threads(
            scope_type=scope_type,
            scope_id=scope_id,
            page_path=page_path,
            limit=limit,
        )
        return {"threads": threads}

    @app.get("/api/qa/threads/{thread_id}")
    async def get_qa_thread(thread_id: str) -> dict[str, Any]:
        thread = store.get_qa_thread(thread_id)
        if not thread:
            raise WikiPageNotFoundError(f"对话不存在：{thread_id}")
        return thread

    @app.delete("/api/qa/threads/{thread_id}")
    async def delete_qa_thread(thread_id: str) -> dict[str, Any]:
        if not store.delete_qa_thread(thread_id):
            raise WikiPageNotFoundError(f"对话不存在：{thread_id}")
        return {"ok": True}

    @app.post("/api/qa/ask")
    async def ask_qa(req: AskQARequest) -> StreamingResponse:
        scope_type = (req.scope_type or "wiki").strip().lower()
        if scope_type not in ("wiki", "inbox"):
            raise ValueError(f"不支持的问答范围：{req.scope_type}")

        question_text = resolve_question(req.question, req.preset)
        profile = store.resolve_llm_profile("qa", profile_id_override=req.profile_id)
        protocol = profile["protocol"]
        eff_model = (req.model or profile.get("model") or "").strip()
        model_label = f"{profile['name']} · {eff_model or protocol}"

        thread: dict[str, Any] | None = None
        if req.thread_id:
            thread = store.get_qa_thread(req.thread_id)
            if thread and (thread["scope_type"] != scope_type or thread["scope_id"] != req.scope_id):
                thread = None

        citations: list[dict[str, Any]] = []
        if scope_type == "wiki":
            wiki = _require_wiki(req.scope_id)
            snap = index_mgr.get_snapshot(wiki)
            if req.page_path:
                resolve_safe_relpath(snap.root_path, req.page_path)
            system_instruction, context_prompt, citations = await build_wiki_qa_context(
                cfg,
                profile,
                snap,
                question=question_text,
                page_path=req.page_path,
                quote=req.quote,
                include_current_page=req.include_current_page,
            )
            default_title = (
                f"{snap.pages[req.page_path].title} · {question_text[:28]}"
                if req.page_path in snap.pages
                else question_text[:48]
            )
        else:
            doc = inbox.get_doc(req.scope_id, touch=False)
            ctx_text = inbox.read_context_text(req.scope_id)
            system_instruction, context_prompt = build_inbox_qa_context(
                doc,
                ctx_text,
                question=question_text,
                quote=req.quote,
            )
            default_title = f"{doc['title'][:24]} · {question_text[:28]}"

        if thread is None:
            thread = store.create_qa_thread(
                scope_type=scope_type,
                scope_id=req.scope_id,
                page_path=req.page_path,
                title=default_title,
                backend_id=profile["id"],
            )

        prior_messages = thread.get("messages") or []
        history_turns = [
            {"role": m["role"], "content": m["content"]}
            for m in prior_messages[-8:]
            if m.get("role") in ("user", "assistant") and m.get("content")
        ]

        store.append_qa_message(
            thread_id=thread["id"],
            role="user",
            content=question_text,
            quote=req.quote,
            page_path=req.page_path,
        )
        if scope_type == "inbox":
            inbox.record_question(req.scope_id)

        async def _event_stream():
            yield _sse_event(
                "meta",
                {
                    "thread_id": thread["id"],
                    "citations": citations,
                    "model_label": model_label,
                    "protocol": protocol,
                },
            )
            full_parts: list[str] = []
            t3_tid = thread.get("t3_thread_id")
            t3_link = thread.get("t3_thread_link")
            try:
                if protocol == "t3":
                    t3_opts = filter_supported_options(
                        cfg.t3_model_catalog,
                        profile.get("provider"),
                        eff_model or cfg.t3_model,
                        profile.get("t3_options") or {},
                    )
                    full_prompt = f"{system_instruction}\n\n{context_prompt}" if not t3_tid else context_prompt
                    if t3_ask_fn is not None:
                        res = await t3_ask_fn(
                            settings=cfg,
                            prompt=full_prompt,
                            title=thread["title"],
                            existing_thread_id=t3_tid,
                            fallback_prompt=f"{system_instruction}\n\n{context_prompt}",
                            provider=profile.get("provider") or cfg.t3_provider,
                            model=eff_model or cfg.t3_model,
                            options=t3_opts,
                        )
                    else:
                        res = await ask_via_t3(
                            cfg,
                            prompt=full_prompt,
                            title=thread["title"],
                            existing_thread_id=t3_tid,
                            fallback_prompt=f"{system_instruction}\n\n{context_prompt}",
                            provider=profile.get("provider") or cfg.t3_provider,
                            model=eff_model or cfg.t3_model,
                            options=t3_opts,
                        )
                    reply_text = str(res.get("reply") or "").strip()
                    t3_tid = res.get("thread_id") or t3_tid
                    t3_link = res.get("thread_link") or t3_link
                    if t3_tid:
                        store.update_qa_thread(
                            thread["id"],
                            t3_thread_id=t3_tid,
                            t3_thread_link=t3_link,
                            backend_id=profile["id"],
                        )
                    if reply_text:
                        full_parts.append(reply_text)
                        yield _sse_event("delta", {"text": reply_text})
                elif protocol == "gemini_dock":
                    dock_url = (profile.get("base_url") or "").strip() or None
                    if gemini_dock_ask_fn is not None:
                        res = await gemini_dock_ask_fn(
                            settings=cfg,
                            system_instruction=system_instruction,
                            prompt=context_prompt,
                            title=thread["title"],
                            history=history_turns,
                            model=eff_model or DEFAULT_GEMINI_DOCK_MODEL,
                            base_url=dock_url,
                        )
                    else:
                        res = await ask_via_gemini_dock(
                            cfg,
                            system_instruction=system_instruction,
                            prompt=context_prompt,
                            title=thread["title"],
                            history=history_turns,
                            model=eff_model or DEFAULT_GEMINI_DOCK_MODEL,
                            base_url=dock_url,
                            transport=llm_transport,
                        )
                    reply_text = str(res.get("reply") or "").strip()
                    if reply_text:
                        full_parts.append(reply_text)
                        yield _sse_event("delta", {"text": reply_text})
                else:
                    chat_history = [*history_turns, {"role": "user", "content": context_prompt}]
                    async for delta in stream_llm_reply(
                        profile=profile,
                        system_instruction=system_instruction,
                        history=chat_history,
                        model_override=eff_model or None,
                        transport=llm_transport,
                    ):
                        full_parts.append(delta)
                        yield _sse_event("delta", {"text": delta})

                final_reply = "".join(full_parts).strip()
                if not final_reply:
                    raise LLMAPIError(502, "模型未返回任何正文内容")

                saved_msg = store.append_qa_message(
                    thread_id=thread["id"],
                    role="assistant",
                    content=final_reply,
                    page_path=req.page_path,
                    citations=citations,
                    model_label=model_label,
                    status="done",
                )
                yield _sse_event(
                    "done",
                    {
                        "thread_id": thread["id"],
                        "message": saved_msg,
                        "citations": citations,
                        "model_label": model_label,
                        "t3_thread_id": t3_tid,
                        "t3_thread_link": t3_link,
                    },
                )
            except (T3BridgeError, GeminiDockError, LLMAPIError, Exception) as exc:
                err_msg = getattr(exc, "message", None) or str(exc) or "问答请求失败"
                store.append_qa_message(
                    thread_id=thread["id"],
                    role="assistant",
                    content=f"请求失败：{err_msg}",
                    page_path=req.page_path,
                    model_label=model_label,
                    status="error",
                )
                yield _sse_event("error", {"detail": err_msg, "thread_id": thread["id"]})

        return StreamingResponse(_event_stream(), media_type="text/event-stream")

    # ---------- Inbox API (ask-ai-inline compatible) ----------

    @app.post("/api/docs")
    async def submit_doc(req: SubmitDocRequest) -> dict[str, Any]:
        return inbox.submit_document(
            content=req.content,
            format=req.format,
            title=req.title,
            source_key=req.source_key,
            source_hint=req.source_hint,
            assets=req.assets,
            reset_thread=req.reset_thread,
            companion_backend=req.companion_backend,
            geminidock_meta=req.geminidock_meta,
        )

    @app.get("/api/docs")
    async def list_docs(
        limit: int = Query(default=20, ge=1, le=200),
        q: str = Query(default=""),
    ) -> dict[str, Any]:
        docs = inbox.list_recent(limit=limit, query=q)
        return {
            "documents": docs,
            "history_limit": cfg.inbox_history_limit,
            "retention_limit": cfg.inbox_retention_limit,
        }

    @app.get("/api/docs/{doc_id}")
    async def get_doc(
        doc_id: str,
        touch: bool = Query(default=False),
        include_content: bool = Query(default=False),
    ) -> dict[str, Any]:
        doc = inbox.get_doc(doc_id, touch=touch)
        if include_content:
            doc["markdown_content"] = inbox.read_source_markdown(doc["doc_id"])
            doc["context_text"] = inbox.read_context_text(doc["doc_id"])
        return doc

    @app.patch("/api/docs/{doc_id}")
    async def update_doc(doc_id: str, req: UpdateDocRequest) -> dict[str, Any]:
        kwargs: dict[str, Any] = {}
        if "pinned" in req.model_fields_set:
            kwargs["pinned"] = req.pinned
        if "title" in req.model_fields_set:
            kwargs["title"] = req.title
        if "thread_id" in req.model_fields_set:
            kwargs["thread_id"] = req.thread_id
        if "thread_link" in req.model_fields_set:
            kwargs["thread_link"] = req.thread_link
        return inbox.update_doc(doc_id, **kwargs)

    @app.delete("/api/docs/{doc_id}")
    async def delete_doc(doc_id: str) -> dict[str, Any]:
        inbox.delete_doc(doc_id)
        return {"ok": True, "deleted_id": doc_id}

    @app.get("/d/{doc_id}/raw")
    async def get_doc_raw(doc_id: str) -> FileResponse:
        html_path = inbox.get_raw_html_path(doc_id)
        return FileResponse(path=str(html_path), media_type="text/html; charset=utf-8")

    @app.get("/d/{doc_id}/assets/{rel_path:path}")
    async def get_doc_asset(doc_id: str, rel_path: str) -> FileResponse:
        asset_path = inbox.get_asset_path(doc_id, rel_path)
        return FileResponse(path=str(asset_path))

    # ---------- SPA & Frontend Static Hosting ----------

    dist_dir = cfg.frontend_dist_dir
    assets_dir = dist_dir / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="frontend-assets")

    def _serve_spa_or_fallback(fallback_title: str = "wiki-desk · AI 案头") -> Response:
        index_html = dist_dir / "index.html"
        if index_html.is_file():
            return FileResponse(
                path=str(index_html),
                media_type="text/html; charset=utf-8",
                headers=dict(_NO_STORE_HEADERS),
            )
        return HTMLResponse(
            content=(
                f"<!doctype html><html><head><meta charset='utf-8'><title>{fallback_title}</title></head>"
                "<body><h2>wiki-desk API Running</h2><p>Frontend dist not built yet. Run <code>cd frontend && pnpm build</code>.</p></body></html>"
            ),
            status_code=200,
        )

    @app.get("/d/{doc_id}")
    async def open_doc_shell(doc_id: str) -> Response:
        inbox.get_doc(doc_id, touch=True)
        index_html = dist_dir / "index.html"
        if index_html.is_file():
            return _serve_spa_or_fallback()
        return FileResponse(
            path=str(inbox.get_raw_html_path(doc_id)),
            media_type="text/html; charset=utf-8",
        )

    @app.get("/manifest.webmanifest")
    async def serve_manifest() -> Response:
        mf = dist_dir / "manifest.webmanifest"
        if mf.is_file():
            return FileResponse(path=str(mf), media_type="application/manifest+json")
        return JSONResponse(
            {
                "name": "wiki-desk · AI 案头",
                "short_name": "AI 案头",
                "start_url": "/",
                "display": "standalone",
                "background_color": "#FAF7F2",
                "theme_color": "#FAF7F2",
            }
        )

    @app.get("/icon.svg")
    async def serve_icon() -> Response:
        ic = dist_dir / "icon.svg"
        if ic.is_file():
            return FileResponse(path=str(ic), media_type="image/svg+xml")
        return Response(status_code=404)

    @app.get("/")
    async def spa_root() -> Response:
        return _serve_spa_or_fallback()

    @app.get("/{full_path:path}")
    async def spa_fallback(full_path: str) -> Response:
        if full_path.startswith("api/") or full_path == "api":
            raise HTTPException_not_found()
        target = (dist_dir / full_path).resolve()
        if dist_dir.is_dir() and target.is_relative_to(dist_dir.resolve()) and target.is_file():
            return FileResponse(path=str(target))
        return _serve_spa_or_fallback()

    return app


def HTTPException_not_found():
    from fastapi import HTTPException

    return HTTPException(status_code=404, detail="Not found")


def main() -> None:
    parser = argparse.ArgumentParser(description="wiki-desk (AI 案头) web server")
    parser.add_argument("--host", default=None, help="Bind host (default WIKI_DESK_HOST or 127.0.0.1)")
    parser.add_argument("--port", type=int, default=None, help="Bind port (default WIKI_DESK_PORT or 8785)")
    args = parser.parse_args()

    cfg = Settings()
    host = args.host or cfg.host
    port = args.port or cfg.port
    app = create_app(cfg)
    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
