"""FastAPI server and CLI entry point for AI Desk (AI 案头)."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from contextlib import asynccontextmanager
import hashlib
import asyncio
import json
import logging
import mimetypes
from pathlib import Path
import re
import socket
import time
from typing import Any, Awaitable, Callable, Literal

mimetypes.add_type("application/javascript", ".mjs")
mimetypes.add_type("application/manifest+json", ".webmanifest")
mimetypes.add_type("application/wasm", ".wasm")
mimetypes.add_type("application/octet-stream", ".bcmap")

import httpx
import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .config import (
    GEMINI_MODEL_OPTIONS,
    LLM_PROVIDER_TEMPLATES,
    PI_THINKING_OPTIONS,
    WEB_RESEARCH_PROTOCOLS,
    Settings,
    filter_supported_options,
    list_available_invest_skills,
    load_pi_model_catalog,
)
from .db import DeskStore, utc_now_iso
from .desk_logger import (
    MonotonicTimer,
    emit_service_event,
    make_request_id,
    query_recent_logs,
)
from .filing_annotator import FilingAnnotationManager
from .filings import (
    convert_deferred_filing_section,
    ensure_filing_markdown,
    extract_pdf_page_text,
    extract_pdf_page_text_prefer_md,
    infer_entity_path_for_filing,
    inspect_pdf,
    list_materials_catalog,
    prioritize_filing_markdown,
    read_text_filing,
    require_existing_filing_path,
    resolve_entity_materials,
    resolve_pdf_qa_excerpt,
)
from .mineru_client import get_mineru_queue_status
from .desk_radar import (
    load_earnings_reminders,
    load_recent_research,
    load_vic_opportunities,
    load_waiting_human_runs,
    read_archive_reports,
    read_vic_digest,
)
from .portfolio_tracker import (
    add_tracking_item,
    build_tracking_radar_summary,
    delete_assumption,
    delete_price_lines,
    export_tracking_json,
    import_tracking_json,
    list_assumptions,
    list_price_lines,
    list_tracking_items,
    patch_assumption,
    resolve_tracked_company,
    resolve_tracking_item,
    run_earnings_sentinel,
    run_price_watch,
    upsert_assumption,
    upsert_price_lines,
)
from .primary_watch_pool import sync_primary_watch_pool
from .gemini_dock_bridge import (
    DEFAULT_GEMINI_DOCK_MODEL,
    GeminiDockCancelConflictError,
    GeminiDockError,
    ask_via_gemini_dock,
    cancel_gemini_dock_job,
    enqueue_gemini_dock_job,
    get_gemini_dock_job,
    get_gemini_dock_scheduler_snapshot,
)
from .inbox_format import polish_inbox_markdown
from .inbox_ingest import execute_inbox_ingest, plan_inbox_ingest
from .inbox_pdf import extract_pdf_bytes_to_markdown, is_pdf_bytes
from .inbox_renderer import detect_format, is_placeholder_title
from .inbox_url import fetch_and_extract_url
from .inbox_store import (
    AccessDeniedError,
    DocumentNotFoundError,
    InboxStore,
    InvalidDocumentError,
    PayloadTooLargeError,
    validate_doc_id,
)
from .inbox_triage import generate_counter_argument, triage_inbox_document
from .knowledge_cards import (
    archive_legacy_spark,
    build_knowledge_loop_radar_summary,
    build_wiki_cards,
    extract_open_questions_from_wiki,
    get_related_cards,
    promote_card_notes_to_inbox,
    record_rag_citations_usage,
)
from .loop_scheduler import LoopSchedulerManager, VALID_JOB_KEYS
from .llm import (
    LLMAPIError,
    close_pooled_clients,
    complete_llm_prompt,
    list_remote_models,
    stream_llm_reply,
    test_llm_profile,
)
from .ir_downloader import IrDownloadManager, IrDownloadValidationError
from .ir_materials_qa import detect_ir_suggestion, normalize_symbol_to_canonical
from .intent_router import classify_desk_intent
from .llm import is_loopback_url
from .nightly_curator import run_nightly_curation
from .pi_auth import PiAuthExpiredError, PiAuthManager
from .pi_invest_agent import PiBridgeError, ask_via_pi, is_pi_auth_error
from .research_orchestrator import ResearchOrchestrator
from .vic_catalog import build_vic_catalog, read_vic_item_detail
from .vic_screener import VicScreenLlmFn, VicScreenManager
from .wiki_activity import collect_wiki_activity
from .wiki_engine import run_wiki_cli
from .qa_visuals import (
    VISUAL_ID_RE,
    capture_t3_visuals,
    list_t3_html_attachment_names,
    read_qa_visual_html,
    sync_thread_t3_visuals,
)
from .rag_context import (
    WIKI_PRESETS,
    build_filing_qa_context,
    build_inbox_qa_context,
    build_research_qa_context,
    build_wiki_qa_context,
    collect_federated_citations,
    collect_wiki_citations,
    detect_overview_gap,
    resolve_question,
)
from .search import search_wiki, search_wiki_federated
from .t3_bridge import T3BridgeError, ask_via_t3, fetch_latest_t3_reply
from .writeback import (
    WritebackConflictError,
    WritebackError,
    apply_writeback,
    detect_wiki_adapter,
    generate_writeback_draft,
    quick_save_thread_to_wiki,
    revert_writeback_run,
    update_wiki_page_metadata,
)
from .wiki_metadata import extract_okf_metadata
from .wiki_index import (
    ALLOWED_ASSET_EXTS,
    HTML_ASSET_EXTS,
    WikiIndexManager,
    WikiPageNotFoundError,
    WikiSecurityError,
    build_tree_nodes,
    collect_cross_wiki_links,
    preprocess_markdown_for_client,
    resolve_safe_relpath,
)

_NO_STORE_HEADERS = {
    "Cache-Control": "no-store, no-cache, must-revalidate",
    "Pragma": "no-cache",
}
_BUILD_META_RE = re.compile(
    r'<meta\s+name=["\'](?:ai-desk-build|wiki-desk-build)["\']\s+content=["\']([^"\']+)["\']',
    re.IGNORECASE,
)


def _read_frontend_build_id(dist_dir: Path, cache: dict[str, Any]) -> str:
    index_html = dist_dir / "index.html"
    try:
        st = index_html.stat()
    except OSError:
        return ""
    sig = (st.st_mtime_ns, st.st_size)
    if cache.get("sig") == sig and isinstance(cache.get("build_id"), str):
        return cache["build_id"]
    try:
        raw = index_html.read_bytes()
    except OSError:
        return ""
    text = raw.decode("utf-8", errors="ignore")
    m = _BUILD_META_RE.search(text)
    build_id = m.group(1).strip() if m else hashlib.sha256(raw).hexdigest()[:12]
    cache["sig"] = sig
    cache["build_id"] = build_id
    return build_id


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
    filing_prefs: dict[str, Any] | None = None
    pi_agent_config: dict[str, Any] | None = None
    research_fastpath_config: dict[str, Any] | None = None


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
    linked_wiki_ids: list[str] | None = None


class UpdateWikiRequest(BaseModel):
    name: str | None = None
    root_path: str | None = None
    entry_page: str | None = None
    schema_page: str | None = None
    agents_page: str | None = None
    log_page: str | None = None
    pinned_pages: list[str] | None = None
    include_top: list[str] | None = None
    linked_wiki_ids: list[str] | None = None


class AskQARequest(BaseModel):
    scope_type: str = "wiki"
    scope_id: str
    wiki_id: str = ""
    page_path: str = ""
    quote: str = ""
    question: str | None = None
    preset: str | None = None
    include_current_page: bool = True
    thread_id: str | None = None
    profile_id: str | None = None
    model: str | None = None
    mode: str = "qa"
    allow_web: bool | None = None
    filing_path: str = ""
    page_number: int | None = None
    entity_path: str = ""
    ir_codes: list[str] = Field(default_factory=list)
    federated: bool = False


class IrDownloadRequest(BaseModel):
    symbol: str
    mode: str = "prepare"
    year: int | None = None
    filing_kind: str = "annual"
    period: str = ""
    include_bundle: bool = False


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
    ingest_meta: dict[str, Any] | None = None
    auto_format: bool = True
    profile_id: str | None = None


class FormatInboxDocRequest(BaseModel):
    regenerate_title: bool = False
    profile_id: str | None = None


class SubmitUrlRequest(BaseModel):
    url: str
    title: str | None = None
    source_hint: str | None = None
    source_key: str | None = None
    reset_thread: bool = False
    parse_mode: str = "auto"
    ingest_meta: dict[str, Any] | None = None


class UpdateDocRequest(BaseModel):
    pinned: bool | None = None
    title: str | None = None
    review_status: str | None = None
    thread_id: str | None = None
    thread_link: str | None = None


class InboxBatchRequest(BaseModel):
    action: Literal["delete", "pin", "unpin", "set_status", "ingest"]
    doc_ids: list[str] = Field(..., min_length=1, max_length=200)
    review_status: str | None = None
    wiki_id: str | None = None
    include_qa_notes: bool = False
    skip_ingested: bool = True


class InboxIngestOverrides(BaseModel):
    intent: str | None = None
    page_type: str | None = None
    category: str | None = None
    company: str | None = None
    title: str | None = None
    target_name: str | None = None
    tags: list[str] | None = None
    summary: str | None = None


class ExtensionEntryPatch(BaseModel):
    enabled: bool | None = None
    url: str | None = None


class UpdateExtensionsRequest(BaseModel):
    gemini_dock: ExtensionEntryPatch | None = None
    mineru: ExtensionEntryPatch | None = None
    magpie: ExtensionEntryPatch | None = None


class ProbeExtensionRequest(BaseModel):
    service: Literal["mineru", "gemini_dock", "magpie"]
    url: str = ""


class UpsertTrackedCompanyRequest(BaseModel):
    symbol: str
    name: str = ""
    market: str = ""
    currency: str = ""
    tier: str = "观察"
    tracking_enabled: bool = True
    next_report_date: str = ""
    next_period: str = ""
    notes: str = ""


class PatchTrackedCompanyRequest(BaseModel):
    name: str | None = None
    currency: str | None = None
    tier: str | None = None
    tracking_enabled: bool | None = None
    watch_policy: str | None = None
    alias_codes: list[str] | None = None
    next_report_date: str | None = None
    next_period: str | None = None
    notes: str | None = None


class SyncTrackedPoolRequest(BaseModel):
    dry_run: bool = False


class CreateTrackingItemRequest(BaseModel):
    company: str
    content: str
    trigger_type: str
    source: str = ""
    due: str | None = None
    falsifier: str | None = None
    id: str | None = None


class ResolveTrackingItemRequest(BaseModel):
    status: str = "done"
    note: str = ""


class UpsertAssumptionRequest(BaseModel):
    company: str
    id: str | None = None
    hypothesis: str
    verify: str = ""
    falsifier: str = ""
    type: str = "事件型"
    status: str = "healthy"
    next_check: str = ""
    note: str = ""


class PatchAssumptionRequest(BaseModel):
    hypothesis: str | None = None
    verify: str | None = None
    falsifier: str | None = None
    type: str | None = None
    status: str | None = None
    next_check: str | None = None
    note: str | None = None


class UpsertPriceLinesRequest(BaseModel):
    company: str
    source_report: str = ""
    enabled: bool = True
    ticker: str = ""
    lines: list[dict[str, Any]] = Field(default_factory=list)
    preserve_existing_status: bool = False


class RunPriceWatchRequest(BaseModel):
    company: str | None = None
    dry_run: bool = False
    today: str | None = None
    price_map: dict[str, float] | None = None


class TrackingImportRequest(BaseModel):
    path: str = ""
    payload: dict[str, Any] | None = None
    overwrite: bool = False


class EarningsSentinelRequest(BaseModel):
    company: str | None = None


class InboxIngestPlanRequest(BaseModel):
    wiki_id: str | None = None
    include_qa_notes: bool = False
    overrides: InboxIngestOverrides | None = None


class InboxIngestExecuteRequest(BaseModel):
    wiki_id: str | None = None
    include_qa_notes: bool = False
    overrides: InboxIngestOverrides | None = None
    selected_item_ids: list[str] | None = None


class InboxIngestDraftRequest(BaseModel):
    wiki_id: str
    intent: str = "raw"
    target_page_path: str = ""
    page_type: str = ""
    category: str = "精读"
    company: str = ""
    user_instruction: str = ""
    include_qa_notes: bool = False
    profile_id: str | None = None


class InboxIngestApplyRequest(BaseModel):
    wiki_id: str
    intent: str = "raw"
    title: str = ""
    markdown: str = ""
    page_type: str = "research"
    category: str = "精读"
    company: str = ""
    target_name: str = ""
    tags: list[str] | None = None
    sources: list[str] | None = None
    summary: str = ""
    description: str = ""
    stale_after: str = ""


class WritebackDraftRequest(BaseModel):
    wiki_id: str
    intent: str = "raw"
    content: str = ""
    thread_id: str = ""
    page_path: str = ""
    quote: str = ""
    citations: list[dict[str, Any]] | None = None
    target_page_path: str = ""
    page_type: str = ""
    category: str = "对话产出"
    company: str = ""
    user_instruction: str = ""
    profile_id: str | None = None


class WritebackApplyRequest(BaseModel):
    wiki_id: str
    intent: str = "raw"
    title: str
    markdown: str
    page_type: str = "research"
    category: str = "对话产出"
    company: str = ""
    target_name: str = ""
    tags: list[str] | None = None
    sources: list[str] | None = None
    summary: str = ""
    description: str = ""
    stale_after: str = ""
    thread_id: str = ""
    message_id: str = ""


class UpdateWikiPageMetadataRequest(BaseModel):
    path: str = Field(..., min_length=1)
    description: str | None = None
    verify: bool = False
    verify_by: str = "process:ai-desk"
    stale_after: str | None = None
    clear_stale_after: bool = False


class QuickSaveThreadRequest(BaseModel):
    wiki_id: str
    thread_id: str
    intent: str = "new_topic"
    page_type: str = "research"
    category: str = "对话产出"
    user_instruction: str = ""
    profile_id: str | None = None


class FilingPrioritizeRequest(BaseModel):
    path: str = Field(..., min_length=1)


class FilingConvertSectionRequest(BaseModel):
    path: str = Field(..., min_length=1)
    section_id: str = Field(..., min_length=1)
    page_range: str = Field(..., min_length=1)


class FilingPrepassRequest(BaseModel):
    wiki_id: str
    entity_path: str = ""
    filing_path: str
    current_page: int = 1
    window_ahead: int | None = None
    include_core: bool | None = None
    profile_id: str | None = None


class FilingAnnotatePageRequest(BaseModel):
    wiki_id: str
    entity_path: str = ""
    filing_path: str
    page_number: int = 1
    profile_id: str | None = None


class FilingScanAllRequest(BaseModel):
    wiki_id: str
    entity_path: str = ""
    filing_path: str
    force: bool = False
    retry_failed_only: bool = False
    concurrency: int | None = None
    profile_id: str | None = None


class FilingScanCancelRequest(BaseModel):
    wiki_id: str
    entity_path: str = ""
    filing_path: str


class DeskIntentRequest(BaseModel):
    text: str = ""
    wiki_id: str = ""
    extra_company: dict[str, Any] | None = None


class StartResearchRunRequest(BaseModel):
    symbol: str
    company_name: str = ""
    period: str = ""
    user_prompt: str = ""
    intent_kind: str = "broad"
    steps: list[str] = Field(default_factory=list)
    engine: str | None = None
    allow_fallback: bool = False
    bundle_path: str = ""
    manifest_path: str = ""
    ir_root: str = ""
    db_root: str = ""
    peers: list[str] = Field(default_factory=list)
    case_id: str = ""
    as_of: str = ""
    no_prior_context: bool = False
    rehearsal_prior: str = ""
    work_data_root: str = ""
    archive_root: str = ""
    export_audit_dir: str = ""
    dry_run: bool = False
    topology: str = "risk_first_gate"
    task_class: str = "interactive"
    batch_id: str = ""


class GateDecisionRequest(BaseModel):
    action: str = "continue"
    rings: list[str] = Field(default_factory=list)
    human_note: str = Field(default="", max_length=500)


class StartResearchBatchRequest(BaseModel):
    title: str = ""
    scope: str = "holdings"
    symbols: list[str] = Field(default_factory=list)
    period: str = ""
    rings: list[str] = Field(default_factory=lambda: ["risk", "3r", "teardown"])
    engine: str | None = None
    topology: str = "risk_first_gate"
    concurrency: int | None = None


class PublishResearchRunRequest(BaseModel):
    wiki_id: str = ""
    force: bool = False


class UpdateCuratorPrefsRequest(BaseModel):
    enabled: bool | None = None
    mode: str | None = None
    target_wiki_id: str | None = None
    min_messages: int | None = None
    schedule_hint: str | None = None


class RunCuratorRequest(BaseModel):
    mode: str | None = None


class InboxTriageRequest(BaseModel):
    wiki_id: str = ""


class KnowledgeCardNoteRequest(BaseModel):
    note_kind: str = "append"
    content: str
    wiki_id: str = ""
    rel_path: str = ""


class UpdateLoopSchedulerRequest(BaseModel):
    enabled: bool | None = None
    target_wiki_id: str | None = None
    cooldown_days: int | None = None
    jobs: dict[str, dict[str, Any]] | None = None


class CardStatePatchRequest(BaseModel):
    rel_path: str
    verdict: str | None = None
    topic_cluster: str | None = None
    summary_override: str | None = None
    increment_manual_use: bool = False
    used_target: str = ""


class CardPathRequest(BaseModel):
    rel_path: str


class CounterArgumentRequest(BaseModel):
    scope_type: str = "wiki"
    wiki_id: str = "yapex_ob"
    target_id: str
    quote: str = ""


class QuestionCreateRequest(BaseModel):
    title: str
    detail: str = ""
    company: str = ""
    topic_cluster: str = ""
    source_type: str = "manual"
    source_ref: str = ""


class QuestionPatchRequest(BaseModel):
    title: str | None = None
    detail: str | None = None
    status: str | None = None
    company: str | None = None
    topic_cluster: str | None = None
    answer_note: str | None = None


class ExtractQuestionsRequest(BaseModel):
    wiki_id: str = "yapex_ob"


class UpdateVicItemRequest(BaseModel):
    user_priority: str | None = None
    ignored: bool | None = None
    note: str | None = None


class StartVicScreenRequest(BaseModel):
    idea_ids: list[str] | None = None
    limit: int = 3
    all_pending: bool = False


def _sse_event(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def create_app(
    settings: Settings | None = None,
    *,
    llm_transport: httpx.AsyncBaseTransport | None = None,
    t3_ask_fn: Callable[..., Awaitable[dict[str, Any]]] | None = None,
    pi_ask_fn: Callable[..., Awaitable[dict[str, Any]]] | None = None,
    t3_show_fn: Callable[..., Awaitable[dict[str, Any]]] | None = None,
    gemini_dock_ask_fn: Callable[..., Awaitable[dict[str, Any]]] | None = None,
    gemini_dock_check_fn: Callable[..., Awaitable[dict[str, Any]]] | None = None,
    gemini_dock_transport: httpx.AsyncBaseTransport | None = None,
    gd_poll_interval_sec: float = 1.2,
    ir_download_runner: Callable[[dict[str, Any]], Awaitable[dict[str, Any]]] | None = None,
    pi_auth_check_runner: Callable[[str, str], Awaitable[tuple[int, str, str]]] | None = None,
    pi_auth_login_launcher: Callable[[dict[str, Any]], Awaitable[dict[str, Any]]] | None = None,
    research_prep_runner: Callable[[dict[str, Any]], Awaitable[dict[str, Any]]] | None = None,
    research_pi_runner: Callable[..., Awaitable[dict[str, Any]]] | None = None,
    research_l0_gate_fn: Callable[[Settings, str, Path], Awaitable[dict[str, Any]]] | None = None,
    qa_deep_runner: Callable[..., Awaitable[dict[str, Any]]] | None = None,
    vic_screen_llm_fn: VicScreenLlmFn | None = None,
    mineru_transport: httpx.BaseTransport | None = None,
    url_transport: httpx.AsyncBaseTransport | None = None,
    extension_probe_transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    cfg = settings or Settings()
    eff_gd_transport = gemini_dock_transport if gemini_dock_transport is not None else llm_transport
    store = DeskStore(cfg)
    inbox = InboxStore(cfg)
    index_mgr = WikiIndexManager()
    annotator = FilingAnnotationManager(
        cfg,
        store,
        llm_transport=llm_transport,
        t3_ask_fn=t3_ask_fn,
        pi_ask_fn=pi_ask_fn,
        gemini_dock_ask_fn=gemini_dock_ask_fn,
    )
    ir_downloader = IrDownloadManager(cfg, runner_fn=ir_download_runner)
    pi_auth = PiAuthManager(
        cfg,
        store,
        login_launcher_fn=pi_auth_login_launcher,
        check_runner_fn=pi_auth_check_runner,
    )
    research_orch = ResearchOrchestrator(
        cfg,
        store,
        gd_transport=eff_gd_transport,
        gd_poll_interval_sec=min(gd_poll_interval_sec, 1.5),
        prep_runner_fn=research_prep_runner,
        pi_runner_fn=research_pi_runner,
        l0_gate_fn=research_l0_gate_fn,
        pi_auth_check_runner=pi_auth_check_runner,
    )
    vic_screener = VicScreenManager(cfg, store, llm_fn=vic_screen_llm_fn)
    loop_scheduler = LoopSchedulerManager(
        cfg,
        store,
        inbox,
        index_mgr,
        research_orch=research_orch,
    )
    inflight_qa_counts: dict[str, int] = {}
    inflight_qa_tasks: set[asyncio.Task[None]] = set()
    inflight_qa_controls: dict[str, dict[str, Any]] = {}

    @asynccontextmanager
    async def _lifespan(_app: FastAPI):
        research_orch.reconcile_interrupted_runs()
        loop_scheduler.start()
        try:
            yield
        finally:
            await loop_scheduler.shutdown()
            for t in list(inflight_qa_tasks):
                t.cancel()
            if inflight_qa_tasks:
                await asyncio.gather(*inflight_qa_tasks, return_exceptions=True)
            await research_orch.shutdown()
            await pi_auth.shutdown()
            await ir_downloader.shutdown()
            await annotator.shutdown()
            await close_pooled_clients()

    app = FastAPI(title="AI Desk", docs_url="/api/docs-swagger", redoc_url=None, lifespan=_lifespan)
    app.state.settings = cfg
    app.state.store = store
    app.state.inbox = inbox
    app.state.index_mgr = index_mgr
    app.state.annotator = annotator
    app.state.ir_downloader = ir_downloader
    app.state.pi_auth = pi_auth
    app.state.research_orch = research_orch
    app.state.vic_screener = vic_screener
    app.state.loop_scheduler = loop_scheduler

    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(cfg.cors_origins),
        allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$",
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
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
    @app.exception_handler(WritebackError)
    @app.exception_handler(ValueError)
    async def _handle_bad_request(_: Request, exc: Exception) -> JSONResponse:
        return JSONResponse({"error": "bad_request", "detail": str(exc)}, status_code=400)

    @app.exception_handler(WritebackConflictError)
    async def _handle_writeback_conflict(_: Request, exc: WritebackConflictError) -> JSONResponse:
        return JSONResponse({"error": "conflict", "detail": str(exc)}, status_code=409)

    @app.exception_handler(PiAuthExpiredError)
    async def _handle_pi_auth_expired(_: Request, exc: PiAuthExpiredError) -> JSONResponse:
        return JSONResponse(
            {
                "error": "pi_auth_expired",
                "detail": exc.message,
                "provider": exc.provider,
                "reauth_available": True,
                "fallback_route": {
                    "provider": cfg.pi_fallback_provider,
                    "model": cfg.pi_fallback_model,
                },
                "auth_status": exc.auth_status,
            },
            status_code=409,
        )

    build_id_cache: dict[str, Any] = {}

    @app.middleware("http")
    async def _cache_control_mw(request: Request, call_next):
        req_id = (request.headers.get("X-Request-Id") or "").strip() or make_request_id()
        timer = MonotonicTimer()
        try:
            response = await call_next(request)
        except Exception as exc:
            emit_service_event(
                cfg.data_dir,
                component="http",
                event="http.error",
                level="ERROR",
                status="error",
                reason_code="UNHANDLED_EXCEPTION",
                duration_ms=timer.elapsed_ms(),
                request_id=req_id,
                detail={
                    "method": request.method,
                    "path": request.url.path,
                    "exc_type": type(exc).__name__,
                    "exc": str(exc)[:300],
                },
            )
            raise
        elapsed_ms = timer.elapsed_ms()
        response.headers["X-Request-Id"] = req_id
        if request.url.path.startswith("/api/"):
            response.headers.update(_NO_STORE_HEADERS)
            if response.status_code >= 500:
                emit_service_event(
                    cfg.data_dir,
                    component="http",
                    event="http.error",
                    level="ERROR",
                    status="error",
                    reason_code="UNHANDLED_EXCEPTION",
                    duration_ms=elapsed_ms,
                    request_id=req_id,
                    detail={"method": request.method, "path": request.url.path, "status_code": response.status_code},
                )
            elif response.status_code >= 400:
                emit_service_event(
                    cfg.data_dir,
                    component="http",
                    event="http.client_error",
                    level="WARN",
                    status="fail",
                    duration_ms=elapsed_ms,
                    request_id=req_id,
                    detail={"method": request.method, "path": request.url.path, "status_code": response.status_code},
                )
            elif elapsed_ms >= 2000.0:
                emit_service_event(
                    cfg.data_dir,
                    component="http",
                    event="http.slow",
                    level="WARN",
                    status="ok",
                    duration_ms=elapsed_ms,
                    request_id=req_id,
                    detail={"method": request.method, "path": request.url.path, "status_code": response.status_code},
                )
        elif request.url.path.startswith("/assets/") and response.status_code == 200:
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        elif request.url.path.startswith("/pdfjs/") and response.status_code == 200:
            response.headers["Cache-Control"] = "public, max-age=604800"
        return response

    def _require_wiki(wiki_id: str) -> dict[str, Any]:
        wiki = store.get_wiki(wiki_id)
        if not wiki:
            raise WikiPageNotFoundError(f"未找到挂载的 Wiki：{wiki_id}")
        return wiki

    def _sanitize_linked_wiki_ids(
        primary_id: str | None,
        raw_ids: list[str] | None,
    ) -> list[str] | None:
        if raw_ids is None:
            return None
        known_ids = {str(w["id"]) for w in store.list_wikis()}
        self_id = (primary_id or "").strip()
        out: list[str] = []
        for item in raw_ids:
            wid = str(item or "").strip()
            if not wid or wid == self_id or wid not in known_ids or wid in out:
                continue
            out.append(wid)
        return out

    def _resolve_linked_wiki_targets(
        primary_wiki: dict[str, Any],
    ) -> list[tuple[dict[str, Any], Any]]:
        primary_id = str(primary_wiki.get("id") or "")
        raw_ids = primary_wiki.get("linked_wiki_ids") or []
        targets: list[tuple[dict[str, Any], Any]] = []
        seen: set[str] = {primary_id}
        for item in raw_ids:
            wid = str(item or "").strip()
            if not wid or wid in seen:
                continue
            seen.add(wid)
            ref_w = store.get_wiki(wid)
            if not ref_w or not ref_w.get("exists"):
                continue
            try:
                ref_snap = index_mgr.get_snapshot(ref_w)
                targets.append((ref_w, ref_snap))
            except (WikiPageNotFoundError, OSError):
                continue
        return targets

    # ---------- Health & Settings ----------

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        wikis = store.list_wikis()
        return {
            "status": "ok",
            "service": "ai-desk",
            "version": "0.2.0",
            "wiki_count": len(wikis),
            "frontend_build": _read_frontend_build_id(cfg.frontend_dist_dir, build_id_cache),
        }

    # ---------- Pi Agent Google OAuth 7-day Guard & Read-Only Endpoint TTL Caches ----------
    _ttl_cache: dict[str, tuple[float, Any]] = {}

    def _cache_get(key: str, ttl_sec: float) -> tuple[bool, Any]:
        entry = _ttl_cache.get(key)
        if entry is not None and (time.monotonic() - entry[0]) < ttl_sec:
            return True, entry[1]
        return False, None

    def _cache_set(key: str, val: Any) -> Any:
        _ttl_cache[key] = (time.monotonic(), val)
        return val

    def _cache_invalidate(*prefixes: str) -> None:
        if not prefixes:
            _ttl_cache.clear()
            return
        for k in list(_ttl_cache.keys()):
            if any(k.startswith(p) for p in prefixes):
                _ttl_cache.pop(k, None)

    @app.get("/api/agent/auth/status")
    async def get_agent_auth_status(provider: str | None = Query(default=None)) -> dict[str, Any]:
        ck = f"auth_status:{provider or ''}"
        hit, cached = _cache_get(ck, 30.0)
        if hit:
            return cached
        res = await pi_auth.get_status(provider=provider)
        if isinstance(res, dict) and res.get("status") == "ok":
            return _cache_set(ck, res)
        return res

    @app.post("/api/agent/auth/reauth")
    async def start_agent_reauth(request: Request) -> dict[str, Any]:
        _cache_invalidate("auth_status:", "desk_radar")
        remote: bool | None = None
        try:
            body = await request.json()
            if isinstance(body, dict) and "remote" in body:
                remote = bool(body["remote"])
        except Exception:
            pass
        if remote is None:
            xff = (request.headers.get("x-forwarded-for") or "").strip()
            host_raw = (request.headers.get("host") or "").strip().lower()
            if host_raw.startswith("["):
                host_name = host_raw.split("]", 1)[0] + "]"
            else:
                host_name = host_raw.split(":", 1)[0]
            client_host = (request.client.host if request.client else "").strip().lower()
            local_clients = ("127.0.0.1", "::1", "localhost", "testclient", "")
            local_hosts = ("127.0.0.1", "localhost", "[::1]", "testserver", "")
            remote = not (not xff and client_host in local_clients and host_name in local_hosts)
        return await pi_auth.start_reauth(remote=remote)

    @app.get("/api/agent/auth/reauth/{job_id}")
    async def get_agent_reauth_job(job_id: str) -> dict[str, Any]:
        job = pi_auth.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="未找到对应的授权任务")
        return job

    # ---------- AI Desk Home Radar (read-only) ----------

    def _get_yapex_snapshot() -> Any | None:
        yapex_prof = store.get_wiki("yapex_ob")
        if yapex_prof and yapex_prof.get("exists"):
            try:
                return index_mgr.get_snapshot(yapex_prof)
            except Exception:
                return None
        return None

    @app.get("/api/desk/radar")
    async def get_desk_radar() -> dict[str, Any]:
        hit, cached = _cache_get("desk_radar", 5.0)
        if hit:
            return cached

        def _sync_radar_parts() -> tuple[Any, Any, Any, Any, Any, Any]:
            recent = load_recent_research(cfg, store)
            waiting_runs = load_waiting_human_runs(store)
            yapex_snap = _get_yapex_snapshot()
            earnings = load_earnings_reminders(cfg, recent, store=store, yapex_snapshot=yapex_snap)
            vic = load_vic_opportunities(cfg, store=store, yapex_snapshot=yapex_snap)
            tracking = build_tracking_radar_summary(store)
            kloop = build_knowledge_loop_radar_summary(
                cfg,
                store,
                inbox,
                index_mgr,
                wiki_id="yapex_ob",
            )
            return recent, waiting_runs, earnings, vic, tracking, kloop

        recent, waiting_runs, earnings, vic, tracking, kloop = await asyncio.to_thread(_sync_radar_parts)
        auth_status = await get_agent_auth_status(provider=None)
        if cfg.gemini_dock_enabled:
            gd_sched = await get_gemini_dock_scheduler_snapshot(cfg, transport=eff_gd_transport)
            gd_health = {
                "enabled": True,
                "online": gd_sched is not None,
                "active_total": int((gd_sched or {}).get("active_total") or 0),
                "total_slots": int((gd_sched or {}).get("total_slots") or 0),
                "waiting_count": int((gd_sched or {}).get("waiting_count") or 0),
            }
        else:
            gd_health = {
                "enabled": False,
                "online": False,
                "active_total": 0,
                "total_slots": 0,
                "waiting_count": 0,
            }
        return _cache_set(
            "desk_radar",
            {
                "recent_research": recent,
                "waiting_human_runs": waiting_runs,
                "earnings": earnings,
                "tracking": tracking,
                "vic": vic,
                "auth_status": auth_status,
                "geminidock_health": gd_health,
                "knowledge_loop": kloop,
            },
        )

    @app.get("/api/desk/vic/items")
    async def list_desk_vic_items(
        tab: str = "actionable",
        market: str = "",
        verdict: str = "",
        q: str = "",
    ) -> dict[str, Any]:
        yapex_snap = _get_yapex_snapshot()
        catalog = build_vic_catalog(
            cfg,
            store,
            yapex_snapshot=yapex_snap,
            tab=tab,
            market=market,
            verdict=verdict,
            q=q,
        )
        summary = load_vic_opportunities(cfg, store=store, yapex_snapshot=yapex_snap)
        return {
            "counts": catalog["counts"],
            "items": catalog["items"],
            "active_job": vic_screener.get_active_job(),
            "latest_run_id": summary["latest_run_id"],
            "latest_run_date": summary["latest_run_date"],
            "batches": summary["batches"],
        }

    @app.get("/api/desk/vic/items/{idea_id}")
    async def get_desk_vic_item_detail(idea_id: str) -> dict[str, Any]:
        detail = read_vic_item_detail(cfg, store, idea_id, yapex_snapshot=_get_yapex_snapshot())
        if detail is None:
            raise HTTPException(status_code=404, detail=f"未找到 VIC 候选标的：{idea_id}")
        return detail

    @app.patch("/api/desk/vic/items/{idea_id}")
    async def patch_desk_vic_item_state(idea_id: str, req: UpdateVicItemRequest) -> dict[str, Any]:
        if not idea_id.isdigit():
            raise HTTPException(status_code=400, detail=f"非法的 VIC idea_id：{idea_id}")
        store.upsert_vic_item_state(
            idea_id,
            user_priority=req.user_priority,
            ignored=req.ignored,
            note=req.note,
        )
        catalog = build_vic_catalog(cfg, store, yapex_snapshot=_get_yapex_snapshot(), tab="all")
        item = next((x for x in catalog["items"] if x["id"] == idea_id), None)
        if item is None:
            raise HTTPException(status_code=404, detail=f"未找到 VIC 候选标的：{idea_id}")
        return {"item": item, "counts": catalog["counts"]}

    @app.post("/api/desk/vic/screen")
    async def start_desk_vic_screen(req: StartVicScreenRequest) -> dict[str, Any]:
        job = vic_screener.start_job(
            idea_ids=req.idea_ids,
            limit=req.limit,
            all_pending=req.all_pending,
            yapex_snapshot=_get_yapex_snapshot(),
        )
        return {"job": job}

    @app.get("/api/desk/vic/screen/{job_id}")
    async def get_desk_vic_screen_job(job_id: str) -> dict[str, Any]:
        job = vic_screener.get_job(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail=f"未找到 VIC 快筛任务：{job_id}")
        return {"job": job}

    @app.get("/api/desk/vic/{run_id}")
    async def get_desk_vic_digest(run_id: str) -> dict[str, Any]:
        data = read_vic_digest(cfg, run_id)
        if data is None:
            raise HTTPException(status_code=404, detail=f"未找到 VIC 快筛记录：{run_id}")
        return data

    @app.get("/api/desk/archive/{run_id}")
    async def get_desk_archive_reports(run_id: str) -> dict[str, Any]:
        data = read_archive_reports(cfg, run_id)
        if data is None:
            raise HTTPException(status_code=404, detail=f"未找到归档投研包：{run_id}")
        return data

    # ---------- Intent Router & Research Runs (M2) ----------

    @app.post("/api/desk/intent")
    async def route_desk_intent(req: DeskIntentRequest) -> dict[str, Any]:
        return classify_desk_intent(cfg, text=req.text, extra_company=req.extra_company, store=store)

    @app.post("/api/research/runs")
    async def start_research_run(req: StartResearchRunRequest) -> dict[str, Any]:
        _cache_invalidate("desk_radar")
        workup_options = {
            "bundle_path": req.bundle_path,
            "manifest_path": req.manifest_path,
            "ir_root": req.ir_root,
            "db_root": req.db_root,
            "peers": list(req.peers or []),
            "case_id": req.case_id,
            "as_of": req.as_of,
            "no_prior_context": req.no_prior_context,
            "rehearsal_prior": req.rehearsal_prior,
            "work_data_root": req.work_data_root,
            "archive_root": req.archive_root,
            "export_audit_dir": req.export_audit_dir,
            "dry_run": bool(req.dry_run),
            "topology": req.topology,
            "task_class": req.task_class,
            "batch_id": req.batch_id,
            "explicit_engine": req.engine,
        }
        try:
            run = await research_orch.start_run(
                symbol=req.symbol,
                company_name=req.company_name,
                period=req.period,
                user_prompt=req.user_prompt,
                intent_kind=req.intent_kind,
                steps=req.steps,
                engine_override=req.engine,
                allow_fallback=req.allow_fallback,
                workup_options=workup_options,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"run": run}

    @app.get("/api/research/runs")
    async def list_research_runs() -> dict[str, Any]:
        return {"runs": store.list_research_runs(limit=30)}

    @app.get("/api/research/runs/{run_id}")
    async def get_research_run(run_id: str) -> dict[str, Any]:
        run = store.get_research_run(run_id)
        if run is None:
            raise HTTPException(status_code=404, detail=f"未找到投研任务：{run_id}")
        return {"run": run}

    @app.get("/api/research/runs/{run_id}/data-quality")
    async def get_research_run_data_quality(run_id: str) -> dict[str, Any]:
        run = store.get_research_run(run_id)
        if run is None:
            raise HTTPException(status_code=404, detail=f"未找到投研任务：{run_id}")
        candidates: list[Path] = []
        for base_raw in (run.get("work_dir"), run.get("archive_dir")):
            if base_raw:
                b = Path(str(base_raw))
                candidates.append(b / "compiled" / "data_quality_report.json")
                candidates.append(b / "data_quality_report.json")
        l0 = run.get("l0_summary") if isinstance(run.get("l0_summary"), dict) else {}
        dq_snap = l0.get("data_quality") if isinstance(l0.get("data_quality"), dict) else None
        if dq_snap and dq_snap.get("report_path"):
            candidates.insert(0, Path(str(dq_snap["report_path"])))
        for p in candidates:
            if p.is_file():
                try:
                    data = json.loads(p.read_text(encoding="utf-8"))
                    if isinstance(data, dict):
                        return {"available": True, "source": "file", "data_quality": data}
                except Exception:
                    pass
        if dq_snap:
            return {"available": True, "source": "snapshot", "data_quality": dq_snap}
        return {"available": False, "source": "none", "data_quality": None}

    @app.post("/api/research/runs/{run_id}/cancel")
    async def cancel_research_run(run_id: str) -> dict[str, Any]:
        run = await research_orch.cancel_run(run_id)
        if run is None:
            raise HTTPException(status_code=404, detail=f"未找到投研任务：{run_id}")
        _cache_invalidate("desk_radar")
        return {"run": run}

    @app.post("/api/research/runs/{run_id}/gate-decision")
    async def submit_research_gate_decision(run_id: str, req: GateDecisionRequest) -> dict[str, Any]:
        try:
            run = await research_orch.submit_gate_decision(
                run_id,
                action=req.action,
                rings=req.rings or None,
                human_note=req.human_note,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        _cache_invalidate("desk_radar")
        return {"run": run}

    @app.post("/api/research/batches")
    async def start_research_batch(req: StartResearchBatchRequest) -> dict[str, Any]:
        try:
            batch = await research_orch.start_batch(
                title=req.title,
                scope=req.scope,
                symbols=req.symbols,
                period=req.period,
                rings=req.rings,
                engine=req.engine,
                topology=req.topology,
                concurrency=req.concurrency,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        _cache_invalidate("desk_radar")
        return {"batch": batch}

    @app.get("/api/research/batches")
    async def list_research_batches(limit: int = Query(default=20, ge=1, le=100)) -> dict[str, Any]:
        return {"batches": store.list_research_batches(limit=limit)}

    @app.get("/api/research/batches/{batch_id}")
    async def get_research_batch(batch_id: str) -> dict[str, Any]:
        batch = store.get_research_batch(batch_id)
        if batch is None:
            raise HTTPException(status_code=404, detail=f"未找到批量投研任务：{batch_id}")
        runs = store.list_research_runs_by_batch(batch_id)
        return {"batch": batch, "runs": runs}

    @app.get("/api/research/quota-stats")
    async def get_research_quota_stats(
        days: int = Query(default=14, ge=1, le=365),
        group_by: str = Query(default="day"),
    ) -> dict[str, Any]:
        return research_orch.get_quota_stats(days=days, group_by=group_by)

    @app.get("/api/research/runs/{run_id}/reports")
    async def get_research_run_reports(run_id: str) -> dict[str, Any]:
        data = research_orch.read_run_reports(run_id)
        if data is None:
            raise HTTPException(status_code=404, detail=f"未找到投研任务：{run_id}")
        return data

    @app.get("/api/research/runs/{run_id}/events")
    async def get_research_run_events(
        run_id: str,
        level: str = Query(default=""),
        layer: str = Query(default=""),
        limit: int = Query(default=500, ge=1, le=5000),
    ) -> dict[str, Any]:
        data = research_orch.read_run_events(run_id, level=level, layer=layer, limit=limit)
        if data is None:
            raise HTTPException(status_code=404, detail=f"未找到投研任务：{run_id}")
        return data

    @app.get("/api/research/runs/{run_id}/steps/{step_key}/log")
    async def get_research_run_step_log(
        run_id: str,
        step_key: str,
        tail_lines: int = Query(default=400, ge=1, le=10000),
        max_bytes: int = Query(default=131072, ge=1024, le=2097152),
    ) -> dict[str, Any]:
        try:
            data = research_orch.read_run_step_log(
                run_id,
                step_key,
                tail_lines=tail_lines,
                max_bytes=max_bytes,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if data is None:
            raise HTTPException(status_code=404, detail=f"未找到投研任务：{run_id}")
        return data

    @app.get("/api/logs/recent")
    async def get_recent_logs(
        source: Literal["service", "runs"] = Query(default="service"),
        level: str = Query(default=""),
        reason_code: str = Query(default=""),
        since: str = Query(default=""),
        limit: int = Query(default=100, ge=1, le=2000),
    ) -> dict[str, Any]:
        return query_recent_logs(
            cfg.data_dir,
            source=source,
            level=level,
            reason_code=reason_code,
            since=since,
            limit=limit,
        )

    @app.post("/api/research/runs/{run_id}/publish")
    async def publish_research_run(run_id: str, req: PublishResearchRunRequest) -> dict[str, Any]:
        bundle = research_orch.read_run_reports(run_id) or read_archive_reports(cfg, run_id)
        if bundle is None:
            raise HTTPException(status_code=404, detail=f"未找到可发布的投研报告包：{run_id}")
        l0_val = bundle.get("l0_passed")
        if l0_val is False and not req.force:
            raise HTTPException(
                status_code=400,
                detail="L0 机械门禁未通过，已拦截正式发布；如需强行发布请显式确认 force=true。",
            )
        target_wid = (req.wiki_id or "").strip()
        if not target_wid:
            wikis = store.list_wikis()
            target_wid = "yapex_ob" if any(w["id"] == "yapex_ob" for w in wikis) else (wikis[0]["id"] if wikis else "")
        if not target_wid:
            raise HTTPException(status_code=400, detail="未找到目标知识库")

        target_wiki = _require_wiki(target_wid)
        adapter = detect_wiki_adapter(cfg, target_wiki)
        company = str(bundle.get("company_name") or bundle.get("symbol") or run_id).strip()
        period = str(bundle.get("period") or "最新").strip()
        published_runs: list[dict[str, Any]] = []
        for rep in bundle.get("reports") or []:
            key = str(rep.get("key") or "")
            if key not in ("3r", "risk", "teardown"):
                continue
            fixed_title = (
                "3R分析"
                if key == "3r"
                else ("排雷报告" if key == "risk" else f"{period}财报拆解")
            )
            scoped_title = fixed_title if adapter == "yapex_ob" else f"{company}-{fixed_title}"
            wb = await apply_writeback(
                cfg,
                store,
                index_mgr,
                wiki_id=target_wid,
                intent="raw",
                title=scoped_title,
                markdown=str(rep.get("content") or ""),
                page_type="report",
                category="财报报告",
                company=company,
                target_name=f"{company}-{fixed_title}",
                tags=[company, key],
                sources=[f"会话:ai-desk/research/{run_id}"],
                summary=f"{company} {period} {rep.get('label') or key} 正式验收归档",
            )
            published_runs.append(wb)
            emit_service_event(
                cfg.data_dir,
                component="writeback",
                event="writeback.apply",
                detail={"wiki_id": target_wid, "run_id": run_id, "key": key, "status": wb.get("status")},
            )
        return {"ok": True, "runs": published_runs}

    # ---------- Nightly Curator (M4) ----------

    @app.get("/api/curator/status")
    async def get_curator_status() -> dict[str, Any]:
        prefs = store.get_curator_prefs()
        pending = store.list_uncurated_qa_threads(min_messages=prefs["min_messages"], limit=50)
        return {
            "prefs": prefs,
            "recent_runs": store.list_curation_runs(limit=15),
            "pending_thread_count": len(pending),
        }

    @app.put("/api/curator/prefs")
    async def update_curator_prefs(req: UpdateCuratorPrefsRequest) -> dict[str, Any]:
        patch = {k: v for k, v in req.model_dump().items() if v is not None}
        store.save_curator_prefs(patch)
        return await get_curator_status()

    @app.post("/api/curator/run")
    async def run_curator_now(req: RunCuratorRequest) -> dict[str, Any]:
        rec = await run_nightly_curation(
            cfg,
            store,
            inbox,
            index_mgr,
            trigger="manual",
            mode_override=req.mode,
        )
        return {"run": rec}

    # ---------- Knowledge Loop Scheduler (Phase 1–3) ----------

    @app.get("/api/loop/scheduler")
    async def get_loop_scheduler_status() -> dict[str, Any]:
        prefs = store.get_loop_scheduler_prefs()
        runs = store.list_loop_job_runs(limit=25)
        return {"prefs": prefs, "recent_runs": runs}

    @app.put("/api/loop/scheduler")
    async def update_loop_scheduler(req: UpdateLoopSchedulerRequest) -> dict[str, Any]:
        patch = {k: v for k, v in req.model_dump().items() if v is not None}
        store.save_loop_scheduler_prefs(patch)
        return await get_loop_scheduler_status()

    _bg_loop_tasks: dict[str, asyncio.Task[Any]] = {}

    @app.post("/api/loop/jobs/{job_key}/run")
    async def trigger_loop_job(
        job_key: str,
        dry_run: bool = False,
        sync: bool = Query(default=False),
    ) -> Any:
        if job_key not in VALID_JOB_KEYS:
            raise HTTPException(status_code=400, detail=f"不支持的任务：{job_key}")
        if sync:
            rec = await loop_scheduler.run_job(job_key, trigger="manual", dry_run=dry_run)
            _cache_invalidate("desk_radar")
            return {"run": rec}
        existing_task = _bg_loop_tasks.get(job_key)
        if existing_task is not None and not existing_task.done():
            return JSONResponse(
                status_code=202,
                content={"accepted": True, "job_key": job_key, "dry_run": dry_run, "status": "already_running"},
            )

        async def _run_bg() -> None:
            try:
                await loop_scheduler.run_job(job_key, trigger="manual", dry_run=dry_run)
            finally:
                _bg_loop_tasks.pop(job_key, None)
                _cache_invalidate("desk_radar")

        _bg_loop_tasks[job_key] = asyncio.create_task(_run_bg())
        return JSONResponse(
            status_code=202,
            content={"accepted": True, "job_key": job_key, "dry_run": dry_run, "status": "queued"},
        )

    @app.post("/api/loop/counter")
    async def run_counter_argument(req: CounterArgumentRequest) -> dict[str, Any]:
        try:
            return await generate_counter_argument(
                cfg,
                store,
                inbox,
                index_mgr,
                scope_type=req.scope_type,
                wiki_id=req.wiki_id,
                target_id=req.target_id,
                quote=req.quote,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/loop/questions")
    async def list_loop_questions(status: str = Query(default="")) -> dict[str, Any]:
        return {"questions": store.list_knowledge_questions(status=status, limit=150)}

    @app.post("/api/loop/questions")
    async def create_loop_question(req: QuestionCreateRequest) -> dict[str, Any]:
        try:
            q = store.create_knowledge_question(
                title=req.title,
                detail=req.detail,
                source_type=req.source_type,
                source_ref=req.source_ref,
                company=req.company,
                topic_cluster=req.topic_cluster,
            )
            return {"question": q}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/loop/questions/extract")
    async def extract_loop_questions(req: ExtractQuestionsRequest) -> dict[str, Any]:
        return extract_open_questions_from_wiki(store, index_mgr, req.wiki_id)

    @app.patch("/api/loop/questions/{question_id}")
    async def patch_loop_question(question_id: str, req: QuestionPatchRequest) -> dict[str, Any]:
        try:
            q = store.update_knowledge_question(
                question_id,
                title=req.title,
                detail=req.detail,
                status=req.status,
                company=req.company,
                topic_cluster=req.topic_cluster,
                answer_note=req.answer_note,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if q is None:
            raise HTTPException(status_code=404, detail=f"未找到问题：{question_id}")
        return {"question": q}

    # ---------- Wiki Cards (Phase 2 & 3) ----------

    @app.get("/api/wiki/{wiki_id}/cards")
    async def get_wiki_cards(
        wiki_id: str,
        include_linked: bool = Query(default=True),
        cluster: str = Query(default=""),
        kind: str = Query(default="all"),
        verdict: str = Query(default="active"),
        sort: str = Query(default="outlet"),
        q: str = Query(default=""),
        limit: int = Query(default=150, ge=1, le=500),
    ) -> dict[str, Any]:
        return build_wiki_cards(
            cfg,
            store,
            index_mgr,
            wiki_id,
            include_linked=include_linked,
            cluster=cluster,
            kind=kind,
            verdict=verdict,
            sort=sort,
            q=q,
            limit=limit,
        )

    @app.get("/api/wiki/{wiki_id}/cards/related")
    async def get_wiki_card_related(
        wiki_id: str,
        rel_path: str = Query(...),
        limit: int = Query(default=8, ge=1, le=30),
    ) -> dict[str, Any]:
        return {"related": get_related_cards(cfg, store, index_mgr, wiki_id, rel_path, limit=limit)}

    @app.patch("/api/wiki/{wiki_id}/cards/state")
    async def patch_wiki_card_state(wiki_id: str, req: CardStatePatchRequest) -> dict[str, Any]:
        try:
            st = store.upsert_knowledge_card_state(
                wiki_id=wiki_id,
                rel_path=req.rel_path,
                verdict=req.verdict,
                topic_cluster=req.topic_cluster,
                summary_override=req.summary_override,
                increment_manual_use=req.increment_manual_use,
                used_target=req.used_target,
            )
            return {"state": st}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/wiki/{wiki_id}/cards/notes")
    async def get_wiki_card_notes(
        wiki_id: str,
        rel_path: str = Query(...),
        status: str = Query(default=""),
    ) -> dict[str, Any]:
        notes = store.list_knowledge_card_notes(
            scope_type="wiki",
            wiki_id=wiki_id,
            target_id=rel_path,
            status=status,
            limit=100,
        )
        return {"notes": notes}

    @app.post("/api/wiki/{wiki_id}/cards/notes")
    async def add_wiki_card_note(wiki_id: str, req: KnowledgeCardNoteRequest) -> dict[str, Any]:
        if not req.rel_path.strip():
            raise HTTPException(status_code=400, detail="rel_path 不能为空")
        note = store.add_knowledge_card_note(
            scope_type="wiki",
            wiki_id=wiki_id,
            target_id=req.rel_path.strip(),
            note_kind=req.note_kind,
            content=req.content,
        )
        return {"note": note}

    @app.post("/api/wiki/{wiki_id}/cards/promote-notes")
    async def promote_wiki_card_notes(wiki_id: str, req: CardPathRequest) -> dict[str, Any]:
        try:
            return promote_card_notes_to_inbox(
                cfg,
                store,
                inbox,
                index_mgr,
                wiki_id=wiki_id,
                rel_path=req.rel_path,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/wiki/{wiki_id}/cards/archive-spark")
    async def archive_wiki_spark(wiki_id: str, req: CardPathRequest) -> dict[str, Any]:
        try:
            return archive_legacy_spark(
                cfg,
                store,
                index_mgr,
                wiki_id=wiki_id,
                rel_path=req.rel_path,
            )
        except WikiSecurityError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/extensions")
    async def get_extensions() -> dict[str, Any]:
        return {
            "extensions": store.get_extensions_config(),
            "capabilities": {
                "gemini_dock_enabled": bool(cfg.gemini_dock_enabled),
                "magpie_enabled": bool(cfg.magpie_enabled),
                "mineru_enabled": bool(cfg.mineru_service_url),
            },
        }

    @app.put("/api/extensions")
    async def update_extensions(req: UpdateExtensionsRequest) -> dict[str, Any]:
        patch: dict[str, dict[str, Any]] = {}
        for key in ("gemini_dock", "mineru", "magpie"):
            part = getattr(req, key)
            if part is not None:
                patch[key] = {k: v for k, v in part.model_dump().items() if v is not None}
        ext = store.save_extensions_config(patch)
        return {
            "extensions": ext,
            "capabilities": {
                "gemini_dock_enabled": bool(cfg.gemini_dock_enabled),
                "magpie_enabled": bool(cfg.magpie_enabled),
                "mineru_enabled": bool(cfg.mineru_service_url),
            },
        }

    @app.post("/api/extensions/probe")
    async def probe_extension(req: ProbeExtensionRequest) -> dict[str, Any]:
        ext_cfg = store.get_extensions_config()
        raw_url = (req.url or ext_cfg[req.service]["url"] or "").strip().rstrip("/")
        if not raw_url.startswith(("http://", "https://")):
            return {
                "ok": False,
                "service": req.service,
                "url": raw_url,
                "status_code": None,
                "latency_ms": 0,
                "detail": "URL 必须以 http:// 或 https:// 开头",
            }
        if req.service == "mineru":
            probe_url = f"{raw_url}/health"
        elif req.service == "gemini_dock":
            probe_url = f"{raw_url}/v1/health"
        else:
            probe_url = f"{raw_url}/models" if raw_url.endswith("/v1") else f"{raw_url}/v1/models"

        t0 = time.monotonic()
        client_kwargs: dict[str, Any] = {
            "timeout": httpx.Timeout(5.0, connect=3.0),
            "trust_env": not is_loopback_url(probe_url),
        }
        if extension_probe_transport is not None:
            client_kwargs["transport"] = extension_probe_transport
        try:
            async with httpx.AsyncClient(**client_kwargs) as client:
                resp = await client.get(probe_url)
            latency_ms = max(0, int((time.monotonic() - t0) * 1000))
            ok = 200 <= resp.status_code < 300
            emit_service_event(
                cfg.data_dir,
                component="extensions",
                event="extension.probe",
                level="INFO" if ok else "WARN",
                status="ok" if ok else "fail",
                duration_ms=float(latency_ms),
                detail={"service": req.service, "url": raw_url, "status_code": resp.status_code},
            )
            return {
                "ok": ok,
                "service": req.service,
                "url": raw_url,
                "status_code": resp.status_code,
                "latency_ms": latency_ms,
                "detail": "连接正常" if ok else f"HTTP {resp.status_code}",
            }
        except httpx.HTTPError as exc:
            latency_ms = max(0, int((time.monotonic() - t0) * 1000))
            emit_service_event(
                cfg.data_dir,
                component="extensions",
                event="extension.probe",
                level="WARN",
                status="fail",
                reason_code="PROVIDER_ERROR",
                duration_ms=float(latency_ms),
                detail={"service": req.service, "url": raw_url, "error": str(exc)[:200]},
            )
            return {
                "ok": False,
                "service": req.service,
                "url": raw_url,
                "status_code": None,
                "latency_ms": latency_ms,
                "detail": str(exc)[:200],
            }

    @app.get("/api/desk/tracked")
    async def list_tracked(include_disabled: bool = False) -> dict[str, Any]:
        return {"items": store.list_tracked_companies(include_disabled=include_disabled)}

    @app.post("/api/desk/tracked")
    async def create_or_update_tracked(req: UpsertTrackedCompanyRequest) -> dict[str, Any]:
        norm = normalize_symbol_to_canonical(req.symbol)
        if norm:
            canon, cli_sym, mkt = norm
        else:
            raw_sym = req.symbol.strip()
            if not raw_sym:
                raise HTTPException(status_code=400, detail="标的代码不能为空")
            canon = raw_sym.lower()
            cli_sym = raw_sym
            mkt = req.market.strip().upper()
        item = store.upsert_tracked_company(
            canonical_code=canon,
            symbol=cli_sym,
            name=(req.name or cli_sym).strip(),
            market=(req.market or mkt).strip().upper(),
            currency=req.currency,
            tier=req.tier,
            tracking_enabled=req.tracking_enabled,
            next_report_date=req.next_report_date,
            next_period=req.next_period,
            notes=req.notes,
            source="manual",
        )
        return {"item": item}

    @app.post("/api/desk/tracked/sync-pool")
    async def api_sync_tracked_pool(req: SyncTrackedPoolRequest | None = None) -> dict[str, Any]:
        dry = bool(req.dry_run) if req is not None else False
        return await asyncio.to_thread(sync_primary_watch_pool, cfg, store, dry_run=dry)

    @app.patch("/api/desk/tracked/{code}")
    async def patch_tracked(code: str, req: PatchTrackedCompanyRequest) -> dict[str, Any]:
        existing = resolve_tracked_company(store, code)
        if existing is None:
            raise HTTPException(status_code=404, detail=f"未找到跟踪标的：{code}")
        try:
            item = store.upsert_tracked_company(
                canonical_code=existing["canonical_code"],
                symbol=existing["symbol"],
                name=req.name if req.name is not None else existing["name"],
                market=existing["market"],
                currency=req.currency,
                tier=req.tier,
                tracking_enabled=req.tracking_enabled,
                watch_policy=req.watch_policy,
                alias_codes=req.alias_codes,
                next_report_date=req.next_report_date,
                next_period=req.next_period,
                notes=req.notes,
                source="manual",
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"item": item}

    @app.delete("/api/desk/tracked/{code}")
    async def remove_tracked(code: str) -> dict[str, Any]:
        ok = store.delete_tracked_company(code)
        if not ok:
            norm = normalize_symbol_to_canonical(code)
            if norm:
                ok = store.delete_tracked_company(norm[0])
        if not ok:
            raise HTTPException(status_code=404, detail=f"未找到跟踪标的：{code}")
        return {"ok": True, "deleted": code}

    @app.get("/api/desk/tracking/summary")
    async def get_tracking_summary() -> dict[str, Any]:
        return build_tracking_radar_summary(store)

    @app.get("/api/desk/tracking/items")
    async def api_list_tracking_items(
        company: str = "",
        status: str = "open",
        due_within: str = "",
        include_frozen: bool = False,
    ) -> dict[str, Any]:
        try:
            items = list_tracking_items(
                store,
                company=company or None,
                status=status or "open",
                due_within=due_within or None,
                include_frozen=include_frozen,
            )
            return {"items": items}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/desk/tracking/items")
    async def api_create_tracking_item(req: CreateTrackingItemRequest) -> dict[str, Any]:
        try:
            item = add_tracking_item(
                store,
                company=req.company,
                content=req.content,
                trigger_type=req.trigger_type,
                source=req.source,
                due=req.due,
                falsifier=req.falsifier,
                item_id=req.id,
            )
            return {"item": item}
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/desk/tracking/items/{item_id}/resolve")
    async def api_resolve_tracking_item(item_id: str, req: ResolveTrackingItemRequest) -> dict[str, Any]:
        try:
            item = resolve_tracking_item(store, item_id, status=req.status, note=req.note)
            return {"item": item}
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/desk/tracking/assumptions")
    async def api_list_assumptions(company: str = "", status: str = "all") -> dict[str, Any]:
        try:
            return {"items": list_assumptions(store, company=company or None, status=status or "all")}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/desk/tracking/assumptions")
    async def api_upsert_assumption(req: UpsertAssumptionRequest) -> dict[str, Any]:
        try:
            item = upsert_assumption(
                store,
                company=req.company,
                assumption_id=req.id,
                hypothesis=req.hypothesis,
                verify=req.verify,
                falsifier=req.falsifier,
                assumption_type=req.type,
                status=req.status,
                next_check=req.next_check,
                note=req.note,
            )
            return {"item": item}
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.patch("/api/desk/tracking/assumptions/{assumption_id}")
    async def api_patch_assumption(assumption_id: str, req: PatchAssumptionRequest) -> dict[str, Any]:
        try:
            item = patch_assumption(
                store,
                assumption_id,
                hypothesis=req.hypothesis,
                verify=req.verify,
                falsifier=req.falsifier,
                assumption_type=req.type,
                status=req.status,
                next_check=req.next_check,
                note=req.note,
            )
            return {"item": item}
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.delete("/api/desk/tracking/assumptions/{assumption_id}")
    async def api_delete_assumption(assumption_id: str) -> dict[str, Any]:
        if not delete_assumption(store, assumption_id):
            raise HTTPException(status_code=404, detail=f"未找到投资假设：{assumption_id}")
        return {"ok": True, "deleted": assumption_id}

    @app.get("/api/desk/tracking/price-lines")
    async def api_list_price_lines(company: str = "", enabled_only: bool = False) -> dict[str, Any]:
        return {"items": list_price_lines(store, company=company or None, enabled_only=enabled_only)}

    @app.post("/api/desk/tracking/price-lines")
    async def api_upsert_price_lines(req: UpsertPriceLinesRequest) -> dict[str, Any]:
        try:
            item = upsert_price_lines(
                store,
                company=req.company,
                source_report=req.source_report,
                enabled=req.enabled,
                ticker=req.ticker,
                lines=req.lines,
                preserve_existing_status=req.preserve_existing_status,
            )
            return {"item": item}
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.delete("/api/desk/tracking/price-lines/{code}")
    async def api_delete_price_lines(code: str) -> dict[str, Any]:
        if not delete_price_lines(store, code):
            raise HTTPException(status_code=404, detail=f"未找到价格线配置：{code}")
        return {"ok": True, "deleted": code}

    @app.post("/api/desk/tracking/price-watch")
    async def api_run_price_watch(req: RunPriceWatchRequest) -> dict[str, Any]:
        try:
            fetcher = (lambda t: req.price_map.get(t)) if req.price_map is not None else None
            return run_price_watch(
                cfg,
                store,
                company=req.company,
                dry_run=req.dry_run,
                today=req.today,
                price_fetcher=fetcher,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/desk/tracking/earnings-sentinel")
    async def api_run_earnings_sentinel(req: EarningsSentinelRequest) -> dict[str, Any]:
        return {"hits": run_earnings_sentinel(cfg, store, company=req.company)}

    @app.post("/api/desk/tracking/import")
    async def api_import_tracking(req: TrackingImportRequest) -> dict[str, Any]:
        _cache_invalidate("desk_radar")
        try:
            source: dict[str, Any] | str
            if req.payload is not None:
                source = req.payload
            elif req.path.strip():
                source = req.path.strip()
            else:
                source = str(cfg.portfolio_tracking_path)
            return import_tracking_json(store, source, overwrite=req.overwrite)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/desk/tracking/export")
    async def api_export_tracking() -> dict[str, Any]:
        return export_tracking_json(store)

    @app.get("/api/config")
    @app.get("/api/settings")
    async def get_settings() -> dict[str, Any]:
        pub = store.get_public_settings()
        hit_cat, cached_cat = _cache_get("config_catalog", 30.0)
        if hit_cat:
            pi_catalog, pi_skills = cached_cat
        else:
            def _load_cat() -> tuple[Any, Any]:
                return (
                    load_pi_model_catalog(cfg.pi_auth_file, include_magpie=cfg.magpie_enabled),
                    list_available_invest_skills(cfg.invest_skills_dir, extra_dirs=[cfg.builtin_skills_dir]),
                )
            pi_catalog, pi_skills = await asyncio.to_thread(_load_cat)
            _cache_set("config_catalog", (pi_catalog, pi_skills))
        pub.update(
            {
                "llm_provider_templates": LLM_PROVIDER_TEMPLATES,
                "gemini_model_options": GEMINI_MODEL_OPTIONS,
                "t3_model_catalog": cfg.t3_model_catalog,
                "pi_model_catalog": pi_catalog,
                "pi_available_skills": pi_skills,
                "pi_thinking_options": list(PI_THINKING_OPTIONS),
                "wiki_presets": [
                    {"id": k, "label": v["label"], "prompt": v["prompt"]}
                    for k, v in WIKI_PRESETS.items()
                ],
                "inbox_history_limit": cfg.inbox_history_limit,
                "inbox_retention_limit": cfg.inbox_retention_limit,
                "research_fastpath_config": store.get_research_fastpath_config(),
            }
        )
        return pub

    @app.put("/api/settings")
    async def update_settings(req: UpdateSettingsRequest) -> dict[str, Any]:
        _cache_invalidate("config_catalog", "auth_status:", "desk_radar")
        if req.llm_profiles is not None or req.default_profile_id is not None or req.task_routes is not None:
            raw_profiles = [p.model_dump() for p in req.llm_profiles] if req.llm_profiles is not None else None
            store.save_llm_config(
                profiles=raw_profiles,
                default_profile_id=req.default_profile_id,
                task_routes=req.task_routes,
            )
        if req.reader_prefs is not None:
            store.save_reader_prefs(req.reader_prefs)
        if req.filing_prefs is not None:
            store.save_filing_prefs(req.filing_prefs)
        if req.pi_agent_config is not None:
            store.save_pi_agent_config(req.pi_agent_config)
        if req.research_fastpath_config is not None:
            store.set_research_fastpath_config(req.research_fastpath_config)
        return await get_settings()

    def _resolve_transient_profile(req: TestLLMProfileRequest | ListLLMModelsRequest) -> dict[str, Any]:
        stored = store.get_profile_by_id(req.profile_id) if req.profile_id else None
        protocol = ((req.protocol or "") or (stored["protocol"] if stored else "pi")).strip()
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
            else (stored.get("requires_api_key", protocol not in ("pi", "openai_compatible")) if stored else protocol not in ("pi", "openai_compatible"))
        )
        req_model = getattr(req, "model", None)
        req_effort = getattr(req, "reasoning_effort", None)
        req_t3_opts = getattr(req, "t3_options", None)
        default_prov = cfg.pi_provider if protocol == "pi" else cfg.t3_provider

        return {
            "id": req.profile_id or "transient",
            "protocol": protocol,
            "provider": ((req.provider or "") or (stored.get("provider") if stored else "") or default_prov).strip(),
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
            pi_ask_fn=pi_ask_fn,
            gemini_dock_check_fn=gemini_dock_check_fn,
            store=store,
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
        hit, cached = _cache_get("wikis_list", 15.0)
        if hit:
            return cached

        def _build_wikis() -> dict[str, Any]:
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

        res = await asyncio.to_thread(_build_wikis)
        return _cache_set("wikis_list", res)

    @app.post("/api/wikis")
    async def create_wiki(req: CreateWikiRequest) -> dict[str, Any]:
        _cache_invalidate("wikis_list", "desk_radar")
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
            linked_wiki_ids=_sanitize_linked_wiki_ids(req.id, req.linked_wiki_ids),
        )
        index_mgr.invalidate(created["id"])
        snap = index_mgr.get_snapshot(created, force=True)
        created["page_count"] = len(snap.pages)
        return created

    @app.patch("/api/wikis/{wiki_id}")
    async def update_wiki(wiki_id: str, req: UpdateWikiRequest) -> dict[str, Any]:
        existing = _require_wiki(wiki_id)
        sanitized_links = (
            _sanitize_linked_wiki_ids(existing["id"], req.linked_wiki_ids)
            if req.linked_wiki_ids is not None
            else None
        )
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
            linked_wiki_ids=sanitized_links,
            sort_order=existing["sort_order"],
        )
        index_mgr.invalidate(updated["id"])
        _cache_invalidate("wikis_list", "desk_radar")
        return updated

    @app.delete("/api/wikis/{wiki_id}")
    async def delete_wiki(wiki_id: str) -> dict[str, Any]:
        ok = store.delete_wiki(wiki_id)
        if not ok:
            raise WikiPageNotFoundError(f"未找到挂载的 Wiki：{wiki_id}")
        index_mgr.invalidate(wiki_id)
        _cache_invalidate("wikis_list", "desk_radar")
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

        linked_targets = _resolve_linked_wiki_targets(wiki)
        linked_snap_by_id = {str(w["id"]): (w, s) for w, s in linked_targets}
        all_other_targets: list[tuple[dict[str, Any], Any]] = []
        other_wikis: list[tuple[str, str, Path]] = []
        for w in store.list_wikis():
            oid = str(w.get("id") or "")
            if not oid or oid == wiki_id or not w.get("root_path"):
                continue
            other_wikis.append((oid, str(w.get("name") or oid), Path(w["root_path"]).expanduser().resolve()))
            if oid in linked_snap_by_id:
                all_other_targets.append(linked_snap_by_id[oid])
            elif w.get("exists"):
                try:
                    all_other_targets.append((w, index_mgr.get_snapshot(w)))
                except (WikiPageNotFoundError, OSError):
                    continue
        cross_wiki_links = collect_cross_wiki_links(
            wiki_id,
            page,
            linked_targets=linked_targets,
            all_other_targets=all_other_targets,
        )
        processed = preprocess_markdown_for_client(
            snap,
            page,
            ir_materials_dir=cfg.ir_materials_dir,
            other_wikis=other_wikis,
        )
        related_resolved = [
            {
                "name": item,
                "resolved_path": snap.resolve_target(item, page.rel_path),
            }
            for item in page.related_to
        ]
        okf = extract_okf_metadata(page.frontmatter)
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
            "cross_wiki_links": cross_wiki_links,
            "is_archived": page.is_archived,
            "is_raw": page.is_raw,
            "is_entry_page": page.rel_path.lower() == (wiki.get("entry_page") or "index.md").strip().lower(),
            **okf,
        }

    @app.patch("/api/wikis/{wiki_id}/page/metadata")
    async def patch_wiki_page_metadata_endpoint(
        wiki_id: str,
        req: UpdateWikiPageMetadataRequest,
    ) -> dict[str, Any]:
        _require_wiki(wiki_id)
        return await update_wiki_page_metadata(
            cfg,
            store,
            index_mgr,
            wiki_id=wiki_id,
            rel_path=req.path,
            description=req.description,
            verify=req.verify,
            verify_by=req.verify_by,
            stale_after=req.stale_after,
            clear_stale_after=req.clear_stale_after,
        )

    @app.get("/api/wikis/{wiki_id}/activity")
    async def get_wiki_activity(
        wiki_id: str,
        days: int = Query(default=14, ge=1, le=60),
        refresh: bool = Query(default=False),
    ) -> dict[str, Any]:
        wiki = _require_wiki(wiki_id)
        snap = index_mgr.get_snapshot(wiki, force=refresh)
        return collect_wiki_activity(
            snap,
            log_page=str(wiki.get("log_page") or "log.md"),
            entry_page=str(wiki.get("entry_page") or "index.md"),
            days=days,
        )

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
    async def get_wiki_asset(wiki_id: str, path: str = Query(..., min_length=1)) -> Response:
        wiki = _require_wiki(wiki_id)
        root_resolved = Path(wiki["root_path"]).expanduser().resolve()
        candidate = resolve_safe_relpath(root_resolved, path)
        if candidate.suffix.lower() not in ALLOWED_ASSET_EXTS:
            raise WikiSecurityError(f"不允许读取该扩展名资源：{candidate.suffix}")
        if not candidate.is_file():
            raise WikiPageNotFoundError(f"资源不存在：{path}")
        if candidate.suffix.lower() in HTML_ASSET_EXTS:
            return Response(
                content=candidate.read_bytes(),
                media_type="text/html; charset=utf-8",
                headers={
                    "X-Content-Type-Options": "nosniff",
                    "Content-Security-Policy": "sandbox allow-scripts allow-popups",
                },
            )
        return FileResponse(
            path=str(candidate),
            headers={"X-Content-Type-Options": "nosniff"},
        )

    @app.get("/api/wikis/{wiki_id}/search")
    async def search_wiki_endpoint(
        wiki_id: str,
        q: str = Query(default=""),
        mode: str = Query(default="auto"),
        limit: int = Query(default=15, ge=1, le=50),
        federated: bool = Query(default=False),
        linked_limit: int = Query(default=6, ge=1, le=20),
    ) -> dict[str, Any]:
        wiki = _require_wiki(wiki_id)
        snap = index_mgr.get_snapshot(wiki)
        if federated:
            linked_targets = _resolve_linked_wiki_targets(wiki)
            return await search_wiki_federated(
                cfg,
                wiki,
                snap,
                q,
                linked_targets=linked_targets,
                mode=mode,
                limit=limit,
                linked_limit=linked_limit,
            )
        res = await search_wiki(cfg, wiki, snap, q, mode=mode, limit=limit)
        res["federated_results"] = []
        return res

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

    async def _sync_gd_running_message(msg: dict[str, Any]) -> dict[str, Any]:
        meta = msg.get("meta") if isinstance(msg.get("meta"), dict) else {}
        gd_job_id = str(meta.get("gd_job_id") or "").strip()
        if not gd_job_id or msg.get("status") != "running":
            return msg
        tid = str(msg.get("thread_id") or "")
        if tid and inflight_qa_counts.get(tid, 0) > 0:
            return msg
        base_url = str(meta.get("gd_base_url") or "").strip() or None
        try:
            job_info = await get_gemini_dock_job(
                cfg, gd_job_id, base_url=base_url, transport=eff_gd_transport
            )
        except Exception:
            return msg

        j_status = job_info["status"]
        stage = job_info["stage"]
        if j_status == "done":
            res = job_info.get("result") or {}
            reply_txt = str(res.get("reply") or "").strip()
            conv_id = str(res.get("conv_id") or "").strip()
            if conv_id and tid:
                store.update_qa_thread(tid, gd_conv_id=conv_id)
            if reply_txt:
                updated = store.update_qa_message(
                    msg["id"],
                    content=reply_txt,
                    status="done",
                    meta={"stage": "done", "finished_at": utc_now_iso()},
                )
                return updated or msg
            updated = store.update_qa_message(
                msg["id"],
                content="请求失败：GeminiDock 返回内容为空",
                status="error",
                meta={"stage": "failed", "finished_at": utc_now_iso()},
            )
            return updated or msg
        if j_status == "failed":
            err_txt = str(job_info.get("error") or "GeminiDock 执行失败")
            updated = store.update_qa_message(
                msg["id"],
                content=f"请求失败：{err_txt}",
                status="error",
                meta={"stage": "failed", "finished_at": utc_now_iso(), "error": err_txt},
            )
            return updated or msg
        if j_status == "cancelled":
            updated = store.update_qa_message(
                msg["id"],
                content="已取消排队",
                status="cancelled",
                meta={"stage": "cancelled", "finished_at": utc_now_iso()},
            )
            return updated or msg

        meta_patch: dict[str, Any] = {"stage": stage or j_status}
        if j_status == "queued":
            sched = await get_gemini_dock_scheduler_snapshot(
                cfg, base_url=base_url, transport=eff_gd_transport
            )
            if sched:
                meta_patch["queue_waiting"] = int(sched.get("waiting_count") or 0)
                meta_patch["active_slots"] = int(sched.get("active_total") or 0)
                meta_patch["total_slots"] = int(sched.get("total_slots") or 0)
        updated = store.update_qa_message(msg["id"], meta=meta_patch)
        return updated or msg

    @app.get("/api/qa/active")
    async def list_active_qa() -> dict[str, Any]:
        rows = store.list_running_qa_messages(limit=20)
        active_out: list[dict[str, Any]] = []
        for item in rows:
            msg_full = store.get_qa_message(item["message_id"])
            if msg_full and msg_full.get("status") == "running":
                synced = await _sync_gd_running_message(msg_full)
                if synced.get("status") == "running":
                    item["status"] = synced["status"]
                    item["meta"] = synced.get("meta") or {}
                    active_out.append(item)
        return {"tasks": active_out}

    @app.post("/api/qa/messages/{message_id}/cancel")
    async def cancel_qa_message(message_id: str) -> dict[str, Any]:
        msg = store.get_qa_message(message_id)
        if not msg:
            raise WikiPageNotFoundError(f"消息不存在：{message_id}")
        meta = msg.get("meta") if isinstance(msg.get("meta"), dict) else {}
        gd_job_id = str(meta.get("gd_job_id") or "").strip()
        if msg.get("status") != "running":
            raise HTTPException(status_code=409, detail="该任务已结束，无需取消")
        if not gd_job_id:
            raise HTTPException(status_code=409, detail="当前任务不支持取消排队")
        base_url = str(meta.get("gd_base_url") or "").strip() or None
        try:
            await cancel_gemini_dock_job(
                cfg, gd_job_id, base_url=base_url, transport=eff_gd_transport
            )
        except GeminiDockCancelConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except GeminiDockError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        updated = store.update_qa_message(
            message_id,
            content="已取消排队",
            status="cancelled",
            meta={"stage": "cancelled", "finished_at": utc_now_iso()},
        )
        return updated or msg

    @app.post("/api/qa/messages/{message_id}/answer-now")
    async def answer_now_qa_message(message_id: str) -> dict[str, Any]:
        ctrl = inflight_qa_controls.get(message_id)
        if ctrl is None:
            msg = store.get_qa_message(message_id)
            if not msg:
                raise HTTPException(status_code=404, detail="未找到对应的问答消息")
            return {"ok": True, "message_id": message_id, "switching": False}
        ev: asyncio.Event = ctrl["answer_now_event"]
        ev.set()
        proc = ctrl.get("proc")
        if proc is not None and getattr(proc, "returncode", None) is None:
            try:
                proc.terminate()
            except ProcessLookupError:
                pass
        return {"ok": True, "message_id": message_id, "switching": True}

    @app.get("/api/qa/threads/{thread_id}")
    async def get_qa_thread(thread_id: str) -> dict[str, Any]:
        thread = store.get_qa_thread(thread_id)
        if not thread:
            raise WikiPageNotFoundError(f"对话不存在：{thread_id}")
        msgs = thread.get("messages") or []
        if msgs and inflight_qa_counts.get(thread["id"], 0) == 0:
            last_msg = msgs[-1]
            if last_msg.get("role") == "assistant" and last_msg.get("status") == "running":
                lm_meta = last_msg.get("meta") if isinstance(last_msg.get("meta"), dict) else {}
                if lm_meta.get("gd_job_id"):
                    await _sync_gd_running_message(last_msg)
                    thread = store.get_qa_thread(thread_id) or thread
                    msgs = thread.get("messages") or []
        t3_tid = (thread.get("t3_thread_id") or "").strip()
        if t3_tid and msgs and inflight_qa_counts.get(thread["id"], 0) == 0:
            last_msg = msgs[-1]
            needs_sync = last_msg.get("role") == "user" or (
                last_msg.get("role") == "assistant" and last_msg.get("status") == "running"
            )
            if needs_sync:
                try:
                    shown = await (t3_show_fn or fetch_latest_t3_reply)(cfg, t3_tid)
                except Exception:
                    shown = None
                if isinstance(shown, dict):
                    st = str(shown.get("status") or "").strip().lower()
                    reply_txt = str(shown.get("reply") or "").strip()
                    err_txt = str(shown.get("error") or "").strip()
                    if st in ("completed", "done") and reply_txt:
                        if last_msg.get("role") == "assistant":
                            store.update_qa_message(last_msg["id"], content=reply_txt, status="done")
                        else:
                            store.append_qa_message(
                                thread_id=thread["id"],
                                role="assistant",
                                content=reply_txt,
                                page_path=last_msg.get("page_path") or thread.get("page_path") or "",
                                model_label="T3 Code",
                                status="done",
                            )
                        thread = store.get_qa_thread(thread_id) or thread
                    elif st == "error" and err_txt:
                        if last_msg.get("role") == "assistant":
                            store.update_qa_message(
                                last_msg["id"], content=f"请求失败：{err_txt}", status="error"
                            )
                        else:
                            store.append_qa_message(
                                thread_id=thread["id"],
                                role="assistant",
                                content=f"请求失败：{err_txt}",
                                page_path=last_msg.get("page_path") or thread.get("page_path") or "",
                                model_label="T3 Code",
                                status="error",
                            )
                        thread = store.get_qa_thread(thread_id) or thread
        if t3_tid and inflight_qa_counts.get(thread["id"], 0) == 0:
            thread = sync_thread_t3_visuals(cfg, store, thread)
        return thread

    @app.get("/api/qa/visuals/{visual_id}")
    async def get_qa_visual(visual_id: str) -> Response:
        if not VISUAL_ID_RE.match((visual_id or "").strip()):
            raise HTTPException(status_code=400, detail="无效的图表 ID")
        raw_bytes = read_qa_visual_html(cfg, visual_id)
        if raw_bytes is None:
            raise HTTPException(status_code=404, detail="图表不存在")
        return Response(
            content=raw_bytes,
            media_type="text/html; charset=utf-8",
            headers={
                "Cache-Control": "private, max-age=86400",
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": "sandbox allow-scripts allow-popups",
            },
        )

    @app.delete("/api/qa/threads/{thread_id}")
    async def delete_qa_thread(thread_id: str) -> dict[str, Any]:
        if not store.delete_qa_thread(thread_id):
            raise WikiPageNotFoundError(f"对话不存在：{thread_id}")
        return {"ok": True}

    @app.post("/api/qa/ask")
    async def ask_qa(req: AskQARequest) -> StreamingResponse:
        scope_type = (req.scope_type or "wiki").strip().lower()
        if scope_type not in ("wiki", "inbox", "filing", "research"):
            raise ValueError(f"不支持的问答范围：{req.scope_type}")

        eff_mode = (req.mode or "qa").strip().lower()
        if eff_mode not in ("overview", "qa", "research"):
            eff_mode = "qa"
        eff_allow_web = bool(req.allow_web) if req.allow_web is not None else (eff_mode == "research")

        question_text = resolve_question(req.question, req.preset)
        profile = store.resolve_llm_profile(eff_mode, profile_id_override=req.profile_id)
        protocol = profile["protocol"]
        if eff_mode == "research" and protocol not in WEB_RESEARCH_PROTOCOLS:
            raise HTTPException(
                status_code=400,
                detail="外网深挖需要具备联网能力的后端（GeminiDock / T3 Code / Gemini 原生），请在「设置 → 场景路由」中配置 research 路由。",
            )
        eff_model = (req.model or profile.get("model") or "").strip()
        model_label = f"{profile['name']} · {eff_model or protocol}"

        thread: dict[str, Any] | None = None
        if req.thread_id:
            thread = store.get_qa_thread(req.thread_id)
            if thread and (thread["scope_type"] != scope_type or thread["scope_id"] != req.scope_id):
                thread = None

        citations: list[dict[str, Any]] = []
        effective_page_path = req.page_path
        federated_meta: list[dict[str, str]] = []
        if scope_type == "wiki":
            wiki = _require_wiki(req.scope_id)
            snap = index_mgr.get_snapshot(wiki)
            if req.page_path:
                resolve_safe_relpath(snap.root_path, req.page_path)
            linked_targets = _resolve_linked_wiki_targets(wiki) if req.federated else []
            if linked_targets:
                federated_meta = [
                    {"id": str(w["id"]), "name": str(w.get("name") or w["id"])}
                    for w, _ in linked_targets
                ]
            system_instruction, context_prompt, citations = await build_wiki_qa_context(
                cfg,
                wiki,
                snap,
                question=question_text,
                page_path=req.page_path,
                quote=req.quote,
                include_current_page=req.include_current_page,
                mode=eff_mode,
                ir_codes=req.ir_codes,
                linked_wikis=linked_targets or None,
            )
            ctx_target = snap.pages[req.page_path].title if req.page_path in snap.pages else ""
            record_rag_citations_usage(store, req.scope_id, citations, context_target=ctx_target)
            default_title = (
                f"{snap.pages[req.page_path].title} · {question_text[:28]}"
                if req.page_path in snap.pages
                else question_text[:48]
            )
        elif scope_type == "filing":
            import asyncio as _asyncio

            wiki = _require_wiki(req.scope_id)
            snap = index_mgr.get_snapshot(wiki)
            filing_rel = (req.filing_path or req.page_path or "").strip()
            filing_fs = require_existing_filing_path(cfg, filing_rel)
            effective_page_path = filing_rel
            if filing_fs.suffix.lower() == ".pdf":
                pg_num, page_text = await _asyncio.to_thread(
                    resolve_pdf_qa_excerpt,
                    cfg,
                    filing_fs,
                    page_number=req.page_number,
                    quote=req.quote,
                )
            else:
                page_text = await _asyncio.to_thread(read_text_filing, filing_fs, 16000)
                pg_num = None
            ent_rel = (req.entity_path or "").strip()
            if not ent_rel:
                ent_rel, _ = infer_entity_path_for_filing(snap, filing_rel)
            ent_page = snap.pages.get(ent_rel) if ent_rel else None
            linked_targets = _resolve_linked_wiki_targets(wiki) if req.federated else []
            ref_full_cits: list[dict[str, Any]] = []
            ref_pub_cits: list[dict[str, Any]] = []
            if linked_targets:
                federated_meta = [
                    {"id": str(w["id"]), "name": str(w.get("name") or w["id"])}
                    for w, _ in linked_targets
                ]
                fed_q = " ".join(
                    p
                    for p in (
                        question_text,
                        (req.quote or "").strip()[:120],
                        ent_page.title if ent_page else filing_fs.stem,
                    )
                    if p
                )[:240]
                ref_full_cits, ref_pub_cits = await collect_federated_citations(
                    cfg,
                    linked_targets,
                    query=fed_q,
                    max_total=4,
                    snippet_limit=900,
                )
            system_instruction, context_prompt, citations = build_filing_qa_context(
                filing_path=filing_rel,
                page_number=pg_num,
                page_text=page_text,
                entity_title=ent_page.title if ent_page else "",
                entity_path=ent_page.rel_path if ent_page else "",
                entity_markdown=ent_page.raw_markdown if ent_page else "",
                question=question_text,
                quote=req.quote,
                mode=eff_mode,
                linked_citations=ref_full_cits or None,
                linked_public_citations=ref_pub_cits or None,
            )
            default_title = f"{filing_fs.stem[:20]} p.{pg_num or 1} · {question_text[:24]}"
        elif scope_type == "research":
            bundle = research_orch.read_run_reports(req.scope_id) or read_archive_reports(cfg, req.scope_id)
            if bundle is None:
                raise WikiPageNotFoundError(f"未找到投研报告包：{req.scope_id}")
            yapex_prof = store.get_wiki("yapex_ob")
            yapex_snap = None
            if yapex_prof and yapex_prof.get("exists"):
                try:
                    yapex_snap = index_mgr.get_snapshot(yapex_prof)
                except Exception:
                    yapex_snap = None
            buffett_prof = store.get_wiki("warren_buffett_wiki")
            buffett_snap = None
            if buffett_prof and buffett_prof.get("exists"):
                try:
                    buffett_snap = index_mgr.get_snapshot(buffett_prof)
                except Exception:
                    buffett_snap = None
            system_instruction, context_prompt, citations = await build_research_qa_context(
                cfg,
                run_id=req.scope_id,
                company_name=str(bundle.get("company_name") or req.scope_id),
                symbol=str(bundle.get("symbol") or ""),
                period=str(bundle.get("period") or ""),
                reports=bundle.get("reports") or [],
                question=question_text,
                quote=req.quote,
                yapex_wiki=yapex_prof,
                yapex_snap=yapex_snap,
                buffett_wiki=buffett_prof,
                buffett_snap=buffett_snap,
            )
            record_rag_citations_usage(
                store,
                "yapex_ob",
                citations,
                context_target=str(bundle.get("company_name") or req.scope_id),
            )
            default_title = f"{bundle.get('company_name') or req.scope_id} · {question_text[:28]}"
        else:
            doc = inbox.get_doc(req.scope_id, touch=False)
            ctx_text = inbox.read_context_text(req.scope_id)
            wiki_name = ""
            full_wiki_cits: list[dict[str, Any]] = []
            ref_full_cits = []
            ref_pub_cits = []
            req_wid = (req.wiki_id or "").strip()
            if req_wid:
                wiki_prof = store.get_wiki(req_wid)
                if wiki_prof and wiki_prof.get("exists"):
                    try:
                        snap = index_mgr.get_snapshot(wiki_prof)
                        wiki_q = " ".join(
                            p for p in (question_text, (req.quote or "").strip()[:100] or doc["title"]) if p
                        )[:240]
                        full_wiki_cits, citations = await collect_wiki_citations(
                            cfg,
                            wiki_prof,
                            snap,
                            query=wiki_q,
                            limit=4,
                            snippet_limit=900,
                        )
                        wiki_name = wiki_prof.get("name") or req_wid
                        if req.federated:
                            linked_targets = _resolve_linked_wiki_targets(wiki_prof)
                            if linked_targets:
                                federated_meta = [
                                    {"id": str(w["id"]), "name": str(w.get("name") or w["id"])}
                                    for w, _ in linked_targets
                                ]
                                ref_full_cits, ref_pub_cits = await collect_federated_citations(
                                    cfg,
                                    linked_targets,
                                    query=wiki_q,
                                    max_total=4,
                                    snippet_limit=900,
                                )
                                citations.extend(ref_pub_cits)
                        record_rag_citations_usage(
                            store,
                            req_wid,
                            citations,
                            context_target=str(doc.get("title") or "")[:40],
                        )
                    except WikiPageNotFoundError:
                        pass
            system_instruction, context_prompt = build_inbox_qa_context(
                doc,
                ctx_text,
                question=question_text,
                quote=req.quote,
                wiki_name=wiki_name,
                wiki_citations=full_wiki_cits,
                linked_citations=ref_full_cits or None,
                mode=eff_mode,
            )
            default_title = f"{doc['title'][:24]} · {question_text[:28]}"

        if thread is None:
            thread = store.create_qa_thread(
                scope_type=scope_type,
                scope_id=req.scope_id,
                page_path=effective_page_path,
                title=default_title,
                backend_id=profile["id"],
            )

        prior_messages = thread.get("messages") or []
        history_turns = [
            {"role": m["role"], "content": m["content"]}
            for m in prior_messages[-8:]
            if m.get("role") in ("user", "assistant")
            and m.get("content")
            and (m.get("status") or "done") == "done"
        ]

        store.append_qa_message(
            thread_id=thread["id"],
            role="user",
            content=question_text,
            quote=req.quote,
            page_path=effective_page_path,
            mode=eff_mode,
        )
        initial_meta: dict[str, Any] = {
            "stage": "starting",
            "started_at": utc_now_iso(),
            "protocol": protocol,
            "model": eff_model or protocol,
            "allow_web": eff_allow_web,
        }
        if req.ir_codes:
            initial_meta["ir_codes"] = [str(c).strip() for c in req.ir_codes if str(c).strip()][:2]
        if federated_meta:
            initial_meta["federated_wikis"] = federated_meta
        pending_msg = store.append_qa_message(
            thread_id=thread["id"],
            role="assistant",
            content="",
            page_path=effective_page_path,
            citations=citations,
            model_label=model_label,
            status="running",
            mode=eff_mode,
            meta=initial_meta,
        )
        if scope_type == "inbox":
            inbox.record_question(req.scope_id)

        event_q: asyncio.Queue[tuple[str, Any] | None] = asyncio.Queue()
        tid_str = thread["id"]
        msg_id_str = pending_msg["id"]
        answer_now_event = asyncio.Event()
        qa_ctrl: dict[str, Any] = {"answer_now_event": answer_now_event, "proc": None}
        inflight_qa_controls[msg_id_str] = qa_ctrl
        inflight_qa_counts[tid_str] = inflight_qa_counts.get(tid_str, 0) + 1

        def _pick_fast_override_profile() -> dict[str, Any]:
            cand = store.resolve_llm_profile("overview")
            if cand["protocol"] not in ("pi", "t3", "gemini_dock"):
                return cand
            if profile["protocol"] not in ("pi", "t3", "gemini_dock"):
                return profile
            for p in store.get_runtime_ai_config().get("llm_profiles") or []:
                if p.get("protocol") in ("openai_compatible", "gemini", "anthropic"):
                    req_key = bool(p.get("requires_api_key", True))
                    has_key = bool((p.get("api_key") or "").strip())
                    if not req_key or has_key:
                        return p
            return cand

        async def _stream_fast_override() -> str:
            fast_profile = _pick_fast_override_profile()
            await event_q.put(
                (
                    "status",
                    {
                        "thread_id": tid_str,
                        "message_id": msg_id_str,
                        "stage": "switching_fast",
                        "status": "running",
                        "can_answer_now": False,
                        "detail": "已中止深度核验，正在切入立刻回答…",
                    },
                )
            )
            fast_parts: list[str] = []
            fast_sys = system_instruction + "\n\n【立刻回答模式】请跳过耗时的脚本重算与外网查证，基于当前已掌握的上下文立刻给出结论前置、简洁准确的快速回答。"
            fast_history = [*history_turns, {"role": "user", "content": context_prompt}]
            if fast_profile["protocol"] not in ("pi", "t3", "gemini_dock"):
                async for delta in stream_llm_reply(
                    profile=fast_profile,
                    system_instruction=fast_sys,
                    history=fast_history,
                    transport=llm_transport,
                ):
                    fast_parts.append(delta)
                    await event_q.put(("delta", {"text": delta}))
                return "".join(fast_parts).strip()
            fallback_txt = await complete_llm_prompt(
                cfg,
                fast_profile,
                system_instruction=fast_sys,
                prompt=context_prompt,
                title=f"立刻回答 · {thread['title'][:24]}",
                transport=llm_transport,
                t3_ask_fn=t3_ask_fn,
                pi_ask_fn=pi_ask_fn,
                gemini_dock_ask_fn=gemini_dock_ask_fn,
                store=store,
            )
            if fallback_txt:
                await event_q.put(("delta", {"text": fallback_txt}))
            return fallback_txt.strip()

        async def _await_or_answer_now(coro: Awaitable[Any]) -> tuple[bool, Any]:
            if answer_now_event.is_set():
                if hasattr(coro, "close"):
                    coro.close()
                return True, None
            work_task = asyncio.create_task(coro)  # type: ignore[arg-type]
            ev_task = asyncio.create_task(answer_now_event.wait())
            done, _pending = await asyncio.wait(
                {work_task, ev_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            if ev_task in done and answer_now_event.is_set():
                if not work_task.done():
                    work_task.cancel()
                    try:
                        await work_task
                    except (asyncio.CancelledError, Exception):
                        pass
                elif not work_task.cancelled():
                    # Consume any exception cleanly
                    _ = work_task.exception()
                return True, None
            ev_task.cancel()
            try:
                await ev_task
            except asyncio.CancelledError:
                pass
            return False, work_task.result()

        async def _run_qa_turn() -> None:
            full_parts: list[str] = []
            eff_model_label = model_label
            pi_fallback_meta: dict[str, Any] = {}
            t3_tid = thread.get("t3_thread_id")
            t3_link = thread.get("t3_thread_link")
            t3_captured_visuals: list[dict[str, Any]] = []
            gd_conv_id = str(thread.get("gd_conv_id") or "").strip()
            t0_mono = asyncio.get_running_loop().time()
            answered_fast_override = False
            tool_traces: list[str] = []
            try:
                if eff_mode != "overview":
                    await event_q.put(
                        (
                            "status",
                            {
                                "thread_id": tid_str,
                                "message_id": msg_id_str,
                                "stage": "thinking",
                                "status": "running",
                                "can_answer_now": True,
                            },
                        )
                    )
                if qa_deep_runner is not None and eff_mode != "overview":

                    async def _on_trace(line: str) -> None:
                        tool_traces.append(line)
                        await event_q.put(
                            (
                                "status",
                                {
                                    "thread_id": tid_str,
                                    "message_id": msg_id_str,
                                    "stage": "tool_running",
                                    "status": "running",
                                    "can_answer_now": True,
                                    "tool_trace": list(tool_traces[-6:]),
                                },
                            )
                        )

                    deep_res = await qa_deep_runner(
                        system_instruction=system_instruction,
                        prompt=context_prompt,
                        answer_now_event=answer_now_event,
                        on_tool_trace=_on_trace,
                    )
                    if answer_now_event.is_set() or deep_res.get("cancelled"):
                        answered_fast_override = True
                        fast_txt = await _stream_fast_override()
                        if fast_txt:
                            full_parts.append(fast_txt)
                    else:
                        rep = str(deep_res.get("reply") or "").strip()
                        if rep:
                            full_parts.append(rep)
                            await event_q.put(("delta", {"text": rep}))
                elif protocol == "pi":
                    pi_cfg = store.get_pi_agent_config()
                    pi_sid = (
                        str(t3_tid)
                        if (t3_tid and str(t3_tid).startswith("pi-"))
                        else f"pi-qa-{tid_str}"
                    )
                    pi_provider = (profile.get("provider") or pi_cfg.get("provider") or cfg.pi_provider).strip()
                    pi_model = (eff_model or pi_cfg.get("model") or cfg.pi_model).strip()
                    pi_thinking = str(profile.get("reasoning_effort") or pi_cfg.get("thinking") or cfg.pi_thinking).strip()
                    pi_skills = tuple(
                        str(s).strip()
                        for s in (pi_cfg.get("skills") or ())
                        if str(s).strip()
                    )
                    pi_use_tools = bool(pi_cfg.get("read_only_tools_for_qa", True))
                    pi_allow_fb = bool(pi_cfg.get("auto_fallback", True))

                    async def _on_pi_delta(delta: str) -> None:
                        if not answer_now_event.is_set() and delta:
                            full_parts.append(delta)
                            await event_q.put(("delta", {"text": delta}))

                    async def _on_pi_trace(line: str) -> None:
                        if answer_now_event.is_set() or not line:
                            return
                        tool_traces.append(line)
                        await event_q.put(
                            (
                                "status",
                                {
                                    "thread_id": tid_str,
                                    "message_id": msg_id_str,
                                    "stage": "tool_running",
                                    "status": "running",
                                    "can_answer_now": True,
                                    "tool_trace": list(tool_traces[-6:]),
                                },
                            )
                        )

                    if pi_ask_fn is not None:
                        pi_coro = pi_ask_fn(
                            settings=cfg,
                            system_instruction=system_instruction,
                            prompt=context_prompt,
                            title=thread["title"],
                            session_id=pi_sid,
                            provider=pi_provider,
                            model=pi_model,
                            thinking=pi_thinking,
                            skills=pi_skills,
                            read_only_tools=pi_use_tools,
                            allow_fallback=pi_allow_fb,
                            on_text_delta=_on_pi_delta,
                            on_tool_trace=_on_pi_trace,
                            cancel_event=answer_now_event,
                        )
                        interrupted, res = await _await_or_answer_now(pi_coro)
                    else:
                        res = await ask_via_pi(
                            cfg,
                            prompt=context_prompt,
                            system_instruction=system_instruction,
                            store=store,
                            session_id=pi_sid,
                            provider=pi_provider,
                            model=pi_model,
                            thinking=pi_thinking,
                            skills=pi_skills,
                            read_only_tools=pi_use_tools,
                            no_tools=not pi_use_tools,
                            include_invest_redlines=True,
                            allow_fallback=pi_allow_fb,
                            on_text_delta=_on_pi_delta,
                            on_tool_trace=_on_pi_trace,
                            cancel_event=answer_now_event,
                            check_runner_fn=pi_auth_check_runner,
                        )
                        interrupted = answer_now_event.is_set() or bool(res.get("cancelled"))

                    if interrupted:
                        answered_fast_override = True
                        full_parts.clear()
                        fast_txt = await _stream_fast_override()
                        if fast_txt:
                            full_parts.append(fast_txt)
                    else:
                        res_sid = str((res or {}).get("session_id") or pi_sid)
                        if res_sid:
                            t3_tid = res_sid
                            store.update_qa_thread(
                                tid_str,
                                t3_thread_id=res_sid,
                                t3_thread_link=t3_link,
                                backend_id=profile["id"],
                            )
                        if (res or {}).get("used_fallback"):
                            fb_prov = str((res or {}).get("provider") or "")
                            fb_mod = str((res or {}).get("model") or "")
                            eff_model_label = f"{profile['name']} · {fb_prov}/{fb_mod}（已自动切备用路由）"
                            pi_fallback_meta = {
                                "used_fallback": True,
                                "provider": fb_prov,
                                "model": fb_mod,
                                "fallback_reason": str((res or {}).get("fallback_reason") or "")[:240],
                            }
                        reply_text = str((res or {}).get("reply") or "").strip()
                        if reply_text and not full_parts:
                            full_parts.append(reply_text)
                            await event_q.put(("delta", {"text": reply_text}))
                elif protocol == "t3":
                    t3_turn_started_ts = time.time()
                    t3_before_names = list_t3_html_attachment_names(cfg, t3_tid) if t3_tid else set()
                    t3_opts = filter_supported_options(
                        cfg.t3_model_catalog,
                        profile.get("provider"),
                        eff_model or cfg.t3_model,
                        profile.get("t3_options") or {},
                    )
                    full_prompt = f"{system_instruction}\n\n{context_prompt}" if not t3_tid else context_prompt
                    t3_coro = (
                        t3_ask_fn(
                            settings=cfg,
                            prompt=full_prompt,
                            title=thread["title"],
                            existing_thread_id=t3_tid,
                            fallback_prompt=f"{system_instruction}\n\n{context_prompt}",
                            provider=profile.get("provider") or cfg.t3_provider,
                            model=eff_model or cfg.t3_model,
                            options=t3_opts,
                        )
                        if t3_ask_fn is not None
                        else ask_via_t3(
                            cfg,
                            prompt=full_prompt,
                            title=thread["title"],
                            existing_thread_id=t3_tid,
                            fallback_prompt=f"{system_instruction}\n\n{context_prompt}",
                            provider=profile.get("provider") or cfg.t3_provider,
                            model=eff_model or cfg.t3_model,
                            options=t3_opts,
                        )
                    )
                    interrupted, res = await _await_or_answer_now(t3_coro)
                    if interrupted:
                        answered_fast_override = True
                        fast_txt = await _stream_fast_override()
                        if fast_txt:
                            full_parts.append(fast_txt)
                    else:
                        reply_text = str(res.get("reply") or "").strip()
                        t3_tid = res.get("thread_id") or t3_tid
                        t3_link = res.get("thread_link") or t3_link
                        if t3_tid:
                            store.update_qa_thread(
                                tid_str,
                                t3_thread_id=t3_tid,
                                t3_thread_link=t3_link,
                                backend_id=profile["id"],
                            )
                            t3_captured_visuals = capture_t3_visuals(
                                cfg,
                                t3_tid,
                                exclude_names=t3_before_names,
                                min_mtime=t3_turn_started_ts - 5.0,
                            )
                        if reply_text:
                            full_parts.append(reply_text)
                            await event_q.put(("delta", {"text": reply_text}))
                elif protocol == "gemini_dock" and gemini_dock_ask_fn is not None:
                    dock_url = (profile.get("base_url") or "").strip() or None
                    gd_coro = gemini_dock_ask_fn(
                        settings=cfg,
                        system_instruction=system_instruction,
                        prompt=context_prompt,
                        title=thread["title"],
                        history=history_turns,
                        model=eff_model or DEFAULT_GEMINI_DOCK_MODEL,
                        base_url=dock_url,
                        allow_web=eff_allow_web,
                    )
                    interrupted, res = await _await_or_answer_now(gd_coro)
                    if interrupted:
                        answered_fast_override = True
                        fast_txt = await _stream_fast_override()
                        if fast_txt:
                            full_parts.append(fast_txt)
                    else:
                        reply_text = str(res.get("reply") or "").strip()
                        if reply_text:
                            full_parts.append(reply_text)
                            await event_q.put(("delta", {"text": reply_text}))
                elif protocol == "gemini_dock":
                    dock_url = (profile.get("base_url") or "").strip() or None
                    enq = await enqueue_gemini_dock_job(
                        cfg,
                        system_instruction=system_instruction,
                        prompt=context_prompt,
                        title=thread["title"],
                        history=history_turns,
                        model=eff_model or DEFAULT_GEMINI_DOCK_MODEL,
                        base_url=dock_url,
                        allow_web=eff_allow_web,
                        conv_id=gd_conv_id,
                        mode="ask",
                        transport=eff_gd_transport,
                    )
                    gd_job_id = enq["job_id"]
                    store.update_qa_message(
                        msg_id_str,
                        meta={
                            "gd_job_id": gd_job_id,
                            "gd_base_url": dock_url or "",
                            "stage": enq.get("status") or "queued",
                        },
                    )
                    max_wait_sec = max(60.0, float(cfg.gemini_dock_timeout_min) * 60.0 + 120.0)
                    poll_idx = 0
                    while True:
                        if answer_now_event.is_set():
                            try:
                                await cancel_gemini_dock_job(
                                    cfg, gd_job_id, base_url=dock_url, transport=eff_gd_transport
                                )
                            except Exception:
                                pass
                            answered_fast_override = True
                            fast_txt = await _stream_fast_override()
                            if fast_txt:
                                full_parts.append(fast_txt)
                            break
                        interrupted, job_info = await _await_or_answer_now(
                            get_gemini_dock_job(
                                cfg,
                                gd_job_id,
                                base_url=dock_url,
                                transport=eff_gd_transport,
                            )
                        )
                        if interrupted:
                            try:
                                await cancel_gemini_dock_job(
                                    cfg, gd_job_id, base_url=dock_url, transport=eff_gd_transport
                                )
                            except Exception:
                                pass
                            answered_fast_override = True
                            fast_txt = await _stream_fast_override()
                            if fast_txt:
                                full_parts.append(fast_txt)
                            break
                        j_status = job_info["status"]
                        j_stage = job_info["stage"] or j_status
                        elapsed_sec = round(max(0.0, asyncio.get_running_loop().time() - t0_mono), 1)
                        status_ev: dict[str, Any] = {
                            "thread_id": tid_str,
                            "message_id": msg_id_str,
                            "gd_job_id": gd_job_id,
                            "stage": j_stage,
                            "status": j_status,
                            "elapsed_sec": elapsed_sec,
                            "model": eff_model or DEFAULT_GEMINI_DOCK_MODEL,
                            "can_answer_now": True,
                        }
                        if j_status == "queued":
                            sched = await get_gemini_dock_scheduler_snapshot(
                                cfg, base_url=dock_url, transport=eff_gd_transport
                            )
                            if sched:
                                status_ev["queue_waiting"] = int(sched.get("waiting_count") or 0)
                                status_ev["active_slots"] = int(sched.get("active_total") or 0)
                                status_ev["total_slots"] = int(sched.get("total_slots") or 0)
                        store.update_qa_message(
                            msg_id_str,
                            meta={
                                "stage": j_stage,
                                "queue_waiting": status_ev.get("queue_waiting"),
                                "active_slots": status_ev.get("active_slots"),
                                "total_slots": status_ev.get("total_slots"),
                            },
                        )
                        await event_q.put(("status", status_ev))

                        if j_status == "done":
                            res_obj = job_info.get("result") or {}
                            reply_text = str(res_obj.get("reply") or "").strip()
                            new_conv = str(res_obj.get("conv_id") or "").strip()
                            if new_conv:
                                gd_conv_id = new_conv
                                store.update_qa_thread(tid_str, gd_conv_id=new_conv)
                            if reply_text:
                                full_parts.append(reply_text)
                                await event_q.put(("delta", {"text": reply_text}))
                            break
                        if j_status == "cancelled":
                            store.update_qa_message(
                                msg_id_str,
                                content="已取消排队",
                                model_label=model_label,
                                status="cancelled",
                                meta={"stage": "cancelled", "finished_at": utc_now_iso()},
                            )
                            await event_q.put(
                                ("error", {"detail": "已取消排队", "thread_id": tid_str, "cancelled": True})
                            )
                            return
                        if j_status == "failed":
                            raise GeminiDockError(str(job_info.get("error") or "GeminiDock 执行失败"))
                        if elapsed_sec > max_wait_sec:
                            raise GeminiDockError("GeminiDock 异步等待超时，任务仍在后台执行，稍后可刷新线程回收结果。")

                        poll_idx += 1
                        cur_msg = store.get_qa_message(msg_id_str)
                        if cur_msg and cur_msg.get("status") == "cancelled":
                            await event_q.put(
                                ("error", {"detail": "已取消排队", "thread_id": tid_str, "cancelled": True})
                            )
                            return
                        try:
                            await asyncio.wait_for(
                                answer_now_event.wait(),
                                timeout=max(0.005, float(gd_poll_interval_sec)),
                            )
                        except asyncio.TimeoutError:
                            pass
                else:
                    chat_history = [*history_turns, {"role": "user", "content": context_prompt}]
                    aiter = stream_llm_reply(
                        profile=profile,
                        system_instruction=system_instruction,
                        history=chat_history,
                        model_override=eff_model or None,
                        enable_web_search=(eff_mode == "research" and protocol == "gemini"),
                        transport=llm_transport,
                    ).__aiter__()
                    try:
                        while True:
                            if answer_now_event.is_set():
                                answered_fast_override = True
                                break
                            next_task = asyncio.create_task(aiter.__anext__())
                            ev_task = asyncio.create_task(answer_now_event.wait())
                            done, _pending = await asyncio.wait(
                                {next_task, ev_task},
                                return_when=asyncio.FIRST_COMPLETED,
                            )
                            if ev_task in done and answer_now_event.is_set():
                                if not next_task.done():
                                    next_task.cancel()
                                    try:
                                        await next_task
                                    except (asyncio.CancelledError, StopAsyncIteration, Exception):
                                        pass
                                elif not next_task.cancelled():
                                    _ = next_task.exception()
                                answered_fast_override = True
                                break
                            ev_task.cancel()
                            try:
                                await ev_task
                            except asyncio.CancelledError:
                                pass
                            try:
                                delta = next_task.result()
                            except StopAsyncIteration:
                                break
                            full_parts.append(delta)
                            await event_q.put(("delta", {"text": delta}))
                    finally:
                        try:
                            await aiter.aclose()
                        except Exception:
                            pass
                    if answered_fast_override and not "".join(full_parts).strip():
                        fast_txt = await _stream_fast_override()
                        if fast_txt:
                            full_parts.append(fast_txt)

                final_reply = "".join(full_parts).strip()
                if not final_reply:
                    raise LLMAPIError(502, "模型未返回任何正文内容")

                done_meta: dict[str, Any] = {
                    "stage": "done",
                    "finished_at": utc_now_iso(),
                    "answered_fast_override": answered_fast_override,
                    **pi_fallback_meta,
                }
                if tool_traces:
                    done_meta["tool_trace"] = tool_traces[-10:]
                if eff_mode == "overview":
                    done_meta["has_gap"] = detect_overview_gap(final_reply, citations)
                if t3_captured_visuals:
                    done_meta["visuals"] = t3_captured_visuals

                saved_msg = store.update_qa_message(
                    msg_id_str,
                    content=final_reply,
                    citations=citations,
                    model_label=eff_model_label,
                    status="done",
                    meta=done_meta,
                )
                await event_q.put(
                    (
                        "done",
                        {
                            "thread_id": tid_str,
                            "message": saved_msg,
                            "citations": citations,
                            "model_label": eff_model_label,
                            "t3_thread_id": t3_tid,
                            "t3_thread_link": t3_link,
                        },
                    )
                )
            except asyncio.CancelledError:
                store.update_qa_message(
                    msg_id_str,
                    content="服务重启或请求已中止，请重新发送",
                    model_label=eff_model_label,
                    status="error",
                    meta={"stage": "failed", "finished_at": utc_now_iso()},
                )
                raise
            except (T3BridgeError, GeminiDockError, LLMAPIError, Exception) as exc:
                err_msg = getattr(exc, "message", None) or str(exc) or "问答请求失败"
                is_auth_err = (
                    isinstance(exc, PiAuthExpiredError)
                    or bool(getattr(exc, "auth_error", False))
                    or is_pi_auth_error(err_msg)
                )
                err_meta: dict[str, Any] = {
                    "stage": "failed",
                    "finished_at": utc_now_iso(),
                    "error": err_msg,
                }
                if is_auth_err:
                    err_meta["auth_expired"] = True
                    err_meta["error_code"] = "pi_auth_expired"
                store.update_qa_message(
                    msg_id_str,
                    content=f"请求失败：{err_msg}",
                    model_label=eff_model_label,
                    status="error",
                    meta=err_meta,
                )
                await event_q.put(
                    (
                        "error",
                        {
                            "detail": err_msg,
                            "thread_id": tid_str,
                            "auth_expired": is_auth_err,
                            "error_code": "pi_auth_expired" if is_auth_err else "",
                        },
                    )
                )
            finally:
                inflight_qa_controls.pop(msg_id_str, None)
                rem = inflight_qa_counts.get(tid_str, 1) - 1
                if rem <= 0:
                    inflight_qa_counts.pop(tid_str, None)
                else:
                    inflight_qa_counts[tid_str] = rem
                await event_q.put(None)

        bg_task = asyncio.create_task(_run_qa_turn())
        inflight_qa_tasks.add(bg_task)
        bg_task.add_done_callback(inflight_qa_tasks.discard)

        async def _event_stream():
            yield _sse_event(
                "meta",
                {
                    "thread_id": tid_str,
                    "message_id": msg_id_str,
                    "mode": eff_mode,
                    "meta": initial_meta,
                    "citations": citations,
                    "model_label": model_label,
                    "protocol": protocol,
                },
            )
            while True:
                item = await event_q.get()
                if item is None:
                    break
                ev_name, ev_payload = item
                yield _sse_event(ev_name, ev_payload)

        return StreamingResponse(_event_stream(), media_type="text/event-stream")

    # ---------- Inbox API (ask-ai-inline compatible) ----------

    @app.post("/api/docs")
    async def submit_doc(req: SubmitDocRequest) -> dict[str, Any]:
        content = req.content
        title = req.title
        merged_meta = dict(req.ingest_meta) if isinstance(req.ingest_meta, dict) else None
        if req.auto_format and isinstance(content, str) and content.strip():
            leading = content.lstrip("\ufeff").lstrip()
            if not leading.startswith("%PDF-") and "\x00" not in content[:4096]:
                if detect_format(content, req.format) == "markdown":
                    polished = await polish_inbox_markdown(
                        cfg,
                        store,
                        content=content,
                        title=title,
                        profile_id=req.profile_id,
                        llm_transport=llm_transport,
                        t3_ask_fn=t3_ask_fn,
                        pi_ask_fn=pi_ask_fn,
                        gemini_dock_ask_fn=gemini_dock_ask_fn,
                    )
                    content = polished["markdown"]
                    title = polished["title"]
                    if polished["meta"].get("mode") != "unchanged":
                        if merged_meta is None:
                            merged_meta = {}
                        merged_meta["auto_format"] = polished["meta"]
        return inbox.submit_document(
            content=content,
            format=req.format,
            title=title,
            source_key=req.source_key,
            source_hint=req.source_hint,
            assets=req.assets,
            reset_thread=req.reset_thread,
            companion_backend=req.companion_backend,
            geminidock_meta=req.geminidock_meta,
            ingest_meta=merged_meta,
        )

    @app.post("/api/docs/url")
    async def submit_doc_url(req: SubmitUrlRequest) -> dict[str, Any]:
        extracted = await fetch_and_extract_url(
            req.url,
            settings=cfg,
            title_override=req.title or "",
            source_hint_override=req.source_hint or "",
            parse_mode=req.parse_mode,
            transport=url_transport,
            mineru_transport=mineru_transport,
        )
        merged_meta = dict(extracted["ingest_meta"])
        if isinstance(req.ingest_meta, dict):
            merged_meta.update(req.ingest_meta)
        return inbox.submit_document(
            content=extracted["markdown"],
            format="markdown",
            title=extracted["title"],
            source_key=(req.source_key or "").strip() or f"url:{extracted['canonical_url']}",
            source_hint=extracted["source_hint"],
            reset_thread=req.reset_thread,
            ingest_meta=merged_meta,
        )

    @app.post("/api/docs/upload")
    async def upload_doc(
        file: UploadFile = File(...),
        title: str = Form(default=""),
        source_hint: str = Form(default="网页端上传"),
        format: str = Form(default="auto"),
        parse_mode: str = Form(default="auto"),
        auto_format: bool = Form(default=True),
    ) -> dict[str, Any]:
        raw = await file.read(cfg.inbox_max_content_bytes + 1)
        if not raw:
            raise InvalidDocumentError("上传文件为空")
        if len(raw) > cfg.inbox_max_content_bytes:
            raise PayloadTooLargeError("上传文件超过大小上限")

        filename = Path((file.filename or "upload").strip()).name or "upload"
        ext = Path(filename).suffix.lower()
        title_override = title.strip()
        base_hint = source_hint.strip() or "网页端上传"

        if ext == ".pdf" or is_pdf_bytes(raw):
            res = await asyncio.to_thread(
                extract_pdf_bytes_to_markdown,
                raw,
                filename=filename,
                settings=cfg,
                parse_mode=parse_mode,
                mineru_transport=mineru_transport,
            )
            resolved_title = title_override or Path(filename).stem.strip() or res["title"]
            eff_hint = f"{base_hint} · {res['source_hint_suffix']}"
            return inbox.submit_document(
                content=res["markdown"],
                format="markdown",
                title=resolved_title,
                source_hint=eff_hint,
                ingest_meta={
                    "source_filename": filename,
                    "pdf_page_count": res["page_count"],
                    "pdf_engine": res["engine"],
                },
            )

        if ext in {".md", ".markdown", ".html", ".htm", ".txt"}:
            if b"\x00" in raw[:4096]:
                raise InvalidDocumentError("检测到二进制内容，请上传有效的纯文本或 PDF 文档")
            try:
                text_content = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                try:
                    text_content = raw.decode("gb18030")
                except UnicodeDecodeError as exc:
                    raise InvalidDocumentError("无法识别该文本文件的字符编码") from exc
            stem_clean = Path(filename).stem.strip()
            generic_stems = {"clipboard", "untitled", "document", "新建文本文档", "upload"}
            is_generic_stem = not stem_clean or stem_clean.lower() in generic_stems or is_placeholder_title(stem_clean)
            resolved_title = title_override or (None if is_generic_stem else stem_clean)
            eff_fmt = format
            if eff_fmt == "auto":
                eff_fmt = "html" if ext in {".html", ".htm"} else "markdown"
            ingest_meta_out: dict[str, Any] = {"source_filename": filename}
            if auto_format and detect_format(text_content, eff_fmt) == "markdown":
                polished = await polish_inbox_markdown(
                    cfg,
                    store,
                    content=text_content,
                    title=resolved_title,
                    llm_transport=llm_transport,
                    t3_ask_fn=t3_ask_fn,
                    pi_ask_fn=pi_ask_fn,
                    gemini_dock_ask_fn=gemini_dock_ask_fn,
                )
                text_content = polished["markdown"]
                resolved_title = polished["title"]
                if polished["meta"].get("mode") != "unchanged":
                    ingest_meta_out["auto_format"] = polished["meta"]
            return inbox.submit_document(
                content=text_content,
                format=eff_fmt,
                title=resolved_title,
                source_hint=base_hint,
                ingest_meta=ingest_meta_out,
            )

        raise InvalidDocumentError(
            f"暂不支持直接上传「{filename}」，当前支持 .pdf / .md / .html / .txt"
        )

    @app.get("/api/docs")
    async def list_docs(
        limit: int = Query(default=20, ge=1, le=200),
        q: str = Query(default=""),
        status: str = Query(default="all"),
        channel: str = Query(default="all"),
    ) -> dict[str, Any]:
        docs = inbox.list_recent(limit=limit, query=q, status=status, channel=channel)
        counts = inbox.count_by_status()
        channel_counts = inbox.count_by_channel(status=status)
        return {
            "documents": docs,
            "counts": counts,
            "channel_counts": channel_counts,
            "history_limit": cfg.inbox_history_limit,
            "retention_limit": cfg.inbox_retention_limit,
        }

    @app.post("/api/docs/{doc_id}/triage")
    async def run_doc_triage(doc_id: str, req: InboxTriageRequest | None = None) -> dict[str, Any]:
        wid = (req.wiki_id if req else "") or ""
        return await triage_inbox_document(
            cfg,
            store,
            inbox,
            index_mgr,
            doc_id,
            wiki_id=wid,
        )

    @app.get("/api/docs/{doc_id}/notes")
    async def get_doc_notes(doc_id: str, status: str = Query(default="")) -> dict[str, Any]:
        clean_id = validate_doc_id(doc_id)
        inbox.get_doc(clean_id, touch=False)
        notes = store.list_knowledge_card_notes(
            scope_type="inbox",
            target_id=clean_id,
            status=status,
            limit=100,
        )
        return {"notes": notes}

    @app.post("/api/docs/{doc_id}/notes")
    async def add_doc_note(doc_id: str, req: KnowledgeCardNoteRequest) -> dict[str, Any]:
        clean_id = validate_doc_id(doc_id)
        inbox.get_doc(clean_id, touch=False)
        note = store.add_knowledge_card_note(
            scope_type="inbox",
            wiki_id=req.wiki_id or "",
            target_id=clean_id,
            note_kind=req.note_kind,
            content=req.content,
        )
        return {"note": note}

    @app.post("/api/docs/batch")
    async def batch_docs(req: InboxBatchRequest) -> dict[str, Any]:
        if req.action == "delete":
            return {"action": "delete", **inbox.batch_delete_docs(req.doc_ids)}
        if req.action == "pin":
            return {"action": "pin", **inbox.batch_update_docs(req.doc_ids, pinned=True)}
        if req.action == "unpin":
            return {"action": "unpin", **inbox.batch_update_docs(req.doc_ids, pinned=False)}
        if req.action == "set_status":
            if not (req.review_status or "").strip():
                raise InvalidDocumentError("set_status 必须提供 review_status（pending 或 rejected）")
            return {
                "action": "set_status",
                **inbox.batch_update_docs(req.doc_ids, review_status=req.review_status),
            }

        # action == "ingest"
        if req.wiki_id and req.wiki_id.strip():
            _require_wiki(req.wiki_id.strip())
        unique_ids = list(dict.fromkeys(str(i) for i in req.doc_ids))
        results: list[dict[str, Any]] = []
        succeeded = 0
        skipped = 0
        failed = 0

        for raw_id in unique_ids:
            try:
                clean_id = validate_doc_id(raw_id)
            except DocumentNotFoundError as exc:
                results.append({"doc_id": raw_id, "status": "error", "reason": str(exc)})
                failed += 1
                continue

            try:
                doc = inbox.get_doc(clean_id, touch=False)
            except DocumentNotFoundError:
                results.append(
                    {"doc_id": clean_id, "status": "skipped", "reason": "文档不存在或已删除"}
                )
                skipped += 1
                continue

            if req.skip_ingested and doc.get("review_status") == "ingested":
                results.append(
                    {
                        "doc_id": clean_id,
                        "status": "skipped",
                        "reason": "已入库稿件已自动跳过",
                        "doc": doc,
                    }
                )
                skipped += 1
                continue

            try:
                executed = await execute_inbox_ingest(
                    cfg,
                    store,
                    inbox,
                    index_mgr,
                    doc_id=clean_id,
                    wiki_id=req.wiki_id,
                    include_qa_notes=req.include_qa_notes,
                )
                res_run = executed.get("run") or {}
                res_doc = executed.get("doc") or doc
                results.append(
                    {
                        "doc_id": clean_id,
                        "status": "ok",
                        "doc": res_doc,
                        "run_id": res_run.get("id", ""),
                        "wiki_id": res_run.get("wiki_id", ""),
                        "target_paths": res_run.get("target_paths") or [],
                    }
                )
                succeeded += 1
            except Exception as exc:
                results.append(
                    {
                        "doc_id": clean_id,
                        "status": "error",
                        "reason": str(exc),
                        "doc": doc,
                    }
                )
                failed += 1

        return {
            "action": "ingest",
            "requested": len(unique_ids),
            "succeeded": succeeded,
            "skipped": skipped,
            "failed": failed,
            "results": results,
            "counts": inbox.count_by_status(),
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
        if "review_status" in req.model_fields_set:
            kwargs["review_status"] = req.review_status
        if "thread_id" in req.model_fields_set:
            kwargs["thread_id"] = req.thread_id
        if "thread_link" in req.model_fields_set:
            kwargs["thread_link"] = req.thread_link
        return inbox.update_doc(doc_id, **kwargs)

    @app.delete("/api/docs/{doc_id}")
    async def delete_doc(doc_id: str) -> dict[str, Any]:
        inbox.delete_doc(doc_id)
        return {"ok": True, "deleted_id": doc_id}

    @app.post("/api/docs/{doc_id}/format")
    async def format_doc(doc_id: str, req: FormatInboxDocRequest | None = None) -> dict[str, Any]:
        payload = req or FormatInboxDocRequest()
        doc = inbox.get_doc(doc_id, touch=False)
        if str(doc.get("format") or "").lower() != "markdown":
            raise InvalidDocumentError("仅支持整理 Markdown 文本稿件，HTML 原稿不可直接改写")
        raw_md = inbox.read_source_markdown(doc["doc_id"]) or inbox.read_context_text(doc["doc_id"])
        if not raw_md.strip():
            raise InvalidDocumentError("稿件正文为空，无法整理")

        cur_title = str(doc.get("title") or "").strip()
        should_regen_title = bool(payload.regenerate_title) or is_placeholder_title(cur_title)
        polished = await polish_inbox_markdown(
            cfg,
            store,
            content=raw_md,
            title=None if should_regen_title else cur_title,
            force_format=True,
            force_title=should_regen_title,
            profile_id=payload.profile_id,
            llm_transport=llm_transport,
            t3_ask_fn=t3_ask_fn,
            pi_ask_fn=pi_ask_fn,
            gemini_dock_ask_fn=gemini_dock_ask_fn,
        )
        updated = inbox.replace_markdown_content(
            doc["doc_id"],
            content=polished["markdown"],
            title=polished["title"],
            ingest_meta_patch={"auto_format": polished["meta"]},
        )
        updated["markdown_content"] = inbox.read_source_markdown(doc["doc_id"])
        updated["context_text"] = inbox.read_context_text(doc["doc_id"])
        return updated

    @app.post("/api/docs/{doc_id}/ingest/plan")
    async def plan_inbox_ingest_endpoint(doc_id: str, req: InboxIngestPlanRequest) -> dict[str, Any]:
        if req.wiki_id and req.wiki_id.strip():
            _require_wiki(req.wiki_id.strip())
        ov_dict = req.overrides.model_dump(exclude_none=True) if req.overrides else None
        return await plan_inbox_ingest(
            cfg,
            store,
            inbox,
            index_mgr,
            doc_id=doc_id,
            wiki_id=req.wiki_id,
            include_qa_notes=req.include_qa_notes,
            overrides=ov_dict,
        )

    @app.post("/api/docs/{doc_id}/ingest/execute")
    async def execute_inbox_ingest_endpoint(doc_id: str, req: InboxIngestExecuteRequest) -> dict[str, Any]:
        if req.wiki_id and req.wiki_id.strip():
            _require_wiki(req.wiki_id.strip())
        ov_dict = req.overrides.model_dump(exclude_none=True) if req.overrides else None
        return await execute_inbox_ingest(
            cfg,
            store,
            inbox,
            index_mgr,
            doc_id=doc_id,
            wiki_id=req.wiki_id,
            include_qa_notes=req.include_qa_notes,
            overrides=ov_dict,
            selected_item_ids=req.selected_item_ids,
        )

    @app.post("/api/docs/{doc_id}/ingest/draft")
    async def draft_inbox_ingest(doc_id: str, req: InboxIngestDraftRequest) -> dict[str, Any]:
        _require_wiki(req.wiki_id)
        doc = inbox.get_doc(doc_id, touch=False)
        body_text = (inbox.read_source_markdown(doc_id) or inbox.read_context_text(doc_id) or doc["title"]).strip()
        if req.include_qa_notes:
            qa_threads = store.list_qa_threads(scope_type="inbox", scope_id=doc_id, limit=5)
            qa_lines: list[str] = []
            for th in qa_threads:
                full_th = store.get_qa_thread(th["id"])
                for m in (full_th or {}).get("messages") or []:
                    if m.get("role") == "user" and m.get("content"):
                        qa_lines.append(f"- **追问**：{m['content'].strip()}")
                    elif m.get("role") == "assistant" and m.get("status") != "error" and m.get("content"):
                        qa_lines.append(f"  - **回答**：{m['content'].strip()[:600]}")
            if qa_lines:
                body_text = f"{body_text}\n\n## 伴读讨论纪要\n\n" + "\n".join(qa_lines)

        instr_parts = [f"收件箱原稿标题：《{doc['title']}》"]
        if doc.get("source_hint"):
            instr_parts.append(f"来源提示：{doc['source_hint']}")
        if req.user_instruction.strip():
            instr_parts.append(req.user_instruction.strip())

        return await generate_writeback_draft(
            cfg,
            store,
            index_mgr,
            wiki_id=req.wiki_id,
            intent=req.intent,
            content=body_text,
            page_path=f"收件箱:{doc_id}",
            target_page_path=req.target_page_path,
            page_type=req.page_type,
            category=req.category,
            company=req.company,
            user_instruction="；".join(instr_parts),
            profile_id=req.profile_id,
            llm_transport=llm_transport,
            t3_ask_fn=t3_ask_fn,
            pi_ask_fn=pi_ask_fn,
            gemini_dock_ask_fn=gemini_dock_ask_fn,
        )

    @app.post("/api/docs/{doc_id}/ingest/apply")
    async def apply_inbox_ingest(doc_id: str, req: InboxIngestApplyRequest) -> dict[str, Any]:
        _require_wiki(req.wiki_id)
        doc = inbox.get_doc(doc_id, touch=False)
        eff_title = (req.title or doc["title"] or "收件箱入库").strip()
        eff_md = (
            req.markdown or inbox.read_source_markdown(doc_id) or inbox.read_context_text(doc_id) or ""
        ).strip()
        if req.sources:
            eff_sources = [s for s in req.sources if str(s).strip()]
        else:
            eff_sources = [f"会话:ai-desk/inbox/{doc_id}"]
            if doc.get("source_hint"):
                hint_clean = str(doc["source_hint"]).replace(",", " ").strip()
                if hint_clean:
                    eff_sources.append(f"文章:{hint_clean[:60]}")

        run = await apply_writeback(
            cfg,
            store,
            index_mgr,
            wiki_id=req.wiki_id,
            intent=req.intent,
            title=eff_title,
            markdown=eff_md,
            page_type=req.page_type,
            category=req.category,
            company=req.company,
            target_name=req.target_name or eff_title,
            tags=req.tags,
            sources=eff_sources,
            summary=req.summary,
            description=req.description,
            stale_after=req.stale_after,
            thread_id=f"inbox:{doc_id}",
            message_id="",
        )
        updated_doc = doc
        if run.get("status") == "committed":
            updated_doc = inbox.mark_ingested(
                doc_id,
                wiki_id=req.wiki_id,
                run_id=run["id"],
                target_paths=run.get("target_paths") or [],
            )
        return {"doc": updated_doc, "run": run}

    # ---------- Phase 2: Compliant Wiki Writeback + Diff/Lint + Git Revert ----------

    @app.post("/api/writeback/draft")
    async def draft_writeback(req: WritebackDraftRequest) -> dict[str, Any]:
        _require_wiki(req.wiki_id)
        return await generate_writeback_draft(
            cfg,
            store,
            index_mgr,
            wiki_id=req.wiki_id,
            intent=req.intent,
            content=req.content,
            thread_id=req.thread_id,
            page_path=req.page_path,
            quote=req.quote,
            citations=req.citations,
            target_page_path=req.target_page_path,
            page_type=req.page_type,
            category=req.category,
            company=req.company,
            user_instruction=req.user_instruction,
            profile_id=req.profile_id,
            llm_transport=llm_transport,
            t3_ask_fn=t3_ask_fn,
            pi_ask_fn=pi_ask_fn,
            gemini_dock_ask_fn=gemini_dock_ask_fn,
        )

    @app.post("/api/writeback/apply")
    async def apply_writeback_endpoint(req: WritebackApplyRequest) -> dict[str, Any]:
        _require_wiki(req.wiki_id)
        wb = await apply_writeback(
            cfg,
            store,
            index_mgr,
            wiki_id=req.wiki_id,
            intent=req.intent,
            title=req.title,
            markdown=req.markdown,
            page_type=req.page_type,
            category=req.category,
            company=req.company,
            target_name=req.target_name,
            tags=req.tags,
            sources=req.sources,
            summary=req.summary,
            description=req.description,
            stale_after=req.stale_after,
            thread_id=req.thread_id,
            message_id=req.message_id,
        )
        emit_service_event(
            cfg.data_dir,
            component="writeback",
            event="writeback.apply",
            detail={"wiki_id": req.wiki_id, "title": req.title, "intent": req.intent, "status": wb.get("status")},
        )
        return wb

    @app.post("/api/writeback/thread-quick-save")
    async def quick_save_thread_endpoint(req: QuickSaveThreadRequest) -> dict[str, Any]:
        _require_wiki(req.wiki_id)
        if not (req.thread_id or "").strip():
            raise HTTPException(status_code=400, detail="请提供有效的 thread_id")
        return await quick_save_thread_to_wiki(
            cfg,
            store,
            index_mgr,
            wiki_id=req.wiki_id,
            thread_id=req.thread_id.strip(),
            intent=req.intent,
            page_type=req.page_type,
            category=req.category,
            user_instruction=req.user_instruction,
            profile_id=req.profile_id,
            llm_transport=llm_transport,
            t3_ask_fn=t3_ask_fn,
            pi_ask_fn=pi_ask_fn,
            gemini_dock_ask_fn=gemini_dock_ask_fn,
        )

    @app.get("/api/writeback/runs")
    async def list_writeback_runs_endpoint(
        wiki_id: str | None = Query(default=None),
        limit: int = Query(default=30, ge=1, le=200),
    ) -> dict[str, Any]:
        return {"runs": store.list_writeback_runs(wiki_id=wiki_id, limit=limit)}

    @app.get("/api/writeback/runs/{run_id}")
    async def get_writeback_run_endpoint(run_id: str) -> dict[str, Any]:
        run = store.get_writeback_run(run_id)
        if not run:
            raise WikiPageNotFoundError(f"写回记录不存在：{run_id}")
        return run

    @app.post("/api/writeback/runs/{run_id}/revert")
    async def revert_writeback_run_endpoint(run_id: str) -> dict[str, Any]:
        rev = await revert_writeback_run(
            cfg,
            store,
            index_mgr,
            run_id=run_id,
        )
        if rev.get("status") == "reverted":
            inbox.mark_reverted_by_run_id(run_id)
        emit_service_event(
            cfg.data_dir,
            component="writeback",
            event="writeback.revert",
            level="INFO" if rev.get("status") == "reverted" else "WARN",
            status=str(rev.get("status") or "unknown"),
            detail={"run_id": run_id},
        )
        return rev

    # ---------- Phase 3: ir-materials Filings + Sliding-Window AI Annotations ----------

    @app.get("/api/wikis/{wiki_id}/materials")
    async def get_wiki_page_materials(wiki_id: str, path: str = Query(..., min_length=1)) -> dict[str, Any]:
        wiki = _require_wiki(wiki_id)
        snap = index_mgr.get_snapshot(wiki)
        resolved_fs = resolve_safe_relpath(snap.root_path, path)
        rel_path = resolved_fs.relative_to(snap.root_path).as_posix()
        page = snap.pages.get(rel_path)
        if not page:
            raise WikiPageNotFoundError(f"页面不存在：{path}")
        return resolve_entity_materials(cfg, snap, page)

    @app.get("/api/filings/catalog")
    async def get_filings_catalog() -> dict[str, Any]:
        import asyncio as _asyncio

        companies = await _asyncio.to_thread(list_materials_catalog, cfg)
        return {"companies": companies}

    # ---------- Firsthand ir-materials / invest-db Suggest & Async Download ----------

    @app.get("/api/ir/suggest")
    async def suggest_ir_materials(
        query: str = Query(default=""),
        wiki_id: str = Query(default=""),
        page_path: str = Query(default=""),
    ) -> dict[str, Any]:
        page_rec = None
        if wiki_id.strip() and page_path.strip():
            wiki = store.get_wiki(wiki_id.strip())
            if wiki and wiki.get("exists"):
                try:
                    snap = index_mgr.get_snapshot(wiki)
                    page_rec = snap.pages.get(page_path.strip())
                except WikiPageNotFoundError:
                    page_rec = None
        return detect_ir_suggestion(cfg, query, page=page_rec, store=store)

    @app.post("/api/ir/download")
    async def start_ir_download(req: IrDownloadRequest) -> dict[str, Any]:
        try:
            job = ir_downloader.start_download(
                symbol=req.symbol,
                mode=req.mode,
                year=req.year,
                filing_kind=req.filing_kind,
                period=req.period,
                include_bundle=req.include_bundle,
            )
            return {"job": job}
        except IrDownloadValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/ir/jobs")
    async def list_ir_jobs() -> dict[str, Any]:
        return {"jobs": ir_downloader.list_jobs()}

    @app.get("/api/ir/jobs/{job_id}")
    async def get_ir_job(job_id: str) -> dict[str, Any]:
        job = ir_downloader.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="下载任务不存在")
        return {"job": job}

    @app.post("/api/ir/jobs/{job_id}/cancel")
    async def cancel_ir_job(job_id: str) -> dict[str, Any]:
        job = await ir_downloader.cancel_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="下载任务不存在")
        return {"job": job}

    @app.get("/api/filings/meta")
    async def get_filing_meta(
        path: str = Query(..., min_length=1),
        wiki_id: str | None = Query(default=None),
    ) -> dict[str, Any]:
        import asyncio as _asyncio

        target = require_existing_filing_path(cfg, path)
        matched_ent_path = ""
        matched_ent_title = ""
        if wiki_id and wiki_id.strip():
            wiki = store.get_wiki(wiki_id.strip())
            if wiki and wiki.get("exists"):
                try:
                    snap = index_mgr.get_snapshot(wiki)
                    matched_ent_path, matched_ent_title = infer_entity_path_for_filing(snap, path)
                except WikiPageNotFoundError:
                    pass
        if target.suffix.lower() == ".pdf":
            meta = await _asyncio.to_thread(inspect_pdf, target)
            return {
                "path": path,
                "kind": "pdf",
                "matched_entity_path": matched_ent_path,
                "matched_entity_title": matched_ent_title,
                **meta,
            }
        return {
            "path": path,
            "kind": "transcript" if "/transcripts/" in path.lower() else "report",
            "matched_entity_path": matched_ent_path,
            "matched_entity_title": matched_ent_title,
            "page_count": 1,
            "toc": [],
            "core_sections": [],
            "recommended_prepass_pages": [],
        }

    @app.get("/api/filings/file")
    async def get_filing_file(path: str = Query(..., min_length=1)) -> Response:
        target = require_existing_filing_path(cfg, path)
        ext = target.suffix.lower()
        if ext == ".pdf":
            return FileResponse(path=str(target), media_type="application/pdf")
        if ext in (".html", ".htm"):
            return FileResponse(path=str(target), media_type="text/html; charset=utf-8")
        return FileResponse(path=str(target), media_type="text/plain; charset=utf-8")

    @app.get("/api/filings/text")
    async def get_filing_text_content(path: str = Query(..., min_length=1)) -> dict[str, Any]:
        import asyncio as _asyncio

        target = require_existing_filing_path(cfg, path)
        if target.suffix.lower() == ".pdf":
            raise ValueError("PDF 请使用 PDF 阅读器接口或 /api/filings/markdown")
        content = await _asyncio.to_thread(read_text_filing, target)
        return {"path": path, "name": target.name, "ext": target.suffix.lower(), "content": content}

    @app.get("/api/filings/markdown")
    async def get_filing_markdown(
        path: str = Query(..., min_length=1),
        force: bool = Query(default=False),
        prefer_queue: bool = Query(default=False),
    ) -> dict[str, Any]:
        import asyncio as _asyncio

        target = require_existing_filing_path(cfg, path)
        if target.suffix.lower() == ".pdf":
            return await _asyncio.to_thread(
                ensure_filing_markdown,
                cfg,
                target,
                force=force,
                prefer_queue=prefer_queue,
            )
        content = await _asyncio.to_thread(read_text_filing, target)
        return {
            "path": path,
            "md_path": path if target.suffix.lower() == ".md" else None,
            "content": content,
            "source": "direct_file",
            "page_count": 1,
            "effective_tier": None,
            "cached": True,
            "deferred_sections": [],
            "queue_progress": None,
        }

    @app.post("/api/filings/markdown/prioritize")
    async def prioritize_filing_markdown_endpoint(req: FilingPrioritizeRequest) -> dict[str, Any]:
        import asyncio as _asyncio

        target = require_existing_filing_path(cfg, req.path)
        if target.suffix.lower() != ".pdf":
            raise ValueError("仅支持对 PDF 财报执行优先插队")
        return await _asyncio.to_thread(prioritize_filing_markdown, cfg, target)

    @app.post("/api/filings/markdown/convert-section")
    async def convert_filing_markdown_section(req: FilingConvertSectionRequest) -> dict[str, Any]:
        import asyncio as _asyncio

        target = require_existing_filing_path(cfg, req.path)
        if target.suffix.lower() != ".pdf":
            raise ValueError("仅支持对 PDF 财报执行章节按需转换")
        try:
            return await _asyncio.to_thread(
                convert_deferred_filing_section,
                cfg,
                target,
                section_id=req.section_id,
                page_range=req.page_range,
            )
        except RuntimeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.get("/api/filings/queue-status")
    async def get_filing_queue_status() -> dict[str, Any]:
        import asyncio as _asyncio

        status = await _asyncio.to_thread(get_mineru_queue_status, cfg.mineru_service_url)
        if status is None:
            return {"available": False}
        return {"available": True, **status}

    def _resolve_filing_entity(
        wiki_id: str,
        filing_path: str,
        entity_path: str = "",
    ) -> tuple[Path, Any, str]:
        wiki = _require_wiki(wiki_id)
        filing_fs = require_existing_filing_path(cfg, filing_path)
        snap = index_mgr.get_snapshot(wiki)
        ent_rel = (entity_path or "").strip()
        if not ent_rel:
            ent_rel, _ = infer_entity_path_for_filing(snap, filing_path)
        return filing_fs, snap, ent_rel

    @app.get("/api/filings/annotations")
    async def get_filing_annotations(
        wiki_id: str = Query(..., min_length=1),
        filing_path: str = Query(..., min_length=1),
        entity_path: str = Query(default=""),
    ) -> dict[str, Any]:
        import asyncio as _asyncio

        filing_fs, _snap, ent_rel = _resolve_filing_entity(wiki_id, filing_path, entity_path)
        if filing_fs.suffix.lower() == ".pdf":
            meta = await _asyncio.to_thread(inspect_pdf, filing_fs)
            total_pages = int(meta["page_count"])
        else:
            total_pages = 1

        anns = store.list_filing_annotations(
            wiki_id=wiki_id,
            filing_path=filing_path,
            entity_path=ent_rel or None,
        )
        scanned = store.get_scanned_filing_pages(
            wiki_id=wiki_id,
            entity_path=ent_rel,
            filing_path=filing_path,
        )
        page_scans = store.list_filing_page_scans(
            wiki_id=wiki_id,
            entity_path=ent_rel,
            filing_path=filing_path,
        )
        inflight = annotator.get_inflight_pages(
            wiki_id=wiki_id,
            entity_path=ent_rel,
            filing_path=filing_path,
        )
        job = annotator.get_job_status(
            wiki_id=wiki_id,
            entity_path=ent_rel,
            filing_path=filing_path,
        )

        ok_pages = sum(1 for s in page_scans if s["status"] == "ok")
        empty_pages = sum(1 for s in page_scans if s["status"] == "empty")
        error_pages = sum(1 for s in page_scans if s["status"] == "error")
        done_pages = ok_pages + empty_pages
        pending_pages = max(0, total_pages - done_pages - error_pages)
        coverage_pct = round(done_pages * 100.0 / total_pages, 1) if total_pages > 0 else 0.0

        annotate_prof = store.resolve_llm_profile("annotate")
        active_model_label = f"{annotate_prof['name']} · {annotate_prof.get('model') or annotate_prof['protocol']}"

        return {
            "resolved_entity_path": ent_rel,
            "total_pages": total_pages,
            "annotations": anns,
            "scanned_pages": scanned,
            "page_scans": page_scans,
            "inflight_pages": inflight,
            "summary": {
                "total_pages": total_pages,
                "ok_pages": ok_pages,
                "empty_pages": empty_pages,
                "error_pages": error_pages,
                "pending_pages": pending_pages,
                "annotation_count": len(anns),
                "coverage_pct": coverage_pct,
            },
            "job": job,
            "active_model_label": active_model_label,
            "active_protocol": annotate_prof["protocol"],
        }

    @app.post("/api/filings/prepass")
    async def trigger_filing_prepass(req: FilingPrepassRequest) -> dict[str, Any]:
        _fs, snap, ent_rel = _resolve_filing_entity(req.wiki_id, req.filing_path, req.entity_path)
        return await annotator.schedule_prepass(
            snap,
            wiki_id=req.wiki_id,
            entity_path=ent_rel,
            filing_path=req.filing_path,
            current_page=req.current_page,
            window_ahead=req.window_ahead,
            include_core=req.include_core,
            profile_id=req.profile_id,
        )

    @app.post("/api/filings/scan-all")
    async def start_filing_full_scan(req: FilingScanAllRequest) -> dict[str, Any]:
        _fs, snap, ent_rel = _resolve_filing_entity(req.wiki_id, req.filing_path, req.entity_path)
        job = await annotator.start_full_scan(
            snap,
            wiki_id=req.wiki_id,
            entity_path=ent_rel,
            filing_path=req.filing_path,
            force=req.force,
            retry_failed_only=req.retry_failed_only,
            concurrency=req.concurrency,
            profile_id=req.profile_id,
        )
        return {"ok": True, "resolved_entity_path": ent_rel, "job": job}

    @app.post("/api/filings/scan-cancel")
    async def cancel_filing_scan(req: FilingScanCancelRequest) -> dict[str, Any]:
        _fs, _snap, ent_rel = _resolve_filing_entity(req.wiki_id, req.filing_path, req.entity_path)
        res = await annotator.cancel_scan(
            wiki_id=req.wiki_id,
            entity_path=ent_rel,
            filing_path=req.filing_path,
        )
        return {"ok": bool(res.get("ok")), "resolved_entity_path": ent_rel, "job": res.get("job")}

    @app.post("/api/filings/annotate-page")
    async def annotate_filing_page(req: FilingAnnotatePageRequest) -> dict[str, Any]:
        _fs, snap, ent_rel = _resolve_filing_entity(req.wiki_id, req.filing_path, req.entity_path)
        anns = await annotator.annotate_page(
            snap,
            wiki_id=req.wiki_id,
            entity_path=ent_rel,
            filing_path=req.filing_path,
            page_number=req.page_number,
            source_mode="on_demand",
            force=True,
            profile_id=req.profile_id,
        )
        return {"annotations": anns, "resolved_entity_path": ent_rel}

    @app.delete("/api/filings/annotations/{ann_id}")
    async def delete_filing_annotation_endpoint(ann_id: str) -> dict[str, Any]:
        if not store.delete_filing_annotation(ann_id):
            raise WikiPageNotFoundError(f"批注不存在：{ann_id}")
        return {"ok": True, "deleted_id": ann_id}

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

    def _serve_spa_or_fallback(fallback_title: str = "AI Desk · AI 案头") -> Response:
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
                "<body><h2>AI Desk API Running</h2><p>Frontend dist not built yet. Run <code>cd frontend && pnpm build</code>.</p></body></html>"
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
            return FileResponse(
                path=str(mf),
                media_type="application/manifest+json",
                headers=dict(_NO_STORE_HEADERS),
            )
        return JSONResponse(
            {
                "name": "AI Desk · AI 案头",
                "short_name": "AI 案头",
                "start_url": "/",
                "scope": "/",
                "display": "standalone",
                "background_color": "#FAF7F2",
                "theme_color": "#FAF7F2",
                "icons": [
                    {"src": "/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
                    {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
                    {"src": "/icon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
                    {"src": "/icon.svg", "sizes": "any", "type": "image/svg+xml", "purpose": "any"},
                ],
            },
            headers=dict(_NO_STORE_HEADERS),
        )

    @app.get("/sw.js")
    async def serve_service_worker() -> Response:
        sw = dist_dir / "sw.js"
        if sw.is_file():
            return FileResponse(
                path=str(sw),
                media_type="application/javascript; charset=utf-8",
                headers=dict(_NO_STORE_HEADERS),
            )
        return Response(status_code=404, headers=dict(_NO_STORE_HEADERS))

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
            raise HTTPException(status_code=404, detail="Not found")
        target = (dist_dir / full_path).resolve()
        if dist_dir.is_dir() and target.is_relative_to(dist_dir.resolve()) and target.is_file():
            if target.name in ("index.html", "sw.js", "manifest.webmanifest"):
                return FileResponse(path=str(target), headers=dict(_NO_STORE_HEADERS))
            return FileResponse(path=str(target))
        if full_path.startswith(("assets/", "pdfjs/")) or full_path in ("assets", "pdfjs"):
            raise HTTPException(status_code=404, detail="Not found")
        return _serve_spa_or_fallback()

    return app


def parse_listen_endpoints(
    host: str,
    port: int,
    extra_listen: Sequence[str] = (),
) -> list[tuple[str, int]]:
    """Parse primary host/port plus extra `host:port` / `[ipv6]:port` specs, deduplicated in order."""
    primary_host = str(host or "").strip()
    if not primary_host:
        raise ValueError("Primary listen host must not be empty")
    primary_port = int(port)
    if not (1 <= primary_port <= 65535):
        raise ValueError(f"Primary listen port out of range: {primary_port}")

    endpoints: list[tuple[str, int]] = [(primary_host, primary_port)]
    seen = set(endpoints)

    for raw_entry in extra_listen:
        for segment in str(raw_entry or "").split(","):
            spec = segment.strip()
            if not spec:
                continue
            if spec.startswith("["):
                if "]:" not in spec:
                    raise ValueError(f"Invalid IPv6 listen spec (expected [host]:port): {spec!r}")
                addr_part, port_str = spec[1:].split("]:", 1)
            else:
                if ":" not in spec or spec.count(":") != 1:
                    raise ValueError(f"Invalid listen spec (expected host:port): {spec!r}")
                addr_part, port_str = spec.split(":", 1)
            ep_host = addr_part.strip()
            if not ep_host:
                raise ValueError(f"Empty host in listen spec: {spec!r}")
            try:
                ep_port = int(port_str.strip())
            except ValueError as exc:
                raise ValueError(f"Invalid port in listen spec: {spec!r}") from exc
            if not (1 <= ep_port <= 65535):
                raise ValueError(f"Listen port out of range in spec {spec!r}: {ep_port}")
            pair = (ep_host, ep_port)
            if pair not in seen:
                seen.add(pair)
                endpoints.append(pair)
    return endpoints


def bind_listen_sockets(endpoints: Sequence[tuple[str, int]]) -> list[socket.socket]:
    """Bind TCP sockets for uvicorn multi-listener serving; closes already bound sockets on error."""
    sockets: list[socket.socket] = []
    try:
        for ep_host, ep_port in endpoints:
            family = socket.AF_INET6 if ":" in ep_host else socket.AF_INET
            sock = socket.socket(family=family, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP)
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                sock.bind((ep_host, ep_port))
                sock.set_inheritable(True)
            except BaseException:
                sock.close()
                raise
            sockets.append(sock)
    except BaseException:
        for sock in sockets:
            try:
                sock.close()
            except OSError:
                pass
        raise
    return sockets


def main() -> None:
    import sys as _sys

    if len(_sys.argv) >= 2 and _sys.argv[1] == "wiki":
        raise SystemExit(run_wiki_cli(_sys.argv[2:]))

    if len(_sys.argv) >= 2 and _sys.argv[1] in ("research", "inbox", "data", "track", "loop", "logs"):
        from .cli_client import run_service_cli

        raise SystemExit(run_service_cli(_sys.argv[1:]))

    if len(_sys.argv) >= 2 and _sys.argv[1] == "curate-sessions":
        cp = argparse.ArgumentParser(prog="ai-desk curate-sessions", description="Run nightly QA session curator")
        cp.add_argument("--mode", choices=["inbox_review", "auto_apply"], default=None)
        cp.add_argument("--json", action="store_true", dest="as_json")
        cargs = cp.parse_args(_sys.argv[2:])
        cfg = Settings()
        store = DeskStore(cfg)
        inbox = InboxStore(cfg)
        index_mgr = WikiIndexManager()
        rec = asyncio.run(
            run_nightly_curation(
                cfg,
                store,
                inbox,
                index_mgr,
                trigger="cron",
                mode_override=cargs.mode,
            )
        )
        emit_service_event(
            cfg.data_dir,
            component="curator",
            event="curator.run",
            detail={
                "mode": rec.get("mode"),
                "scanned_threads": rec.get("scanned_threads"),
                "extracted_count": rec.get("extracted_count"),
            },
        )
        if cargs.as_json:
            print(json.dumps(rec, ensure_ascii=False, indent=2))
        else:
            print(
                f"curate-sessions done: mode={rec['mode']} scanned={rec['scanned_threads']} extracted={rec['extracted_count']}"
            )
        return

    parser = argparse.ArgumentParser(description="AI Desk (AI 案头) web server")
    parser.add_argument("--host", default=None, help="Bind host (default AI_DESK_HOST or 127.0.0.1)")
    parser.add_argument("--port", type=int, default=None, help="Bind port (default AI_DESK_PORT or 8785)")
    parser.add_argument(
        "--extra-listen",
        action="append",
        default=None,
        help="Additional host:port (or [ipv6]:port) to bind; repeatable or comma-separated (default AI_DESK_EXTRA_LISTEN)",
    )
    args = parser.parse_args()

    cfg = Settings()
    host = args.host or cfg.host
    port = args.port or cfg.port
    extra_raw = args.extra_listen if args.extra_listen is not None else cfg.extra_listen
    endpoints = parse_listen_endpoints(host, port, extra_raw)
    app = create_app(cfg)
    if len(endpoints) == 1:
        uvicorn.run(app, host=endpoints[0][0], port=endpoints[0][1], log_level="info", timeout_graceful_shutdown=3)
        return

    config = uvicorn.Config(
        app,
        host=endpoints[0][0],
        port=endpoints[0][1],
        log_level="info",
        timeout_graceful_shutdown=3,
    )
    config.configure_logging()
    sockets = bind_listen_sockets(endpoints)
    uv_logger = logging.getLogger("uvicorn.error")
    for (ep_host, _), sock in zip(endpoints, sockets):
        bound_port = sock.getsockname()[1]
        display_host = f"[{ep_host}]" if ":" in ep_host else ep_host
        uv_logger.info("Uvicorn running on http://%s:%d (Press CTRL+C to quit)", display_host, bound_port)
    server = uvicorn.Server(config)
    try:
        server.run(sockets=sockets)
    finally:
        for sock in sockets:
            try:
                sock.close()
            except OSError:
                pass


if __name__ == "__main__":
    main()
