"""Regression tests for source-verified code audit fixes."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path
from typing import Any

import httpx
import pymupdf
import pytest
from fastapi.testclient import TestClient

from ai_desk.config import Settings
from ai_desk.db import DeskStore
from ai_desk.filing_annotator import FilingAnnotationManager
from ai_desk.inbox_store import InboxStore
from ai_desk.server import create_app
from ai_desk.wiki_index import WikiIndexManager
from ai_desk.writeback import WritebackError, apply_writeback


def _make_settings(tmp_path: Path, **extra: Any) -> Settings:
    data_dir = tmp_path / "data"
    ir_dir = tmp_path / "ir_materials"
    ob_scripts = tmp_path / "ob_scripts"
    data_dir.mkdir(parents=True, exist_ok=True)
    ir_dir.mkdir(parents=True, exist_ok=True)
    ob_scripts.mkdir(parents=True, exist_ok=True)
    return Settings(
        data_dir=data_dir,
        ir_materials_dir=ir_dir,
        ob_wiki_scripts_dir=ob_scripts,
        gemini_dock_archive_dir=tmp_path / "gd_archive",
        writeback_trigger_hooks=False,
        **extra,
    )


def _create_two_page_pdf(pdf_path: Path) -> None:
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    for idx, text in enumerate(
        (
            "Tencent 2026 interim revenue reached 320 billion CNY with 11 percent growth and strong operating cash flow across core gaming and advertising segments.",
            "Capital expenditure reached 81 billion CNY reflecting continued investment in AI computing infrastructure and cloud platform capacity for future demand.",
        ),
        start=1,
    ):
        page = doc.new_page(width=595, height=842)
        page.insert_text((60, 80), f"Page {idx}: {text}", fontsize=11)
    doc.save(str(pdf_path))
    doc.close()


def test_generic_writeback_rejects_path_traversal(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    store = DeskStore(cfg)
    index_mgr = WikiIndexManager()
    wiki_root = tmp_path / "generic_wiki"
    wiki_root.mkdir(parents=True)
    (wiki_root / "index.md").write_text("# Index\n", encoding="utf-8")
    (wiki_root / "log.md").write_text("# Log\n", encoding="utf-8")

    store.upsert_wiki(
        wiki_id="gen_wiki",
        name="Generic Wiki",
        root_path=str(wiki_root),
        entry_page="index.md",
        schema_page="",
        log_page="../escape-log.md",
    )

    escaped_md = tmp_path / "escaped.md"
    escaped_log = tmp_path / "escape-log.md"
    escaped_log.write_text("# Outside Log\n", encoding="utf-8")

    with pytest.raises(WritebackError):
        asyncio.run(
            apply_writeback(
                cfg,
                store,
                index_mgr,
                wiki_id="gen_wiki",
                intent="update_live",
                title="Traversal Test",
                markdown="Should not escape root.",
                page_type="research",
                target_name="../escaped.md",
            )
        )
    assert not escaped_md.exists()

    run = asyncio.run(
        apply_writeback(
            cfg,
            store,
            index_mgr,
            wiki_id="gen_wiki",
            intent="new_topic",
            title="Safe Topic",
            markdown="Inside root only.",
            page_type="research",
            target_name="Safe Topic",
        )
    )
    assert run["status"] == "committed"
    assert escaped_log.read_text(encoding="utf-8") == "# Outside Log\n"


def test_cors_blocks_untrusted_origin_and_allows_localhost(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("WIKI_DESK_CORS_ORIGINS", raising=False)
    cfg = _make_settings(tmp_path)
    app = create_app(cfg)
    client = TestClient(app)

    r_evil = client.get("/api/health", headers={"Origin": "https://evil.example"})
    assert r_evil.status_code == 200
    assert "access-control-allow-origin" not in r_evil.headers

    r_evil_preflight = client.options(
        "/api/settings",
        headers={
            "Origin": "https://evil.example",
            "Access-Control-Request-Method": "PUT",
        },
    )
    assert "access-control-allow-origin" not in r_evil_preflight.headers

    r_local = client.get("/api/health", headers={"Origin": "http://localhost:5173"})
    assert r_local.status_code == 200
    assert r_local.headers.get("access-control-allow-origin") == "http://localhost:5173"

    r_local_preflight = client.options(
        "/api/settings",
        headers={
            "Origin": "http://127.0.0.1:8785",
            "Access-Control-Request-Method": "PUT",
        },
    )
    assert r_local_preflight.headers.get("access-control-allow-origin") == "http://127.0.0.1:8785"

    monkeypatch.setenv("WIKI_DESK_CORS_ORIGINS", "https://allowed.example, https://desk.tailnet.ts.net")
    cfg_extra = _make_settings(tmp_path / "extra")
    client_extra = TestClient(create_app(cfg_extra))
    r_allowed = client_extra.get("/api/health", headers={"Origin": "https://allowed.example"})
    assert r_allowed.headers.get("access-control-allow-origin") == "https://allowed.example"


def test_delete_qa_thread_cascades_to_qa_messages(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    store = DeskStore(cfg)
    thread = store.create_qa_thread(scope_type="wiki", scope_id="w1", title="Cascade Check")
    store.append_qa_message(thread_id=thread["id"], role="user", content="Question 1")
    store.append_qa_message(thread_id=thread["id"], role="assistant", content="Answer 1")

    assert store.delete_qa_thread(thread["id"]) is True

    con = sqlite3.connect(str(cfg.db_path))
    try:
        cnt = con.execute("SELECT COUNT(*) FROM qa_messages WHERE thread_id = ?", (thread["id"],)).fetchone()[0]
    finally:
        con.close()
    assert cnt == 0


def test_inbox_store_connect_closes_connection(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    inbox = InboxStore(cfg)

    with inbox._connect() as con:
        assert con.execute("SELECT 1").fetchone()[0] == 1
    with pytest.raises(sqlite3.ProgrammingError):
        con.execute("SELECT 1")

    captured: list[sqlite3.Connection] = []
    with pytest.raises(RuntimeError, match="boom"):
        with inbox._connect() as con2:
            captured.append(con2)
            raise RuntimeError("boom")
    with pytest.raises(sqlite3.ProgrammingError):
        captured[0].execute("SELECT 1")


def test_full_scan_counts_reused_inflight_pages(tmp_path: Path) -> None:
    async def _run() -> dict[str, Any]:
        cfg = _make_settings(tmp_path)
        store = DeskStore(cfg)
        index_mgr = WikiIndexManager()

        wiki_root = tmp_path / "wiki"
        (wiki_root / "entities").mkdir(parents=True)
        (wiki_root / "index.md").write_text("# Index\n", encoding="utf-8")
        (wiki_root / "entities" / "Tencent.md").write_text(
            "---\ntitle: Tencent\ntype: entity\n---\n\n# Tencent\nCore gaming and AI capex.\n",
            encoding="utf-8",
        )
        wiki = store.upsert_wiki(wiki_id="w_scan", name="Scan Wiki", root_path=str(wiki_root))
        snap = index_mgr.get_snapshot(wiki)

        rel_pdf = "hk00700/sample.pdf"
        _create_two_page_pdf(cfg.ir_materials_dir / rel_pdf)

        store.save_llm_config(
            profiles=[
                {
                    "id": "mock-oai",
                    "name": "Mock OAI",
                    "protocol": "openai_compatible",
                    "base_url": "http://127.0.0.1:9/v1",
                    "model": "mock-flash",
                    "requires_api_key": False,
                }
            ],
            default_profile_id="mock-oai",
            task_routes={"annotate": "mock-oai"},
        )

        page1_started = asyncio.Event()

        async def _handler(request: httpx.Request) -> httpx.Response:
            body_txt = request.content.decode("utf-8", errors="ignore")
            if "Page 1:" in body_txt:
                page1_started.set()
                await asyncio.sleep(0.25)
                payload = {
                    "annotations": [
                        {
                            "quote": "revenue reached 320 billion CNY",
                            "reason": "Core revenue growth",
                            "category": "corroborate",
                            "echoes_wiki_paths": [],
                        }
                    ]
                }
            else:
                await asyncio.sleep(0.05)
                payload = {
                    "annotations": [
                        {
                            "quote": "Capital expenditure reached 81 billion CNY",
                            "reason": "AI capex scale",
                            "category": "risk",
                            "echoes_wiki_paths": [],
                        }
                    ]
                }
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": json.dumps(payload, ensure_ascii=False)}}]},
            )

        annotator = FilingAnnotationManager(cfg, store, llm_transport=httpx.MockTransport(_handler))
        try:
            await annotator.schedule_prepass(
                snap,
                wiki_id="w_scan",
                entity_path="entities/Tencent.md",
                filing_path=rel_pdf,
                current_page=1,
                window_ahead=1,
                include_core=False,
            )
            await asyncio.wait_for(page1_started.wait(), timeout=2.0)

            await annotator.start_full_scan(
                snap,
                wiki_id="w_scan",
                entity_path="entities/Tencent.md",
                filing_path=rel_pdf,
                force=False,
                concurrency=2,
            )

            job: dict[str, Any] | None = None
            for _ in range(80):
                job = annotator.get_job_status(
                    wiki_id="w_scan",
                    entity_path="entities/Tencent.md",
                    filing_path=rel_pdf,
                )
                if job and not job["running"]:
                    break
                await asyncio.sleep(0.05)
            assert job is not None
            return job
        finally:
            await annotator.shutdown()

    job = asyncio.run(_run())
    assert job["running"] is False
    assert job["target_pages"] == 2
    assert job["completed_pages"] == 2
    assert job["failed_pages"] == 0
    assert job["annotations_added"] >= 1


def _create_four_page_pdf(pdf_path: Path) -> None:
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    for idx in range(1, 5):
        page = doc.new_page(width=595, height=842)
        page.insert_text(
            (60, 80),
            f"Page {idx}: Tencent interim financials revenue operating margin capex guidance cash flow and cloud growth details.",
            fontsize=11,
        )
    doc.save(str(pdf_path))
    doc.close()


def test_prepass_reuses_per_doc_semaphore_under_rapid_page_flips(tmp_path: Path) -> None:
    async def _run() -> int:
        cfg = _make_settings(tmp_path)
        store = DeskStore(cfg)
        index_mgr = WikiIndexManager()

        wiki_root = tmp_path / "wiki"
        (wiki_root / "entities").mkdir(parents=True)
        (wiki_root / "index.md").write_text("# Index\n", encoding="utf-8")
        (wiki_root / "entities" / "Tencent.md").write_text(
            "---\ntitle: Tencent\ntype: entity\n---\n\n# Tencent\nCore metrics.\n",
            encoding="utf-8",
        )
        wiki = store.upsert_wiki(wiki_id="w_sem", name="Sem Wiki", root_path=str(wiki_root))
        snap = index_mgr.get_snapshot(wiki)

        rel_pdf = "hk00700/four.pdf"
        _create_four_page_pdf(cfg.ir_materials_dir / rel_pdf)

        store.save_filing_prefs({"concurrency": 1})
        store.save_llm_config(
            profiles=[
                {
                    "id": "mock-oai",
                    "name": "Mock OAI",
                    "protocol": "openai_compatible",
                    "base_url": "http://127.0.0.1:9/v1",
                    "model": "mock-flash",
                    "requires_api_key": False,
                }
            ],
            default_profile_id="mock-oai",
            task_routes={"annotate": "mock-oai"},
        )

        active_calls = 0
        max_active_calls = 0

        async def _handler(_request: httpx.Request) -> httpx.Response:
            nonlocal active_calls, max_active_calls
            active_calls += 1
            max_active_calls = max(max_active_calls, active_calls)
            try:
                await asyncio.sleep(0.08)
                return httpx.Response(
                    200,
                    json={"choices": [{"message": {"content": json.dumps({"annotations": []})}}]},
                )
            finally:
                active_calls -= 1

        annotator = FilingAnnotationManager(cfg, store, llm_transport=httpx.MockTransport(_handler))
        try:
            for start_pg in (1, 2, 3):
                await annotator.schedule_prepass(
                    snap,
                    wiki_id="w_sem",
                    entity_path="entities/Tencent.md",
                    filing_path=rel_pdf,
                    current_page=start_pg,
                    window_ahead=1,
                    include_core=False,
                )

            for _ in range(120):
                inflight = annotator.get_inflight_pages(
                    wiki_id="w_sem",
                    entity_path="entities/Tencent.md",
                    filing_path=rel_pdf,
                )
                if not inflight:
                    break
                await asyncio.sleep(0.02)
            assert not annotator.get_inflight_pages(
                wiki_id="w_sem",
                entity_path="entities/Tencent.md",
                filing_path=rel_pdf,
            )
            return max_active_calls
        finally:
            await annotator.shutdown()

    assert asyncio.run(_run()) == 1


def test_schema_migrations_upgrade_legacy_db_and_stay_idempotent(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    con = sqlite3.connect(str(cfg.db_path))
    try:
        con.executescript(
            """
            CREATE TABLE writeback_runs (
                id TEXT PRIMARY KEY,
                wiki_id TEXT NOT NULL,
                thread_id TEXT NOT NULL DEFAULT '',
                intent TEXT NOT NULL DEFAULT 'auto',
                commit_before TEXT NOT NULL DEFAULT '',
                commit_after TEXT NOT NULL DEFAULT '',
                target_paths_json TEXT NOT NULL DEFAULT '[]',
                diff_summary TEXT NOT NULL DEFAULT '',
                lint_report_json TEXT NOT NULL DEFAULT '{}',
                status TEXT NOT NULL DEFAULT 'pending',
                error TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE filing_page_scans (
                wiki_id TEXT NOT NULL,
                entity_path TEXT NOT NULL DEFAULT '',
                filing_path TEXT NOT NULL,
                page_number INTEGER NOT NULL,
                source_mode TEXT NOT NULL DEFAULT 'pre_pass',
                model_label TEXT NOT NULL DEFAULT '',
                annotation_count INTEGER NOT NULL DEFAULT 0,
                scanned_at TEXT NOT NULL,
                PRIMARY KEY (wiki_id, entity_path, filing_path, page_number)
            );
            CREATE TABLE inbox_documents (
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
                backend_meta TEXT
            );
            """
        )
        con.commit()
    finally:
        con.close()

    DeskStore(cfg)
    InboxStore(cfg)

    con = sqlite3.connect(str(cfg.db_path))
    try:
        wb_cols = {r[1] for r in con.execute("PRAGMA table_info(writeback_runs)").fetchall()}
        fps_cols = {r[1] for r in con.execute("PRAGMA table_info(filing_page_scans)").fetchall()}
        inbox_cols = {r[1] for r in con.execute("PRAGMA table_info(inbox_documents)").fetchall()}
        assert {"message_id", "title", "draft_json", "revert_commit"}.issubset(wb_cols)
        assert {"status", "error_msg"}.issubset(fps_cols)
        assert {
            "review_status",
            "ingested_wiki_id",
            "ingested_run_id",
            "ingested_paths_json",
            "ingested_at",
            "ingest_meta_json",
        }.issubset(inbox_cols)

        rows_before = con.execute("SELECT version, applied_at FROM schema_migrations ORDER BY version").fetchall()
        assert [r[0] for r in rows_before] == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13]
    finally:
        con.close()

    DeskStore(cfg)
    con = sqlite3.connect(str(cfg.db_path))
    try:
        rows_after = con.execute("SELECT version, applied_at FROM schema_migrations ORDER BY version").fetchall()
        assert rows_after == rows_before
    finally:
        con.close()


def test_schema_migrations_standalone_inbox_then_desk_store(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    InboxStore(cfg)

    con = sqlite3.connect(str(cfg.db_path))
    try:
        versions_first = [r[0] for r in con.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall()]
        assert versions_first == [3]
    finally:
        con.close()

    DeskStore(cfg)
    con = sqlite3.connect(str(cfg.db_path))
    try:
        versions_second = [r[0] for r in con.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall()]
        assert versions_second == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13]
    finally:
        con.close()


def test_schema_migrations_upgrade_from_prod_v6_preserves_wikis(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    # Seed a DB that already applied Phase F1 v6 (wiki_profiles_linked_wikis_col)
    from ai_desk.db import SCHEMA_SQL

    con = sqlite3.connect(str(cfg.db_path))
    try:
        con.executescript(SCHEMA_SQL)
        con.execute(
            """
            CREATE TABLE schema_migrations (
                version INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                applied_at TEXT NOT NULL
            )
            """
        )
        for ver, name in (
            (1, "writeback_runs_audit_cols"),
            (2, "filing_page_scans_status_cols"),
            (3, "inbox_documents_review_and_ingest_cols"),
            (4, "qa_messages_mode_and_meta_cols"),
            (5, "qa_threads_gd_conv_col"),
            (6, "wiki_profiles_linked_wikis_col"),
        ):
            con.execute(
                "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, '2026-12-22T02:00:54Z')",
                (ver, name),
            )
        con.execute(
            """
            INSERT INTO wiki_profiles (
                id, name, root_path, entry_page, schema_page, agents_page, log_page,
                pinned_pages_json, include_top_json, linked_wiki_ids_json,
                sort_order, created_at, updated_at
            ) VALUES (
                'yapex_ob', 'yapex_ob', ?, 'index.md', 'SCHEMA.md', '', 'log.md',
                '[]', '[]', '["warren_buffett_wiki"]', 0, '2026-12-22T00:00:00Z', '2026-12-22T00:00:00Z'
            )
            """,
            (str(tmp_path / "yapex_ob"),),
        )
        con.commit()
    finally:
        con.close()

    store = DeskStore(cfg)
    con = sqlite3.connect(str(cfg.db_path))
    try:
        vers = [(r[0], r[1]) for r in con.execute("SELECT version, name FROM schema_migrations ORDER BY version").fetchall()]
        assert [v for v, _ in vers] == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13]
        assert dict(vers)[6] == "wiki_profiles_linked_wikis_col"
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert {
            "research_runs",
            "research_steps",
            "research_batches",
            "curation_runs",
            "tracking_items",
            "tracking_assumptions",
            "tracking_price_lines",
            "knowledge_card_states",
            "knowledge_card_notes",
            "knowledge_questions",
            "loop_job_runs",
        }.issubset(tables)
        qa_cols = {r[1] for r in con.execute("PRAGMA table_info(qa_threads)").fetchall()}
        assert {"curated_message_count", "curated_at"}.issubset(qa_cols)
    finally:
        con.close()
    w = store.get_wiki("yapex_ob")
    assert w is not None and w["linked_wiki_ids"] == ["warren_buffett_wiki"]
