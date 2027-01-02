"""Versioned, idempotent SQLite schema migrations for AI Desk."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Callable

SCHEMA_MIGRATIONS_DDL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    applied_at TEXT NOT NULL
);
"""


def _default_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table_name,),
    ).fetchone()
    return row is not None


def _ensure_columns(
    conn: sqlite3.Connection,
    table_name: str,
    columns: tuple[tuple[str, str], ...],
) -> None:
    existing = {
        str(r[1]) for r in conn.execute(f"PRAGMA table_info({table_name})").fetchall()
    }
    for col_name, col_ddl in columns:
        if col_name not in existing:
            conn.execute(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_ddl}")


def _migrate_v6_linked_wikis(conn: sqlite3.Connection) -> None:
    _ensure_columns(
        conn,
        "wiki_profiles",
        (("linked_wiki_ids_json", "TEXT NOT NULL DEFAULT '[]'"),),
    )
    rows = {
        str(r[0]): r[1]
        for r in conn.execute(
            "SELECT id, linked_wiki_ids_json FROM wiki_profiles WHERE id IN ('yapex_ob', 'warren_buffett_wiki')"
        ).fetchall()
    }
    if "yapex_ob" in rows and "warren_buffett_wiki" in rows:
        cur_val = rows["yapex_ob"]
        if cur_val is None or str(cur_val).strip() in ("", "[]"):
            conn.execute(
                "UPDATE wiki_profiles SET linked_wiki_ids_json = '[\"warren_buffett_wiki\"]' WHERE id = 'yapex_ob'"
            )


MigrationFn = Callable[[sqlite3.Connection], None]

MIGRATIONS: tuple[tuple[int, str, str, MigrationFn], ...] = (
    (
        1,
        "writeback_runs_audit_cols",
        "writeback_runs",
        lambda c: _ensure_columns(
            c,
            "writeback_runs",
            (
                ("message_id", "TEXT NOT NULL DEFAULT ''"),
                ("title", "TEXT NOT NULL DEFAULT ''"),
                ("draft_json", "TEXT NOT NULL DEFAULT '{}'"),
                ("revert_commit", "TEXT NOT NULL DEFAULT ''"),
            ),
        ),
    ),
    (
        2,
        "filing_page_scans_status_cols",
        "filing_page_scans",
        lambda c: _ensure_columns(
            c,
            "filing_page_scans",
            (
                ("status", "TEXT NOT NULL DEFAULT 'ok'"),
                ("error_msg", "TEXT NOT NULL DEFAULT ''"),
            ),
        ),
    ),
    (
        3,
        "inbox_documents_review_and_ingest_cols",
        "inbox_documents",
        lambda c: _ensure_columns(
            c,
            "inbox_documents",
            (
                ("review_status", "TEXT NOT NULL DEFAULT 'pending'"),
                ("ingested_wiki_id", "TEXT NOT NULL DEFAULT ''"),
                ("ingested_run_id", "TEXT NOT NULL DEFAULT ''"),
                ("ingested_paths_json", "TEXT NOT NULL DEFAULT '[]'"),
                ("ingested_at", "REAL"),
                ("ingest_meta_json", "TEXT"),
            ),
        ),
    ),
    (
        4,
        "qa_messages_mode_and_meta_cols",
        "qa_messages",
        lambda c: _ensure_columns(
            c,
            "qa_messages",
            (
                ("mode", "TEXT NOT NULL DEFAULT 'qa'"),
                ("meta_json", "TEXT NOT NULL DEFAULT '{}'"),
            ),
        ),
    ),
    (
        5,
        "qa_threads_gd_conv_col",
        "qa_threads",
        lambda c: _ensure_columns(
            c,
            "qa_threads",
            (
                ("gd_conv_id", "TEXT"),
            ),
        ),
    ),
    (
        6,
        "wiki_profiles_linked_wikis_col",
        "wiki_profiles",
        _migrate_v6_linked_wikis,
    ),
    (
        7,
        "research_runs_and_steps_tables",
        "qa_threads",
        lambda c: c.executescript(
            """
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
                error TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                finished_at TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_research_runs_updated
            ON research_runs(updated_at DESC);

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
            """
        ),
    ),
    (
        8,
        "nightly_curator_tables_and_watermarks",
        "qa_threads",
        lambda c: (
            _ensure_columns(
                c,
                "qa_threads",
                (
                    ("curated_message_count", "INTEGER NOT NULL DEFAULT 0"),
                    ("curated_at", "TEXT"),
                ),
            ),
            c.executescript(
                """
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
                """
            ),
        ),
    ),
    (
        9,
        "tracked_companies_table",
        "qa_threads",
        lambda c: c.executescript(
            """
            CREATE TABLE IF NOT EXISTS tracked_companies (
                canonical_code TEXT PRIMARY KEY,
                symbol TEXT NOT NULL,
                name TEXT NOT NULL DEFAULT '',
                market TEXT NOT NULL DEFAULT '',
                tier TEXT NOT NULL DEFAULT '观察',
                tracking_enabled INTEGER NOT NULL DEFAULT 1,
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
            """
        ),
    ),
    (
        10,
        "portfolio_tracker_ledger",
        "qa_threads",
        lambda c: _migrate_v10_portfolio_tracker(c),
    ),
    (
        11,
        "knowledge_loop_tables",
        "qa_threads",
        lambda c: _migrate_v11_knowledge_loop(c),
    ),
    (
        12,
        "primary_watch_tables",
        "tracked_companies",
        lambda c: _migrate_v12_primary_watch(c),
    ),
    (
        13,
        "research_fastpath_gate_and_batches",
        "research_runs",
        lambda c: _migrate_v13_research_fastpath(c),
    ),
)


def _migrate_v12_primary_watch(conn: sqlite3.Connection) -> None:
    _ensure_columns(
        conn,
        "tracked_companies",
        (
            ("watch_policy", "TEXT NOT NULL DEFAULT 'auto'"),
            ("alias_codes_json", "TEXT NOT NULL DEFAULT '[]'"),
        ),
    )
    conn.executescript(
        """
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
    )


def _migrate_v13_research_fastpath(conn: sqlite3.Connection) -> None:
    _ensure_columns(
        conn,
        "research_runs",
        (
            ("batch_id", "TEXT NOT NULL DEFAULT ''"),
            ("topology", "TEXT NOT NULL DEFAULT 'risk_first_gate'"),
            ("risk_gate_json", "TEXT NOT NULL DEFAULT '{}'"),
            ("human_decision_json", "TEXT NOT NULL DEFAULT '{}'"),
            ("timing_json", "TEXT NOT NULL DEFAULT '{}'"),
        ),
    )
    conn.executescript(
        """
        CREATE INDEX IF NOT EXISTS idx_research_runs_batch_id
        ON research_runs(batch_id);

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
        """
    )


def _migrate_v11_knowledge_loop(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS knowledge_card_states (
            wiki_id TEXT NOT NULL,
            rel_path TEXT NOT NULL,
            verdict TEXT NOT NULL DEFAULT 'normal',
            topic_cluster TEXT NOT NULL DEFAULT '',
            summary_override TEXT NOT NULL DEFAULT '',
            manual_use_count INTEGER NOT NULL DEFAULT 0,
            rag_hit_count INTEGER NOT NULL DEFAULT 0,
            used_targets_json TEXT NOT NULL DEFAULT '[]',
            last_sprouted_at TEXT NOT NULL DEFAULT '',
            last_used_at TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL,
            PRIMARY KEY (wiki_id, rel_path)
        );
        CREATE INDEX IF NOT EXISTS idx_kcard_states_wiki_verdict
        ON knowledge_card_states(wiki_id, verdict);

        CREATE TABLE IF NOT EXISTS knowledge_card_notes (
            id TEXT PRIMARY KEY,
            scope_type TEXT NOT NULL,
            wiki_id TEXT NOT NULL DEFAULT '',
            target_id TEXT NOT NULL,
            note_kind TEXT NOT NULL,
            content TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open',
            meta_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_kcard_notes_target
        ON knowledge_card_notes(scope_type, target_id, status, created_at DESC);

        CREATE TABLE IF NOT EXISTS knowledge_questions (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            detail TEXT NOT NULL DEFAULT '',
            source_type TEXT NOT NULL DEFAULT 'manual',
            source_ref TEXT NOT NULL DEFAULT '',
            company TEXT NOT NULL DEFAULT '',
            topic_cluster TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'open',
            linked_docs_json TEXT NOT NULL DEFAULT '[]',
            answer_note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_kquestions_status
        ON knowledge_questions(status, updated_at DESC);

        CREATE TABLE IF NOT EXISTS loop_job_runs (
            id TEXT PRIMARY KEY,
            job_key TEXT NOT NULL,
            trigger TEXT NOT NULL DEFAULT 'manual',
            run_date TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'done',
            summary TEXT NOT NULL DEFAULT '',
            created_count INTEGER NOT NULL DEFAULT 0,
            items_json TEXT NOT NULL DEFAULT '[]',
            error TEXT NOT NULL DEFAULT '',
            started_at TEXT NOT NULL,
            finished_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_loop_job_runs_job_date
        ON loop_job_runs(job_key, run_date DESC, started_at DESC);
        """
    )


def _migrate_v10_portfolio_tracker(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS tracked_companies (
            canonical_code TEXT PRIMARY KEY,
            symbol TEXT NOT NULL,
            name TEXT NOT NULL DEFAULT '',
            market TEXT NOT NULL DEFAULT '',
            currency TEXT NOT NULL DEFAULT '',
            tier TEXT NOT NULL DEFAULT '观察',
            tracking_enabled INTEGER NOT NULL DEFAULT 1,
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
        """
    )
    _ensure_columns(
        conn,
        "tracked_companies",
        (
            ("currency", "TEXT NOT NULL DEFAULT ''"),
            ("added_at", "TEXT NOT NULL DEFAULT ''"),
            ("frozen_since", "TEXT NOT NULL DEFAULT ''"),
        ),
    )
    conn.executescript(
        """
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
        """
    )


def apply_schema_migrations(
    conn: sqlite3.Connection,
    now_iso: str | None = None,
) -> list[int]:
    """Apply pending versioned schema migrations for tables present in conn."""
    conn.execute(SCHEMA_MIGRATIONS_DDL)
    applied = {
        int(r[0]) for r in conn.execute("SELECT version FROM schema_migrations").fetchall()
    }
    ts = now_iso or _default_now_iso()
    newly_applied: list[int] = []
    for version, name, required_table, fn in MIGRATIONS:
        if version in applied or not _table_exists(conn, required_table):
            continue
        fn(conn)
        conn.execute(
            "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
            (version, name, ts),
        )
        newly_applied.append(version)
    return newly_applied
