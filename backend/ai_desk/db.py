"""SQLite WAL persistence layer for AI Desk (wikis, settings, Q&A threads, inbox, Phase 2/3 tables)."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from .config import (
    DEFAULT_CURATOR_PREFS,
    DEFAULT_FILING_PREFS,
    DEFAULT_GEMINI_DOCK_URL,
    DEFAULT_MAGPIE_BASE_URL,
    DEFAULT_MINERU_SERVICE_URL,
    DEFAULT_PI_AGENT_CONFIG,
    FILING_CATEGORIES,
    FILING_SCAN_MODES,
    LLM_PROTOCOLS,
    LLM_REASONING_EFFORTS,
    LLM_TASK_SLOTS,
    PI_API_STYLES,
    PI_PROVIDER_ENV_KEYS,
    PI_THINKING_OPTIONS,
    WEB_RESEARCH_PROTOCOLS,
    Settings,
    default_wiki_profiles,
    filter_supported_options,
)
from .migrations import apply_schema_migrations

WIKI_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def mask_secret(secret: str) -> str:
    s = (secret or "").strip()
    if not s:
        return ""
    if len(s) <= 8:
        return "•" * len(s)
    return f"{s[:4]}{'•' * 6}{s[-4:]}"


def _clean_str_list(val: Any) -> list[str]:
    if not isinstance(val, list):
        return []
    out: list[str] = []
    for item in val:
        s = str(item or "").strip()
        if s and s not in out:
            out.append(s)
    return out


SCHEMA_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS wiki_profiles (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    root_path TEXT NOT NULL,
    entry_page TEXT NOT NULL DEFAULT 'index.md',
    schema_page TEXT NOT NULL DEFAULT 'SCHEMA.md',
    agents_page TEXT NOT NULL DEFAULT '',
    log_page TEXT NOT NULL DEFAULT 'log.md',
    pinned_pages_json TEXT NOT NULL DEFAULT '[]',
    include_top_json TEXT NOT NULL DEFAULT '[]',
    linked_wiki_ids_json TEXT NOT NULL DEFAULT '[]',
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings_kv (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS qa_threads (
    id TEXT PRIMARY KEY,
    scope_type TEXT NOT NULL,
    scope_id TEXT NOT NULL,
    page_path TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    backend_id TEXT NOT NULL DEFAULT '',
    t3_thread_id TEXT,
    t3_thread_link TEXT,
    gd_conv_id TEXT,
    curated_message_count INTEGER NOT NULL DEFAULT 0,
    curated_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_qa_threads_scope
ON qa_threads(scope_type, scope_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS qa_messages (
    id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL REFERENCES qa_threads(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL DEFAULT '',
    quote TEXT NOT NULL DEFAULT '',
    page_path TEXT NOT NULL DEFAULT '',
    citations_json TEXT NOT NULL DEFAULT '[]',
    model_label TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'done',
    mode TEXT NOT NULL DEFAULT 'qa',
    meta_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_qa_messages_thread
ON qa_messages(thread_id, created_at ASC);

CREATE TABLE IF NOT EXISTS inbox_documents (
    doc_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    format TEXT NOT NULL,
    source_key TEXT UNIQUE,
    source_hint TEXT,
    thread_id TEXT,
    thread_link TEXT,
    question_count INTEGER NOT NULL DEFAULT 0,
    pinned INTEGER NOT NULL DEFAULT 0,
    byte_size INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    last_opened_at REAL NOT NULL,
    last_asked_at REAL,
    backend TEXT NOT NULL DEFAULT 't3',
    backend_meta TEXT,
    review_status TEXT NOT NULL DEFAULT 'pending',
    ingested_wiki_id TEXT NOT NULL DEFAULT '',
    ingested_run_id TEXT NOT NULL DEFAULT '',
    ingested_paths_json TEXT NOT NULL DEFAULT '[]',
    ingested_at REAL,
    ingest_meta_json TEXT
);

CREATE INDEX IF NOT EXISTS idx_inbox_recency
ON inbox_documents(pinned DESC, last_opened_at DESC, updated_at DESC);

-- Phase 2 reserved table: compliant auto writeback runs + diff/lint report + git rollback
CREATE TABLE IF NOT EXISTS writeback_runs (
    id TEXT PRIMARY KEY,
    wiki_id TEXT NOT NULL,
    thread_id TEXT NOT NULL DEFAULT '',
    message_id TEXT NOT NULL DEFAULT '',
    intent TEXT NOT NULL DEFAULT 'auto',
    title TEXT NOT NULL DEFAULT '',
    commit_before TEXT NOT NULL DEFAULT '',
    commit_after TEXT NOT NULL DEFAULT '',
    revert_commit TEXT NOT NULL DEFAULT '',
    target_paths_json TEXT NOT NULL DEFAULT '[]',
    draft_json TEXT NOT NULL DEFAULT '{}',
    diff_summary TEXT NOT NULL DEFAULT '',
    lint_report_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'pending',
    error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_writeback_runs_wiki
ON writeback_runs(wiki_id, created_at DESC);

-- Phase 3 reserved table: sliding-window pre-pass & on-demand AI filing annotations
CREATE TABLE IF NOT EXISTS filing_annotations (
    id TEXT PRIMARY KEY,
    wiki_id TEXT NOT NULL,
    entity_path TEXT NOT NULL DEFAULT '',
    filing_path TEXT NOT NULL,
    page_number INTEGER NOT NULL DEFAULT 1,
    quote TEXT NOT NULL DEFAULT '',
    locator_json TEXT NOT NULL DEFAULT '{}',
    reason TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT 'evidence',
    echoes_wiki_paths_json TEXT NOT NULL DEFAULT '[]',
    source_mode TEXT NOT NULL DEFAULT 'pre_pass',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_filing_ann_lookup
ON filing_annotations(wiki_id, filing_path, page_number);

CREATE TABLE IF NOT EXISTS filing_page_scans (
    wiki_id TEXT NOT NULL,
    entity_path TEXT NOT NULL DEFAULT '',
    filing_path TEXT NOT NULL,
    page_number INTEGER NOT NULL,
    source_mode TEXT NOT NULL DEFAULT 'pre_pass',
    model_label TEXT NOT NULL DEFAULT '',
    annotation_count INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'ok',
    error_msg TEXT NOT NULL DEFAULT '',
    scanned_at TEXT NOT NULL,
    PRIMARY KEY (wiki_id, entity_path, filing_path, page_number)
);

CREATE TABLE IF NOT EXISTS research_runs (
    id TEXT PRIMARY KEY,
    symbol TEXT NOT NULL,
    canonical_code TEXT NOT NULL DEFAULT '',
    company_name TEXT NOT NULL DEFAULT '',
    period TEXT NOT NULL DEFAULT '',
    user_prompt TEXT NOT NULL DEFAULT '',
    intent_kind TEXT NOT NULL DEFAULT 'broad',
    steps_json TEXT NOT NULL DEFAULT '[]',
    engine TEXT NOT NULL DEFAULT 'pi',
    status TEXT NOT NULL DEFAULT 'running',
    current_step TEXT NOT NULL DEFAULT '',
    gd_job_id TEXT NOT NULL DEFAULT '',
    pi_session_id TEXT NOT NULL DEFAULT '',
    work_dir TEXT NOT NULL DEFAULT '',
    archive_dir TEXT NOT NULL DEFAULT '',
    l0_summary_json TEXT NOT NULL DEFAULT '{}',
    batch_id TEXT NOT NULL DEFAULT '',
    topology TEXT NOT NULL DEFAULT 'risk_first_gate',
    risk_gate_json TEXT NOT NULL DEFAULT '{}',
    human_decision_json TEXT NOT NULL DEFAULT '{}',
    timing_json TEXT NOT NULL DEFAULT '{}',
    error TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    finished_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_research_runs_updated
ON research_runs(updated_at DESC);

CREATE TABLE IF NOT EXISTS research_batches (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL DEFAULT '',
    scope TEXT NOT NULL DEFAULT 'custom',
    rings_json TEXT NOT NULL DEFAULT '[]',
    engine TEXT NOT NULL DEFAULT 'pi_fastpath',
    topology TEXT NOT NULL DEFAULT 'risk_first_gate',
    concurrency INTEGER NOT NULL DEFAULT 3,
    status TEXT NOT NULL DEFAULT 'running',
    total_count INTEGER NOT NULL DEFAULT 0,
    done_count INTEGER NOT NULL DEFAULT 0,
    waiting_count INTEGER NOT NULL DEFAULT 0,
    error_count INTEGER NOT NULL DEFAULT 0,
    run_ids_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    finished_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_research_batches_updated
ON research_batches(updated_at DESC);

CREATE TABLE IF NOT EXISTS research_steps (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES research_runs(id) ON DELETE CASCADE,
    step_key TEXT NOT NULL,
    label TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    report_path TEXT NOT NULL DEFAULT '',
    l0_passed INTEGER,
    l0_report_json TEXT NOT NULL DEFAULT '{}',
    log_tail TEXT NOT NULL DEFAULT '',
    started_at TEXT,
    finished_at TEXT,
    UNIQUE(run_id, step_key)
);

CREATE INDEX IF NOT EXISTS idx_research_steps_run
ON research_steps(run_id);

CREATE TABLE IF NOT EXISTS curation_runs (
    id TEXT PRIMARY KEY,
    trigger TEXT NOT NULL DEFAULT 'manual',
    mode TEXT NOT NULL DEFAULT 'inbox_review',
    scanned_threads INTEGER NOT NULL DEFAULT 0,
    extracted_count INTEGER NOT NULL DEFAULT 0,
    items_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'done',
    error TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    finished_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_curation_runs_created
ON curation_runs(created_at DESC);

CREATE TABLE IF NOT EXISTS tracked_companies (
    canonical_code TEXT PRIMARY KEY,
    symbol TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    market TEXT NOT NULL DEFAULT '',
    currency TEXT NOT NULL DEFAULT '',
    tier TEXT NOT NULL DEFAULT '观察',
    tracking_enabled INTEGER NOT NULL DEFAULT 1,
    watch_policy TEXT NOT NULL DEFAULT 'auto',
    alias_codes_json TEXT NOT NULL DEFAULT '[]',
    added_at TEXT NOT NULL DEFAULT '',
    frozen_since TEXT NOT NULL DEFAULT '',
    next_report_date TEXT NOT NULL DEFAULT '',
    next_period TEXT NOT NULL DEFAULT '',
    last_analyzed_period TEXT NOT NULL DEFAULT '',
    last_analyzed_at TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'manual',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tracked_companies_tier
ON tracked_companies(tracking_enabled, tier, updated_at DESC);

CREATE TABLE IF NOT EXISTS tracking_items (
    id TEXT PRIMARY KEY,
    canonical_code TEXT NOT NULL,
    company TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL,
    trigger_type TEXT NOT NULL,
    due TEXT,
    falsifier TEXT,
    status TEXT NOT NULL DEFAULT 'open',
    resolved_note TEXT,
    resolved_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tracking_items_status_code
ON tracking_items(status, canonical_code, due);

CREATE TABLE IF NOT EXISTS tracking_assumptions (
    id TEXT PRIMARY KEY,
    canonical_code TEXT NOT NULL,
    company TEXT NOT NULL,
    hypothesis TEXT NOT NULL,
    verify TEXT NOT NULL DEFAULT '',
    falsifier TEXT NOT NULL DEFAULT '',
    type TEXT NOT NULL DEFAULT '事件型',
    status TEXT NOT NULL DEFAULT 'healthy',
    next_check TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tracking_assumptions_code
ON tracking_assumptions(canonical_code, status);

CREATE TABLE IF NOT EXISTS tracking_price_lines (
    canonical_code TEXT PRIMARY KEY,
    company TEXT NOT NULL,
    ticker TEXT NOT NULL,
    source_report TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 1,
    lines_json TEXT NOT NULL DEFAULT '[]',
    last_checked TEXT NOT NULL DEFAULT '',
    last_price REAL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS vic_item_states (
    idea_id TEXT PRIMARY KEY,
    user_priority TEXT NOT NULL DEFAULT '',
    ignored INTEGER NOT NULL DEFAULT 0,
    note TEXT NOT NULL DEFAULT '',
    ai_verdict TEXT NOT NULL DEFAULT '',
    ai_priority TEXT NOT NULL DEFAULT '',
    ai_company_cn TEXT NOT NULL DEFAULT '',
    ai_one_liner TEXT NOT NULL DEFAULT '',
    ai_reason TEXT NOT NULL DEFAULT '',
    ai_why_author TEXT NOT NULL DEFAULT '',
    ai_top_l1_to_verify TEXT NOT NULL DEFAULT '',
    ai_market TEXT NOT NULL DEFAULT '',
    ai_exchange TEXT NOT NULL DEFAULT '',
    ai_workup_symbol TEXT NOT NULL DEFAULT '',
    ai_five_q_json TEXT NOT NULL DEFAULT '{}',
    ai_screened_at TEXT NOT NULL DEFAULT '',
    ai_model TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS primary_watch_watermarks (
    canonical_code TEXT NOT NULL,
    source_layer TEXT NOT NULL,
    last_event_date TEXT NOT NULL DEFAULT '',
    last_checked_at TEXT NOT NULL DEFAULT '',
    last_status TEXT NOT NULL DEFAULT 'ok',
    last_error TEXT NOT NULL DEFAULT '',
    consecutive_failures INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (canonical_code, source_layer)
);

CREATE TABLE IF NOT EXISTS primary_watch_seen (
    id TEXT PRIMARY KEY,
    canonical_code TEXT NOT NULL,
    source_layer TEXT NOT NULL,
    url_hash TEXT NOT NULL DEFAULT '',
    title_hash TEXT NOT NULL DEFAULT '',
    published_at TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    event_type TEXT NOT NULL DEFAULT '',
    inbox_doc_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_pw_seen_url
ON primary_watch_seen(canonical_code, url_hash);

CREATE INDEX IF NOT EXISTS idx_pw_seen_title
ON primary_watch_seen(canonical_code, title_hash);
"""


class DeskStore:
    """Thread-safe SQLite WAL store for wiki profiles, AI settings, Q&A history, and Phase 2/3 tables."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._lock = threading.RLock()
        self._init_db()
        self.apply_extensions_to_settings()

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        con = sqlite3.connect(str(self.settings.db_path), timeout=15.0, check_same_thread=False)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        try:
            yield con
            con.commit()
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

    def _init_db(self) -> None:
        with self._lock, self._conn() as conn:
            conn.executescript(SCHEMA_SQL)
            apply_schema_migrations(conn, utc_now_iso())
            seeded = conn.execute(
                "SELECT value_json FROM settings_kv WHERE key = 'wikis_seeded'"
            ).fetchone()
            if not seeded:
                defaults = default_wiki_profiles()
                now = utc_now_iso()
                for idx, item in enumerate(defaults):
                    wid = str(item.get("id") or f"wiki-{idx + 1}").strip()
                    if not WIKI_ID_RE.match(wid):
                        continue
                    root_path = str(Path(str(item.get("root_path") or "")).expanduser().resolve())
                    linked_init = [
                        x for x in _clean_str_list(item.get("linked_wiki_ids")) if x != wid
                    ]
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO wiki_profiles (
                            id, name, root_path, entry_page, schema_page, agents_page, log_page,
                            pinned_pages_json, include_top_json, linked_wiki_ids_json,
                            sort_order, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            wid,
                            str(item.get("name") or wid).strip(),
                            root_path,
                            str(item.get("entry_page") or "index.md").strip(),
                            str(item.get("schema_page") or "SCHEMA.md").strip(),
                            str(item.get("agents_page") or "").strip(),
                            str(item.get("log_page") or "log.md").strip(),
                            json.dumps(_clean_str_list(item.get("pinned_pages")), ensure_ascii=False),
                            json.dumps(_clean_str_list(item.get("include_top")), ensure_ascii=False),
                            json.dumps(linked_init, ensure_ascii=False),
                            int(item.get("sort_order", idx)),
                            now,
                            now,
                        ),
                    )
                conn.execute(
                    "INSERT OR REPLACE INTO settings_kv (key, value_json, updated_at) VALUES (?, ?, ?)",
                    ("wikis_seeded", "true", now),
                )

    # ---------- Wiki Profiles ----------

    @staticmethod
    def _serialize_wiki(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        r = dict(row)
        root_str = str(r["root_path"])
        root_p = Path(root_str)
        exists = root_p.is_dir()
        has_zg = exists and (root_p / ".zvec-grep").is_dir()
        raw_linked = _clean_str_list(json.loads(r.get("linked_wiki_ids_json") or "[]"))
        linked_ids = [x for x in raw_linked if x != r["id"]]
        return {
            "id": r["id"],
            "name": r["name"],
            "root_path": root_str,
            "entry_page": r["entry_page"],
            "schema_page": r["schema_page"],
            "agents_page": r["agents_page"],
            "log_page": r["log_page"],
            "pinned_pages": json.loads(r["pinned_pages_json"] or "[]"),
            "include_top": json.loads(r["include_top_json"] or "[]"),
            "linked_wiki_ids": linked_ids,
            "sort_order": int(r["sort_order"] or 0),
            "exists": exists,
            "has_zg_index": has_zg,
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        }

    def list_wikis(self) -> list[dict[str, Any]]:
        with self._lock, self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM wiki_profiles ORDER BY sort_order ASC, created_at ASC"
            ).fetchall()
        return [self._serialize_wiki(r) for r in rows]

    def get_wiki(self, wiki_id: str) -> dict[str, Any] | None:
        wid = (wiki_id or "").strip()
        if not wid:
            return None
        with self._lock, self._conn() as conn:
            row = conn.execute("SELECT * FROM wiki_profiles WHERE id = ?", (wid,)).fetchone()
        return self._serialize_wiki(row) if row else None

    def upsert_wiki(
        self,
        *,
        wiki_id: str | None = None,
        name: str,
        root_path: str,
        entry_page: str = "index.md",
        schema_page: str = "SCHEMA.md",
        agents_page: str = "",
        log_page: str = "log.md",
        pinned_pages: list[str] | None = None,
        include_top: list[str] | None = None,
        linked_wiki_ids: list[str] | None = None,
        sort_order: int | None = None,
    ) -> dict[str, Any]:
        clean_name = (name or "").strip()
        if not clean_name:
            raise ValueError("Wiki 名称不能为空")
        raw_root = (root_path or "").strip()
        if not raw_root:
            raise ValueError("Wiki 本地目录不能为空")
        resolved_root = Path(raw_root).expanduser().resolve()
        if not resolved_root.is_dir():
            raise ValueError(f"目录不存在：{resolved_root}")

        if wiki_id:
            wid = wiki_id.strip()
            if not WIKI_ID_RE.match(wid):
                raise ValueError("Wiki ID 仅允许字母、数字、下划线和连字符")
        else:
            slug = re.sub(r"[^A-Za-z0-9_-]+", "-", resolved_root.name).strip("-_")
            wid = (slug or f"wiki-{uuid.uuid4().hex[:6]}")[:48]
            if not WIKI_ID_RE.match(wid):
                wid = f"wiki-{uuid.uuid4().hex[:6]}"

        now = utc_now_iso()
        pins = _clean_str_list(pinned_pages) if pinned_pages is not None else [entry_page or "index.md", schema_page or "SCHEMA.md"]
        tops = _clean_str_list(include_top) if include_top is not None else []

        with self._lock, self._conn() as conn:
            existing = conn.execute("SELECT * FROM wiki_profiles WHERE id = ?", (wid,)).fetchone()
            if existing is None and wiki_id is None:
                # Ensure unique auto-generated id
                base = wid
                n = 2
                while conn.execute("SELECT 1 FROM wiki_profiles WHERE id = ?", (wid,)).fetchone():
                    wid = f"{base[:40]}-{n}"
                    n += 1
            eff_order = (
                int(sort_order)
                if sort_order is not None
                else (
                    int(existing["sort_order"])
                    if existing
                    else int(conn.execute("SELECT COUNT(*) FROM wiki_profiles").fetchone()[0])
                )
            )
            if linked_wiki_ids is not None:
                linked_json = json.dumps(
                    [x for x in _clean_str_list(linked_wiki_ids) if x != wid],
                    ensure_ascii=False,
                )
            elif existing is not None:
                linked_json = str(existing["linked_wiki_ids_json"] or "[]")
            else:
                linked_json = "[]"
            if existing:
                conn.execute(
                    """
                    UPDATE wiki_profiles
                    SET name = ?, root_path = ?, entry_page = ?, schema_page = ?,
                        agents_page = ?, log_page = ?, pinned_pages_json = ?,
                        include_top_json = ?, linked_wiki_ids_json = ?,
                        sort_order = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        clean_name,
                        str(resolved_root),
                        (entry_page or "index.md").strip(),
                        (schema_page or "").strip(),
                        (agents_page or "").strip(),
                        (log_page or "").strip(),
                        json.dumps(pins, ensure_ascii=False),
                        json.dumps(tops, ensure_ascii=False),
                        linked_json,
                        eff_order,
                        now,
                        wid,
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO wiki_profiles (
                        id, name, root_path, entry_page, schema_page, agents_page, log_page,
                        pinned_pages_json, include_top_json, linked_wiki_ids_json,
                        sort_order, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        wid,
                        clean_name,
                        str(resolved_root),
                        (entry_page or "index.md").strip(),
                        (schema_page or "").strip(),
                        (agents_page or "").strip(),
                        (log_page or "").strip(),
                        json.dumps(pins, ensure_ascii=False),
                        json.dumps(tops, ensure_ascii=False),
                        linked_json,
                        eff_order,
                        now,
                        now,
                    ),
                )
            row = conn.execute("SELECT * FROM wiki_profiles WHERE id = ?", (wid,)).fetchone()
        return self._serialize_wiki(row)

    def delete_wiki(self, wiki_id: str) -> bool:
        """Unregister a Wiki profile without touching any file on disk."""
        wid = (wiki_id or "").strip()
        now = utc_now_iso()
        with self._lock, self._conn() as conn:
            cur = conn.execute("DELETE FROM wiki_profiles WHERE id = ?", (wid,))
            deleted = cur.rowcount > 0
            if deleted:
                rows = conn.execute(
                    "SELECT id, linked_wiki_ids_json FROM wiki_profiles"
                ).fetchall()
                for row in rows:
                    cur_links = _clean_str_list(json.loads(row["linked_wiki_ids_json"] or "[]"))
                    if wid in cur_links:
                        cleaned = [x for x in cur_links if x != wid and x != row["id"]]
                        conn.execute(
                            "UPDATE wiki_profiles SET linked_wiki_ids_json = ?, updated_at = ? WHERE id = ?",
                            (json.dumps(cleaned, ensure_ascii=False), now, row["id"]),
                        )
            return deleted

    # ---------- Settings & LLM Config ----------

    def get_setting(self, key: str, default: Any = None) -> Any:
        with self._lock, self._conn() as conn:
            row = conn.execute("SELECT value_json FROM settings_kv WHERE key = ?", (key,)).fetchone()
            if not row:
                return default
            return json.loads(row["value_json"])

    def set_setting(self, key: str, value: Any) -> None:
        now = utc_now_iso()
        with self._lock, self._conn() as conn:
            conn.execute(
                """
                INSERT INTO settings_kv (key, value_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at = excluded.updated_at
                """,
                (key, json.dumps(value, ensure_ascii=False), now),
            )

    def _normalize_profile_record(
        self,
        raw: dict[str, Any],
        idx: int,
        *,
        strict: bool = False,
    ) -> dict[str, Any]:
        pid = str(raw.get("id") or f"prof-{idx + 1}").strip() or f"prof-{idx + 1}"
        protocol = str(raw.get("protocol") or "openai_compatible").strip()
        if protocol not in LLM_PROTOCOLS:
            if strict:
                raise ValueError(f"不支持的后端协议：{protocol}")
            protocol = "openai_compatible"
        name = str(raw.get("name") or pid).strip() or pid
        model = str(raw.get("model") or "").strip()
        template_id = str(raw.get("template_id") or ("pi" if protocol == "pi" else ("t3" if protocol == "t3" else ""))).strip()
        if protocol == "pi":
            provider = str(raw.get("provider") or self.settings.pi_provider).strip()
            pi_model = model or self.settings.pi_model
            raw_think = str(raw.get("reasoning_effort") if raw.get("reasoning_effort") is not None else self.settings.pi_thinking).strip().lower()
            if raw_think not in PI_THINKING_OPTIONS:
                raw_think = self.settings.pi_thinking
            return {
                "id": pid,
                "name": name,
                "protocol": "pi",
                "template_id": template_id or "pi",
                "provider": provider,
                "model": pi_model,
                "base_url": str(raw.get("base_url") or "").strip().rstrip("/"),
                "api_key": str(raw.get("api_key") or "").strip(),
                "requires_api_key": False,
                "reasoning_effort": raw_think,
                "t3_options": {},
            }
        if protocol == "t3":
            provider = str(raw.get("provider") or self.settings.t3_provider).strip()
            t3_model = model or self.settings.t3_model
            raw_opts = raw.get("t3_options") if isinstance(raw.get("t3_options"), dict) else {}
            t3_options = filter_supported_options(
                self.settings.t3_model_catalog, provider, t3_model, raw_opts
            )
            return {
                "id": pid,
                "name": name,
                "protocol": "t3",
                "template_id": template_id or "t3",
                "provider": provider,
                "model": t3_model,
                "base_url": "",
                "api_key": "",
                "requires_api_key": False,
                "reasoning_effort": "",
                "t3_options": t3_options,
            }
        if protocol == "gemini_dock":
            return {
                "id": pid,
                "name": name,
                "protocol": "gemini_dock",
                "template_id": template_id or "gemini_dock",
                "provider": "gemini_dock",
                "model": model or "gemini-app-current",
                "base_url": str(raw.get("base_url") or "").strip().rstrip("/"),
                "api_key": "",
                "requires_api_key": False,
                "reasoning_effort": "",
                "t3_options": {},
            }
        base_url = str(raw.get("base_url") or "").strip().rstrip("/")
        api_key = str(raw.get("api_key") or "").strip()
        requires_api_key = bool(
            raw.get("requires_api_key", protocol in ("anthropic", "gemini", "openai_compatible"))
        )
        raw_effort = str(raw.get("reasoning_effort") or "").strip().lower()
        if raw_effort not in LLM_REASONING_EFFORTS:
            raw_effort = ""
        reasoning_effort = raw_effort if protocol == "openai_compatible" else ""
        return {
            "id": pid,
            "name": name,
            "protocol": protocol,
            "template_id": template_id,
            "provider": "",
            "model": model,
            "base_url": base_url,
            "api_key": api_key,
            "requires_api_key": requires_api_key,
            "reasoning_effort": reasoning_effort,
            "t3_options": {},
        }

    def _sanitize_pi_agent_config(self, raw: dict[str, Any] | None) -> dict[str, Any]:
        base = dict(DEFAULT_PI_AGENT_CONFIG)
        base["provider"] = self.settings.pi_provider or base["provider"]
        base["model"] = self.settings.pi_model or base["model"]
        base["thinking"] = self.settings.pi_thinking or base["thinking"]
        base["api_key"] = (self.settings.pi_api_key or "").strip()
        base["base_url"] = (self.settings.pi_base_url or "").strip().rstrip("/")
        base["api_style"] = (self.settings.pi_api_style or base["api_style"]).strip()
        base["fallback_provider"] = self.settings.pi_fallback_provider or base["fallback_provider"]
        base["fallback_model"] = self.settings.pi_fallback_model or base["fallback_model"]
        base["heartbeat_timeout_sec"] = int(max(30, min(900, round(float(self.settings.pi_heartbeat_timeout_sec or 180)))))
        if not isinstance(raw, dict):
            base["skills"] = list(base["skills"])
            return base
        for key in ("provider", "model", "fallback_provider", "fallback_model"):
            val = raw.get(key)
            if isinstance(val, str) and val.strip():
                base[key] = val.strip()
        if "api_key" in raw and isinstance(raw.get("api_key"), str):
            base["api_key"] = raw["api_key"].strip()
        if "base_url" in raw and isinstance(raw.get("base_url"), str):
            base["base_url"] = raw["base_url"].strip().rstrip("/")
        style = str(raw.get("api_style") or base["api_style"]).strip()
        base["api_style"] = style if style in PI_API_STYLES else str(DEFAULT_PI_AGENT_CONFIG["api_style"])
        think = str(raw.get("thinking") if raw.get("thinking") is not None else base["thinking"]).strip().lower()
        base["thinking"] = think if think in PI_THINKING_OPTIONS else str(base["thinking"])
        if isinstance(raw.get("auto_fallback"), bool):
            base["auto_fallback"] = raw["auto_fallback"]
        if isinstance(raw.get("read_only_tools_for_qa"), bool):
            base["read_only_tools_for_qa"] = raw["read_only_tools_for_qa"]
        if isinstance(raw.get("heartbeat_timeout_sec"), (int, float)):
            base["heartbeat_timeout_sec"] = max(30, min(900, int(raw["heartbeat_timeout_sec"])))
        raw_skills = raw.get("skills")
        if isinstance(raw_skills, list):
            cleaned_skills: list[str] = []
            for item in raw_skills:
                s = str(item or "").strip()
                if s and s not in cleaned_skills and re.fullmatch(r"[A-Za-z0-9._-]+", s):
                    cleaned_skills.append(s)
            base["skills"] = cleaned_skills
        else:
            base["skills"] = list(base["skills"])
        return base

    def get_pi_agent_config(self) -> dict[str, Any]:
        saved = self.get_setting("pi_agent_config", {})
        return self._sanitize_pi_agent_config(saved if isinstance(saved, dict) else {})

    def save_pi_agent_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        current = self.get_pi_agent_config()
        merged = dict(current)
        if isinstance(patch, dict):
            clean_patch = dict(patch)
            clear_key = bool(clean_patch.pop("clear_api_key", False))
            incoming_key = clean_patch.pop("api_key", None)
            clean_patch.pop("has_api_key", None)
            clean_patch.pop("api_key_masked", None)
            merged.update(clean_patch)
            if clear_key:
                merged["api_key"] = ""
            elif isinstance(incoming_key, str) and incoming_key.strip():
                merged["api_key"] = incoming_key.strip()
        sanitized = self._sanitize_pi_agent_config(merged)
        self.set_setting("pi_agent_config", sanitized)

        # Keep builtin-pi backend profile synchronized with pi_agent_config
        saved_ai = self.get_setting("ai_config", None)
        if isinstance(saved_ai, dict) and isinstance(saved_ai.get("llm_profiles"), list):
            changed = False
            for prof in saved_ai["llm_profiles"]:
                if isinstance(prof, dict) and (prof.get("id") == "builtin-pi" or prof.get("protocol") == "pi"):
                    prof["provider"] = sanitized["provider"]
                    prof["model"] = sanitized["model"]
                    prof["reasoning_effort"] = sanitized["thinking"]
                    prof["base_url"] = sanitized["base_url"]
                    prof["api_key"] = sanitized["api_key"]
                    changed = True
                    break
            if changed:
                self.set_setting("ai_config", saved_ai)
        if str(sanitized.get("api_key") or "").strip() or str(sanitized.get("base_url") or "").strip():
            self.mark_onboarding_completed(True)
        return sanitized

    def get_runtime_ai_config(self) -> dict[str, Any]:
        saved = self.get_setting("ai_config", {}) or {}
        pi_cfg = self.get_pi_agent_config()
        legacy_ai_mode = (saved.get("ai_mode") or self.settings.ai_mode or "pi").strip()
        if legacy_ai_mode not in ("pi", "t3", "gemini_direct"):
            legacy_ai_mode = "pi"
        legacy_gem_key = (saved.get("gemini_api_key") or self.settings.gemini_api_key or "").strip()
        legacy_gem_model = (saved.get("gemini_model") or self.settings.gemini_model).strip()
        legacy_gem_base = (saved.get("gemini_base_url") or self.settings.gemini_base_url).strip().rstrip("/")
        legacy_t3_prov = (saved.get("t3_provider") or self.settings.t3_provider).strip()
        legacy_t3_model = (saved.get("t3_model") or self.settings.t3_model).strip()
        legacy_t3_opts = saved.get("t3_options") if isinstance(saved.get("t3_options"), dict) else {}

        raw_profiles = saved.get("llm_profiles")
        if isinstance(raw_profiles, list) and len(raw_profiles) > 0:
            # One-time seamless migration: replace legacy builtin-t3 with dedicated builtin-pi
            if (
                not saved.get("pi_migrated")
                and any(isinstance(p, dict) and p.get("id") == "builtin-t3" for p in raw_profiles)
                and not any(isinstance(p, dict) and p.get("id") == "builtin-pi" for p in raw_profiles)
            ):
                migrated_list: list[dict[str, Any]] = []
                for p in raw_profiles:
                    if isinstance(p, dict) and p.get("id") == "builtin-t3":
                        migrated_list.append(
                            self._normalize_profile_record(
                                {
                                    "id": "builtin-pi",
                                    "name": "专属 Pi Agent（本机隔离）",
                                    "protocol": "pi",
                                    "template_id": "pi",
                                    "provider": pi_cfg["provider"],
                                    "model": pi_cfg["model"],
                                    "reasoning_effort": pi_cfg["thinking"],
                                    "requires_api_key": False,
                                },
                                len(migrated_list),
                            )
                        )
                    elif isinstance(p, dict):
                        migrated_list.append(p)
                saved["llm_profiles"] = migrated_list
                if saved.get("default_profile_id") == "builtin-t3":
                    saved["default_profile_id"] = "builtin-pi"
                raw_tr = saved.get("task_routes")
                if isinstance(raw_tr, dict):
                    for sk, sv in list(raw_tr.items()):
                        if sv == "builtin-t3":
                            raw_tr[sk] = "builtin-pi"
                if saved.get("ai_mode") == "t3":
                    saved["ai_mode"] = "pi"
                saved["pi_migrated"] = True
                raw_profiles = migrated_list
                self.set_setting("ai_config", saved)

            profiles = [
                self._normalize_profile_record(p, i)
                for i, p in enumerate(raw_profiles)
                if isinstance(p, dict)
            ]
        else:
            profiles = []

        if not profiles:
            defaults_raw: list[dict[str, Any]] = [
                {
                    "id": "builtin-pi",
                    "name": "专属 Pi Agent（隔离运行环境）",
                    "protocol": "pi",
                    "template_id": "pi",
                    "provider": pi_cfg["provider"],
                    "model": pi_cfg["model"],
                    "base_url": pi_cfg.get("base_url", ""),
                    "api_key": pi_cfg.get("api_key", ""),
                    "reasoning_effort": pi_cfg["thinking"],
                    "requires_api_key": False,
                },
            ]
            if self.settings.gemini_dock_enabled:
                defaults_raw.append(
                    {
                        "id": "builtin-gemini-dock",
                        "name": "GeminiDock（本机 Gemini.app）",
                        "protocol": "gemini_dock",
                        "template_id": "gemini_dock",
                        "model": "gemini-app-current",
                        "base_url": "",
                        "requires_api_key": False,
                    }
                )
            if self.settings.magpie_enabled:
                defaults_raw.append(
                    {
                        "id": "builtin-magpie",
                        "name": "Magpie 极速（本机免Key）",
                        "protocol": "openai_compatible",
                        "template_id": "magpie",
                        "base_url": self.settings.magpie_base_url,
                        "model": "group/routine",
                        "api_key": "",
                        "requires_api_key": False,
                        "reasoning_effort": "none",
                    }
                )
                defaults_raw.append(
                    {
                        "id": "builtin-magpie-flash",
                        "name": "Magpie 极速划线（hy4-flash·免Key）",
                        "protocol": "openai_compatible",
                        "template_id": "magpie",
                        "base_url": self.settings.magpie_base_url,
                        "model": "tokenhub/hy4-flash",
                        "api_key": "",
                        "requires_api_key": False,
                        "reasoning_effort": "none",
                    }
                )
            defaults_raw.append(
                {
                    "id": "builtin-gemini",
                    "name": "Gemini API 直连",
                    "protocol": "gemini",
                    "template_id": "gemini",
                    "base_url": legacy_gem_base,
                    "model": legacy_gem_model,
                    "api_key": legacy_gem_key,
                    "requires_api_key": True,
                }
            )
            profiles = [self._normalize_profile_record(item, idx) for idx, item in enumerate(defaults_raw)]
            default_profile_id = "builtin-gemini" if legacy_ai_mode == "gemini_direct" else "builtin-pi"
        else:
            valid_ids = {p["id"] for p in profiles}
            cand_default = str(saved.get("default_profile_id") or "").strip()
            default_profile_id = cand_default if cand_default in valid_ids else profiles[0]["id"]

        valid_ids = {p["id"] for p in profiles}
        has_saved_routes = isinstance(saved.get("task_routes"), dict)
        raw_routes = saved.get("task_routes") if has_saved_routes else {}
        task_routes: dict[str, str | None] = {}
        for slot in LLM_TASK_SLOTS:
            val = raw_routes.get(slot)
            val_str = str(val).strip() if isinstance(val, str) and val.strip() else None
            task_routes[slot] = val_str if (val_str and val_str in valid_ids) else None
        if not has_saved_routes and "builtin-magpie-flash" in valid_ids:
            task_routes["annotate"] = "builtin-magpie-flash"
        if "overview" not in raw_routes:
            if "builtin-magpie-flash" in valid_ids:
                task_routes["overview"] = "builtin-magpie-flash"
            elif "builtin-magpie" in valid_ids:
                task_routes["overview"] = "builtin-magpie"
        if "research" not in raw_routes:
            if "builtin-gemini-dock" in valid_ids:
                task_routes["research"] = "builtin-gemini-dock"
            else:
                first_web = next(
                    (p["id"] for p in profiles if p.get("protocol") in WEB_RESEARCH_PROTOCOLS),
                    None,
                )
                task_routes["research"] = first_web

        by_id = {p["id"]: p for p in profiles}
        def_prof = by_id[default_profile_id]
        t3_prof = def_prof if def_prof["protocol"] == "t3" else next((p for p in profiles if p["protocol"] == "t3"), None)
        gem_prof = def_prof if def_prof["protocol"] == "gemini" else next((p for p in profiles if p["protocol"] == "gemini"), None)

        ai_mode_out = "pi" if def_prof["protocol"] == "pi" else ("t3" if def_prof["protocol"] == "t3" else "gemini_direct")
        return {
            "ai_mode": ai_mode_out,
            "gemini_api_key": (gem_prof["api_key"] if gem_prof else legacy_gem_key),
            "gemini_model": (gem_prof["model"] if gem_prof and gem_prof["model"] else legacy_gem_model),
            "gemini_base_url": (gem_prof["base_url"] if gem_prof and gem_prof["base_url"] else legacy_gem_base),
            "t3_provider": (t3_prof["provider"] if t3_prof else legacy_t3_prov),
            "t3_model": (t3_prof["model"] if t3_prof else legacy_t3_model),
            "t3_options": (t3_prof["t3_options"] if t3_prof else legacy_t3_opts),
            "pi_provider": pi_cfg["provider"],
            "pi_model": pi_cfg["model"],
            "pi_thinking": pi_cfg["thinking"],
            "llm_profiles": profiles,
            "default_profile_id": default_profile_id,
            "task_routes": task_routes,
        }

    def resolve_llm_profile(self, task: str = "qa", profile_id_override: str | None = None) -> dict[str, Any]:
        ai = self.get_runtime_ai_config()
        profiles = ai["llm_profiles"]
        by_id = {p["id"]: p for p in profiles}
        override_id = (profile_id_override or "").strip()
        if override_id and override_id in by_id:
            target_id = override_id
        else:
            target_id = ai["task_routes"].get(task) or ai["default_profile_id"]
        prof = dict(by_id.get(target_id) or by_id.get(ai["default_profile_id"]) or profiles[0])
        if prof["protocol"] == "t3":
            prov = prof.get("provider") or self.settings.t3_provider
            mod = prof.get("model") or self.settings.t3_model
            prof["provider"] = prov
            prof["model"] = mod
            prof["t3_options"] = filter_supported_options(
                self.settings.t3_model_catalog, prov, mod, prof.get("t3_options")
            )
        return prof

    def get_profile_by_id(self, profile_id: str) -> dict[str, Any] | None:
        pid = (profile_id or "").strip()
        if not pid:
            return None
        for prof in self.get_runtime_ai_config()["llm_profiles"]:
            if prof["id"] == pid:
                return dict(prof)
        return None

    def save_llm_config(
        self,
        *,
        profiles: list[dict[str, Any]] | None = None,
        default_profile_id: str | None = None,
        task_routes: dict[str, str | None] | None = None,
    ) -> dict[str, Any]:
        current = self.get_runtime_ai_config()
        existing_by_id = {p["id"]: p for p in current["llm_profiles"]}

        source_profiles = profiles if profiles is not None else current["llm_profiles"]
        if not isinstance(source_profiles, list) or len(source_profiles) == 0:
            raise ValueError("至少需要保留 1 个后端配置档案")

        normalized: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for idx, raw in enumerate(source_profiles):
            if not isinstance(raw, dict):
                raise ValueError("后端配置格式错误")
            pid = str(raw.get("id") or f"prof-{idx + 1}").strip() or f"prof-{idx + 1}"
            if pid in seen_ids:
                raise ValueError(f"配置 ID 重复：{pid}")
            seen_ids.add(pid)
            merged_raw = dict(raw)
            clear_key = bool(raw.get("clear_api_key"))
            incoming_key = raw.get("api_key")
            protocol = str(raw.get("protocol") or "openai_compatible").strip()
            if protocol in ("t3", "gemini_dock") or clear_key:
                merged_raw["api_key"] = ""
            elif isinstance(incoming_key, str) and incoming_key.strip():
                merged_raw["api_key"] = incoming_key.strip()
            else:
                merged_raw["api_key"] = existing_by_id.get(pid, {}).get("api_key", "")
            normalized.append(self._normalize_profile_record(merged_raw, idx, strict=True))

        cand_default = (
            str(default_profile_id).strip()
            if default_profile_id is not None
            else current["default_profile_id"]
        )
        final_default = cand_default if cand_default in seen_ids else normalized[0]["id"]

        merged_routes = dict(current["task_routes"])
        if task_routes is not None:
            for slot in LLM_TASK_SLOTS:
                if slot in task_routes:
                    val = task_routes[slot]
                    merged_routes[slot] = str(val).strip() if isinstance(val, str) and val.strip() else None
        final_routes: dict[str, str | None] = {
            slot: (
                merged_routes.get(slot)
                if merged_routes.get(slot) and merged_routes.get(slot) in seen_ids
                else None
            )
            for slot in LLM_TASK_SLOTS
        }

        def_prof = next(p for p in normalized if p["id"] == final_default)
        pi_prof = next((p for p in normalized if p["id"] == "builtin-pi"), None) or next(
            (p for p in normalized if p["protocol"] == "pi"), None
        )
        t3_prof = def_prof if def_prof["protocol"] == "t3" else next((p for p in normalized if p["protocol"] == "t3"), None)
        gem_prof = def_prof if def_prof["protocol"] == "gemini" else next((p for p in normalized if p["protocol"] == "gemini"), None)

        saved = self.get_setting("ai_config", {}) or {}
        saved["llm_profiles"] = normalized
        saved["default_profile_id"] = final_default
        saved["task_routes"] = final_routes
        saved["ai_mode"] = "pi" if def_prof["protocol"] == "pi" else ("t3" if def_prof["protocol"] == "t3" else "gemini_direct")
        saved["pi_migrated"] = True
        if t3_prof:
            saved["t3_provider"] = t3_prof["provider"]
            saved["t3_model"] = t3_prof["model"]
            saved["t3_options"] = t3_prof["t3_options"]
        if gem_prof:
            saved["gemini_api_key"] = gem_prof["api_key"]
            saved["gemini_model"] = gem_prof["model"]
            saved["gemini_base_url"] = gem_prof["base_url"]
        self.set_setting("ai_config", saved)
        if pi_prof:
            cur_pi = self.get_pi_agent_config()
            cur_pi["provider"] = pi_prof["provider"] or cur_pi["provider"]
            cur_pi["model"] = pi_prof["model"] or cur_pi["model"]
            cur_pi["thinking"] = pi_prof.get("reasoning_effort") or cur_pi["thinking"]
            if pi_prof.get("base_url") is not None:
                cur_pi["base_url"] = pi_prof.get("base_url", "")
            if pi_prof.get("api_key") is not None:
                cur_pi["api_key"] = pi_prof.get("api_key", "")
            self.set_setting("pi_agent_config", cur_pi)
        if any(
            str(p.get("api_key") or "").strip()
            or (p.get("protocol") == "openai_compatible" and not p.get("requires_api_key", True) and str(p.get("base_url") or "").strip())
            or p.get("protocol") == "gemini_dock"
            for p in normalized
        ):
            self.mark_onboarding_completed(True)
        return self.get_runtime_ai_config()

    def save_reader_prefs(self, prefs: dict[str, Any]) -> dict[str, Any]:
        current = self.get_setting(
            "reader_prefs",
            {
                "theme": "warm",
                "font_size": 17,
                "font_family": "sans",
                "line_height": 1.8,
            },
        )
        merged = dict(current)
        if prefs.get("theme") in ("warm", "clean", "dark"):
            merged["theme"] = prefs["theme"]
        if isinstance(prefs.get("font_size"), (int, float)):
            merged["font_size"] = max(14, min(22, int(prefs["font_size"])))
        if prefs.get("font_family") in ("sans", "serif"):
            merged["font_family"] = prefs["font_family"]
        if isinstance(prefs.get("line_height"), (int, float)):
            merged["line_height"] = max(1.5, min(2.2, round(float(prefs["line_height"]), 2)))
        self.set_setting("reader_prefs", merged)
        return merged

    @staticmethod
    def _sanitize_filing_prefs(raw: dict[str, Any] | None) -> dict[str, Any]:
        base = dict(DEFAULT_FILING_PREFS)
        if not isinstance(raw, dict):
            return base
        mode = str(raw.get("scan_mode") or base["scan_mode"]).strip()
        base["scan_mode"] = mode if mode in FILING_SCAN_MODES else DEFAULT_FILING_PREFS["scan_mode"]
        if isinstance(raw.get("auto_prepass"), bool):
            base["auto_prepass"] = raw["auto_prepass"]
        if isinstance(raw.get("lookahead_pages"), (int, float)):
            base["lookahead_pages"] = max(1, min(15, int(raw["lookahead_pages"])))
        if isinstance(raw.get("include_core_sections"), bool):
            base["include_core_sections"] = raw["include_core_sections"]
        if isinstance(raw.get("concurrency"), (int, float)):
            base["concurrency"] = max(1, min(8, int(raw["concurrency"])))
        if isinstance(raw.get("max_annotations_per_page"), (int, float)):
            base["max_annotations_per_page"] = max(1, min(6, int(raw["max_annotations_per_page"])))
        if isinstance(raw.get("min_page_chars"), (int, float)):
            base["min_page_chars"] = max(20, min(500, int(raw["min_page_chars"])))
        raw_cats = raw.get("default_categories")
        if isinstance(raw_cats, list):
            cleaned_cats: list[str] = []
            for item in raw_cats:
                c = str(item or "").strip()
                if c in FILING_CATEGORIES and c not in cleaned_cats:
                    cleaned_cats.append(c)
            base["default_categories"] = cleaned_cats or list(DEFAULT_FILING_PREFS["default_categories"])
        return base

    def get_filing_prefs(self) -> dict[str, Any]:
        saved = self.get_setting("filing_prefs", {})
        return self._sanitize_filing_prefs(saved if isinstance(saved, dict) else {})

    def save_filing_prefs(self, prefs: dict[str, Any]) -> dict[str, Any]:
        merged = dict(self.get_filing_prefs())
        if isinstance(prefs, dict):
            merged.update(prefs)
        sanitized = self._sanitize_filing_prefs(merged)
        self.set_setting("filing_prefs", sanitized)
        return sanitized

    def get_public_settings(self) -> dict[str, Any]:
        ai = self.get_runtime_ai_config()
        prefs = self.get_setting(
            "reader_prefs",
            {
                "theme": "warm",
                "font_size": 17,
                "font_family": "sans",
                "line_height": 1.8,
            },
        )
        public_profiles = [
            {
                "id": p["id"],
                "name": p["name"],
                "protocol": p["protocol"],
                "template_id": p["template_id"],
                "provider": p["provider"],
                "model": p["model"],
                "base_url": p["base_url"],
                "has_api_key": bool(p["api_key"]),
                "api_key_masked": mask_secret(p["api_key"]),
                "requires_api_key": p["requires_api_key"],
                "reasoning_effort": p.get("reasoning_effort", ""),
                "t3_options": p["t3_options"],
            }
            for p in ai["llm_profiles"]
        ]
        qa_prof = self.resolve_llm_profile("qa")
        active_qa_needs_key = bool(
            qa_prof["protocol"] not in ("pi", "t3", "gemini_dock")
            and qa_prof.get("requires_api_key", True)
            and not (qa_prof.get("api_key") or "").strip()
        )
        raw_pi_cfg = self.get_pi_agent_config()
        raw_pi_key = str(raw_pi_cfg.get("api_key") or "").strip()
        public_pi_cfg = {k: v for k, v in raw_pi_cfg.items() if k != "api_key"}
        public_pi_cfg["has_api_key"] = bool(raw_pi_key)
        public_pi_cfg["api_key_masked"] = mask_secret(raw_pi_key)
        return {
            "ai_mode": ai["ai_mode"],
            "has_gemini_api_key": bool(ai["gemini_api_key"]),
            "gemini_api_key_masked": mask_secret(ai["gemini_api_key"]),
            "gemini_model": ai["gemini_model"],
            "gemini_base_url": ai["gemini_base_url"],
            "t3_provider": ai["t3_provider"],
            "t3_model": ai["t3_model"],
            "t3_options": ai["t3_options"],
            "pi_provider": ai["pi_provider"],
            "pi_model": ai["pi_model"],
            "pi_thinking": ai["pi_thinking"],
            "pi_agent_config": public_pi_cfg,
            "extensions": self.get_extensions_config(),
            "needs_onboarding": self.compute_needs_onboarding(),
            "capabilities": {
                "gemini_dock_enabled": bool(self.settings.gemini_dock_enabled),
                "magpie_enabled": bool(self.settings.magpie_enabled),
                "mineru_enabled": bool(self.settings.mineru_service_url),
            },
            "llm_profiles": public_profiles,
            "default_profile_id": ai["default_profile_id"],
            "task_routes": ai["task_routes"],
            "active_qa_profile_needs_key": active_qa_needs_key,
            "reader_prefs": prefs,
            "filing_prefs": self.get_filing_prefs(),
        }

    # ---------- Q&A Threads & Messages ----------

    @staticmethod
    def _serialize_thread(row: sqlite3.Row | dict[str, Any], message_count: int | None = None) -> dict[str, Any]:
        r = dict(row)
        out = {
            "id": r["id"],
            "scope_type": r["scope_type"],
            "scope_id": r["scope_id"],
            "page_path": r["page_path"] or "",
            "title": r["title"],
            "backend_id": r["backend_id"] or "",
            "t3_thread_id": r["t3_thread_id"],
            "t3_thread_link": r["t3_thread_link"],
            "gd_conv_id": r.get("gd_conv_id"),
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        }
        if message_count is not None:
            out["message_count"] = message_count
        return out

    @staticmethod
    def _serialize_message(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        r = dict(row)
        try:
            citations = json.loads(r["citations_json"] or "[]")
        except json.JSONDecodeError:
            citations = []
        try:
            meta = json.loads(r.get("meta_json") or "{}")
        except json.JSONDecodeError:
            meta = {}
        return {
            "id": r["id"],
            "thread_id": r["thread_id"],
            "role": r["role"],
            "content": r["content"],
            "quote": r["quote"] or "",
            "page_path": r["page_path"] or "",
            "citations": citations if isinstance(citations, list) else [],
            "model_label": r["model_label"] or "",
            "status": r["status"] or "done",
            "mode": r.get("mode") or "qa",
            "meta": meta if isinstance(meta, dict) else {},
            "created_at": r["created_at"],
        }

    def list_qa_threads(
        self,
        *,
        scope_type: str = "wiki",
        scope_id: str = "",
        page_path: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        eff_limit = max(1, min(int(limit), 200))
        params: list[Any] = [scope_type, scope_id]
        extra = ""
        if page_path is not None and page_path.strip():
            extra = " AND t.page_path = ?"
            params.append(page_path.strip())
        params.append(eff_limit)
        with self._lock, self._conn() as conn:
            rows = conn.execute(
                f"""
                SELECT t.*, COUNT(m.id) AS msg_count
                FROM qa_threads t
                LEFT JOIN qa_messages m ON m.thread_id = t.id
                WHERE t.scope_type = ? AND t.scope_id = ? {extra}
                GROUP BY t.id
                ORDER BY t.updated_at DESC
                LIMIT ?
                """,
                params,
            ).fetchall()
        return [self._serialize_thread(r, int(r["msg_count"] or 0)) for r in rows]

    def get_qa_thread(self, thread_id: str) -> dict[str, Any] | None:
        tid = (thread_id or "").strip()
        if not tid:
            return None
        with self._lock, self._conn() as conn:
            row = conn.execute("SELECT * FROM qa_threads WHERE id = ?", (tid,)).fetchone()
            if not row:
                return None
            msgs = conn.execute(
                "SELECT * FROM qa_messages WHERE thread_id = ? ORDER BY created_at ASC, rowid ASC",
                (tid,),
            ).fetchall()
        data = self._serialize_thread(row, len(msgs))
        data["messages"] = [self._serialize_message(m) for m in msgs]
        return data

    def create_qa_thread(
        self,
        *,
        scope_type: str,
        scope_id: str,
        page_path: str = "",
        title: str = "新对话",
        backend_id: str = "",
    ) -> dict[str, Any]:
        tid = uuid.uuid4().hex[:16]
        now = utc_now_iso()
        clean_title = (title or "新对话").strip()[:120] or "新对话"
        with self._lock, self._conn() as conn:
            conn.execute(
                """
                INSERT INTO qa_threads (
                    id, scope_type, scope_id, page_path, title, backend_id,
                    t3_thread_id, t3_thread_link, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?)
                """,
                (tid, scope_type, scope_id, (page_path or "").strip(), clean_title, backend_id, now, now),
            )
            row = conn.execute("SELECT * FROM qa_threads WHERE id = ?", (tid,)).fetchone()
        return self._serialize_thread(row, 0)

    def update_qa_thread(
        self,
        thread_id: str,
        *,
        title: str | None = None,
        t3_thread_id: str | None = None,
        t3_thread_link: str | None = None,
        gd_conv_id: str | None = None,
        backend_id: str | None = None,
    ) -> None:
        now = utc_now_iso()
        updates = ["updated_at = ?"]
        params: list[Any] = [now]
        if title is not None and title.strip():
            updates.append("title = ?")
            params.append(title.strip()[:120])
        if t3_thread_id is not None:
            updates.append("t3_thread_id = ?")
            params.append(t3_thread_id.strip() or None)
        if t3_thread_link is not None:
            updates.append("t3_thread_link = ?")
            params.append(t3_thread_link.strip() or None)
        if gd_conv_id is not None:
            updates.append("gd_conv_id = ?")
            params.append(gd_conv_id.strip() or None)
        if backend_id is not None:
            updates.append("backend_id = ?")
            params.append(backend_id.strip())
        params.append(thread_id)
        with self._lock, self._conn() as conn:
            conn.execute(f"UPDATE qa_threads SET {', '.join(updates)} WHERE id = ?", params)

    def append_qa_message(
        self,
        *,
        thread_id: str,
        role: str,
        content: str,
        quote: str = "",
        page_path: str = "",
        citations: list[dict[str, Any]] | None = None,
        model_label: str = "",
        status: str = "done",
        mode: str = "qa",
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        mid = uuid.uuid4().hex[:16]
        now = utc_now_iso()
        cit_json = json.dumps(citations or [], ensure_ascii=False)
        meta_json = json.dumps(meta or {}, ensure_ascii=False)
        eff_mode = (mode or "qa").strip() or "qa"
        with self._lock, self._conn() as conn:
            conn.execute(
                """
                INSERT INTO qa_messages (
                    id, thread_id, role, content, quote, page_path,
                    citations_json, model_label, status, mode, meta_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    mid,
                    thread_id,
                    role,
                    content,
                    (quote or "").strip(),
                    (page_path or "").strip(),
                    cit_json,
                    (model_label or "").strip(),
                    status,
                    eff_mode,
                    meta_json,
                    now,
                ),
            )
            conn.execute("UPDATE qa_threads SET updated_at = ? WHERE id = ?", (now, thread_id))
            row = conn.execute("SELECT * FROM qa_messages WHERE id = ?", (mid,)).fetchone()
        return self._serialize_message(row)

    def get_qa_message(self, message_id: str) -> dict[str, Any] | None:
        mid = (message_id or "").strip()
        if not mid:
            return None
        with self._lock, self._conn() as conn:
            row = conn.execute("SELECT * FROM qa_messages WHERE id = ?", (mid,)).fetchone()
        return self._serialize_message(row) if row else None

    def list_running_qa_messages(self, limit: int = 20) -> list[dict[str, Any]]:
        eff_limit = max(1, min(int(limit), 100))
        with self._lock, self._conn() as conn:
            rows = conn.execute(
                """
                SELECT m.*,
                       t.title AS thread_title,
                       t.scope_type AS scope_type,
                       t.scope_id AS scope_id,
                       t.page_path AS thread_page_path
                FROM qa_messages m
                JOIN qa_threads t ON t.id = m.thread_id
                WHERE m.role = 'assistant' AND m.status = 'running'
                ORDER BY m.created_at DESC
                LIMIT ?
                """,
                (eff_limit,),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            msg = self._serialize_message(row)
            r = dict(row)
            out.append(
                {
                    "message_id": msg["id"],
                    "thread_id": msg["thread_id"],
                    "thread_title": r.get("thread_title") or "",
                    "scope_type": r.get("scope_type") or "wiki",
                    "scope_id": r.get("scope_id") or "",
                    "page_path": msg["page_path"] or r.get("thread_page_path") or "",
                    "mode": msg["mode"],
                    "status": msg["status"],
                    "model_label": msg["model_label"],
                    "meta": msg["meta"],
                    "created_at": msg["created_at"],
                }
            )
        return out

    def update_qa_message(
        self,
        message_id: str,
        *,
        content: str | None = None,
        citations: list[dict[str, Any]] | None = None,
        model_label: str | None = None,
        status: str | None = None,
        mode: str | None = None,
        meta: dict[str, Any] | None = None,
        replace_meta: bool = False,
    ) -> dict[str, Any] | None:
        mid = (message_id or "").strip()
        if not mid:
            return None
        now = utc_now_iso()
        updates: list[str] = []
        params: list[Any] = []
        if content is not None:
            updates.append("content = ?")
            params.append(content)
        if citations is not None:
            updates.append("citations_json = ?")
            params.append(json.dumps(citations, ensure_ascii=False))
        if model_label is not None:
            updates.append("model_label = ?")
            params.append(model_label.strip())
        if status is not None:
            updates.append("status = ?")
            params.append(status)
        if mode is not None and mode.strip():
            updates.append("mode = ?")
            params.append(mode.strip())

        with self._lock, self._conn() as conn:
            if meta is not None:
                if replace_meta:
                    merged_meta = dict(meta)
                else:
                    existing_row = conn.execute(
                        "SELECT meta_json FROM qa_messages WHERE id = ?", (mid,)
                    ).fetchone()
                    existing_meta: dict[str, Any] = {}
                    if existing_row:
                        try:
                            parsed = json.loads(existing_row["meta_json"] or "{}")
                            if isinstance(parsed, dict):
                                existing_meta = parsed
                        except json.JSONDecodeError:
                            existing_meta = {}
                    merged_meta = {**existing_meta, **meta}
                updates.append("meta_json = ?")
                params.append(json.dumps(merged_meta, ensure_ascii=False))
            if not updates:
                row = conn.execute("SELECT * FROM qa_messages WHERE id = ?", (mid,)).fetchone()
                return self._serialize_message(row) if row else None
            params.append(mid)
            conn.execute(f"UPDATE qa_messages SET {', '.join(updates)} WHERE id = ?", params)
            row = conn.execute("SELECT * FROM qa_messages WHERE id = ?", (mid,)).fetchone()
            if row:
                conn.execute("UPDATE qa_threads SET updated_at = ? WHERE id = ?", (now, row["thread_id"]))
        return self._serialize_message(row) if row else None

    def delete_qa_thread(self, thread_id: str) -> bool:
        tid = (thread_id or "").strip()
        with self._lock, self._conn() as conn:
            cur = conn.execute("DELETE FROM qa_threads WHERE id = ?", (tid,))
            return cur.rowcount > 0

    # ---------- Phase 2: Writeback Runs ----------

    @staticmethod
    def _serialize_writeback_run(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        r = dict(row)
        try:
            target_paths = json.loads(r.get("target_paths_json") or "[]")
        except json.JSONDecodeError:
            target_paths = []
        try:
            lint_report = json.loads(r.get("lint_report_json") or "{}")
        except json.JSONDecodeError:
            lint_report = {}
        try:
            draft = json.loads(r.get("draft_json") or "{}")
        except json.JSONDecodeError:
            draft = {}
        return {
            "id": r["id"],
            "wiki_id": r["wiki_id"],
            "thread_id": r.get("thread_id") or "",
            "message_id": r.get("message_id") or "",
            "intent": r.get("intent") or "raw",
            "title": r.get("title") or "",
            "commit_before": r.get("commit_before") or "",
            "commit_after": r.get("commit_after") or "",
            "revert_commit": r.get("revert_commit") or "",
            "target_paths": target_paths if isinstance(target_paths, list) else [],
            "draft": draft if isinstance(draft, dict) else {},
            "diff_summary": r.get("diff_summary") or "",
            "lint_report": lint_report if isinstance(lint_report, dict) else {},
            "status": r.get("status") or "pending",
            "error": r.get("error"),
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        }

    def create_writeback_run(
        self,
        *,
        run_id: str | None = None,
        wiki_id: str,
        thread_id: str = "",
        message_id: str = "",
        intent: str = "raw",
        title: str = "",
        commit_before: str = "",
        commit_after: str = "",
        revert_commit: str = "",
        target_paths: list[str] | None = None,
        draft: dict[str, Any] | None = None,
        diff_summary: str = "",
        lint_report: dict[str, Any] | None = None,
        status: str = "pending",
        error: str | None = None,
    ) -> dict[str, Any]:
        rid = (run_id or uuid.uuid4().hex[:16]).strip()
        now = utc_now_iso()
        with self._lock, self._conn() as conn:
            conn.execute(
                """
                INSERT INTO writeback_runs (
                    id, wiki_id, thread_id, message_id, intent, title,
                    commit_before, commit_after, revert_commit,
                    target_paths_json, draft_json, diff_summary, lint_report_json,
                    status, error, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rid,
                    wiki_id,
                    (thread_id or "").strip(),
                    (message_id or "").strip(),
                    (intent or "raw").strip(),
                    (title or "").strip(),
                    (commit_before or "").strip(),
                    (commit_after or "").strip(),
                    (revert_commit or "").strip(),
                    json.dumps(target_paths or [], ensure_ascii=False),
                    json.dumps(draft or {}, ensure_ascii=False),
                    diff_summary or "",
                    json.dumps(lint_report or {}, ensure_ascii=False),
                    (status or "pending").strip(),
                    error,
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM writeback_runs WHERE id = ?", (rid,)).fetchone()
        return self._serialize_writeback_run(row)

    def update_writeback_run(
        self,
        run_id: str,
        *,
        commit_before: str | None = None,
        commit_after: str | None = None,
        revert_commit: str | None = None,
        target_paths: list[str] | None = None,
        diff_summary: str | None = None,
        lint_report: dict[str, Any] | None = None,
        status: str | None = None,
        error: str | None = None,
    ) -> dict[str, Any] | None:
        now = utc_now_iso()
        updates = ["updated_at = ?"]
        params: list[Any] = [now]
        if commit_before is not None:
            updates.append("commit_before = ?")
            params.append(commit_before.strip())
        if commit_after is not None:
            updates.append("commit_after = ?")
            params.append(commit_after.strip())
        if revert_commit is not None:
            updates.append("revert_commit = ?")
            params.append(revert_commit.strip())
        if target_paths is not None:
            updates.append("target_paths_json = ?")
            params.append(json.dumps(target_paths, ensure_ascii=False))
        if diff_summary is not None:
            updates.append("diff_summary = ?")
            params.append(diff_summary)
        if lint_report is not None:
            updates.append("lint_report_json = ?")
            params.append(json.dumps(lint_report, ensure_ascii=False))
        if status is not None:
            updates.append("status = ?")
            params.append(status.strip())
        if error is not None:
            updates.append("error = ?")
            params.append(error)
        params.append(run_id)
        with self._lock, self._conn() as conn:
            conn.execute(f"UPDATE writeback_runs SET {', '.join(updates)} WHERE id = ?", params)
            row = conn.execute("SELECT * FROM writeback_runs WHERE id = ?", (run_id,)).fetchone()
        return self._serialize_writeback_run(row) if row else None

    def get_writeback_run(self, run_id: str) -> dict[str, Any] | None:
        rid = (run_id or "").strip()
        if not rid:
            return None
        with self._lock, self._conn() as conn:
            row = conn.execute("SELECT * FROM writeback_runs WHERE id = ?", (rid,)).fetchone()
        return self._serialize_writeback_run(row) if row else None

    def list_writeback_runs(self, wiki_id: str | None = None, limit: int = 30) -> list[dict[str, Any]]:
        eff_limit = max(1, min(int(limit), 200))
        with self._lock, self._conn() as conn:
            if wiki_id and wiki_id.strip():
                rows = conn.execute(
                    "SELECT * FROM writeback_runs WHERE wiki_id = ? ORDER BY created_at DESC, rowid DESC LIMIT ?",
                    (wiki_id.strip(), eff_limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM writeback_runs ORDER BY created_at DESC, rowid DESC LIMIT ?",
                    (eff_limit,),
                ).fetchall()
        return [self._serialize_writeback_run(r) for r in rows]

    # ---------- Phase 3: Filing Annotations & Sliding-Window Scan Ledger ----------

    @staticmethod
    def _serialize_filing_annotation(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        r = dict(row)
        try:
            locator = json.loads(r.get("locator_json") or "{}")
        except json.JSONDecodeError:
            locator = {}
        try:
            echoes = json.loads(r.get("echoes_wiki_paths_json") or "[]")
        except json.JSONDecodeError:
            echoes = []
        return {
            "id": r["id"],
            "wiki_id": r["wiki_id"],
            "entity_path": r.get("entity_path") or "",
            "filing_path": r["filing_path"],
            "page_number": int(r["page_number"] or 1),
            "quote": r.get("quote") or "",
            "locator": locator if isinstance(locator, dict) else {},
            "reason": r.get("reason") or "",
            "category": r.get("category") or "corroborate",
            "echoes_wiki_paths": echoes if isinstance(echoes, list) else [],
            "source_mode": r.get("source_mode") or "pre_pass",
            "created_at": r["created_at"],
        }

    def list_filing_annotations(
        self,
        *,
        wiki_id: str,
        filing_path: str,
        entity_path: str | None = None,
        page_number: int | None = None,
    ) -> list[dict[str, Any]]:
        clauses = ["wiki_id = ?", "filing_path = ?"]
        params: list[Any] = [wiki_id.strip(), filing_path.strip()]
        if entity_path is not None and entity_path.strip():
            clauses.append("entity_path = ?")
            params.append(entity_path.strip())
        if page_number is not None:
            clauses.append("page_number = ?")
            params.append(int(page_number))
        with self._lock, self._conn() as conn:
            rows = conn.execute(
                f"SELECT * FROM filing_annotations WHERE {' AND '.join(clauses)} ORDER BY page_number ASC, created_at ASC, rowid ASC",
                params,
            ).fetchall()
        return [self._serialize_filing_annotation(r) for r in rows]

    def replace_page_filing_annotations(
        self,
        *,
        wiki_id: str,
        entity_path: str,
        filing_path: str,
        page_number: int,
        annotations: list[dict[str, Any]],
        source_mode: str,
    ) -> list[dict[str, Any]]:
        wid = wiki_id.strip()
        ep = (entity_path or "").strip()
        fp = filing_path.strip()
        pg = int(page_number)
        now = utc_now_iso()
        inserted_ids: list[str] = []
        with self._lock, self._conn() as conn:
            conn.execute(
                "DELETE FROM filing_annotations WHERE wiki_id = ? AND entity_path = ? AND filing_path = ? AND page_number = ?",
                (wid, ep, fp, pg),
            )
            for item in annotations:
                aid = str(item.get("id") or uuid.uuid4().hex[:16]).strip()
                inserted_ids.append(aid)
                conn.execute(
                    """
                    INSERT INTO filing_annotations (
                        id, wiki_id, entity_path, filing_path, page_number,
                        quote, locator_json, reason, category, echoes_wiki_paths_json,
                        source_mode, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        aid,
                        wid,
                        ep,
                        fp,
                        pg,
                        str(item.get("quote") or "").strip(),
                        json.dumps(item.get("locator") or {}, ensure_ascii=False),
                        str(item.get("reason") or "").strip(),
                        str(item.get("category") or "corroborate").strip(),
                        json.dumps(item.get("echoes_wiki_paths") or [], ensure_ascii=False),
                        str(item.get("source_mode") or source_mode).strip(),
                        now,
                    ),
                )
            if not inserted_ids:
                return []
            placeholders = ",".join("?" for _ in inserted_ids)
            rows = conn.execute(
                f"SELECT * FROM filing_annotations WHERE id IN ({placeholders}) ORDER BY rowid ASC",
                inserted_ids,
            ).fetchall()
        return [self._serialize_filing_annotation(r) for r in rows]

    def delete_filing_annotation(self, ann_id: str) -> bool:
        aid = (ann_id or "").strip()
        with self._lock, self._conn() as conn:
            cur = conn.execute("DELETE FROM filing_annotations WHERE id = ?", (aid,))
            return cur.rowcount > 0

    def get_scanned_filing_pages(
        self,
        *,
        wiki_id: str,
        entity_path: str,
        filing_path: str,
    ) -> list[int]:
        with self._lock, self._conn() as conn:
            rows = conn.execute(
                """
                SELECT page_number FROM filing_page_scans
                WHERE wiki_id = ? AND entity_path = ? AND filing_path = ? AND status != 'error'
                ORDER BY page_number ASC
                """,
                (wiki_id.strip(), (entity_path or "").strip(), filing_path.strip()),
            ).fetchall()
        return [int(r["page_number"]) for r in rows]

    def list_filing_page_scans(
        self,
        *,
        wiki_id: str,
        entity_path: str,
        filing_path: str,
    ) -> list[dict[str, Any]]:
        with self._lock, self._conn() as conn:
            rows = conn.execute(
                """
                SELECT page_number, source_mode, model_label, annotation_count, status, error_msg, scanned_at
                FROM filing_page_scans
                WHERE wiki_id = ? AND entity_path = ? AND filing_path = ?
                ORDER BY page_number ASC
                """,
                (wiki_id.strip(), (entity_path or "").strip(), filing_path.strip()),
            ).fetchall()
        return [
            {
                "page_number": int(r["page_number"]),
                "source_mode": r["source_mode"] or "pre_pass",
                "model_label": r["model_label"] or "",
                "annotation_count": int(r["annotation_count"] or 0),
                "status": r["status"] or ("ok" if int(r["annotation_count"] or 0) > 0 else "empty"),
                "error_msg": r["error_msg"] or "",
                "scanned_at": r["scanned_at"] or "",
            }
            for r in rows
        ]

    def record_filing_page_scan(
        self,
        *,
        wiki_id: str,
        entity_path: str,
        filing_path: str,
        page_number: int,
        source_mode: str,
        model_label: str = "",
        annotation_count: int = 0,
        status: str | None = None,
        error_msg: str = "",
    ) -> None:
        now = utc_now_iso()
        eff_status = (status or ("ok" if int(annotation_count) > 0 else "empty")).strip()
        with self._lock, self._conn() as conn:
            conn.execute(
                """
                INSERT INTO filing_page_scans (
                    wiki_id, entity_path, filing_path, page_number,
                    source_mode, model_label, annotation_count, status, error_msg, scanned_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(wiki_id, entity_path, filing_path, page_number) DO UPDATE SET
                    source_mode = excluded.source_mode,
                    model_label = excluded.model_label,
                    annotation_count = excluded.annotation_count,
                    status = excluded.status,
                    error_msg = excluded.error_msg,
                    scanned_at = excluded.scanned_at
                """,
                (
                    wiki_id.strip(),
                    (entity_path or "").strip(),
                    filing_path.strip(),
                    int(page_number),
                    (source_mode or "pre_pass").strip(),
                    (model_label or "").strip(),
                    int(annotation_count),
                    eff_status,
                    (error_msg or "")[:500],
                    now,
                ),
            )

    # ---------- Research Runs & Steps (M2) ----------

    @staticmethod
    def _serialize_research_step(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        raw_l0 = row["l0_passed"]
        l0_val: bool | None = None if raw_l0 is None else bool(int(raw_l0))
        try:
            l0_report = json.loads(row["l0_report_json"] or "{}")
            if not isinstance(l0_report, dict):
                l0_report = {}
        except (TypeError, json.JSONDecodeError):
            l0_report = {}
        return {
            "id": row["id"],
            "run_id": row["run_id"],
            "step_key": row["step_key"],
            "label": row["label"] or row["step_key"],
            "status": row["status"] or "pending",
            "report_path": row["report_path"] or "",
            "l0_passed": l0_val,
            "l0_report": l0_report,
            "log_tail": row["log_tail"] or "",
            "started_at": row["started_at"],
            "finished_at": row["finished_at"],
        }

    @staticmethod
    def _serialize_research_run(
        row: sqlite3.Row | dict[str, Any],
        step_records: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        try:
            steps = json.loads(row["steps_json"] or "[]")
            if not isinstance(steps, list):
                steps = []
        except (TypeError, json.JSONDecodeError):
            steps = []
        try:
            l0_summary = json.loads(row["l0_summary_json"] or "{}")
            if not isinstance(l0_summary, dict):
                l0_summary = {}
        except (TypeError, json.JSONDecodeError):
            l0_summary = {}
        keys = set(row.keys()) if hasattr(row, "keys") else set()
        def _json_dict(col: str) -> dict[str, Any]:
            if col not in keys:
                return {}
            try:
                val = json.loads(row[col] or "{}")
                return val if isinstance(val, dict) else {}
            except (TypeError, json.JSONDecodeError):
                return {}
        out = {
            "id": row["id"],
            "symbol": row["symbol"],
            "canonical_code": row["canonical_code"] or "",
            "company_name": row["company_name"] or row["symbol"],
            "period": row["period"] or "",
            "user_prompt": row["user_prompt"] or "",
            "intent_kind": row["intent_kind"] or "broad",
            "steps": [str(s) for s in steps],
            "engine": row["engine"] or "pi",
            "status": row["status"] or "running",
            "current_step": row["current_step"] or "",
            "gd_job_id": row["gd_job_id"] or "",
            "pi_session_id": row["pi_session_id"] or "",
            "work_dir": row["work_dir"] or "",
            "archive_dir": row["archive_dir"] or "",
            "l0_summary": l0_summary,
            "l0_passed": l0_summary.get("all_passed"),
            "batch_id": str(row["batch_id"] or "") if "batch_id" in keys else "",
            "topology": str(row["topology"] or "risk_first_gate") if "topology" in keys else "risk_first_gate",
            "risk_gate": _json_dict("risk_gate_json"),
            "human_decision": _json_dict("human_decision_json"),
            "timing": _json_dict("timing_json"),
            "error": row["error"] or "",
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "finished_at": row["finished_at"],
        }
        if step_records is not None:
            out["step_records"] = step_records
        return out

    def create_research_run(
        self,
        *,
        run_id: str | None = None,
        symbol: str,
        canonical_code: str = "",
        company_name: str = "",
        period: str = "",
        user_prompt: str = "",
        intent_kind: str = "broad",
        steps: list[str] | None = None,
        engine: str = "pi",
        status: str = "running",
        work_dir: str = "",
        pi_session_id: str = "",
        batch_id: str = "",
        topology: str = "risk_first_gate",
    ) -> dict[str, Any]:
        rid = run_id or f"run-{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()
        clean_steps = [str(s).strip() for s in (steps or []) if str(s).strip()]
        with self._lock, self._conn() as conn:
            conn.execute(
                """
                INSERT INTO research_runs (
                    id, symbol, canonical_code, company_name, period, user_prompt,
                    intent_kind, steps_json, engine, status, current_step,
                    gd_job_id, pi_session_id, work_dir, archive_dir, l0_summary_json,
                    batch_id, topology, risk_gate_json, human_decision_json, timing_json,
                    error, created_at, updated_at, finished_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', '', ?, ?, '', '{}', ?, ?, '{}', '{}', '{}', '', ?, ?, NULL)
                """,
                (
                    rid,
                    symbol.strip(),
                    (canonical_code or "").strip(),
                    (company_name or symbol).strip(),
                    (period or "").strip(),
                    (user_prompt or "").strip(),
                    (intent_kind or "broad").strip(),
                    json.dumps(clean_steps, ensure_ascii=False),
                    (engine or "pi").strip(),
                    (status or "running").strip(),
                    (pi_session_id or "").strip(),
                    (work_dir or "").strip(),
                    (batch_id or "").strip(),
                    (topology or "risk_first_gate").strip(),
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM research_runs WHERE id = ?", (rid,)).fetchone()
        return self._serialize_research_run(row, [])

    def update_research_run(self, run_id: str, **fields: Any) -> dict[str, Any] | None:
        allowed_map = {
            "status": "status",
            "current_step": "current_step",
            "engine": "engine",
            "gd_job_id": "gd_job_id",
            "pi_session_id": "pi_session_id",
            "work_dir": "work_dir",
            "archive_dir": "archive_dir",
            "error": "error",
            "finished_at": "finished_at",
            "period": "period",
            "company_name": "company_name",
            "batch_id": "batch_id",
            "topology": "topology",
        }
        sets: list[str] = ["updated_at = ?"]
        params: list[Any] = [utc_now_iso()]
        for key, col in allowed_map.items():
            if key in fields:
                sets.append(f"{col} = ?")
                val = fields[key]
                params.append(None if val is None and key == "finished_at" else str(val or ""))
        for jkey, jcol in (
            ("l0_summary", "l0_summary_json"),
            ("risk_gate", "risk_gate_json"),
            ("human_decision", "human_decision_json"),
            ("timing", "timing_json"),
        ):
            if jkey in fields:
                sets.append(f"{jcol} = ?")
                params.append(json.dumps(fields[jkey] or {}, ensure_ascii=False))
        if "steps" in fields and isinstance(fields["steps"], list):
            sets.append("steps_json = ?")
            params.append(json.dumps([str(s) for s in fields["steps"]], ensure_ascii=False))
        params.append(run_id)
        with self._lock, self._conn() as conn:
            cur = conn.execute(f"UPDATE research_runs SET {', '.join(sets)} WHERE id = ?", params)
            if cur.rowcount == 0:
                return None
        return self.get_research_run(run_id)

    def list_research_runs_by_batch(self, batch_id: str) -> list[dict[str, Any]]:
        with self._lock, self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM research_runs WHERE batch_id = ? ORDER BY created_at ASC",
                (str(batch_id or "").strip(),),
            ).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                srows = conn.execute(
                    "SELECT * FROM research_steps WHERE run_id = ? ORDER BY rowid ASC",
                    (r["id"],),
                ).fetchall()
                out.append(self._serialize_research_run(r, [self._serialize_research_step(sr) for sr in srows]))
        return out

    def list_research_runs_since(self, *, since_iso: str, limit: int = 500) -> list[dict[str, Any]]:
        with self._lock, self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM research_runs WHERE created_at >= ? ORDER BY created_at DESC LIMIT ?",
                (str(since_iso), max(1, min(int(limit), 2000))),
            ).fetchall()
        return [self._serialize_research_run(r, None) for r in rows]

    @staticmethod
    def _serialize_research_batch(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        try:
            rings = json.loads(row["rings_json"] or "[]")
            if not isinstance(rings, list):
                rings = []
        except (TypeError, json.JSONDecodeError):
            rings = []
        try:
            run_ids = json.loads(row["run_ids_json"] or "[]")
            if not isinstance(run_ids, list):
                run_ids = []
        except (TypeError, json.JSONDecodeError):
            run_ids = []
        return {
            "id": row["id"],
            "title": row["title"] or "",
            "scope": row["scope"] or "custom",
            "rings": [str(r) for r in rings],
            "engine": row["engine"] or "pi_fastpath",
            "topology": row["topology"] or "risk_first_gate",
            "concurrency": int(row["concurrency"] or 1),
            "status": row["status"] or "running",
            "total_count": int(row["total_count"] or 0),
            "done_count": int(row["done_count"] or 0),
            "waiting_count": int(row["waiting_count"] or 0),
            "error_count": int(row["error_count"] or 0),
            "run_ids": [str(x) for x in run_ids],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "finished_at": row["finished_at"],
        }

    def create_research_batch(
        self,
        *,
        batch_id: str | None = None,
        title: str = "",
        scope: str = "custom",
        rings: list[str] | None = None,
        engine: str = "pi_fastpath",
        topology: str = "risk_first_gate",
        concurrency: int = 3,
        total_count: int = 0,
        run_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        bid = batch_id or f"batch-{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()
        with self._lock, self._conn() as conn:
            conn.execute(
                """
                INSERT INTO research_batches (
                    id, title, scope, rings_json, engine, topology, concurrency,
                    status, total_count, done_count, waiting_count, error_count,
                    run_ids_json, created_at, updated_at, finished_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'running', ?, 0, 0, 0, ?, ?, ?, NULL)
                """,
                (
                    bid,
                    (title or "").strip(),
                    (scope or "custom").strip(),
                    json.dumps([str(r) for r in (rings or [])], ensure_ascii=False),
                    (engine or "pi_fastpath").strip(),
                    (topology or "risk_first_gate").strip(),
                    max(1, int(concurrency or 1)),
                    max(0, int(total_count or 0)),
                    json.dumps([str(x) for x in (run_ids or [])], ensure_ascii=False),
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM research_batches WHERE id = ?", (bid,)).fetchone()
        return self._serialize_research_batch(row)

    def update_research_batch(self, batch_id: str, **fields: Any) -> dict[str, Any] | None:
        sets: list[str] = ["updated_at = ?"]
        params: list[Any] = [utc_now_iso()]
        for key in ("title", "scope", "engine", "topology", "status", "finished_at"):
            if key in fields:
                sets.append(f"{key} = ?")
                val = fields[key]
                params.append(None if val is None and key == "finished_at" else str(val or ""))
        for key in ("concurrency", "total_count", "done_count", "waiting_count", "error_count"):
            if key in fields:
                sets.append(f"{key} = ?")
                params.append(int(fields[key] or 0))
        if "run_ids" in fields and isinstance(fields["run_ids"], list):
            sets.append("run_ids_json = ?")
            params.append(json.dumps([str(x) for x in fields["run_ids"]], ensure_ascii=False))
        params.append(batch_id)
        with self._lock, self._conn() as conn:
            cur = conn.execute(f"UPDATE research_batches SET {', '.join(sets)} WHERE id = ?", params)
            if cur.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM research_batches WHERE id = ?", (batch_id,)).fetchone()
        return self._serialize_research_batch(row) if row else None

    def get_research_batch(self, batch_id: str) -> dict[str, Any] | None:
        with self._lock, self._conn() as conn:
            row = conn.execute("SELECT * FROM research_batches WHERE id = ?", (batch_id,)).fetchone()
        return self._serialize_research_batch(row) if row else None

    def list_research_batches(self, *, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock, self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM research_batches ORDER BY updated_at DESC LIMIT ?",
                (max(1, min(int(limit), 100)),),
            ).fetchall()
        return [self._serialize_research_batch(r) for r in rows]

    def refresh_research_batch_counts(self, batch_id: str) -> dict[str, Any] | None:
        batch = self.get_research_batch(batch_id)
        if not batch:
            return None
        runs = self.list_research_runs_by_batch(batch_id)
        run_ids = [str(r["id"]) for r in runs]
        total = max(int(batch.get("total_count") or 0), len(runs))
        done_c = sum(1 for r in runs if str(r.get("status") or "") in ("done", "done_gated"))
        wait_c = sum(1 for r in runs if str(r.get("status") or "") == "waiting_human")
        err_c = sum(1 for r in runs if str(r.get("status") or "") == "error")
        cancel_c = sum(1 for r in runs if str(r.get("status") or "") == "cancelled")
        running_c = sum(1 for r in runs if str(r.get("status") or "") == "running")
        pending_not_created = max(0, total - len(runs))

        finished_at = batch.get("finished_at")
        if running_c > 0 or pending_not_created > 0:
            status = "running"
            finished_at = None
        elif wait_c > 0:
            status = "waiting_human"
            finished_at = None
        elif cancel_c == total and total > 0:
            status = "cancelled"
            finished_at = finished_at or utc_now_iso()
        elif err_c > 0:
            status = "partial_error"
            finished_at = finished_at or utc_now_iso()
        else:
            status = "done"
            finished_at = finished_at or utc_now_iso()
        return self.update_research_batch(
            batch_id,
            total_count=total,
            done_count=done_c,
            waiting_count=wait_c,
            error_count=err_c,
            run_ids=run_ids,
            status=status,
            finished_at=finished_at,
        )

    @staticmethod
    def default_research_fastpath_config() -> dict[str, Any]:
        return {
            "default_engine": "pi_fastpath",
            "topology": "risk_first_gate",
            "quota_policy": "balanced",
            "provider": "google-ai-ultra",
            "fallback_chain": [
                {
                    "id": "pi-ultra",
                    "engine": "pi_fastpath",
                    "provider": "google-ai-ultra",
                    "quota_pool": "pi_oauth",
                    "enabled": True,
                    "max_company_concurrency": 3,
                    "max_llm_concurrency": 6,
                    "circuit_breaker": {"fail_threshold": 3, "cooldown_sec": 900},
                },
                {
                    "id": "magpie-backup",
                    "engine": "pi_fastpath",
                    "provider": "magpie",
                    "quota_pool": "magpie",
                    "enabled": True,
                    "max_company_concurrency": 3,
                    "max_llm_concurrency": 6,
                    "circuit_breaker": {"fail_threshold": 3, "cooldown_sec": 600},
                },
                {
                    "id": "geminidock-floor",
                    "engine": "geminidock",
                    "provider": "gemini_dock",
                    "quota_pool": "geminidock_web",
                    "enabled": True,
                    "max_company_concurrency": 1,
                    "max_llm_concurrency": 2,
                    "circuit_breaker": {"fail_threshold": 2, "cooldown_sec": 300},
                },
            ],
            "ring_models": {
                "risk-scan": {"model": "gemini-4-hydrogen", "thinking": "medium", "timeout_sec": 120},
                "3r": {"model": "gemini-4-neon", "thinking": "medium", "timeout_sec": 180},
                "teardown": {"model": "gemini-4-neon", "thinking": "medium", "timeout_sec": 180},
            },
            "risk_gate_auto_pass_tiers": ["low", "medium"],
            "require_l0_for_gate_pass": True,
            "missed_core_blocks": True,
            "auto_reprepare_once": True,
            "company_concurrency": 3,
            "llm_concurrency": 6,
            "rate_limit_max_retries": 2,
            "max_autofix_retries": 1,
            "brief_max_bytes": 30720,
        }

    @classmethod
    def sanitize_research_fastpath_config(cls, raw: dict[str, Any] | None) -> dict[str, Any]:
        defaults = cls.default_research_fastpath_config()
        src = raw if isinstance(raw, dict) else {}
        out = json.loads(json.dumps(defaults))

        eng = str(src.get("default_engine") or defaults["default_engine"]).strip()
        if eng in ("pi_fastpath", "geminidock", "pi", "hybrid"):
            out["default_engine"] = eng
        topo = str(src.get("topology") or defaults["topology"]).strip()
        if topo in ("risk_first_gate", "a2_safe", "legacy_serial"):
            out["topology"] = topo
        qp = str(src.get("quota_policy") or defaults["quota_policy"]).strip()
        if qp in ("speed_first", "balanced", "quota_save"):
            out["quota_policy"] = qp
        if str(src.get("provider") or "").strip():
            out["provider"] = str(src["provider"]).strip()

        raw_chain = src.get("fallback_chain")
        if isinstance(raw_chain, list) and raw_chain:
            clean_chain: list[dict[str, Any]] = []
            for idx, node in enumerate(raw_chain):
                if not isinstance(node, dict):
                    continue
                n_eng = str(node.get("engine") or "pi_fastpath").strip()
                if n_eng not in ("pi_fastpath", "geminidock", "pi"):
                    n_eng = "pi_fastpath"
                n_prov = str(node.get("provider") or "").strip() or ("gemini_dock" if n_eng == "geminidock" else "google-ai-ultra")
                n_pool = str(node.get("quota_pool") or "").strip()
                if n_pool not in ("pi_oauth", "developer_credits_api", "geminidock_web", "magpie"):
                    if n_eng == "geminidock":
                        n_pool = "geminidock_web"
                    elif n_prov == "magpie":
                        n_pool = "magpie"
                    elif n_prov in ("google", "gemini"):
                        n_pool = "developer_credits_api"
                    else:
                        n_pool = "pi_oauth"
                cb = node.get("circuit_breaker") if isinstance(node.get("circuit_breaker"), dict) else {}
                max_co = 1 if n_eng == "geminidock" else max(1, min(int(node.get("max_company_concurrency") or 3), 10))
                max_llm = min(2, max(1, int(node.get("max_llm_concurrency") or 2))) if n_eng == "geminidock" else max(1, min(int(node.get("max_llm_concurrency") or 6), 20))
                clean_chain.append({
                    "id": str(node.get("id") or f"chan-{idx + 1}").strip(),
                    "engine": n_eng,
                    "provider": n_prov,
                    "quota_pool": n_pool,
                    "enabled": bool(node.get("enabled", True)),
                    "max_company_concurrency": max_co,
                    "max_llm_concurrency": max_llm,
                    "circuit_breaker": {
                        "fail_threshold": max(1, min(int(cb.get("fail_threshold") or 3), 20)),
                        "cooldown_sec": max(10, min(int(cb.get("cooldown_sec") or 600), 86400)),
                    },
                })
            if clean_chain:
                out["fallback_chain"] = clean_chain
        elif str(src.get("fallback_provider") or "").strip():
            # Backward-compat single fallback_provider -> fallback_chain
            fp = str(src["fallback_provider"]).strip()
            out["fallback_chain"] = [
                out["fallback_chain"][0],
                {
                    "id": f"compat-{fp}",
                    "engine": "geminidock" if fp == "gemini_dock" else "pi_fastpath",
                    "provider": fp,
                    "quota_pool": "geminidock_web" if fp == "gemini_dock" else ("magpie" if fp == "magpie" else "developer_credits_api"),
                    "enabled": True,
                    "max_company_concurrency": 1 if fp == "gemini_dock" else 3,
                    "max_llm_concurrency": 2 if fp == "gemini_dock" else 6,
                    "circuit_breaker": {"fail_threshold": 3, "cooldown_sec": 600},
                },
            ]

        raw_rm = src.get("ring_models")
        if isinstance(raw_rm, dict):
            for rk in ("risk-scan", "3r", "teardown"):
                if isinstance(raw_rm.get(rk), dict):
                    item = raw_rm[rk]
                    cur = out["ring_models"][rk]
                    if str(item.get("model") or "").strip():
                        cur["model"] = str(item["model"]).strip()
                    th = str(item.get("thinking") or cur["thinking"]).strip()
                    if th in ("", "off", "minimal", "low", "medium", "high", "xhigh", "max"):
                        cur["thinking"] = th
                    if item.get("timeout_sec") is not None:
                        cur["timeout_sec"] = max(30, min(int(item["timeout_sec"]), 1200))

        raw_tiers = src.get("risk_gate_auto_pass_tiers")
        if isinstance(raw_tiers, list):
            valid_tiers = {"low", "medium", "medium_high", "high", "exclude"}
            cleaned = [str(t).strip() for t in raw_tiers if str(t).strip() in valid_tiers]
            out["risk_gate_auto_pass_tiers"] = cleaned

        if "require_l0_for_gate_pass" in src:
            out["require_l0_for_gate_pass"] = bool(src["require_l0_for_gate_pass"])
        if "missed_core_blocks" in src:
            out["missed_core_blocks"] = bool(src["missed_core_blocks"])
        if "auto_reprepare_once" in src:
            out["auto_reprepare_once"] = bool(src["auto_reprepare_once"])
        for ik, lo, hi in (
            ("company_concurrency", 1, 10),
            ("llm_concurrency", 1, 20),
            ("rate_limit_max_retries", 0, 5),
            ("max_autofix_retries", 0, 3),
            ("brief_max_bytes", 10240, 131072),
        ):
            if ik in src and src[ik] is not None:
                try:
                    out[ik] = max(lo, min(int(src[ik]), hi))
                except (TypeError, ValueError):
                    pass
        return out

    def get_research_fastpath_config(self) -> dict[str, Any]:
        saved = self.get_setting("research_fastpath_config", {})
        return self.sanitize_research_fastpath_config(saved if isinstance(saved, dict) else {})

    def set_research_fastpath_config(self, raw: dict[str, Any]) -> dict[str, Any]:
        clean = self.sanitize_research_fastpath_config(raw)
        self.set_setting("research_fastpath_config", clean)
        return clean

    def get_research_run(self, run_id: str) -> dict[str, Any] | None:
        with self._lock, self._conn() as conn:
            row = conn.execute("SELECT * FROM research_runs WHERE id = ?", (run_id,)).fetchone()
            if not row:
                return None
            srows = conn.execute(
                "SELECT * FROM research_steps WHERE run_id = ? ORDER BY rowid ASC",
                (run_id,),
            ).fetchall()
        steps = [self._serialize_research_step(sr) for sr in srows]
        return self._serialize_research_run(row, steps)

    def list_research_runs(self, *, limit: int = 30) -> list[dict[str, Any]]:
        with self._lock, self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM research_runs ORDER BY updated_at DESC LIMIT ?",
                (max(1, min(int(limit), 100)),),
            ).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                srows = conn.execute(
                    "SELECT * FROM research_steps WHERE run_id = ? ORDER BY rowid ASC",
                    (r["id"],),
                ).fetchall()
                out.append(self._serialize_research_run(r, [self._serialize_research_step(sr) for sr in srows]))
        return out

    def upsert_research_step(
        self,
        *,
        run_id: str,
        step_key: str,
        label: str = "",
        status: str = "pending",
        report_path: str | None = None,
        l0_passed: bool | None = None,
        l0_report: dict[str, Any] | None = None,
        log_tail: str | None = None,
        started_at: str | None = None,
        finished_at: str | None = None,
    ) -> dict[str, Any]:
        sid = f"{run_id}:{step_key}"
        with self._lock, self._conn() as conn:
            existing = conn.execute(
                "SELECT * FROM research_steps WHERE run_id = ? AND step_key = ?",
                (run_id, step_key),
            ).fetchone()
            if existing is None:
                conn.execute(
                    """
                    INSERT INTO research_steps (
                        id, run_id, step_key, label, status, report_path,
                        l0_passed, l0_report_json, log_tail, started_at, finished_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        sid,
                        run_id,
                        step_key,
                        label or step_key,
                        status,
                        report_path or "",
                        None if l0_passed is None else (1 if l0_passed else 0),
                        json.dumps(l0_report or {}, ensure_ascii=False),
                        (log_tail or "")[-1500:],
                        started_at,
                        finished_at,
                    ),
                )
            else:
                conn.execute(
                    """
                    UPDATE research_steps SET
                        label = ?,
                        status = ?,
                        report_path = ?,
                        l0_passed = ?,
                        l0_report_json = ?,
                        log_tail = ?,
                        started_at = ?,
                        finished_at = ?
                    WHERE run_id = ? AND step_key = ?
                    """,
                    (
                        label or existing["label"] or step_key,
                        status,
                        existing["report_path"] if report_path is None else report_path,
                        existing["l0_passed"] if l0_passed is None else (1 if l0_passed else 0),
                        existing["l0_report_json"] if l0_report is None else json.dumps(l0_report, ensure_ascii=False),
                        existing["log_tail"] if log_tail is None else log_tail[-1500:],
                        existing["started_at"] if started_at is None else started_at,
                        existing["finished_at"] if finished_at is None else finished_at,
                        run_id,
                        step_key,
                    ),
                )
            conn.execute("UPDATE research_runs SET updated_at = ? WHERE id = ?", (utc_now_iso(), run_id))
            row = conn.execute(
                "SELECT * FROM research_steps WHERE run_id = ? AND step_key = ?",
                (run_id, step_key),
            ).fetchone()
        return self._serialize_research_step(row)

    # ---------- Nightly Curator (M4) ----------

    @staticmethod
    def _sanitize_curator_prefs(raw: dict[str, Any] | None) -> dict[str, Any]:
        merged = dict(DEFAULT_CURATOR_PREFS)
        if isinstance(raw, dict):
            if "enabled" in raw:
                merged["enabled"] = bool(raw["enabled"])
            mode = str(raw.get("mode") or merged["mode"]).strip().lower()
            if mode in ("inbox_review", "auto_apply"):
                merged["mode"] = mode
            tw = str(raw.get("target_wiki_id") or "").strip()
            if tw and WIKI_ID_RE.match(tw):
                merged["target_wiki_id"] = tw
            if "min_messages" in raw:
                try:
                    merged["min_messages"] = max(1, min(20, int(raw["min_messages"])))
                except (TypeError, ValueError):
                    pass
            sh = str(raw.get("schedule_hint") or "").strip()
            if sh:
                merged["schedule_hint"] = sh[:32]
        return merged

    def get_curator_prefs(self) -> dict[str, Any]:
        raw = self.get_setting("curator_prefs", {})
        return self._sanitize_curator_prefs(raw if isinstance(raw, dict) else {})

    def save_curator_prefs(self, prefs: dict[str, Any]) -> dict[str, Any]:
        current = self.get_curator_prefs()
        current.update(prefs or {})
        clean = self._sanitize_curator_prefs(current)
        self.set_setting("curator_prefs", clean)
        return clean

    def list_uncurated_qa_threads(self, *, min_messages: int = 2, limit: int = 30) -> list[dict[str, Any]]:
        """Return threads with new messages past curated_message_count and >= min_messages done turns."""
        eff_min = max(1, int(min_messages))
        eff_limit = max(1, min(int(limit), 100))
        with self._lock, self._conn() as conn:
            rows = conn.execute(
                """
                SELECT t.*,
                    (SELECT COUNT(*) FROM qa_messages m WHERE m.thread_id = t.id) AS msg_cnt,
                    (SELECT COUNT(*) FROM qa_messages m WHERE m.thread_id = t.id AND m.role = 'assistant' AND m.status = 'done') AS done_asst_cnt
                FROM qa_threads t
                WHERE (SELECT COUNT(*) FROM qa_messages m WHERE m.thread_id = t.id) > COALESCE(t.curated_message_count, 0)
                  AND (SELECT COUNT(*) FROM qa_messages m WHERE m.thread_id = t.id AND m.role = 'assistant' AND m.status = 'done') >= ?
                ORDER BY t.updated_at DESC
                LIMIT ?
                """,
                (eff_min, eff_limit),
            ).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                mrows = conn.execute(
                    "SELECT * FROM qa_messages WHERE thread_id = ? ORDER BY created_at ASC",
                    (r["id"],),
                ).fetchall()
                t = self._serialize_thread(r, int(r["msg_cnt"] or 0))
                t["curated_message_count"] = int(r["curated_message_count"] or 0)
                t["curated_at"] = r["curated_at"]
                t["messages"] = [self._serialize_message(mr) for mr in mrows]
                out.append(t)
        return out

    def mark_thread_curated(self, thread_id: str, message_count: int) -> None:
        with self._lock, self._conn() as conn:
            conn.execute(
                "UPDATE qa_threads SET curated_message_count = ?, curated_at = ? WHERE id = ?",
                (int(message_count), utc_now_iso(), thread_id),
            )

    def create_curation_run(
        self,
        *,
        trigger: str,
        mode: str,
        scanned_threads: int,
        extracted_count: int,
        items: list[dict[str, Any]],
        status: str = "done",
        error: str = "",
    ) -> dict[str, Any]:
        rid = f"cur-{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()
        with self._lock, self._conn() as conn:
            conn.execute(
                """
                INSERT INTO curation_runs (
                    id, trigger, mode, scanned_threads, extracted_count,
                    items_json, status, error, created_at, finished_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rid,
                    trigger,
                    mode,
                    int(scanned_threads),
                    int(extracted_count),
                    json.dumps(items, ensure_ascii=False),
                    status,
                    (error or "")[:500],
                    now,
                    now,
                ),
            )
        return {
            "id": rid,
            "trigger": trigger,
            "mode": mode,
            "scanned_threads": int(scanned_threads),
            "extracted_count": int(extracted_count),
            "items": items,
            "status": status,
            "error": error,
            "created_at": now,
            "finished_at": now,
        }

    def list_curation_runs(self, *, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock, self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM curation_runs ORDER BY created_at DESC LIMIT ?",
                (max(1, min(int(limit), 100)),),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            try:
                items = json.loads(r["items_json"] or "[]")
                if not isinstance(items, list):
                    items = []
            except (TypeError, json.JSONDecodeError):
                items = []
            out.append(
                {
                    "id": r["id"],
                    "trigger": r["trigger"],
                    "mode": r["mode"],
                    "scanned_threads": int(r["scanned_threads"] or 0),
                    "extracted_count": int(r["extracted_count"] or 0),
                    "items": items,
                    "status": r["status"],
                    "error": r["error"] or "",
                    "created_at": r["created_at"],
                    "finished_at": r["finished_at"],
                }
            )
        return out

    # ---------- VIC Workbench Item States ----------

    @staticmethod
    def _serialize_vic_state(row: sqlite3.Row) -> dict[str, Any]:
        try:
            five_q = json.loads(row["ai_five_q_json"] or "{}")
            if not isinstance(five_q, dict):
                five_q = {}
        except (TypeError, json.JSONDecodeError):
            five_q = {}
        return {
            "idea_id": str(row["idea_id"]),
            "user_priority": str(row["user_priority"] or ""),
            "ignored": bool(row["ignored"]),
            "note": str(row["note"] or ""),
            "ai_verdict": str(row["ai_verdict"] or ""),
            "ai_priority": str(row["ai_priority"] or ""),
            "ai_company_cn": str(row["ai_company_cn"] or ""),
            "ai_one_liner": str(row["ai_one_liner"] or ""),
            "ai_reason": str(row["ai_reason"] or ""),
            "ai_why_author": str(row["ai_why_author"] or ""),
            "ai_top_l1_to_verify": str(row["ai_top_l1_to_verify"] or ""),
            "ai_market": str(row["ai_market"] or ""),
            "ai_exchange": str(row["ai_exchange"] or ""),
            "ai_workup_symbol": str(row["ai_workup_symbol"] or ""),
            "ai_five_q": {str(k): str(v) for k, v in five_q.items()},
            "ai_screened_at": str(row["ai_screened_at"] or ""),
            "ai_model": str(row["ai_model"] or ""),
            "updated_at": str(row["updated_at"] or ""),
        }

    def list_vic_item_states(self) -> dict[str, dict[str, Any]]:
        with self._lock, self._conn() as conn:
            rows = conn.execute("SELECT * FROM vic_item_states").fetchall()
        return {str(r["idea_id"]): self._serialize_vic_state(r) for r in rows}

    def get_vic_item_state(self, idea_id: str) -> dict[str, Any] | None:
        iid = str(idea_id or "").strip()
        if not iid:
            return None
        with self._lock, self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM vic_item_states WHERE idea_id = ?",
                (iid,),
            ).fetchone()
        return self._serialize_vic_state(row) if row else None

    def upsert_vic_item_state(
        self,
        idea_id: str,
        *,
        user_priority: str | None = None,
        ignored: bool | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        iid = str(idea_id or "").strip()
        if not iid or not iid.isdigit():
            raise ValueError(f"非法的 VIC idea_id：{idea_id}")
        if user_priority is not None and user_priority not in ("", "pinned", "P1", "P2", "P3"):
            raise ValueError(f"非法的优先级：{user_priority}")

        now = utc_now_iso()
        with self._lock, self._conn() as conn:
            existing = conn.execute(
                "SELECT user_priority, ignored, note FROM vic_item_states WHERE idea_id = ?",
                (iid,),
            ).fetchone()
            cur_prio = str(existing["user_priority"] or "") if existing else ""
            cur_ignored = int(existing["ignored"] or 0) if existing else 0
            cur_note = str(existing["note"] or "") if existing else ""

            new_prio = cur_prio if user_priority is None else user_priority
            new_ignored = cur_ignored if ignored is None else (1 if ignored else 0)
            new_note = cur_note if note is None else str(note)[:2000]

            if existing:
                conn.execute(
                    """
                    UPDATE vic_item_states
                    SET user_priority = ?, ignored = ?, note = ?, updated_at = ?
                    WHERE idea_id = ?
                    """,
                    (new_prio, new_ignored, new_note, now, iid),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO vic_item_states (
                        idea_id, user_priority, ignored, note, updated_at
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (iid, new_prio, new_ignored, new_note, now),
                )
            row = conn.execute(
                "SELECT * FROM vic_item_states WHERE idea_id = ?",
                (iid,),
            ).fetchone()
        return self._serialize_vic_state(row)

    def save_vic_ai_screen(
        self,
        idea_id: str,
        result: dict[str, Any],
        *,
        model_label: str = "",
    ) -> dict[str, Any]:
        iid = str(idea_id or "").strip()
        if not iid or not iid.isdigit():
            raise ValueError(f"非法的 VIC idea_id：{idea_id}")

        now = utc_now_iso()
        ai_verdict = str(result.get("verdict") or "").strip()
        ai_priority = str(result.get("suggested_priority") or result.get("ai_priority") or "").strip()
        if ai_priority not in ("", "P1", "P2", "P3"):
            ai_priority = ""
        ai_company_cn = str(result.get("company_cn") or "").strip()[:120]
        ai_one_liner = str(result.get("one_liner") or "").strip()[:600]
        ai_reason = str(result.get("reason") or "").strip()[:1200]
        ai_why_author = str(result.get("why_author") or "").strip()[:1000]
        ai_top_l1 = str(result.get("top_l1_to_verify") or "").strip()[:800]
        ai_market = str(result.get("market") or "").strip().upper()
        if ai_market not in ("", "US", "HK", "CN", "OTHER"):
            ai_market = ""
        ai_exchange = str(result.get("exchange") or "").strip()[:40]
        ai_workup_symbol = str(result.get("workup_symbol") or "").strip()[:32]
        raw_five_q = result.get("five_q") if isinstance(result.get("five_q"), dict) else {}
        five_q_clean = {str(k): str(v)[:600] for k, v in raw_five_q.items()}
        ai_model = str(model_label or "").strip()[:120]

        with self._lock, self._conn() as conn:
            existing = conn.execute(
                "SELECT idea_id FROM vic_item_states WHERE idea_id = ?",
                (iid,),
            ).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE vic_item_states
                    SET ai_verdict = ?, ai_priority = ?, ai_company_cn = ?,
                        ai_one_liner = ?, ai_reason = ?, ai_why_author = ?,
                        ai_top_l1_to_verify = ?, ai_market = ?, ai_exchange = ?,
                        ai_workup_symbol = ?, ai_five_q_json = ?,
                        ai_screened_at = ?, ai_model = ?, updated_at = ?
                    WHERE idea_id = ?
                    """,
                    (
                        ai_verdict,
                        ai_priority,
                        ai_company_cn,
                        ai_one_liner,
                        ai_reason,
                        ai_why_author,
                        ai_top_l1,
                        ai_market,
                        ai_exchange,
                        ai_workup_symbol,
                        json.dumps(five_q_clean, ensure_ascii=False),
                        now,
                        ai_model,
                        now,
                        iid,
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO vic_item_states (
                        idea_id, user_priority, ignored, note,
                        ai_verdict, ai_priority, ai_company_cn,
                        ai_one_liner, ai_reason, ai_why_author,
                        ai_top_l1_to_verify, ai_market, ai_exchange,
                        ai_workup_symbol, ai_five_q_json,
                        ai_screened_at, ai_model, updated_at
                    ) VALUES (?, '', 0, '', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        iid,
                        ai_verdict,
                        ai_priority,
                        ai_company_cn,
                        ai_one_liner,
                        ai_reason,
                        ai_why_author,
                        ai_top_l1,
                        ai_market,
                        ai_exchange,
                        ai_workup_symbol,
                        json.dumps(five_q_clean, ensure_ascii=False),
                        now,
                        ai_model,
                        now,
                    ),
                )
            row = conn.execute(
                "SELECT * FROM vic_item_states WHERE idea_id = ?",
                (iid,),
            ).fetchone()
        return self._serialize_vic_state(row)

    # ---------- Hot-Toggle Amplifier Extensions & Onboarding ----------

    def _default_extensions_config(self) -> dict[str, dict[str, Any]]:
        return {
            "gemini_dock": {
                "enabled": bool(self.settings.gemini_dock_enabled),
                "url": (self.settings.gemini_dock_url or DEFAULT_GEMINI_DOCK_URL).rstrip("/"),
            },
            "mineru": {
                "enabled": bool((self.settings.mineru_service_url or "").strip()),
                "url": (
                    self.settings.mineru_service_url
                    or os.environ.get("AI_DESK_MINERU_DEFAULT_URL", "").strip()
                    or DEFAULT_MINERU_SERVICE_URL
                ).rstrip("/"),
            },
            "magpie": {
                "enabled": bool(self.settings.magpie_enabled),
                "url": (self.settings.magpie_base_url or DEFAULT_MAGPIE_BASE_URL).rstrip("/"),
            },
        }

    def _sanitize_extensions_config(self, raw: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
        base = self._default_extensions_config()
        if not isinstance(raw, dict):
            return base
        for key in ("gemini_dock", "mineru", "magpie"):
            entry = raw.get(key)
            if not isinstance(entry, dict):
                continue
            if isinstance(entry.get("enabled"), bool):
                base[key]["enabled"] = entry["enabled"]
            url_raw = entry.get("url")
            if isinstance(url_raw, str) and url_raw.strip():
                base[key]["url"] = url_raw.strip().rstrip("/")
        return base

    def get_extensions_config(self) -> dict[str, dict[str, Any]]:
        saved = self.get_setting("extensions_config", None)
        return self._sanitize_extensions_config(saved if isinstance(saved, dict) else None)

    def apply_extensions_to_settings(self, cfg: dict[str, dict[str, Any]] | None = None) -> dict[str, dict[str, Any]]:
        ext = self._sanitize_extensions_config(cfg) if cfg is not None else self.get_extensions_config()
        self.settings.gemini_dock_enabled = bool(ext["gemini_dock"]["enabled"])
        self.settings.gemini_dock_url = str(ext["gemini_dock"]["url"]).rstrip("/")
        self.settings.mineru_service_url = (
            str(ext["mineru"]["url"]).rstrip("/") if ext["mineru"]["enabled"] else ""
        )
        self.settings.magpie_enabled = bool(ext["magpie"]["enabled"])
        self.settings.magpie_base_url = str(ext["magpie"]["url"]).rstrip("/")
        return ext

    def save_extensions_config(self, patch: dict[str, Any]) -> dict[str, dict[str, Any]]:
        cur = self.get_extensions_config()
        merged: dict[str, Any] = {k: dict(v) for k, v in cur.items()}
        if isinstance(patch, dict):
            for key in ("gemini_dock", "mineru", "magpie"):
                if isinstance(patch.get(key), dict):
                    merged[key].update(patch[key])
        sanitized = self._sanitize_extensions_config(merged)
        self.set_setting("extensions_config", sanitized)
        self.apply_extensions_to_settings(sanitized)

        saved_ai = self.get_setting("ai_config", None)
        if isinstance(saved_ai, dict) and isinstance(saved_ai.get("llm_profiles"), list):
            profs = [dict(p) for p in saved_ai["llm_profiles"] if isinstance(p, dict)]
            ids = {str(p.get("id") or "") for p in profs}
            changed = False

            if sanitized["gemini_dock"]["enabled"]:
                if "builtin-gemini-dock" not in ids:
                    profs.append(
                        self._normalize_profile_record(
                            {
                                "id": "builtin-gemini-dock",
                                "name": "GeminiDock（本机 Gemini.app）",
                                "protocol": "gemini_dock",
                                "template_id": "gemini_dock",
                                "model": "gemini-app-current",
                                "base_url": sanitized["gemini_dock"]["url"],
                                "requires_api_key": False,
                            },
                            len(profs),
                        )
                    )
                    changed = True
                else:
                    for p in profs:
                        if p.get("id") == "builtin-gemini-dock":
                            p["base_url"] = sanitized["gemini_dock"]["url"]
                            changed = True
            else:
                new_profs = [p for p in profs if p.get("id") != "builtin-gemini-dock"]
                if len(new_profs) != len(profs) and new_profs:
                    profs = new_profs
                    changed = True

            if sanitized["magpie"]["enabled"]:
                if "builtin-magpie" not in {str(p.get("id") or "") for p in profs}:
                    profs.append(
                        self._normalize_profile_record(
                            {
                                "id": "builtin-magpie",
                                "name": "Magpie 极速（本机免Key）",
                                "protocol": "openai_compatible",
                                "template_id": "magpie",
                                "base_url": sanitized["magpie"]["url"],
                                "model": "group/routine",
                                "api_key": "",
                                "requires_api_key": False,
                                "reasoning_effort": "none",
                            },
                            len(profs),
                        )
                    )
                    changed = True
                else:
                    for p in profs:
                        if p.get("id") in ("builtin-magpie", "builtin-magpie-flash"):
                            p["base_url"] = sanitized["magpie"]["url"]
                            changed = True
            else:
                new_profs = [p for p in profs if p.get("id") not in ("builtin-magpie", "builtin-magpie-flash")]
                if len(new_profs) != len(profs) and new_profs:
                    profs = new_profs
                    changed = True

            if changed and profs:
                valid_ids = {str(p.get("id") or "") for p in profs}
                saved_ai["llm_profiles"] = profs
                if saved_ai.get("default_profile_id") not in valid_ids:
                    saved_ai["default_profile_id"] = profs[0]["id"]
                if isinstance(saved_ai.get("task_routes"), dict):
                    for slot, pid in list(saved_ai["task_routes"].items()):
                        if pid and pid not in valid_ids:
                            saved_ai["task_routes"][slot] = None
                self.set_setting("ai_config", saved_ai)
        return sanitized

    def compute_needs_onboarding(self) -> bool:
        import os as _os

        if self.get_setting("onboarding_completed", False):
            return False
        pi_cfg = self.get_pi_agent_config()
        if str(pi_cfg.get("api_key") or "").strip():
            return False
        if str(pi_cfg.get("base_url") or "").strip():
            return False
        if str(pi_cfg.get("provider") or "").strip() == "google-ai-ultra" and self.settings.pi_auth_file.is_file():
            return False
        for env_keys in PI_PROVIDER_ENV_KEYS.values():
            for ek in env_keys:
                if (_os.environ.get(ek) or "").strip():
                    return False
        if self.settings.gemini_dock_enabled or self.settings.magpie_enabled:
            return False
        ai = self.get_runtime_ai_config()
        for prof in ai.get("llm_profiles") or []:
            if not isinstance(prof, dict):
                continue
            if str(prof.get("api_key") or "").strip():
                return False
            proto = str(prof.get("protocol") or "").strip()
            if proto == "openai_compatible" and not prof.get("requires_api_key", True) and str(prof.get("base_url") or "").strip():
                return False
        return True

    def mark_onboarding_completed(self, completed: bool = True) -> None:
        self.set_setting("onboarding_completed", bool(completed))

    # ---------- Self-Maintained Tracked Companies & Earnings Calendar ----------

    @staticmethod
    def _serialize_tracked_company(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        r = dict(row)
        raw_aliases = r.get("alias_codes_json") or "[]"
        try:
            aliases_parsed = json.loads(raw_aliases) if isinstance(raw_aliases, str) else raw_aliases
            alias_codes = [str(x).strip() for x in aliases_parsed if str(x).strip()] if isinstance(aliases_parsed, list) else []
        except (TypeError, json.JSONDecodeError):
            alias_codes = []
        raw_policy = str(r.get("watch_policy") or "auto").strip().lower()
        if raw_policy not in ("auto", "pinned", "muted"):
            raw_policy = "auto"
        return {
            "canonical_code": str(r.get("canonical_code") or ""),
            "symbol": str(r.get("symbol") or ""),
            "name": str(r.get("name") or ""),
            "market": str(r.get("market") or ""),
            "currency": str(r.get("currency") or ""),
            "tier": str(r.get("tier") or "观察"),
            "tracking_enabled": bool(r.get("tracking_enabled", 1)),
            "watch_policy": raw_policy,
            "alias_codes": alias_codes,
            "added_at": str(r.get("added_at") or ""),
            "frozen_since": str(r.get("frozen_since") or ""),
            "next_report_date": str(r.get("next_report_date") or ""),
            "next_period": str(r.get("next_period") or ""),
            "last_analyzed_period": str(r.get("last_analyzed_period") or ""),
            "last_analyzed_at": str(r.get("last_analyzed_at") or ""),
            "source": str(r.get("source") or "manual"),
            "notes": str(r.get("notes") or ""),
            "created_at": str(r.get("created_at") or ""),
            "updated_at": str(r.get("updated_at") or ""),
        }

    def list_tracked_companies(self, *, include_disabled: bool = False) -> list[dict[str, Any]]:
        with self._lock, self._conn() as conn:
            if include_disabled:
                rows = conn.execute(
                    "SELECT * FROM tracked_companies ORDER BY tracking_enabled DESC, tier ASC, updated_at DESC"
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM tracked_companies WHERE tracking_enabled = 1 ORDER BY tier ASC, updated_at DESC"
                ).fetchall()
        return [self._serialize_tracked_company(r) for r in rows]

    def get_tracked_company(self, canonical_code: str) -> dict[str, Any] | None:
        code = (canonical_code or "").strip()
        if not code:
            return None
        with self._lock, self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM tracked_companies WHERE canonical_code = ?",
                (code,),
            ).fetchone()
        return self._serialize_tracked_company(row) if row is not None else None

    def upsert_tracked_company(
        self,
        *,
        canonical_code: str,
        symbol: str,
        name: str = "",
        market: str = "",
        currency: str | None = None,
        tier: str | None = None,
        tracking_enabled: bool | None = None,
        watch_policy: str | None = None,
        alias_codes: list[str] | None = None,
        added_at: str | None = None,
        frozen_since: str | None = None,
        next_report_date: str | None = None,
        next_period: str | None = None,
        last_analyzed_period: str | None = None,
        last_analyzed_at: str | None = None,
        source: str = "manual",
        notes: str | None = None,
    ) -> dict[str, Any]:
        code = (canonical_code or "").strip()
        if not code:
            raise ValueError("canonical_code 不能为空")
        clean_policy: str | None = None
        if watch_policy is not None:
            clean_policy = watch_policy.strip().lower()
            if clean_policy not in ("auto", "pinned", "muted"):
                raise ValueError(f"watch_policy 必须是 auto/pinned/muted，收到: {watch_policy!r}")
        now = utc_now_iso()
        today_str = now[:10]
        is_auto = source == "auto_research"
        with self._lock, self._conn() as conn:
            existing = conn.execute(
                "SELECT * FROM tracked_companies WHERE canonical_code = ?",
                (code,),
            ).fetchone()
            if existing is not None:
                ex = dict(existing)
                eff_symbol = (symbol or ex.get("symbol") or code).strip()
                eff_name = (name or ex.get("name") or eff_symbol).strip()
                eff_market = (market or ex.get("market") or "").strip().upper()
                eff_currency = (
                    str(ex.get("currency") or "")
                    if (is_auto or currency is None)
                    else currency.strip().upper()
                )
                eff_tier = ex.get("tier") if (is_auto or tier is None) else (tier.strip() or "观察")
                eff_enabled = int(ex.get("tracking_enabled", 1)) if (is_auto or tracking_enabled is None) else int(bool(tracking_enabled))
                ex_policy = str(ex.get("watch_policy") or "auto").strip().lower()
                if ex_policy not in ("auto", "pinned", "muted"):
                    ex_policy = "auto"
                eff_policy = ex_policy if (is_auto or clean_policy is None) else clean_policy
                try:
                    ex_aliases = json.loads(ex.get("alias_codes_json") or "[]")
                    if not isinstance(ex_aliases, list):
                        ex_aliases = []
                except (TypeError, json.JSONDecodeError):
                    ex_aliases = []
                if alias_codes is None:
                    eff_aliases = [str(x).strip() for x in ex_aliases if str(x).strip() and str(x).strip() != code]
                else:
                    eff_aliases = list(dict.fromkeys(str(x).strip() for x in alias_codes if str(x).strip() and str(x).strip() != code))
                eff_aliases_json = json.dumps(eff_aliases, ensure_ascii=False)
                eff_added_at = (
                    added_at.strip()[:10]
                    if (added_at is not None and added_at.strip())
                    else (str(ex.get("added_at") or "") or str(ex.get("created_at") or today_str)[:10])
                )
                if frozen_since is not None and not is_auto:
                    eff_frozen_since = frozen_since.strip()[:10]
                elif eff_enabled == 0:
                    eff_frozen_since = str(ex.get("frozen_since") or "") or today_str
                else:
                    eff_frozen_since = ""
                eff_next_date = ex.get("next_report_date") if (is_auto or next_report_date is None) else next_report_date.strip()[:10]
                eff_next_period = ex.get("next_period") if (is_auto or next_period is None) else next_period.strip()
                eff_last_period = (
                    last_analyzed_period.strip()
                    if (last_analyzed_period is not None and last_analyzed_period.strip())
                    else str(ex.get("last_analyzed_period") or "")
                )
                eff_last_at = (
                    last_analyzed_at.strip()
                    if (last_analyzed_at is not None and last_analyzed_at.strip())
                    else str(ex.get("last_analyzed_at") or "")
                )
                eff_notes = ex.get("notes") if (is_auto or notes is None) else notes.strip()
                eff_source = str(ex.get("source") or source) if is_auto else source
                conn.execute(
                    """
                    UPDATE tracked_companies
                    SET symbol = ?, name = ?, market = ?, currency = ?, tier = ?, tracking_enabled = ?,
                        watch_policy = ?, alias_codes_json = ?,
                        added_at = ?, frozen_since = ?,
                        next_report_date = ?, next_period = ?, last_analyzed_period = ?,
                        last_analyzed_at = ?, source = ?, notes = ?, updated_at = ?
                    WHERE canonical_code = ?
                    """,
                    (
                        eff_symbol,
                        eff_name,
                        eff_market,
                        eff_currency,
                        eff_tier,
                        eff_enabled,
                        eff_policy,
                        eff_aliases_json,
                        eff_added_at,
                        eff_frozen_since,
                        eff_next_date,
                        eff_next_period,
                        eff_last_period,
                        eff_last_at,
                        eff_source,
                        eff_notes,
                        now,
                        code,
                    ),
                )
            else:
                eff_symbol = (symbol or code).strip()
                eff_name = (name or eff_symbol).strip()
                eff_market = (market or "").strip().upper()
                eff_currency = (currency or "").strip().upper()
                eff_tier = (tier or "观察").strip() or "观察"
                eff_enabled = 1 if tracking_enabled is None else int(bool(tracking_enabled))
                eff_policy = clean_policy or "auto"
                eff_aliases = list(dict.fromkeys(str(x).strip() for x in (alias_codes or []) if str(x).strip() and str(x).strip() != code))
                eff_aliases_json = json.dumps(eff_aliases, ensure_ascii=False)
                eff_added_at = (added_at or "").strip()[:10] or today_str
                eff_frozen_since = (
                    (frozen_since or "").strip()[:10]
                    if frozen_since is not None
                    else (today_str if eff_enabled == 0 else "")
                )
                conn.execute(
                    """
                    INSERT INTO tracked_companies (
                        canonical_code, symbol, name, market, currency, tier, tracking_enabled,
                        watch_policy, alias_codes_json,
                        added_at, frozen_since,
                        next_report_date, next_period, last_analyzed_period, last_analyzed_at,
                        source, notes, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        code,
                        eff_symbol,
                        eff_name,
                        eff_market,
                        eff_currency,
                        eff_tier,
                        eff_enabled,
                        eff_policy,
                        eff_aliases_json,
                        eff_added_at,
                        eff_frozen_since,
                        (next_report_date or "").strip()[:10],
                        (next_period or "").strip(),
                        (last_analyzed_period or "").strip(),
                        (last_analyzed_at or "").strip(),
                        source,
                        (notes or "").strip(),
                        now,
                        now,
                    ),
                )
            row = conn.execute(
                "SELECT * FROM tracked_companies WHERE canonical_code = ?",
                (code,),
            ).fetchone()
        return self._serialize_tracked_company(row)

    def delete_tracked_company(self, canonical_code: str) -> bool:
        code = (canonical_code or "").strip()
        if not code:
            return False
        with self._lock, self._conn() as conn:
            cur = conn.execute(
                "DELETE FROM tracked_companies WHERE canonical_code = ?",
                (code,),
            )
            return cur.rowcount > 0

    # ---------- Primary Watch Watermarks & Seen Fingerprints (Migration v12) ----------

    @staticmethod
    def _serialize_primary_watch_watermark(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        r = dict(row)
        return {
            "canonical_code": str(r.get("canonical_code") or ""),
            "source_layer": str(r.get("source_layer") or ""),
            "last_event_date": str(r.get("last_event_date") or ""),
            "last_checked_at": str(r.get("last_checked_at") or ""),
            "last_status": str(r.get("last_status") or "ok"),
            "last_error": str(r.get("last_error") or ""),
            "consecutive_failures": int(r.get("consecutive_failures") or 0),
            "updated_at": str(r.get("updated_at") or ""),
        }

    def get_primary_watch_watermark(
        self,
        canonical_code: str,
        source_layer: str,
    ) -> dict[str, Any] | None:
        code = (canonical_code or "").strip()
        layer = (source_layer or "").strip()
        if not code or not layer:
            return None
        with self._lock, self._conn() as conn:
            row = conn.execute(
                """
                SELECT * FROM primary_watch_watermarks
                WHERE canonical_code = ? AND source_layer = ?
                """,
                (code, layer),
            ).fetchone()
        return self._serialize_primary_watch_watermark(row) if row is not None else None

    def list_primary_watch_watermarks(
        self,
        canonical_code: str | None = None,
    ) -> list[dict[str, Any]]:
        with self._lock, self._conn() as conn:
            if canonical_code and canonical_code.strip():
                rows = conn.execute(
                    """
                    SELECT * FROM primary_watch_watermarks
                    WHERE canonical_code = ?
                    ORDER BY source_layer ASC
                    """,
                    (canonical_code.strip(),),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM primary_watch_watermarks
                    ORDER BY canonical_code ASC, source_layer ASC
                    """
                ).fetchall()
        return [self._serialize_primary_watch_watermark(r) for r in rows]

    def upsert_primary_watch_watermark(
        self,
        canonical_code: str,
        source_layer: str,
        *,
        last_event_date: str | None = None,
        last_checked_at: str | None = None,
        last_status: str = "ok",
        last_error: str = "",
        reset_failures: bool = False,
        increment_failures: bool = False,
    ) -> dict[str, Any]:
        code = (canonical_code or "").strip()
        layer = (source_layer or "").strip()
        if not code or not layer:
            raise ValueError("canonical_code 和 source_layer 不能为空")
        now = utc_now_iso()
        eff_status = "error" if (last_status or "").strip().lower() == "error" else "ok"
        with self._lock, self._conn() as conn:
            existing = conn.execute(
                """
                SELECT * FROM primary_watch_watermarks
                WHERE canonical_code = ? AND source_layer = ?
                """,
                (code, layer),
            ).fetchone()
            if existing is not None:
                ex = dict(existing)
                prev_event_date = str(ex.get("last_event_date") or "").strip()[:10]
                cand_event_date = (
                    last_event_date.strip()[:10]
                    if (last_event_date is not None and last_event_date.strip())
                    else ""
                )
                # Strictly monotonic watermark advancement: never regress backward
                if cand_event_date and prev_event_date:
                    eff_event_date = max(prev_event_date, cand_event_date)
                else:
                    eff_event_date = cand_event_date or prev_event_date
                eff_checked = (
                    last_checked_at.strip()
                    if (last_checked_at is not None and last_checked_at.strip())
                    else now
                )
                prev_fail = int(ex.get("consecutive_failures") or 0)
                if reset_failures:
                    eff_fail = 0
                elif increment_failures:
                    eff_fail = prev_fail + 1
                else:
                    eff_fail = prev_fail
                conn.execute(
                    """
                    UPDATE primary_watch_watermarks
                    SET last_event_date = ?, last_checked_at = ?, last_status = ?,
                        last_error = ?, consecutive_failures = ?, updated_at = ?
                    WHERE canonical_code = ? AND source_layer = ?
                    """,
                    (
                        eff_event_date,
                        eff_checked,
                        eff_status,
                        (last_error or "").strip()[:400],
                        eff_fail,
                        now,
                        code,
                        layer,
                    ),
                )
            else:
                eff_event_date = (last_event_date or "").strip()[:10]
                eff_checked = (last_checked_at or "").strip() or now
                eff_fail = 1 if increment_failures else 0
                conn.execute(
                    """
                    INSERT INTO primary_watch_watermarks (
                        canonical_code, source_layer, last_event_date, last_checked_at,
                        last_status, last_error, consecutive_failures, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        code,
                        layer,
                        eff_event_date,
                        eff_checked,
                        eff_status,
                        (last_error or "").strip()[:400],
                        eff_fail,
                        now,
                    ),
                )
            row = conn.execute(
                """
                SELECT * FROM primary_watch_watermarks
                WHERE canonical_code = ? AND source_layer = ?
                """,
                (code, layer),
            ).fetchone()
        return self._serialize_primary_watch_watermark(row)

    def is_primary_watch_seen(
        self,
        canonical_code: str,
        *,
        url_hash: str = "",
        title_hash: str = "",
    ) -> bool:
        code = (canonical_code or "").strip()
        uh = (url_hash or "").strip()
        th = (title_hash or "").strip()
        if not code or (not uh and not th):
            return False
        with self._lock, self._conn() as conn:
            if uh:
                row = conn.execute(
                    "SELECT 1 FROM primary_watch_seen WHERE canonical_code = ? AND url_hash = ? LIMIT 1",
                    (code, uh),
                ).fetchone()
                if row is not None:
                    return True
            if th:
                row = conn.execute(
                    "SELECT 1 FROM primary_watch_seen WHERE canonical_code = ? AND title_hash = ? LIMIT 1",
                    (code, th),
                ).fetchone()
                if row is not None:
                    return True
        return False

    def record_primary_watch_seen(
        self,
        *,
        canonical_code: str,
        source_layer: str,
        url_hash: str = "",
        title_hash: str = "",
        published_at: str = "",
        title: str = "",
        url: str = "",
        event_type: str = "",
        inbox_doc_id: str = "",
    ) -> dict[str, Any]:
        code = (canonical_code or "").strip()
        layer = (source_layer or "").strip()
        if not code or not layer:
            raise ValueError("canonical_code 和 source_layer 不能为空")
        now = utc_now_iso()
        rec_id = f"pws_{uuid.uuid4().hex[:12]}"
        with self._lock, self._conn() as conn:
            conn.execute(
                """
                INSERT INTO primary_watch_seen (
                    id, canonical_code, source_layer, url_hash, title_hash,
                    published_at, title, url, event_type, inbox_doc_id, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rec_id,
                    code,
                    layer,
                    (url_hash or "").strip(),
                    (title_hash or "").strip(),
                    (published_at or "").strip()[:10],
                    (title or "").strip()[:300],
                    (url or "").strip()[:500],
                    (event_type or "").strip()[:40],
                    (inbox_doc_id or "").strip(),
                    now,
                ),
            )
        return {
            "id": rec_id,
            "canonical_code": code,
            "source_layer": layer,
            "url_hash": (url_hash or "").strip(),
            "title_hash": (title_hash or "").strip(),
            "published_at": (published_at or "").strip()[:10],
            "title": (title or "").strip()[:300],
            "url": (url or "").strip()[:500],
            "event_type": (event_type or "").strip()[:40],
            "inbox_doc_id": (inbox_doc_id or "").strip(),
            "created_at": now,
        }

    def list_primary_watch_seen(
        self,
        canonical_code: str | None = None,
        *,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        eff_limit = max(1, min(int(limit), 500))
        with self._lock, self._conn() as conn:
            if canonical_code and canonical_code.strip():
                rows = conn.execute(
                    """
                    SELECT * FROM primary_watch_seen
                    WHERE canonical_code = ?
                    ORDER BY created_at DESC LIMIT ?
                    """,
                    (canonical_code.strip(), eff_limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM primary_watch_seen ORDER BY created_at DESC LIMIT ?",
                    (eff_limit,),
                ).fetchall()
        return [dict(r) for r in rows]

    # ---------- Internalized Portfolio-Tracker Ledger (Items / Assumptions / Price Lines) ----------

    @staticmethod
    def _serialize_tracking_item(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        r = dict(row)
        return {
            "id": str(r.get("id") or ""),
            "canonical_code": str(r.get("canonical_code") or ""),
            "company": str(r.get("company") or ""),
            "source": str(r.get("source") or ""),
            "content": str(r.get("content") or ""),
            "trigger_type": str(r.get("trigger_type") or "事件"),
            "due": r.get("due") if r.get("due") else None,
            "falsifier": r.get("falsifier") if r.get("falsifier") else None,
            "status": str(r.get("status") or "open"),
            "resolved_note": r.get("resolved_note") if r.get("resolved_note") is not None else None,
            "resolved_at": r.get("resolved_at") if r.get("resolved_at") else None,
            "created_at": str(r.get("created_at") or ""),
            "updated_at": str(r.get("updated_at") or ""),
        }

    def list_tracking_items(
        self,
        *,
        canonical_code: str | None = None,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if canonical_code:
            clauses.append("canonical_code = ?")
            params.append(canonical_code.strip())
        if status and status != "all":
            clauses.append("status = ?")
            params.append(status.strip())
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM tracking_items {where} ORDER BY created_at DESC, id ASC"
        with self._lock, self._conn() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        return [self._serialize_tracking_item(r) for r in rows]

    def get_tracking_item(self, item_id: str) -> dict[str, Any] | None:
        key = (item_id or "").strip()
        if not key:
            return None
        with self._lock, self._conn() as conn:
            row = conn.execute("SELECT * FROM tracking_items WHERE id = ?", (key,)).fetchone()
        return self._serialize_tracking_item(row) if row is not None else None

    def upsert_tracking_item(
        self,
        *,
        item_id: str,
        canonical_code: str,
        company: str,
        source: str,
        content: str,
        trigger_type: str,
        due: str | None = None,
        falsifier: str | None = None,
        status: str = "open",
        resolved_note: str | None = None,
        resolved_at: str | None = None,
        created_at: str | None = None,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        eff_created = (created_at or "").strip()[:10] or now[:10]
        with self._lock, self._conn() as conn:
            conn.execute(
                """
                INSERT INTO tracking_items (
                    id, canonical_code, company, source, content, trigger_type,
                    due, falsifier, status, resolved_note, resolved_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    canonical_code = excluded.canonical_code,
                    company = excluded.company,
                    source = excluded.source,
                    content = excluded.content,
                    trigger_type = excluded.trigger_type,
                    due = excluded.due,
                    falsifier = excluded.falsifier,
                    status = excluded.status,
                    resolved_note = excluded.resolved_note,
                    resolved_at = excluded.resolved_at,
                    updated_at = excluded.updated_at
                """,
                (
                    item_id.strip(),
                    canonical_code.strip(),
                    company.strip(),
                    source.strip(),
                    content.strip(),
                    trigger_type.strip(),
                    due.strip() if isinstance(due, str) and due.strip() else None,
                    falsifier.strip() if isinstance(falsifier, str) and falsifier.strip() else None,
                    status.strip(),
                    resolved_note,
                    resolved_at.strip()[:10] if isinstance(resolved_at, str) and resolved_at.strip() else None,
                    eff_created,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM tracking_items WHERE id = ?", (item_id.strip(),)).fetchone()
        return self._serialize_tracking_item(row)

    @staticmethod
    def _serialize_tracking_assumption(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        r = dict(row)
        return {
            "id": str(r.get("id") or ""),
            "canonical_code": str(r.get("canonical_code") or ""),
            "company": str(r.get("company") or ""),
            "hypothesis": str(r.get("hypothesis") or ""),
            "verify": str(r.get("verify") or ""),
            "falsifier": str(r.get("falsifier") or ""),
            "type": str(r.get("type") or "事件型"),
            "status": str(r.get("status") or "healthy"),
            "next_check": str(r.get("next_check") or ""),
            "note": str(r.get("note") or ""),
            "updated_at": str(r.get("updated_at") or ""),
        }

    def list_tracking_assumptions(
        self,
        *,
        canonical_code: str | None = None,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if canonical_code:
            clauses.append("canonical_code = ?")
            params.append(canonical_code.strip())
        if status and status != "all":
            clauses.append("status = ?")
            params.append(status.strip())
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM tracking_assumptions {where} ORDER BY canonical_code ASC, id ASC"
        with self._lock, self._conn() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        return [self._serialize_tracking_assumption(r) for r in rows]

    def get_tracking_assumption(self, assumption_id: str) -> dict[str, Any] | None:
        key = (assumption_id or "").strip()
        if not key:
            return None
        with self._lock, self._conn() as conn:
            row = conn.execute("SELECT * FROM tracking_assumptions WHERE id = ?", (key,)).fetchone()
        return self._serialize_tracking_assumption(row) if row is not None else None

    def upsert_tracking_assumption(
        self,
        *,
        assumption_id: str,
        canonical_code: str,
        company: str,
        hypothesis: str,
        verify: str = "",
        falsifier: str = "",
        assumption_type: str = "事件型",
        status: str = "healthy",
        next_check: str = "",
        note: str = "",
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with self._lock, self._conn() as conn:
            conn.execute(
                """
                INSERT INTO tracking_assumptions (
                    id, canonical_code, company, hypothesis, verify, falsifier,
                    type, status, next_check, note, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    canonical_code = excluded.canonical_code,
                    company = excluded.company,
                    hypothesis = excluded.hypothesis,
                    verify = excluded.verify,
                    falsifier = excluded.falsifier,
                    type = excluded.type,
                    status = excluded.status,
                    next_check = excluded.next_check,
                    note = excluded.note,
                    updated_at = excluded.updated_at
                """,
                (
                    assumption_id.strip(),
                    canonical_code.strip(),
                    company.strip(),
                    hypothesis.strip(),
                    verify.strip(),
                    falsifier.strip(),
                    assumption_type.strip(),
                    status.strip(),
                    next_check.strip(),
                    note.strip(),
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM tracking_assumptions WHERE id = ?",
                (assumption_id.strip(),),
            ).fetchone()
        return self._serialize_tracking_assumption(row)

    def delete_tracking_assumption(self, assumption_id: str) -> bool:
        key = (assumption_id or "").strip()
        if not key:
            return False
        with self._lock, self._conn() as conn:
            cur = conn.execute("DELETE FROM tracking_assumptions WHERE id = ?", (key,))
            return cur.rowcount > 0

    @staticmethod
    def _serialize_tracking_price_line(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        r = dict(row)
        try:
            lines = json.loads(str(r.get("lines_json") or "[]"))
            if not isinstance(lines, list):
                lines = []
        except json.JSONDecodeError:
            lines = []
        last_price_raw = r.get("last_price")
        return {
            "canonical_code": str(r.get("canonical_code") or ""),
            "company": str(r.get("company") or ""),
            "ticker": str(r.get("ticker") or ""),
            "source_report": str(r.get("source_report") or ""),
            "enabled": bool(r.get("enabled", 1)),
            "lines": lines,
            "last_checked": str(r.get("last_checked") or ""),
            "last_price": float(last_price_raw) if isinstance(last_price_raw, (int, float)) else None,
            "updated_at": str(r.get("updated_at") or ""),
        }

    def list_tracking_price_lines(
        self,
        *,
        canonical_code: str | None = None,
        enabled_only: bool = False,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if canonical_code:
            clauses.append("canonical_code = ?")
            params.append(canonical_code.strip())
        if enabled_only:
            clauses.append("enabled = 1")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM tracking_price_lines {where} ORDER BY canonical_code ASC"
        with self._lock, self._conn() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        return [self._serialize_tracking_price_line(r) for r in rows]

    def get_tracking_price_line(self, canonical_code: str) -> dict[str, Any] | None:
        code = (canonical_code or "").strip()
        if not code:
            return None
        with self._lock, self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM tracking_price_lines WHERE canonical_code = ?",
                (code,),
            ).fetchone()
        return self._serialize_tracking_price_line(row) if row is not None else None

    def upsert_tracking_price_line(
        self,
        *,
        canonical_code: str,
        company: str,
        ticker: str,
        source_report: str = "",
        enabled: bool = True,
        lines: list[dict[str, Any]] | None = None,
        last_checked: str = "",
        last_price: float | None = None,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        lines_json = json.dumps(lines if isinstance(lines, list) else [], ensure_ascii=False)
        with self._lock, self._conn() as conn:
            conn.execute(
                """
                INSERT INTO tracking_price_lines (
                    canonical_code, company, ticker, source_report, enabled,
                    lines_json, last_checked, last_price, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(canonical_code) DO UPDATE SET
                    company = excluded.company,
                    ticker = excluded.ticker,
                    source_report = excluded.source_report,
                    enabled = excluded.enabled,
                    lines_json = excluded.lines_json,
                    last_checked = excluded.last_checked,
                    last_price = excluded.last_price,
                    updated_at = excluded.updated_at
                """,
                (
                    canonical_code.strip(),
                    company.strip(),
                    ticker.strip(),
                    source_report.strip(),
                    int(bool(enabled)),
                    lines_json,
                    last_checked.strip()[:10],
                    float(last_price) if last_price is not None else None,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM tracking_price_lines WHERE canonical_code = ?",
                (canonical_code.strip(),),
            ).fetchone()
        return self._serialize_tracking_price_line(row)

    def delete_tracking_price_line(self, canonical_code: str) -> bool:
        code = (canonical_code or "").strip()
        if not code:
            return False
        with self._lock, self._conn() as conn:
            cur = conn.execute(
                "DELETE FROM tracking_price_lines WHERE canonical_code = ?",
                (code,),
            )
            return cur.rowcount > 0

    # ---------- Knowledge OS v2.0 (Phase 1–3) ----------

    @staticmethod
    def _default_loop_scheduler_prefs() -> dict[str, Any]:
        return {
            "enabled": False,
            "target_wiki_id": "yapex_ob",
            "cooldown_days": 90,
            "jobs": {
                "daily_sprout": {
                    "enabled": False,
                    "time": "07:30",
                    "max_items": 1,
                    "last_run_date": "",
                },
                "nightly_curate": {
                    "enabled": False,
                    "time": "03:30",
                    "max_items": 5,
                    "last_run_date": "",
                },
                "cluster_mature": {
                    "enabled": False,
                    "time": "04:00",
                    "max_items": 1,
                    "last_run_date": "",
                },
                "conflict_scan": {
                    "enabled": False,
                    "time": "04:30",
                    "max_items": 2,
                    "last_run_date": "",
                },
                "primary_watch": {
                    "enabled": False,
                    "time": "08:00",
                    "max_items": 6,
                    "scope": "holdings",
                    "enable_ir_web": True,
                    "lookback_days": 7,
                    "last_run_date": "",
                },
            },
        }

    @classmethod
    def _sanitize_loop_scheduler_prefs(cls, raw: dict[str, Any] | None) -> dict[str, Any]:
        base = cls._default_loop_scheduler_prefs()
        if not isinstance(raw, dict):
            return base
        if "enabled" in raw:
            base["enabled"] = bool(raw["enabled"])
        twid = str(raw.get("target_wiki_id") or base["target_wiki_id"]).strip()
        if twid:
            base["target_wiki_id"] = twid
        if "cooldown_days" in raw:
            try:
                base["cooldown_days"] = max(1, min(int(raw["cooldown_days"]), 365))
            except (TypeError, ValueError):
                pass
        raw_jobs = raw.get("jobs")
        if isinstance(raw_jobs, dict):
            for key, default_cfg in base["jobs"].items():
                patch = raw_jobs.get(key)
                if not isinstance(patch, dict):
                    continue
                if "enabled" in patch:
                    default_cfg["enabled"] = bool(patch["enabled"])
                if "time" in patch and isinstance(patch["time"], str):
                    m = re.match(r"^([01]\d|2[0-3]):([0-5]\d)$", patch["time"].strip())
                    if m:
                        default_cfg["time"] = f"{m.group(1)}:{m.group(2)}"
                if "max_items" in patch:
                    try:
                        max_cap = 50 if key == "primary_watch" else 20
                        default_cfg["max_items"] = max(1, min(int(patch["max_items"]), max_cap))
                    except (TypeError, ValueError):
                        pass
                if "last_run_date" in patch and isinstance(patch["last_run_date"], str):
                    default_cfg["last_run_date"] = patch["last_run_date"].strip()[:10]
                if key == "primary_watch":
                    if "scope" in patch and isinstance(patch["scope"], str):
                        sc = patch["scope"].strip().lower()
                        if sc in ("holdings", "all"):
                            default_cfg["scope"] = sc
                    if "enable_ir_web" in patch:
                        default_cfg["enable_ir_web"] = bool(patch["enable_ir_web"])
                    if "lookback_days" in patch:
                        try:
                            default_cfg["lookback_days"] = max(1, min(int(patch["lookback_days"]), 30))
                        except (TypeError, ValueError):
                            pass
        return base

    def get_loop_scheduler_prefs(self) -> dict[str, Any]:
        raw = self.get_setting("loop_scheduler_prefs", {})
        return self._sanitize_loop_scheduler_prefs(raw if isinstance(raw, dict) else {})

    def save_loop_scheduler_prefs(self, patch: dict[str, Any]) -> dict[str, Any]:
        current = self.get_loop_scheduler_prefs()
        if isinstance(patch, dict):
            for key in ("enabled", "target_wiki_id", "cooldown_days"):
                if key in patch and patch[key] is not None:
                    current[key] = patch[key]
            if isinstance(patch.get("jobs"), dict):
                jobs_copy = {k: dict(v) for k, v in current["jobs"].items()}
                for jk, jv in patch["jobs"].items():
                    if jk in jobs_copy and isinstance(jv, dict):
                        for fk, fv in jv.items():
                            if fv is not None:
                                jobs_copy[jk][fk] = fv
                current["jobs"] = jobs_copy
        clean = self._sanitize_loop_scheduler_prefs(current)
        self.set_setting("loop_scheduler_prefs", clean)
        return clean

    @staticmethod
    def _serialize_card_state(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        r = dict(row)
        try:
            used_targets = json.loads(r.get("used_targets_json") or "[]")
            if not isinstance(used_targets, list):
                used_targets = []
        except (TypeError, json.JSONDecodeError):
            used_targets = []
        return {
            "wiki_id": str(r["wiki_id"]),
            "rel_path": str(r["rel_path"]),
            "verdict": str(r.get("verdict") or "normal"),
            "topic_cluster": str(r.get("topic_cluster") or ""),
            "summary_override": str(r.get("summary_override") or ""),
            "manual_use_count": int(r.get("manual_use_count") or 0),
            "rag_hit_count": int(r.get("rag_hit_count") or 0),
            "used_targets": [str(x) for x in used_targets if str(x).strip()],
            "last_sprouted_at": str(r.get("last_sprouted_at") or ""),
            "last_used_at": str(r.get("last_used_at") or ""),
            "updated_at": str(r.get("updated_at") or ""),
        }

    def get_knowledge_card_state(self, wiki_id: str, rel_path: str) -> dict[str, Any] | None:
        with self._lock, self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM knowledge_card_states WHERE wiki_id = ? AND rel_path = ?",
                (wiki_id.strip(), rel_path.strip()),
            ).fetchone()
        return self._serialize_card_state(row) if row is not None else None

    def list_knowledge_card_states(self, wiki_id: str = "") -> dict[tuple[str, str], dict[str, Any]]:
        with self._lock, self._conn() as conn:
            if wiki_id.strip():
                rows = conn.execute(
                    "SELECT * FROM knowledge_card_states WHERE wiki_id = ?",
                    (wiki_id.strip(),),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM knowledge_card_states").fetchall()
        return {(str(r["wiki_id"]), str(r["rel_path"])): self._serialize_card_state(r) for r in rows}

    def upsert_knowledge_card_state(
        self,
        *,
        wiki_id: str,
        rel_path: str,
        verdict: str | None = None,
        topic_cluster: str | None = None,
        summary_override: str | None = None,
        increment_manual_use: bool = False,
        increment_rag_hit: bool = False,
        used_target: str = "",
        last_sprouted_at: str | None = None,
    ) -> dict[str, Any]:
        wid = wiki_id.strip()
        rp = rel_path.strip()
        if not wid or not rp:
            raise ValueError("wiki_id and rel_path are required")
        valid_verdicts = {"normal", "useful", "dismissed"}
        now = utc_now_iso()
        with self._lock, self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM knowledge_card_states WHERE wiki_id = ? AND rel_path = ?",
                (wid, rp),
            ).fetchone()
            cur = self._serialize_card_state(row) if row is not None else {
                "wiki_id": wid,
                "rel_path": rp,
                "verdict": "normal",
                "topic_cluster": "",
                "summary_override": "",
                "manual_use_count": 0,
                "rag_hit_count": 0,
                "used_targets": [],
                "last_sprouted_at": "",
                "last_used_at": "",
                "updated_at": now,
            }
            if verdict is not None:
                v_clean = verdict.strip().lower()
                if v_clean not in valid_verdicts:
                    raise ValueError(f"Unsupported card verdict: {verdict}")
                cur["verdict"] = v_clean
            if topic_cluster is not None:
                cur["topic_cluster"] = topic_cluster.strip()[:60]
            if summary_override is not None:
                cur["summary_override"] = summary_override.strip()[:400]
            if increment_manual_use:
                cur["manual_use_count"] = int(cur["manual_use_count"]) + 1
                cur["last_used_at"] = now
            if increment_rag_hit:
                cur["rag_hit_count"] = int(cur["rag_hit_count"]) + 1
                cur["last_used_at"] = now
            ut = (used_target or "").strip()[:60]
            if ut:
                targets = list(cur["used_targets"])
                if ut not in targets:
                    targets.append(ut)
                cur["used_targets"] = targets[:20]
            if last_sprouted_at is not None:
                cur["last_sprouted_at"] = last_sprouted_at.strip()[:32]
            conn.execute(
                """
                INSERT INTO knowledge_card_states (
                    wiki_id, rel_path, verdict, topic_cluster, summary_override,
                    manual_use_count, rag_hit_count, used_targets_json,
                    last_sprouted_at, last_used_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(wiki_id, rel_path) DO UPDATE SET
                    verdict = excluded.verdict,
                    topic_cluster = excluded.topic_cluster,
                    summary_override = excluded.summary_override,
                    manual_use_count = excluded.manual_use_count,
                    rag_hit_count = excluded.rag_hit_count,
                    used_targets_json = excluded.used_targets_json,
                    last_sprouted_at = excluded.last_sprouted_at,
                    last_used_at = excluded.last_used_at,
                    updated_at = excluded.updated_at
                """,
                (
                    wid,
                    rp,
                    cur["verdict"],
                    cur["topic_cluster"],
                    cur["summary_override"],
                    cur["manual_use_count"],
                    cur["rag_hit_count"],
                    json.dumps(cur["used_targets"], ensure_ascii=False),
                    cur["last_sprouted_at"],
                    cur["last_used_at"],
                    now,
                ),
            )
            fresh = conn.execute(
                "SELECT * FROM knowledge_card_states WHERE wiki_id = ? AND rel_path = ?",
                (wid, rp),
            ).fetchone()
        return self._serialize_card_state(fresh)

    @staticmethod
    def _serialize_card_note(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        r = dict(row)
        try:
            meta = json.loads(r.get("meta_json") or "{}")
            if not isinstance(meta, dict):
                meta = {}
        except (TypeError, json.JSONDecodeError):
            meta = {}
        return {
            "id": str(r["id"]),
            "scope_type": str(r["scope_type"]),
            "wiki_id": str(r.get("wiki_id") or ""),
            "target_id": str(r["target_id"]),
            "note_kind": str(r["note_kind"]),
            "content": str(r["content"]),
            "status": str(r.get("status") or "open"),
            "meta": meta,
            "created_at": str(r["created_at"]),
            "updated_at": str(r["updated_at"]),
        }

    def add_knowledge_card_note(
        self,
        *,
        scope_type: str,
        target_id: str,
        note_kind: str,
        content: str,
        wiki_id: str = "",
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        st = scope_type.strip().lower()
        if st not in ("wiki", "inbox"):
            raise ValueError(f"Unsupported scope_type: {scope_type}")
        nk = note_kind.strip().lower()
        if nk not in ("append", "counter"):
            raise ValueError(f"Unsupported note_kind: {note_kind}")
        body = (content or "").strip()
        if not body:
            raise ValueError("Note content cannot be empty")
        nid = f"kcn-{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()
        with self._lock, self._conn() as conn:
            conn.execute(
                """
                INSERT INTO knowledge_card_notes (
                    id, scope_type, wiki_id, target_id, note_kind,
                    content, status, meta_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'open', ?, ?, ?)
                """,
                (
                    nid,
                    st,
                    wiki_id.strip(),
                    target_id.strip(),
                    nk,
                    body[:8000],
                    json.dumps(meta or {}, ensure_ascii=False),
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM knowledge_card_notes WHERE id = ?", (nid,)).fetchone()
        return self._serialize_card_note(row)

    def list_knowledge_card_notes(
        self,
        *,
        scope_type: str = "",
        wiki_id: str = "",
        target_id: str = "",
        status: str = "",
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if scope_type.strip():
            clauses.append("scope_type = ?")
            params.append(scope_type.strip().lower())
        if wiki_id.strip():
            clauses.append("wiki_id = ?")
            params.append(wiki_id.strip())
        if target_id.strip():
            clauses.append("target_id = ?")
            params.append(target_id.strip())
        if status.strip():
            clauses.append("status = ?")
            params.append(status.strip().lower())
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(int(limit), 500)))
        with self._lock, self._conn() as conn:
            rows = conn.execute(
                f"SELECT * FROM knowledge_card_notes {where} ORDER BY created_at DESC LIMIT ?",
                tuple(params),
            ).fetchall()
        return [self._serialize_card_note(r) for r in rows]

    def mark_knowledge_card_notes_status(
        self,
        *,
        note_ids: list[str] | None = None,
        scope_type: str = "",
        target_id: str = "",
        wiki_id: str = "",
        from_status: str = "open",
        to_status: str = "merged",
    ) -> int:
        if to_status not in ("open", "merged", "archived"):
            raise ValueError(f"Unsupported note status: {to_status}")
        now = utc_now_iso()
        with self._lock, self._conn() as conn:
            if note_ids:
                cleaned = [str(x).strip() for x in note_ids if str(x).strip()]
                if not cleaned:
                    return 0
                ph = ",".join("?" for _ in cleaned)
                cur = conn.execute(
                    f"UPDATE knowledge_card_notes SET status = ?, updated_at = ? WHERE id IN ({ph})",
                    tuple([to_status, now, *cleaned]),
                )
                return int(cur.rowcount or 0)
            clauses = ["status = ?"]
            params: list[Any] = [from_status]
            if scope_type.strip():
                clauses.append("scope_type = ?")
                params.append(scope_type.strip().lower())
            if target_id.strip():
                clauses.append("target_id = ?")
                params.append(target_id.strip())
            if wiki_id.strip():
                clauses.append("wiki_id = ?")
                params.append(wiki_id.strip())
            cur = conn.execute(
                f"UPDATE knowledge_card_notes SET status = ?, updated_at = ? WHERE {' AND '.join(clauses)}",
                tuple([to_status, now, *params]),
            )
            return int(cur.rowcount or 0)

    @staticmethod
    def _serialize_question(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        r = dict(row)
        try:
            linked_docs = json.loads(r.get("linked_docs_json") or "[]")
            if not isinstance(linked_docs, list):
                linked_docs = []
        except (TypeError, json.JSONDecodeError):
            linked_docs = []
        return {
            "id": str(r["id"]),
            "title": str(r["title"]),
            "detail": str(r.get("detail") or ""),
            "source_type": str(r.get("source_type") or "manual"),
            "source_ref": str(r.get("source_ref") or ""),
            "company": str(r.get("company") or ""),
            "topic_cluster": str(r.get("topic_cluster") or ""),
            "status": str(r.get("status") or "open"),
            "linked_docs": [str(x) for x in linked_docs if str(x).strip()],
            "answer_note": str(r.get("answer_note") or ""),
            "created_at": str(r["created_at"]),
            "updated_at": str(r["updated_at"]),
        }

    def create_knowledge_question(
        self,
        *,
        title: str,
        detail: str = "",
        source_type: str = "manual",
        source_ref: str = "",
        company: str = "",
        topic_cluster: str = "",
    ) -> dict[str, Any]:
        t = (title or "").strip()[:200]
        if not t:
            raise ValueError("Question title cannot be empty")
        qid = f"kq-{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()
        with self._lock, self._conn() as conn:
            conn.execute(
                """
                INSERT INTO knowledge_questions (
                    id, title, detail, source_type, source_ref, company,
                    topic_cluster, status, linked_docs_json, answer_note,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'open', '[]', '', ?, ?)
                """,
                (
                    qid,
                    t,
                    (detail or "").strip()[:2000],
                    (source_type or "manual").strip()[:32],
                    (source_ref or "").strip()[:200],
                    (company or "").strip()[:60],
                    (topic_cluster or "").strip()[:60],
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM knowledge_questions WHERE id = ?", (qid,)).fetchone()
        return self._serialize_question(row)

    def get_knowledge_question(self, question_id: str) -> dict[str, Any] | None:
        with self._lock, self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM knowledge_questions WHERE id = ?",
                (question_id.strip(),),
            ).fetchone()
        return self._serialize_question(row) if row is not None else None

    def list_knowledge_questions(self, *, status: str = "", limit: int = 100) -> list[dict[str, Any]]:
        st = (status or "").strip().lower()
        params: list[Any] = []
        where = ""
        if st in ("open", "answered", "archived"):
            where = "WHERE status = ?"
            params.append(st)
        params.append(max(1, min(int(limit), 300)))
        with self._lock, self._conn() as conn:
            rows = conn.execute(
                f"SELECT * FROM knowledge_questions {where} ORDER BY updated_at DESC, created_at DESC LIMIT ?",
                tuple(params),
            ).fetchall()
        return [self._serialize_question(r) for r in rows]

    def update_knowledge_question(
        self,
        question_id: str,
        *,
        title: str | None = None,
        detail: str | None = None,
        status: str | None = None,
        company: str | None = None,
        topic_cluster: str | None = None,
        answer_note: str | None = None,
        add_linked_doc: str = "",
    ) -> dict[str, Any] | None:
        qid = question_id.strip()
        with self._lock, self._conn() as conn:
            row = conn.execute("SELECT * FROM knowledge_questions WHERE id = ?", (qid,)).fetchone()
            if row is None:
                return None
            cur = self._serialize_question(row)
            if title is not None and title.strip():
                cur["title"] = title.strip()[:200]
            if detail is not None:
                cur["detail"] = detail.strip()[:2000]
            if status is not None:
                st = status.strip().lower()
                if st not in ("open", "answered", "archived"):
                    raise ValueError(f"Unsupported question status: {status}")
                cur["status"] = st
            if company is not None:
                cur["company"] = company.strip()[:60]
            if topic_cluster is not None:
                cur["topic_cluster"] = topic_cluster.strip()[:60]
            if answer_note is not None:
                cur["answer_note"] = answer_note.strip()[:2000]
            doc_id = (add_linked_doc or "").strip()
            if doc_id and doc_id not in cur["linked_docs"]:
                cur["linked_docs"].append(doc_id)
                cur["linked_docs"] = cur["linked_docs"][-30:]
            now = utc_now_iso()
            conn.execute(
                """
                UPDATE knowledge_questions
                SET title = ?, detail = ?, status = ?, company = ?,
                    topic_cluster = ?, answer_note = ?, linked_docs_json = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    cur["title"],
                    cur["detail"],
                    cur["status"],
                    cur["company"],
                    cur["topic_cluster"],
                    cur["answer_note"],
                    json.dumps(cur["linked_docs"], ensure_ascii=False),
                    now,
                    qid,
                ),
            )
            fresh = conn.execute("SELECT * FROM knowledge_questions WHERE id = ?", (qid,)).fetchone()
        return self._serialize_question(fresh)

    def create_loop_job_run(
        self,
        *,
        job_key: str,
        trigger: str,
        run_date: str,
        status: str,
        summary: str,
        created_count: int = 0,
        items: list[dict[str, Any]] | None = None,
        error: str = "",
        started_at: str = "",
    ) -> dict[str, Any]:
        rid = f"lrun-{uuid.uuid4().hex[:10]}"
        finished = utc_now_iso()
        started = started_at or finished
        item_list = items if isinstance(items, list) else []
        with self._lock, self._conn() as conn:
            conn.execute(
                """
                INSERT INTO loop_job_runs (
                    id, job_key, trigger, run_date, status, summary,
                    created_count, items_json, error, started_at, finished_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rid,
                    job_key.strip(),
                    trigger.strip(),
                    run_date.strip()[:10],
                    status.strip(),
                    (summary or "")[:500],
                    int(created_count),
                    json.dumps(item_list, ensure_ascii=False),
                    (error or "")[:500],
                    started,
                    finished,
                ),
            )
        return {
            "id": rid,
            "job_key": job_key.strip(),
            "trigger": trigger.strip(),
            "run_date": run_date.strip()[:10],
            "status": status.strip(),
            "summary": (summary or "")[:500],
            "created_count": int(created_count),
            "items": item_list,
            "error": (error or "")[:500],
            "started_at": started,
            "finished_at": finished,
        }

    def list_loop_job_runs(self, *, job_key: str = "", limit: int = 30) -> list[dict[str, Any]]:
        params: list[Any] = []
        where = ""
        if job_key.strip():
            where = "WHERE job_key = ?"
            params.append(job_key.strip())
        params.append(max(1, min(int(limit), 100)))
        with self._lock, self._conn() as conn:
            rows = conn.execute(
                f"SELECT * FROM loop_job_runs {where} ORDER BY started_at DESC LIMIT ?",
                tuple(params),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            try:
                items = json.loads(r["items_json"] or "[]")
                if not isinstance(items, list):
                    items = []
            except (TypeError, json.JSONDecodeError):
                items = []
            out.append(
                {
                    "id": str(r["id"]),
                    "job_key": str(r["job_key"]),
                    "trigger": str(r["trigger"]),
                    "run_date": str(r["run_date"]),
                    "status": str(r["status"]),
                    "summary": str(r["summary"] or ""),
                    "created_count": int(r["created_count"] or 0),
                    "items": items,
                    "error": str(r["error"] or ""),
                    "started_at": str(r["started_at"]),
                    "finished_at": str(r["finished_at"]),
                }
            )
        return out
