"""SQLite + filesystem inbox document store (compatible with ask-ai-inline /api/docs and /d/{doc_id})."""

from __future__ import annotations

import base64
import binascii
import json
import os
import re
import secrets
import shutil
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import unquote

from .config import Settings
from .inbox_renderer import detect_format, extract_text_from_html, infer_title_from_html, render_markdown_text
from .migrations import apply_schema_migrations

DOC_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{3,47}$")
VALID_REVIEW_STATUSES = frozenset({"pending", "ingested", "rejected"})
ALLOWED_ASSET_EXTS = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".svg",
        ".ico",
        ".bmp",
        ".css",
        ".js",
        ".mjs",
        ".woff",
        ".woff2",
        ".ttf",
        ".otf",
        ".json",
    }
)
_UNSET = object()


class DocumentNotFoundError(Exception):
    pass


class InvalidDocumentError(ValueError):
    pass


class AccessDeniedError(Exception):
    pass


class PayloadTooLargeError(Exception):
    pass


def validate_doc_id(doc_id: str) -> str:
    cleaned = (doc_id or "").strip()
    if not DOC_ID_RE.match(cleaned):
        raise DocumentNotFoundError(f"Unknown or invalid document id: {doc_id!r}")
    return cleaned


def _safe_asset_relpath(raw_rel: str, *, strip_assets_prefix: bool = False) -> Path:
    if not raw_rel or "\x00" in raw_rel:
        raise AccessDeniedError("Empty or invalid asset path")
    decoded = unquote(raw_rel).replace("\\", "/")
    if "\x00" in decoded or decoded.startswith("/"):
        raise AccessDeniedError("Absolute or invalid asset path is forbidden")
    if strip_assets_prefix and decoded.startswith("assets/"):
        decoded = decoded[len("assets/") :]
    parts = [p for p in decoded.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        raise AccessDeniedError("Path traversal in asset path is forbidden")
    rel = Path(*parts)
    ext = rel.suffix.lower()
    if ext not in ALLOWED_ASSET_EXTS:
        raise AccessDeniedError(f"Asset extension not permitted: {ext or '(none)'}")
    return rel


class InboxStore:
    """Stores submitted HTML/Markdown report snapshots in ai_desk.sqlite and inbox_docs/."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.docs_dir = settings.inbox_docs_dir
        self.db_path = settings.db_path
        self._lock = threading.Lock()
        self._init_storage()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        con = sqlite3.connect(str(self.db_path), timeout=15.0, check_same_thread=False)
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

    def _init_storage(self) -> None:
        self.docs_dir.mkdir(parents=True, exist_ok=True)
        with self._lock, self._connect() as con:
            con.execute("PRAGMA journal_mode=WAL;")
            con.execute(
                """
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
                """
            )
            apply_schema_migrations(con)
            con.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_inbox_recency
                ON inbox_documents(pinned DESC, last_opened_at DESC, updated_at DESC);
                """
            )
            con.commit()

    @staticmethod
    def _parse_json_dict(raw: Any) -> dict[str, Any] | None:
        if isinstance(raw, dict):
            return raw
        if not isinstance(raw, str) or not raw.strip():
            return None
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return None
        return parsed if isinstance(parsed, dict) else None

    @classmethod
    def _serialize(cls, row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        r = dict(row)
        doc_id = r["doc_id"]
        last_asked = r["last_asked_at"]
        last_interacted = max(
            float(r["last_opened_at"] or 0.0),
            float(last_asked or 0.0),
            float(r["updated_at"] or 0.0),
        )
        raw_paths = r.get("ingested_paths_json") or "[]"
        try:
            ingested_paths = json.loads(raw_paths)
        except json.JSONDecodeError:
            ingested_paths = []
        if not isinstance(ingested_paths, list):
            ingested_paths = []
        review_status = str(r.get("review_status") or "pending").strip() or "pending"
        if review_status not in VALID_REVIEW_STATUSES:
            review_status = "pending"
        return {
            "doc_id": doc_id,
            "title": r["title"],
            "format": r["format"],
            "source_key": r["source_key"],
            "source_hint": r["source_hint"],
            "thread_id": r["thread_id"],
            "thread_link": r["thread_link"],
            "question_count": int(r["question_count"] or 0),
            "pinned": bool(r["pinned"]),
            "byte_size": int(r["byte_size"] or 0),
            "created_at": float(r["created_at"]),
            "updated_at": float(r["updated_at"]),
            "last_opened_at": float(r["last_opened_at"]),
            "last_asked_at": float(last_asked) if last_asked is not None else None,
            "last_interacted_at": last_interacted,
            "backend": (r.get("backend") or "t3"),
            "backend_meta": cls._parse_json_dict(r.get("backend_meta")),
            "review_status": review_status,
            "ingested_wiki_id": r.get("ingested_wiki_id") or "",
            "ingested_run_id": r.get("ingested_run_id") or "",
            "ingested_paths": [str(p) for p in ingested_paths if str(p).strip()],
            "ingested_at": float(r["ingested_at"]) if r.get("ingested_at") is not None else None,
            "ingest_meta": cls._parse_json_dict(r.get("ingest_meta_json")),
            "url_path": f"/d/{doc_id}",
            "raw_url": f"/d/{doc_id}/raw",
        }

    def _decode_assets(self, assets: dict[str, str] | None, html_bytes_len: int) -> list[tuple[Path, bytes]]:
        if not assets:
            return []
        if not isinstance(assets, dict):
            raise InvalidDocumentError("assets must be a mapping of relative path -> base64 data")

        decoded: list[tuple[Path, bytes]] = []
        total_bytes = html_bytes_len
        for raw_key, b64_val in assets.items():
            rel = _safe_asset_relpath(str(raw_key), strip_assets_prefix=True)
            if not isinstance(b64_val, str) or not b64_val.strip():
                raise InvalidDocumentError(f"Asset {raw_key!r} must be a non-empty base64 string")
            payload_str = b64_val.strip()
            if payload_str.startswith("data:") and "," in payload_str:
                payload_str = payload_str.split(",", 1)[1]
            try:
                raw_bytes = base64.b64decode(payload_str, validate=True)
            except (binascii.Error, ValueError) as exc:
                raise InvalidDocumentError(f"Invalid base64 data for asset {raw_key!r}: {exc}") from exc
            total_bytes += len(raw_bytes)
            if total_bytes > self.settings.inbox_max_content_bytes:
                raise PayloadTooLargeError("Submitted document and assets exceed max_content_bytes")
            decoded.append((rel, raw_bytes))
        return decoded

    def _write_doc_files(
        self,
        doc_id: str,
        rendered_html: str,
        context_text: str,
        raw_markdown: str | None,
        assets: list[tuple[Path, bytes]],
    ) -> int:
        doc_dir = self.docs_dir / doc_id
        staging_dir = self.docs_dir / f".staging-{doc_id}-{os.getpid()}-{threading.get_ident()}"
        if staging_dir.exists():
            shutil.rmtree(staging_dir, ignore_errors=True)
        staging_dir.mkdir(parents=True, exist_ok=True)
        try:
            html_bytes = rendered_html.encode("utf-8")
            ctx_bytes = context_text.encode("utf-8")
            (staging_dir / "index.html").write_bytes(html_bytes)
            (staging_dir / "context.txt").write_bytes(ctx_bytes)
            if raw_markdown is not None:
                (staging_dir / "source.md").write_text(raw_markdown, encoding="utf-8")

            assets_root = staging_dir / "assets"
            total_asset_bytes = 0
            for rel, data in assets:
                target = assets_root / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
                total_asset_bytes += len(data)

            if doc_dir.exists():
                backup_dir = self.docs_dir / f".backup-{doc_id}-{os.getpid()}"
                if backup_dir.exists():
                    shutil.rmtree(backup_dir, ignore_errors=True)
                os.replace(doc_dir, backup_dir)
                try:
                    os.replace(staging_dir, doc_dir)
                except Exception:
                    os.replace(backup_dir, doc_dir)
                    raise
                shutil.rmtree(backup_dir, ignore_errors=True)
            else:
                os.replace(staging_dir, doc_dir)
            return len(html_bytes) + total_asset_bytes
        finally:
            if staging_dir.exists():
                shutil.rmtree(staging_dir, ignore_errors=True)

    def _prune_overflow_locked(self, con: sqlite3.Connection) -> list[str]:
        keep = max(1, int(self.settings.inbox_retention_limit))
        rows = con.execute(
            """
            SELECT doc_id FROM inbox_documents
            WHERE pinned = 0
            ORDER BY MAX(last_opened_at, COALESCE(last_asked_at, 0), updated_at) DESC, doc_id DESC
            LIMIT -1 OFFSET ?
            """,
            (keep,),
        ).fetchall()
        pruned_ids: list[str] = []
        for r in rows:
            old_id = r["doc_id"]
            con.execute("DELETE FROM inbox_documents WHERE doc_id = ?", (old_id,))
            pruned_ids.append(old_id)
        return pruned_ids

    def submit_document(
        self,
        *,
        content: str,
        format: str = "auto",
        title: str | None = None,
        source_key: str | None = None,
        source_hint: str | None = None,
        assets: dict[str, str] | None = None,
        reset_thread: bool = False,
        companion_backend: str | None = None,
        geminidock_meta: dict[str, Any] | None = None,
        ingest_meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not isinstance(content, str) or not content.strip():
            raise InvalidDocumentError("Document content cannot be empty")
        raw_bytes_len = len(content.encode("utf-8"))
        if raw_bytes_len > self.settings.inbox_max_content_bytes:
            raise PayloadTooLargeError("Document content exceeds max_content_bytes")
        leading = content.lstrip("\ufeff").lstrip()
        if leading.startswith("%PDF-") or "\x00" in content[:4096]:
            raise InvalidDocumentError(
                "检测到原始 PDF 或二进制内容，不能按纯文本投稿，请通过文件上传接口（/api/docs/upload）上传原件"
            )

        norm_backend: str | None = None
        if companion_backend is not None and str(companion_backend).strip():
            norm_backend = str(companion_backend).strip().lower()
        meta_json = json.dumps(geminidock_meta, ensure_ascii=False) if isinstance(geminidock_meta, dict) else None
        ingest_meta_json = json.dumps(ingest_meta, ensure_ascii=False) if isinstance(ingest_meta, dict) else None

        fmt = detect_format(content, format)
        title_clean = (title or "").strip() or None
        raw_md: str | None = None
        if fmt == "markdown":
            rendered_html, resolved_title = render_markdown_text(content, title=title_clean)
            context_text = content.strip()
            raw_md = content.lstrip("\ufeff")
        else:
            rendered_html = content
            resolved_title = title_clean or infer_title_from_html(content)
            context_text = extract_text_from_html(content) or content.strip()
        resolved_title = resolved_title[:160]

        decoded_assets = self._decode_assets(assets, raw_bytes_len)

        src_key = (source_key or "").strip() or None
        src_hint = (source_hint or "").strip() or None
        now = time.time()
        pruned_ids: list[str] = []

        with self._lock, self._connect() as con:
            existing = None
            if src_key:
                existing = con.execute(
                    "SELECT * FROM inbox_documents WHERE source_key = ?",
                    (src_key,),
                ).fetchone()

            if existing is not None:
                doc_id = existing["doc_id"]
                byte_size = self._write_doc_files(doc_id, rendered_html, context_text, raw_md, decoded_assets)
                existing_backend = existing["backend"] or "t3"
                next_backend = norm_backend or existing_backend
                next_meta_json = meta_json if geminidock_meta is not None else existing["backend_meta"]
                if reset_thread:
                    con.execute(
                        """
                        UPDATE inbox_documents
                        SET title = ?, format = ?, source_hint = ?,
                            thread_id = NULL, thread_link = NULL, question_count = 0,
                            byte_size = ?, updated_at = ?, last_opened_at = ?,
                            backend = ?, backend_meta = ?,
                            review_status = 'pending', ingested_wiki_id = '',
                            ingested_run_id = '', ingested_paths_json = '[]',
                            ingested_at = NULL,
                            ingest_meta_json = COALESCE(?, ingest_meta_json)
                        WHERE doc_id = ?
                        """,
                        (
                            resolved_title,
                            fmt,
                            src_hint or existing["source_hint"],
                            byte_size,
                            now,
                            now,
                            next_backend,
                            next_meta_json,
                            ingest_meta_json,
                            doc_id,
                        ),
                    )
                else:
                    con.execute(
                        """
                        UPDATE inbox_documents
                        SET title = ?, format = ?, source_hint = COALESCE(?, source_hint),
                            byte_size = ?, updated_at = ?, last_opened_at = ?,
                            backend = ?, backend_meta = ?,
                            ingest_meta_json = COALESCE(?, ingest_meta_json)
                        WHERE doc_id = ?
                        """,
                        (
                            resolved_title,
                            fmt,
                            src_hint,
                            byte_size,
                            now,
                            now,
                            next_backend,
                            next_meta_json,
                            ingest_meta_json,
                            doc_id,
                        ),
                    )
            else:
                doc_id = secrets.token_hex(5)
                while con.execute("SELECT 1 FROM inbox_documents WHERE doc_id = ?", (doc_id,)).fetchone():
                    doc_id = secrets.token_hex(5)
                byte_size = self._write_doc_files(doc_id, rendered_html, context_text, raw_md, decoded_assets)
                eff_backend = norm_backend or "t3"
                con.execute(
                    """
                    INSERT INTO inbox_documents (
                        doc_id, title, format, source_key, source_hint,
                        thread_id, thread_link, question_count, pinned,
                        byte_size, created_at, updated_at, last_opened_at, last_asked_at,
                        backend, backend_meta, review_status, ingested_wiki_id,
                        ingested_run_id, ingested_paths_json, ingested_at, ingest_meta_json
                    ) VALUES (?, ?, ?, ?, ?, NULL, NULL, 0, 0, ?, ?, ?, ?, NULL, ?, ?, 'pending', '', '', '[]', NULL, ?)
                    """,
                    (
                        doc_id,
                        resolved_title,
                        fmt,
                        src_key,
                        src_hint,
                        byte_size,
                        now,
                        now,
                        now,
                        eff_backend,
                        meta_json,
                        ingest_meta_json,
                    ),
                )
                pruned_ids = self._prune_overflow_locked(con)

            row = con.execute("SELECT * FROM inbox_documents WHERE doc_id = ?", (doc_id,)).fetchone()
            con.commit()
            for old_id in pruned_ids:
                shutil.rmtree(self.docs_dir / old_id, ignore_errors=True)
            return self._serialize(row)

    @staticmethod
    def classify_channel(doc: dict[str, Any]) -> str:
        meta = doc.get("ingest_meta")
        if isinstance(meta, dict):
            ch = str(meta.get("loop_channel") or "").strip().lower()
            if ch in ("sprout", "mature", "curate", "conflict", "primary_watch", "external"):
                return ch
        hint = str(doc.get("source_hint") or "").strip()
        title = str(doc.get("title") or "").strip()
        if "一手信息追踪" in hint or title.startswith("[一手追踪]"):
            return "primary_watch"
        if "夜班发芽" in hint or "本地发芽" in hint or title.startswith("[发芽]"):
            return "sprout"
        if "聚类催熟" in hint or "概念催熟" in hint or title.startswith("[催熟]"):
            return "mature"
        if "夜间自动沉淀" in hint or "对话萃取" in hint or title.startswith("[沉淀]"):
            return "curate"
        if "冲突裁决" in hint or "反驳舱" in hint or title.startswith("[冲突") or title.startswith("🔴 [冲突"):
            return "conflict"
        return "external"

    def list_recent(
        self,
        *,
        limit: int | None = None,
        query: str = "",
        status: str = "all",
        channel: str = "all",
    ) -> list[dict[str, Any]]:
        eff_limit = self.settings.inbox_history_limit if limit is None else int(limit)
        eff_limit = max(1, min(eff_limit, 200))
        q_norm = (query or "").strip().lower()
        st_clean = (status or "all").strip().lower()
        ch_clean = (channel or "all").strip().lower()

        clauses: list[str] = []
        params: list[Any] = []
        if st_clean in VALID_REVIEW_STATUSES:
            clauses.append("review_status = ?")
            params.append(st_clean)
        if q_norm:
            like = f"%{q_norm}%"
            clauses.append(
                "(LOWER(title) LIKE ? OR LOWER(COALESCE(source_hint, '')) LIKE ? OR LOWER(doc_id) LIKE ?)"
            )
            params.extend([like, like, like])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql_limit = (
            max(eff_limit, self.settings.inbox_retention_limit)
            if ch_clean in ("sprout", "mature", "curate", "conflict", "primary_watch", "external")
            else eff_limit
        )
        params.append(sql_limit)

        with self._lock, self._connect() as con:
            rows = con.execute(
                f"""
                SELECT * FROM inbox_documents
                {where_sql}
                ORDER BY pinned DESC, MAX(last_opened_at, COALESCE(last_asked_at, 0), updated_at) DESC, doc_id DESC
                LIMIT ?
                """,
                params,
            ).fetchall()
        docs = [self._serialize(r) for r in rows]
        if ch_clean in ("sprout", "mature", "curate", "conflict", "primary_watch", "external"):
            docs = [d for d in docs if self.classify_channel(d) == ch_clean][:eff_limit]
        return docs

    def count_by_channel(self, *, status: str = "pending") -> dict[str, int]:
        st_clean = (status or "pending").strip().lower()
        counts = {
            "all": 0,
            "sprout": 0,
            "mature": 0,
            "curate": 0,
            "conflict": 0,
            "primary_watch": 0,
            "external": 0,
        }
        with self._lock, self._connect() as con:
            if st_clean in VALID_REVIEW_STATUSES:
                rows = con.execute(
                    "SELECT * FROM inbox_documents WHERE review_status = ?",
                    (st_clean,),
                ).fetchall()
            else:
                rows = con.execute("SELECT * FROM inbox_documents").fetchall()
        for r in rows:
            doc = self._serialize(r)
            ch = self.classify_channel(doc)
            counts["all"] += 1
            counts[ch] = counts.get(ch, 0) + 1
        return counts

    def update_ingest_meta(self, doc_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        clean_id = validate_doc_id(doc_id)
        if not isinstance(patch, dict):
            raise InvalidDocumentError("ingest_meta patch must be a dict")
        with self._lock, self._connect() as con:
            row = con.execute("SELECT * FROM inbox_documents WHERE doc_id = ?", (clean_id,)).fetchone()
            if row is None:
                raise DocumentNotFoundError(f"Document not found: {clean_id}")
            cur = self._parse_json_dict(row["ingest_meta_json"]) or {}
            cur.update(patch)
            con.execute(
                "UPDATE inbox_documents SET ingest_meta_json = ?, updated_at = ? WHERE doc_id = ?",
                (json.dumps(cur, ensure_ascii=False), time.time(), clean_id),
            )
            con.commit()
            updated = con.execute("SELECT * FROM inbox_documents WHERE doc_id = ?", (clean_id,)).fetchone()
        return self._serialize(updated)

    def count_by_status(self) -> dict[str, int]:
        counts = {"all": 0, "pending": 0, "ingested": 0, "rejected": 0}
        with self._lock, self._connect() as con:
            rows = con.execute(
                "SELECT review_status, COUNT(*) AS cnt FROM inbox_documents GROUP BY review_status"
            ).fetchall()
        for r in rows:
            st = str(r["review_status"] or "pending").strip()
            cnt = int(r["cnt"] or 0)
            counts["all"] += cnt
            if st in counts:
                counts[st] += cnt
            else:
                counts["pending"] += cnt
        return counts

    def get_doc(self, doc_id: str, *, touch: bool = False) -> dict[str, Any]:
        clean_id = validate_doc_id(doc_id)
        with self._lock, self._connect() as con:
            row = con.execute("SELECT * FROM inbox_documents WHERE doc_id = ?", (clean_id,)).fetchone()
            if row is None:
                raise DocumentNotFoundError(f"Document not found: {clean_id}")
            if touch:
                now = time.time()
                con.execute(
                    "UPDATE inbox_documents SET last_opened_at = ? WHERE doc_id = ?",
                    (now, clean_id),
                )
                con.commit()
                row = con.execute("SELECT * FROM inbox_documents WHERE doc_id = ?", (clean_id,)).fetchone()
        return self._serialize(row)

    def update_doc(
        self,
        doc_id: str,
        *,
        pinned: bool | None = None,
        title: str | None = None,
        review_status: str | None = None,
        thread_id: Any = _UNSET,
        thread_link: Any = _UNSET,
    ) -> dict[str, Any]:
        clean_id = validate_doc_id(doc_id)
        with self._lock, self._connect() as con:
            row = con.execute("SELECT * FROM inbox_documents WHERE doc_id = ?", (clean_id,)).fetchone()
            if row is None:
                raise DocumentNotFoundError(f"Document not found: {clean_id}")

            updates: list[str] = []
            params: list[Any] = []
            if pinned is not None:
                updates.append("pinned = ?")
                params.append(1 if pinned else 0)
            if title is not None:
                t_clean = title.strip()
                if not t_clean:
                    raise InvalidDocumentError("Document title cannot be empty")
                updates.append("title = ?")
                params.append(t_clean[:160])
            if review_status is not None:
                rs = review_status.strip().lower()
                if rs not in VALID_REVIEW_STATUSES:
                    raise InvalidDocumentError(f"Invalid review_status: {review_status}")
                updates.append("review_status = ?")
                params.append(rs)
            cleared_thread = False
            if thread_id is not _UNSET:
                if thread_id is None or str(thread_id).strip() == "":
                    cleared_thread = True
                    updates.extend(["thread_id = NULL", "thread_link = NULL", "question_count = 0"])
                else:
                    updates.append("thread_id = ?")
                    params.append(str(thread_id).strip())
            if thread_link is not _UNSET and not cleared_thread:
                link_clean = str(thread_link).strip() if thread_link else None
                updates.append("thread_link = ?")
                params.append(link_clean)

            if updates:
                params.append(clean_id)
                con.execute(f"UPDATE inbox_documents SET {', '.join(updates)} WHERE doc_id = ?", params)
                con.commit()
                row = con.execute("SELECT * FROM inbox_documents WHERE doc_id = ?", (clean_id,)).fetchone()
        return self._serialize(row)

    def replace_markdown_content(
        self,
        doc_id: str,
        *,
        content: str,
        title: str | None = None,
        ingest_meta_patch: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        clean_id = validate_doc_id(doc_id)
        if not isinstance(content, str) or not content.strip():
            raise InvalidDocumentError("Document content cannot be empty")
        raw_bytes_len = len(content.encode("utf-8"))
        if raw_bytes_len > self.settings.inbox_max_content_bytes:
            raise PayloadTooLargeError("Document content exceeds max_content_bytes")
        leading = content.lstrip("\ufeff").lstrip()
        if leading.startswith("%PDF-") or "\x00" in content[:4096]:
            raise InvalidDocumentError("检测到二进制内容，不能按 Markdown 文本保存")

        with self._lock, self._connect() as con:
            row = con.execute("SELECT * FROM inbox_documents WHERE doc_id = ?", (clean_id,)).fetchone()
            if row is None:
                raise DocumentNotFoundError(f"Document not found: {clean_id}")
            if str(row["format"] or "").lower() != "markdown":
                raise InvalidDocumentError("仅支持整理 Markdown 文本稿件，HTML 原稿不可直接改写")

            existing_title = str(row["title"] or "").strip()
            title_arg = (title or "").strip() or existing_title or None
            rendered_html, resolved_title = render_markdown_text(content, title=title_arg)
            resolved_title = resolved_title[:160]
            context_text = content.strip()
            raw_md = content.lstrip("\ufeff")

            # Preserve existing doc assets by copying them into staging before atomic swap
            doc_dir = self.docs_dir / clean_id
            staging_dir = self.docs_dir / f".staging-{clean_id}-{os.getpid()}-{threading.get_ident()}"
            if staging_dir.exists():
                shutil.rmtree(staging_dir, ignore_errors=True)
            staging_dir.mkdir(parents=True, exist_ok=True)
            try:
                html_bytes = rendered_html.encode("utf-8")
                ctx_bytes = context_text.encode("utf-8")
                (staging_dir / "index.html").write_bytes(html_bytes)
                (staging_dir / "context.txt").write_bytes(ctx_bytes)
                (staging_dir / "source.md").write_text(raw_md, encoding="utf-8")

                total_asset_bytes = 0
                existing_assets = doc_dir / "assets"
                if existing_assets.is_dir():
                    dst_assets = staging_dir / "assets"
                    shutil.copytree(existing_assets, dst_assets)
                    for fp in dst_assets.rglob("*"):
                        if fp.is_file():
                            total_asset_bytes += fp.stat().st_size

                if doc_dir.exists():
                    backup_dir = self.docs_dir / f".backup-{clean_id}-{os.getpid()}"
                    if backup_dir.exists():
                        shutil.rmtree(backup_dir, ignore_errors=True)
                    os.replace(doc_dir, backup_dir)
                    try:
                        os.replace(staging_dir, doc_dir)
                    except Exception:
                        os.replace(backup_dir, doc_dir)
                        raise
                    shutil.rmtree(backup_dir, ignore_errors=True)
                else:
                    os.replace(staging_dir, doc_dir)
                byte_size = len(html_bytes) + total_asset_bytes
            finally:
                if staging_dir.exists():
                    shutil.rmtree(staging_dir, ignore_errors=True)

            merged_meta = self._parse_json_dict(row["ingest_meta_json"]) or {}
            if isinstance(ingest_meta_patch, dict):
                merged_meta.update(ingest_meta_patch)
            next_meta_json = json.dumps(merged_meta, ensure_ascii=False) if merged_meta else row["ingest_meta_json"]
            now = time.time()
            con.execute(
                """
                UPDATE inbox_documents
                SET title = ?, byte_size = ?, updated_at = ?, ingest_meta_json = ?
                WHERE doc_id = ?
                """,
                (resolved_title, byte_size, now, next_meta_json, clean_id),
            )
            con.commit()
            updated = con.execute("SELECT * FROM inbox_documents WHERE doc_id = ?", (clean_id,)).fetchone()
        return self._serialize(updated)

    def delete_doc(self, doc_id: str) -> None:
        clean_id = validate_doc_id(doc_id)
        with self._lock, self._connect() as con:
            cur = con.execute("DELETE FROM inbox_documents WHERE doc_id = ?", (clean_id,))
            if cur.rowcount == 0:
                raise DocumentNotFoundError(f"Document not found: {clean_id}")
            con.commit()
        shutil.rmtree(self.docs_dir / clean_id, ignore_errors=True)

    def batch_update_docs(
        self,
        doc_ids: list[str],
        *,
        pinned: bool | None = None,
        review_status: str | None = None,
        skip_ingested_for_status: bool = True,
    ) -> dict[str, Any]:
        unique_ids = list(dict.fromkeys(str(i) for i in doc_ids))
        if not unique_ids:
            raise InvalidDocumentError("请至少选择 1 篇稿件")
        if pinned is None and review_status is None:
            raise InvalidDocumentError("批量更新必须指定 pinned 或 review_status")

        norm_status: str | None = None
        if review_status is not None:
            norm_status = review_status.strip().lower()
            if norm_status == "ingested":
                raise InvalidDocumentError(
                    "批量修改审阅状态仅支持 pending / rejected，入库请使用 ingest 动作"
                )
            if norm_status not in ("pending", "rejected"):
                raise InvalidDocumentError(f"Invalid review_status: {review_status}")

        results: list[dict[str, Any]] = []
        succeeded = 0
        skipped = 0
        failed = 0

        with self._lock, self._connect() as con:
            for raw_id in unique_ids:
                try:
                    clean_id = validate_doc_id(raw_id)
                except DocumentNotFoundError as exc:
                    results.append({"doc_id": raw_id, "status": "error", "reason": str(exc)})
                    failed += 1
                    continue

                row = con.execute(
                    "SELECT * FROM inbox_documents WHERE doc_id = ?",
                    (clean_id,),
                ).fetchone()
                if row is None:
                    results.append(
                        {"doc_id": clean_id, "status": "skipped", "reason": "文档不存在或已删除"}
                    )
                    skipped += 1
                    continue

                cur_status = str(row["review_status"] or "pending").strip()
                cur_pinned = bool(row["pinned"])

                if (
                    norm_status is not None
                    and skip_ingested_for_status
                    and cur_status == "ingested"
                ):
                    results.append(
                        {
                            "doc_id": clean_id,
                            "status": "skipped",
                            "reason": "已入库稿件不可直接更改审阅状态，请使用 Git 回滚",
                            "doc": self._serialize(row),
                        }
                    )
                    skipped += 1
                    continue

                updates: list[str] = []
                params: list[Any] = []
                if pinned is not None and cur_pinned != pinned:
                    updates.append("pinned = ?")
                    params.append(1 if pinned else 0)
                if norm_status is not None and cur_status != norm_status:
                    updates.append("review_status = ?")
                    params.append(norm_status)

                if not updates:
                    results.append(
                        {
                            "doc_id": clean_id,
                            "status": "skipped",
                            "reason": "状态未变化",
                            "doc": self._serialize(row),
                        }
                    )
                    skipped += 1
                    continue

                params.append(clean_id)
                con.execute(
                    f"UPDATE inbox_documents SET {', '.join(updates)} WHERE doc_id = ?",
                    params,
                )
                updated_row = con.execute(
                    "SELECT * FROM inbox_documents WHERE doc_id = ?",
                    (clean_id,),
                ).fetchone()
                results.append(
                    {
                        "doc_id": clean_id,
                        "status": "ok",
                        "doc": self._serialize(updated_row),
                    }
                )
                succeeded += 1
            con.commit()

        return {
            "requested": len(unique_ids),
            "succeeded": succeeded,
            "skipped": skipped,
            "failed": failed,
            "results": results,
            "counts": self.count_by_status(),
        }

    def batch_delete_docs(self, doc_ids: list[str]) -> dict[str, Any]:
        unique_ids = list(dict.fromkeys(str(i) for i in doc_ids))
        if not unique_ids:
            raise InvalidDocumentError("请至少选择 1 篇稿件")

        results: list[dict[str, Any]] = []
        deleted_ids: list[str] = []
        succeeded = 0
        skipped = 0
        failed = 0

        with self._lock, self._connect() as con:
            for raw_id in unique_ids:
                try:
                    clean_id = validate_doc_id(raw_id)
                except DocumentNotFoundError as exc:
                    results.append({"doc_id": raw_id, "status": "error", "reason": str(exc)})
                    failed += 1
                    continue

                cur = con.execute("DELETE FROM inbox_documents WHERE doc_id = ?", (clean_id,))
                if cur.rowcount == 0:
                    results.append(
                        {"doc_id": clean_id, "status": "skipped", "reason": "文档不存在或已删除"}
                    )
                    skipped += 1
                else:
                    deleted_ids.append(clean_id)
                    results.append({"doc_id": clean_id, "status": "ok"})
                    succeeded += 1
            con.commit()

        for did in deleted_ids:
            shutil.rmtree(self.docs_dir / did, ignore_errors=True)

        return {
            "requested": len(unique_ids),
            "succeeded": succeeded,
            "skipped": skipped,
            "failed": failed,
            "results": results,
            "deleted_ids": deleted_ids,
            "counts": self.count_by_status(),
        }

    def record_question(self, doc_id: str) -> None:
        clean_id = validate_doc_id(doc_id)
        now = time.time()
        with self._lock, self._connect() as con:
            con.execute(
                "UPDATE inbox_documents SET question_count = question_count + 1, last_asked_at = ? WHERE doc_id = ?",
                (now, clean_id),
            )
            con.commit()

    def mark_ingested(
        self,
        doc_id: str,
        *,
        wiki_id: str,
        run_id: str,
        target_paths: list[str],
    ) -> dict[str, Any]:
        clean_id = validate_doc_id(doc_id)
        now = time.time()
        cleaned_paths = [str(p).strip() for p in target_paths if str(p).strip()]
        with self._lock, self._connect() as con:
            row = con.execute("SELECT 1 FROM inbox_documents WHERE doc_id = ?", (clean_id,)).fetchone()
            if row is None:
                raise DocumentNotFoundError(f"Document not found: {clean_id}")
            con.execute(
                """
                UPDATE inbox_documents
                SET review_status = 'ingested',
                    ingested_wiki_id = ?,
                    ingested_run_id = ?,
                    ingested_paths_json = ?,
                    ingested_at = ?,
                    updated_at = ?
                WHERE doc_id = ?
                """,
                (
                    wiki_id.strip(),
                    run_id.strip(),
                    json.dumps(cleaned_paths, ensure_ascii=False),
                    now,
                    now,
                    clean_id,
                ),
            )
            con.commit()
            updated = con.execute("SELECT * FROM inbox_documents WHERE doc_id = ?", (clean_id,)).fetchone()
        return self._serialize(updated)

    def mark_reverted_by_run_id(self, run_id: str) -> list[str]:
        rid = (run_id or "").strip()
        if not rid:
            return []
        now = time.time()
        with self._lock, self._connect() as con:
            rows = con.execute(
                "SELECT doc_id FROM inbox_documents WHERE ingested_run_id = ?",
                (rid,),
            ).fetchall()
            doc_ids = [str(r["doc_id"]) for r in rows]
            if doc_ids:
                con.execute(
                    """
                    UPDATE inbox_documents
                    SET review_status = 'pending',
                        ingested_wiki_id = '',
                        ingested_run_id = '',
                        ingested_paths_json = '[]',
                        ingested_at = NULL,
                        updated_at = ?
                    WHERE ingested_run_id = ?
                    """,
                    (now, rid),
                )
                con.commit()
        return doc_ids

    def get_raw_html_path(self, doc_id: str) -> Path:
        clean_id = validate_doc_id(doc_id)
        self.get_doc(clean_id, touch=False)
        html_path = self.docs_dir / clean_id / "index.html"
        if not html_path.is_file():
            raise DocumentNotFoundError(f"Rendered HTML missing for document: {clean_id}")
        return html_path

    def read_source_markdown(self, doc_id: str) -> str | None:
        clean_id = validate_doc_id(doc_id)
        md_path = self.docs_dir / clean_id / "source.md"
        if md_path.is_file():
            return md_path.read_text(encoding="utf-8", errors="replace")
        return None

    def read_context_text(self, doc_id: str) -> str:
        clean_id = validate_doc_id(doc_id)
        ctx_path = self.docs_dir / clean_id / "context.txt"
        if ctx_path.is_file():
            return ctx_path.read_text(encoding="utf-8", errors="replace")
        return ""

    def get_asset_path(self, doc_id: str, rel_path: str) -> Path:
        clean_id = validate_doc_id(doc_id)
        self.get_doc(clean_id, touch=False)
        rel = _safe_asset_relpath(rel_path, strip_assets_prefix=False)
        assets_root = (self.docs_dir / clean_id / "assets").resolve()
        candidate = (assets_root / rel).resolve()
        if not candidate.is_relative_to(assets_root):
            raise AccessDeniedError("Asset path escapes document directory")
        if not candidate.is_file():
            raise DocumentNotFoundError(f"Asset not found: {rel_path}")
        return candidate
