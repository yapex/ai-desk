"""Phase 3 ir-materials discovery, PyMuPDF PDF inspection, text extraction, and bounding-box quote locator."""

from __future__ import annotations

import os
import re
import threading
import uuid
from pathlib import Path
from typing import Any

import httpx
import pymupdf

from .config import Settings
from .mineru_client import (
    convert_pdf_via_mineru,
    find_deferred_section_for_page,
    get_pdf_queue_tasks,
    has_meaningful_markdown_content,
    has_page_markers,
    has_unfinished_auto_sections,
    join_pages_markdown,
    locate_quote_in_markdown,
    merge_pages_into_progressive_markdown,
    parse_deferred_sections,
    parse_page_range_spec,
    prioritize_pdf_in_mineru,
    slice_markdown_page,
    splice_deferred_section,
)
from .wiki_index import WikiIndexSnapshot, WikiPageNotFoundError, WikiPageRecord, WikiSecurityError

ALLOWED_FILING_EXTS = frozenset({".pdf", ".md", ".txt", ".html", ".htm"})
SHORT_DOC_MAX_PAGES = 20
_HTML_COMMENT_STRIP_RE = re.compile(r"<!--.*?-->", re.DOTALL)

_CODE_IN_PATH_RE = re.compile(r"ir-materials/([A-Za-z0-9_-]+)", re.IGNORECASE)
_HK_TICKER_RE = re.compile(r"\b(\d{4,5})\.HK\b", re.IGNORECASE)
_SH_TICKER_RE = re.compile(r"\b(6\d{5}|9\d{5})\.SH\b", re.IGNORECASE)
_SZ_TICKER_RE = re.compile(r"\b([03]\d{5})\.SZ\b", re.IGNORECASE)
_US_TICKER_RE = re.compile(r"\b([A-Z]{2,5})\.(?:US|N|O|OQ)\b")
_YEAR_QUARTER_RE = re.compile(r"(20\d{2})(?:Q([1-4])|[_-]?(H1|an|interim|ar))?", re.IGNORECASE)

_CORE_SECTION_RULES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (
        "highlights",
        "财务摘要 / 主席报告",
        (
            "财务摘要",
            "財務摘要",
            "业绩摘要",
            "業績摘要",
            "财务概要",
            "財務概要",
            "主要财务数据",
            "主要財務數據",
            "主要会计数据",
            "主要會計數據",
            "financial highlights",
            "key financials",
            "主席报告",
            "主席報告",
            "chairman",
        ),
    ),
    (
        "mda",
        "管理层讨论与分析 (MD&A)",
        (
            "管理层讨论",
            "管理層討論",
            "业务回顾",
            "業務回顧",
            "经营情况讨论",
            "經營情況討論",
            "md&a",
            "management discussion",
            "business review",
        ),
    ),
    (
        "segments",
        "分部资料与收入构成",
        (
            "分部资料",
            "分部資料",
            "分部信息",
            "分部資訊",
            "分部报告",
            "分部報告",
            "综合收益表",
            "綜合收益表",
            "segment",
            "revenue breakdown",
        ),
    ),
    (
        "cashflow",
        "现金流量与资本开支",
        (
            "现金流量",
            "現金流量",
            "资本开支",
            "資本開支",
            "综合现金流量",
            "綜合現金流量",
            "capital expenditure",
            "cash flow",
            "liquidity",
        ),
    ),
)

_PDF_META_CACHE: dict[tuple[str, int, int], dict[str, Any]] = {}
_PDF_META_CACHE_LOCK = threading.Lock()
_FILING_MD_LOCKS: dict[str, threading.Lock] = {}
_FILING_MD_LOCKS_GUARD = threading.Lock()


def _get_filing_md_lock(pdf_path: Path) -> threading.Lock:
    key = str(pdf_path.resolve())
    with _FILING_MD_LOCKS_GUARD:
        lock = _FILING_MD_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _FILING_MD_LOCKS[key] = lock
        return lock


def resolve_safe_filing_path(settings: Settings, rel_path: str) -> Path:
    """Strictly contain relative paths inside settings.ir_materials_dir (raises WikiSecurityError on escape)."""
    base = settings.ir_materials_dir.expanduser().resolve()
    raw = (rel_path or "").strip().replace("\\", "/")
    if not raw or "\x00" in raw:
        raise WikiSecurityError("无效的材料路径")
    if Path(raw).is_absolute():
        raise WikiSecurityError("材料路径必须为相对路径")
    candidate = (base / raw).resolve()
    if candidate == base or not candidate.is_relative_to(base):
        raise WikiSecurityError(f"禁止越权访问目录外材料：{rel_path}")
    if candidate.suffix.lower() not in ALLOWED_FILING_EXTS:
        raise WikiSecurityError(f"不支持的材料文件类型：{candidate.suffix or '(无扩展名)'}")
    return candidate


def require_existing_filing_path(settings: Settings, rel_path: str) -> Path:
    candidate = resolve_safe_filing_path(settings, rel_path)
    if not candidate.is_file():
        raise WikiPageNotFoundError(f"材料文件不存在：{rel_path}")
    return candidate


def _classify_material_file(rel_posix: str) -> str:
    low = rel_posix.lower()
    if low.endswith(".pdf"):
        return "pdf"
    if "/transcripts/" in low or "transcript" in low or "纪要" in low or "电话会" in low:
        return "transcript"
    return "report"


def _sort_key_for_filename(name: str, mtime: float) -> tuple[int, int, float, str]:
    m = _YEAR_QUARTER_RE.search(name)
    year = int(m.group(1)) if m else 0
    sub = 0
    if m:
        if m.group(2):
            sub = int(m.group(2)) * 10
        elif m.group(3):
            tag = m.group(3).lower()
            sub = 40 if tag in ("an", "ar") else (25 if tag in ("h1", "interim") else 10)
    return (-year, -sub, -mtime, name)


def _list_company_dir_materials(ir_root: Path, code_dir: Path) -> list[dict[str, Any]]:
    if not code_dir.is_dir():
        return []
    pdf_stems_by_dir: dict[Path, set[str]] = {}
    md_stems_by_dir: dict[Path, set[str]] = {}
    collected: list[tuple[Path, str]] = []

    for sub_root in (code_dir, code_dir / "transcripts"):
        if not sub_root.is_dir():
            continue
        for entry in sub_root.iterdir():
            if not entry.is_file():
                continue
            name = entry.name
            if name.startswith(".") or name.startswith("_"):
                continue
            ext = entry.suffix.lower()
            if ext not in ALLOWED_FILING_EXTS:
                continue
            if ext == ".pdf":
                pdf_stems_by_dir.setdefault(sub_root, set()).add(entry.stem)
            elif ext == ".md" and _read_usable_markdown(entry) is not None:
                md_stems_by_dir.setdefault(sub_root, set()).add(entry.stem)
            collected.append((entry, ext))

    items: list[dict[str, Any]] = []
    for entry, ext in collected:
        # Fold sibling .txt and .md matching a .pdf stem so the catalog never lists duplicates.
        if ext in (".txt", ".md") and entry.stem in pdf_stems_by_dir.get(entry.parent, set()):
            continue
        rel_posix = entry.relative_to(ir_root).as_posix()
        st = entry.stat()
        kind = _classify_material_file(rel_posix)
        item: dict[str, Any] = {
            "rel_path": rel_posix,
            "name": entry.name,
            "title": entry.stem,
            "code": code_dir.name,
            "kind": kind,
            "ext": ext,
            "size_bytes": int(st.st_size),
            "mtime": float(st.st_mtime),
        }
        if ext == ".pdf":
            item["has_markdown"] = entry.stem in md_stems_by_dir.get(entry.parent, set())
        items.append(item)

    items.sort(key=lambda it: _sort_key_for_filename(it["name"], it["mtime"]))
    return items


def _infer_company_codes_for_page(settings: Settings, page: WikiPageRecord) -> list[str]:
    ir_root = settings.ir_materials_dir
    if not ir_root.is_dir():
        return []

    codes: list[str] = []

    def _add(code: str) -> None:
        c = code.strip()
        if c and c not in codes and (ir_root / c).is_dir():
            codes.append(c)

    # Priority 1: explicit ir-materials/<code> references in sources or body
    for src in page.sources:
        for m in _CODE_IN_PATH_RE.finditer(src):
            _add(m.group(1))
    for m in _CODE_IN_PATH_RE.finditer(page.raw_markdown):
        _add(m.group(1))

    # Priority 2: ticker patterns in title / first lines / frontmatter
    probe_txt = f"{page.title}\n{page.stem}\n{page.raw_markdown[:1200]}"
    for m in _HK_TICKER_RE.finditer(probe_txt):
        _add(f"hk{m.group(1).zfill(5)}")
    for m in _SH_TICKER_RE.finditer(probe_txt):
        _add(f"sh{m.group(1)}")
    for m in _SZ_TICKER_RE.finditer(probe_txt):
        _add(f"sz{m.group(1)}")
    for m in _US_TICKER_RE.finditer(probe_txt):
        _add(f"us{m.group(1).upper()}")

    # Priority 3: scan directory filenames containing page stem (e.g. 腾讯控股)
    if not codes and len(page.stem) >= 2:
        for child in sorted(ir_root.iterdir()):
            if not child.is_dir() or child.name.startswith("."):
                continue
            try:
                for f in child.iterdir():
                    if f.is_file() and page.stem in f.name:
                        _add(child.name)
                        break
            except OSError:
                continue

    return codes


def resolve_entity_materials(
    settings: Settings,
    snapshot: WikiIndexSnapshot,
    page: WikiPageRecord,
) -> dict[str, Any]:
    codes = _infer_company_codes_for_page(settings, page)
    # If this is a research page linking to an entity page, inherit codes from linked entity
    if not codes:
        for outlink in snapshot.resolved_outlinks.get(page.rel_path, []):
            rp = outlink.get("resolved_path")
            if rp and rp in snapshot.pages and rp.startswith("entities/"):
                for c in _infer_company_codes_for_page(settings, snapshot.pages[rp]):
                    if c not in codes:
                        codes.append(c)

    materials: list[dict[str, Any]] = []
    for code in codes:
        materials.extend(_list_company_dir_materials(settings.ir_materials_dir, settings.ir_materials_dir / code))

    return {
        "entity_path": page.rel_path,
        "entity_title": page.title,
        "matched_codes": codes,
        "materials": materials,
    }


def _infer_company_label(code: str, files: list[dict[str, Any]]) -> str:
    for f in files:
        stem = f["title"]
        parts = [p for p in stem.split("_") if p and not p.isdigit() and not p.lower().startswith(("hk", "sh", "sz", "us"))]
        for part in parts:
            if any("\u4e00" <= ch <= "\u9fff" for ch in part):
                return part
    return code


def list_materials_catalog(settings: Settings) -> list[dict[str, Any]]:
    ir_root = settings.ir_materials_dir
    if not ir_root.is_dir():
        return []
    companies: list[dict[str, Any]] = []
    for child in sorted(ir_root.iterdir()):
        if not child.is_dir() or child.name.startswith("."):
            continue
        files = _list_company_dir_materials(ir_root, child)
        if not files:
            continue
        companies.append(
            {
                "code": child.name,
                "label": _infer_company_label(child.name, files),
                "pdf_count": sum(1 for f in files if f["kind"] == "pdf"),
                "transcript_count": sum(1 for f in files if f["kind"] == "transcript"),
                "report_count": sum(1 for f in files if f["kind"] == "report"),
                "files": files[:60],
            }
        )
    return companies


def inspect_pdf(pdf_path: Path) -> dict[str, Any]:
    st = pdf_path.stat()
    cache_key = (str(pdf_path), int(st.st_mtime_ns), int(st.st_size))
    with _PDF_META_CACHE_LOCK:
        cached = _PDF_META_CACHE.get(cache_key)
    if cached is not None:
        return cached

    with pymupdf.open(str(pdf_path)) as doc:
        page_count = int(doc.page_count)
        raw_toc = doc.get_toc(simple=True) or []
        toc: list[dict[str, Any]] = []
        for row in raw_toc:
            if not isinstance(row, (list, tuple)) or len(row) < 3:
                continue
            lvl, title, pg = int(row[0]), str(row[1]).strip(), int(row[2])
            if 1 <= pg <= page_count and title:
                toc.append({"level": lvl, "title": title, "page": pg})

        core_sections: list[dict[str, Any]] = []
        seen_section_ids: set[str] = set()
        for entry in toc:
            low_title = entry["title"].lower()
            for sec_id, sec_label, keywords in _CORE_SECTION_RULES:
                if sec_id in seen_section_ids:
                    continue
                if any(kw in low_title for kw in keywords):
                    seen_section_ids.add(sec_id)
                    core_sections.append(
                        {
                            "id": sec_id,
                            "label": sec_label,
                            "title": entry["title"],
                            "page": entry["page"],
                        }
                    )

        # Fallback scan of first 12 pages if TOC lacked core keywords
        if not core_sections:
            probe_limit = min(page_count, 12)
            for idx in range(probe_limit):
                txt = (doc[idx].get_text("text") or "")[:1200].lower()
                for sec_id, sec_label, keywords in _CORE_SECTION_RULES:
                    if sec_id in seen_section_ids:
                        continue
                    if any(kw in txt for kw in keywords):
                        seen_section_ids.add(sec_id)
                        core_sections.append(
                            {
                                "id": sec_id,
                                "label": sec_label,
                                "title": sec_label,
                                "page": idx + 1,
                            }
                        )

    rec_pages: list[int] = []
    for p in range(1, min(page_count, 3) + 1):
        if p not in rec_pages:
            rec_pages.append(p)
    for sec in core_sections:
        pg = int(sec["page"])
        if 1 <= pg <= page_count and pg not in rec_pages:
            rec_pages.append(pg)
        if len(rec_pages) >= 8:
            break

    result = {
        "page_count": page_count,
        "toc": toc[:200],
        "core_sections": core_sections,
        "recommended_prepass_pages": rec_pages[:8],
    }
    with _PDF_META_CACHE_LOCK:
        if len(_PDF_META_CACHE) >= 64:
            _PDF_META_CACHE.clear()
        _PDF_META_CACHE[cache_key] = result
    return result


def _atomic_write_text(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + f".{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        with tmp.open("w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def _resolve_sibling_md_path(pdf_path: Path) -> Path:
    """Return existing sibling .md/.markdown (case-insensitive stem), defaulting to `<stem>.md`."""
    exact = pdf_path.with_suffix(".md")
    if exact.is_file():
        return exact
    parent = pdf_path.parent
    stem_low = pdf_path.stem.lower()
    if parent.is_dir():
        try:
            for ext in (".md", ".markdown"):
                for cand in parent.iterdir():
                    if cand.is_file() and cand.suffix.lower() == ext and cand.stem.lower() == stem_low:
                        return cand
        except OSError:
            pass
    return exact


def _read_usable_markdown(md_path: Path) -> str | None:
    """Read sibling Markdown iff it exists, is non-empty, and has content beyond HTML comments."""
    if not md_path.is_file():
        return None
    try:
        if md_path.stat().st_size <= 0:
            return None
        content = md_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    if not has_meaningful_markdown_content(content):
        return None
    return content


def _slice_unmarked_markdown_for_page(
    pdf_path: Path,
    md_text: str,
    page_number: int,
    page_count: int,
) -> str:
    """Locate the best slice for `page_number` inside an existing Markdown file lacking page markers."""
    cleaned = md_text.strip()
    if not cleaned:
        return ""
    if page_count <= 1 or len(cleaned) <= 6000:
        return cleaned

    try:
        pdf_page = extract_pdf_page_text(pdf_path, page_number)
        probes = [
            re.sub(r"\s+", " ", ln).strip()
            for ln in (pdf_page.get("text") or "").splitlines()
            if len(re.sub(r"\s+", "", ln)) >= 8
        ]
        for probe in probes[:3]:
            hit = locate_quote_in_markdown(cleaned, probe[:64])
            if hit is not None and hit[1].strip():
                return hit[1].strip()
    except Exception:
        pass

    eff_pages = max(1, page_count)
    pg = max(1, min(int(page_number), eff_pages))
    total_len = len(cleaned)
    start = max(0, int(total_len * (pg - 1) / eff_pages) - 600)
    end = min(total_len, int(total_len * pg / eff_pages) + 600)
    return cleaned[start:end].strip() or cleaned[:6000]


def _extract_pdf_page_count(pdf_path: Path) -> int:
    try:
        with pymupdf.open(str(pdf_path)) as doc:
            return int(doc.page_count)
    except Exception:
        return 0


def _summarize_pdf_queue_progress(tasks: list[dict[str, Any]] | None) -> dict[str, Any] | None:
    if not tasks:
        return None
    active = [t for t in tasks if t.get("status") != "cancelled"]
    if not active:
        return None
    pending_tasks = [t for t in active if t.get("status") in ("queued", "running")]
    total_pages = sum(int(t.get("total_pages") or 0) for t in active)
    done_pages = sum(int(t.get("done_pages") or 0) for t in active)
    if any(t.get("status") == "running" for t in active):
        active_status = "running"
    elif pending_tasks:
        active_status = "queued"
    elif any(t.get("status") == "failed" for t in active):
        active_status = "failed"
    else:
        active_status = "completed"
    return {
        "pending": len(pending_tasks) > 0,
        "done_pages": done_pages,
        "total_pages": total_pages,
        "is_urgent": any(int(t.get("priority_rank", 20)) <= 0 for t in pending_tasks),
        "active_status": active_status,
        "task_ids": [str(t.get("task_id") or "") for t in pending_tasks if t.get("task_id")],
    }


def _rel_to_ir(settings: Settings, target: Path) -> str:
    ir_root = settings.ir_materials_dir.expanduser().resolve()
    resolved = target.resolve()
    return resolved.relative_to(ir_root).as_posix() if resolved.is_relative_to(ir_root) else target.name


def prioritize_filing_markdown(
    settings: Settings,
    pdf_path: Path,
    *,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """Promote/urgently enqueue an unconverted or partial filing PDF and return current Markdown + queue progress."""
    rel_pdf = _rel_to_ir(settings, pdf_path)
    canonical_md_path = pdf_path.with_suffix(".md")

    with _get_filing_md_lock(pdf_path):
        existing_md_path = _resolve_sibling_md_path(pdf_path)
        existing_content = _read_usable_markdown(existing_md_path)
        if existing_content is not None and not has_unfinished_auto_sections(existing_content):
            return {
                "path": rel_pdf,
                "md_path": _rel_to_ir(settings, existing_md_path),
                "content": existing_content,
                "source": "sibling_md",
                "page_count": _extract_pdf_page_count(pdf_path),
                "effective_tier": None,
                "cached": True,
                "deferred_sections": parse_deferred_sections(existing_content),
                "queue_progress": None,
            }

        res = prioritize_pdf_in_mineru(
            settings.mineru_service_url,
            pdf_path,
            output_path=canonical_md_path,
            enqueue_if_missing=True,
            transport=transport,
        )
        tasks = (res or {}).get("tasks") if isinstance(res, dict) else None
        progress = _summarize_pdf_queue_progress(tasks)
        has_md = existing_content is not None
        return {
            "path": rel_pdf,
            "md_path": _rel_to_ir(settings, existing_md_path) if has_md else None,
            "content": existing_content or "",
            "source": "sibling_md" if has_md else "queued_priority",
            "page_count": _extract_pdf_page_count(pdf_path),
            "effective_tier": None,
            "cached": has_md,
            "deferred_sections": parse_deferred_sections(existing_content or ""),
            "queue_progress": progress,
        }


def ensure_filing_markdown(
    settings: Settings,
    pdf_path: Path,
    *,
    force: bool = False,
    prefer_queue: bool = False,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """Return Route A Markdown for a filing PDF: sibling .md -> priority queue / mineru_service -> .txt -> PyMuPDF."""
    rel_pdf = _rel_to_ir(settings, pdf_path)
    canonical_md_path = pdf_path.with_suffix(".md")
    rel_canonical_md = _rel_to_ir(settings, canonical_md_path)

    # Serialize per-PDF conversion so concurrent requests share a single MinerU run.
    with _get_filing_md_lock(pdf_path):
        existing_md_path = _resolve_sibling_md_path(pdf_path)
        existing_content = None if force else _read_usable_markdown(existing_md_path)

        # 1. Existing sibling .md (instant, zero GPU calls when complete / unmarked / Tier C only)
        if existing_content is not None:
            rel_existing_md = _rel_to_ir(settings, existing_md_path)
            progress: dict[str, Any] | None = None
            if (
                has_unfinished_auto_sections(existing_content)
                and prefer_queue
                and (settings.mineru_service_url or transport is not None)
            ):
                tasks = get_pdf_queue_tasks(settings.mineru_service_url, pdf_path, transport=transport)
                progress = _summarize_pdf_queue_progress(tasks)
                if tasks == []:
                    pr = prioritize_pdf_in_mineru(
                        settings.mineru_service_url,
                        pdf_path,
                        output_path=canonical_md_path,
                        enqueue_if_missing=True,
                        transport=transport,
                    )
                    if isinstance(pr, dict) and pr.get("tasks"):
                        progress = _summarize_pdf_queue_progress(pr["tasks"]) or progress
                elif progress and progress["pending"] and not progress["is_urgent"]:
                    pr = prioritize_pdf_in_mineru(
                        settings.mineru_service_url,
                        pdf_path,
                        output_path=canonical_md_path,
                        enqueue_if_missing=False,
                        transport=transport,
                    )
                    if isinstance(pr, dict) and pr.get("tasks"):
                        progress = _summarize_pdf_queue_progress(pr["tasks"]) or progress
            return {
                "path": rel_pdf,
                "md_path": rel_existing_md,
                "content": existing_content,
                "source": "sibling_md",
                "page_count": _extract_pdf_page_count(pdf_path),
                "effective_tier": None,
                "cached": True,
                "deferred_sections": parse_deferred_sections(existing_content),
                "queue_progress": progress,
            }

        # 1.5 Non-blocking urgent queue insertion for large (>20p) unconverted PDFs when prefer_queue=True.
        page_count_hint = _extract_pdf_page_count(pdf_path)
        if (
            not force
            and prefer_queue
            and page_count_hint > SHORT_DOC_MAX_PAGES
            and (settings.mineru_service_url or transport is not None)
        ):
            existing_tasks = get_pdf_queue_tasks(settings.mineru_service_url, pdf_path, transport=transport)
            active_tasks = [t for t in (existing_tasks or []) if t.get("status") != "cancelled"]
            pending_tasks = [t for t in active_tasks if t.get("status") in ("queued", "running")]
            progress: dict[str, Any] | None = None
            if pending_tasks:
                progress = _summarize_pdf_queue_progress(active_tasks)
                if progress and not progress["is_urgent"]:
                    pr = prioritize_pdf_in_mineru(
                        settings.mineru_service_url,
                        pdf_path,
                        output_path=canonical_md_path,
                        enqueue_if_missing=False,
                        transport=transport,
                    )
                    if isinstance(pr, dict) and pr.get("tasks"):
                        progress = _summarize_pdf_queue_progress(pr["tasks"]) or progress
            elif not active_tasks:
                pr = prioritize_pdf_in_mineru(
                    settings.mineru_service_url,
                    pdf_path,
                    output_path=canonical_md_path,
                    enqueue_if_missing=True,
                    transport=transport,
                )
                if isinstance(pr, dict) and pr.get("tasks"):
                    progress = _summarize_pdf_queue_progress(pr["tasks"])
            if progress and progress["pending"]:
                return {
                    "path": rel_pdf,
                    "md_path": None,
                    "content": "",
                    "source": "queued_priority",
                    "page_count": page_count_hint,
                    "effective_tier": None,
                    "cached": False,
                    "deferred_sections": [],
                    "queue_progress": progress,
                }

        # 2. On-demand MinerU conversion (persisted atomically as canonical sibling .md)
        data = convert_pdf_via_mineru(
            settings.mineru_service_url,
            pdf_path,
            tier="auto",
            priority="high",
            transport=transport,
        )
        if data is not None:
            md_text = join_pages_markdown(data.get("pages") or [], str(data.get("markdown") or ""))
            if has_meaningful_markdown_content(md_text):
                _atomic_write_text(canonical_md_path, md_text)
                meta = data.get("meta") or {}
                return {
                    "path": rel_pdf,
                    "md_path": rel_canonical_md,
                    "content": md_text,
                    "source": "mineru",
                    "page_count": int(meta.get("page_count") or _extract_pdf_page_count(pdf_path)),
                    "effective_tier": meta.get("effective_tier"),
                    "cached": bool(meta.get("cached", False)),
                    "deferred_sections": parse_deferred_sections(md_text),
                    "queue_progress": None,
                }

        # 3. Fallback: sibling .txt (do not overwrite .md)
        txt_path = pdf_path.with_suffix(".txt")
        if txt_path.is_file() and txt_path.stat().st_size > 0:
            content = read_text_filing(txt_path)
            return {
                "path": rel_pdf,
                "md_path": None,
                "content": content,
                "source": "sibling_txt",
                "page_count": _extract_pdf_page_count(pdf_path),
                "effective_tier": None,
                "cached": False,
                "deferred_sections": [],
                "queue_progress": None,
            }

        # 4. Fallback: PyMuPDF page-by-page extraction (do not persist as .md)
        parts: list[str] = []
        page_count = 0
        with pymupdf.open(str(pdf_path)) as doc:
            page_count = int(doc.page_count)
            for idx in range(page_count):
                t = (doc[idx].get_text("text") or "").strip()
                parts.append(f"<!-- page: {idx + 1} -->\n\n{t}" if t else f"<!-- page: {idx + 1} -->")
        return {
            "path": rel_pdf,
            "md_path": None,
            "content": "\n\n".join(parts).strip() + ("\n" if parts else ""),
            "source": "pymupdf_fallback",
            "page_count": page_count,
            "effective_tier": None,
            "cached": False,
            "deferred_sections": [],
            "queue_progress": None,
        }


def convert_deferred_filing_section(
    settings: Settings,
    pdf_path: Path,
    *,
    section_id: str,
    page_range: str,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """Convert one deferred section via mineru_service (high priority) and splice it into sibling .md."""
    rel_pdf = _rel_to_ir(settings, pdf_path)
    canonical_md_path = pdf_path.with_suffix(".md")
    rel_canonical_md = _rel_to_ir(settings, canonical_md_path)

    with _get_filing_md_lock(pdf_path):
        existing_md_path = _resolve_sibling_md_path(pdf_path)
        existing = _read_usable_markdown(existing_md_path) or ""
        if existing:
            deferred_ids = {sec.get("id") for sec in parse_deferred_sections(existing)}
            req_pages = parse_page_range_spec(page_range)
            if (
                section_id not in deferred_ids
                and req_pages
                and all(slice_markdown_page(existing, p) is not None for p in req_pages)
            ):
                return {
                    "path": rel_pdf,
                    "md_path": _rel_to_ir(settings, existing_md_path),
                    "content": existing,
                    "source": "sibling_md",
                    "page_count": _extract_pdf_page_count(pdf_path),
                    "effective_tier": None,
                    "cached": True,
                    "deferred_sections": parse_deferred_sections(existing),
                }

        data = convert_pdf_via_mineru(
            settings.mineru_service_url,
            pdf_path,
            page_range=page_range,
            tier="auto",
            priority="high",
            transport=transport,
        )
        if data is None:
            raise RuntimeError(f"MinerU 服务暂不可用或转换失败（章节 {section_id}，页码 {page_range}）")

        updated = splice_deferred_section(
            existing,
            section_id,
            data.get("pages") or [],
            str(data.get("markdown") or ""),
        )
        if has_meaningful_markdown_content(updated):
            _atomic_write_text(canonical_md_path, updated)
        meta = data.get("meta") or {}
        return {
            "path": rel_pdf,
            "md_path": rel_canonical_md if has_meaningful_markdown_content(updated) else None,
            "content": updated,
            "source": "mineru_section",
            "page_count": int(meta.get("page_count") or _extract_pdf_page_count(pdf_path)),
            "effective_tier": meta.get("effective_tier"),
            "cached": bool(meta.get("cached", False)),
            "deferred_sections": parse_deferred_sections(updated),
        }


def extract_pdf_page_text(pdf_path: Path, page_number: int) -> dict[str, Any]:
    with pymupdf.open(str(pdf_path)) as doc:
        page_count = int(doc.page_count)
        if page_count <= 0:
            return {"page_number": 1, "page_count": 0, "text": ""}
        pg = max(1, min(int(page_number), page_count))
        text = doc[pg - 1].get_text("text") or ""
        return {
            "page_number": pg,
            "page_count": page_count,
            "text": text,
        }


def extract_pdf_page_text_prefer_md(
    settings: Settings,
    pdf_path: Path,
    page_number: int,
    *,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """Prefer sibling .md page slice/unmarked reuse -> MinerU (persisted to .md) -> PyMuPDF text."""
    page_count = _extract_pdf_page_count(pdf_path)
    pg = max(1, min(int(page_number), page_count)) if page_count > 0 else max(1, int(page_number))

    def _from_existing_md(existing_md: str) -> dict[str, Any] | None:
        sliced = slice_markdown_page(existing_md, pg)
        if sliced is not None:
            return {
                "page_number": pg,
                "page_count": page_count,
                "text": sliced,
                "source": "sibling_md",
            }
        if not has_page_markers(existing_md):
            return {
                "page_number": pg,
                "page_count": page_count,
                "text": _slice_unmarked_markdown_for_page(pdf_path, existing_md, pg, page_count),
                "source": "sibling_md",
            }
        def_sec = find_deferred_section_for_page(existing_md, pg)
        if def_sec is not None and def_sec.get("tier") == "C" and not has_unfinished_auto_sections(existing_md):
            fb = extract_pdf_page_text(pdf_path, pg)
            fb["source"] = "pymupdf_fallback"
            return fb
        return None

    existing_md_path = _resolve_sibling_md_path(pdf_path)
    existing_md = _read_usable_markdown(existing_md_path)
    if existing_md is not None:
        reused = _from_existing_md(existing_md)
        if reused is not None:
            return reused

    if settings.mineru_service_url or transport is not None:
        canonical_md_path = pdf_path.with_suffix(".md")
        with _get_filing_md_lock(pdf_path):
            existing_after = _read_usable_markdown(_resolve_sibling_md_path(pdf_path))
            if existing_after is not None:
                reused_after = _from_existing_md(existing_after)
                if reused_after is not None:
                    return reused_after

            if existing_after is None and 0 < page_count <= SHORT_DOC_MAX_PAGES:
                data = convert_pdf_via_mineru(
                    settings.mineru_service_url,
                    pdf_path,
                    page_range="",
                    tier="auto",
                    priority="high",
                    timeout=300.0,
                    transport=transport,
                )
                if data is not None:
                    md_text = join_pages_markdown(data.get("pages") or [], str(data.get("markdown") or ""))
                    if has_meaningful_markdown_content(md_text):
                        _atomic_write_text(canonical_md_path, md_text)
                    eff_pages = int((data.get("meta") or {}).get("page_count") or page_count)
                    sliced_new = slice_markdown_page(md_text, pg)
                    if sliced_new is None:
                        pages = data.get("pages") or []
                        match_p = next((p for p in pages if int(p.get("page_number") or 0) == pg), None)
                        if match_p is not None:
                            sliced_new = str(match_p.get("markdown") or "")
                        elif pages:
                            sliced_new = str(pages[0].get("markdown") or "")
                        else:
                            sliced_new = str(data.get("markdown") or "")
                    return {
                        "page_number": pg,
                        "page_count": eff_pages,
                        "text": sliced_new,
                        "source": "mineru",
                    }
            else:
                data = convert_pdf_via_mineru(
                    settings.mineru_service_url,
                    pdf_path,
                    page_range=str(pg),
                    tier="auto",
                    priority="high",
                    timeout=120.0,
                    transport=transport,
                )
                if data is not None:
                    pages = data.get("pages") or []
                    eff_pages = int((data.get("meta") or {}).get("page_count") or page_count)
                    new_pages = pages if pages else [{"page_number": pg, "markdown": str(data.get("markdown") or "")}]
                    merged_md = merge_pages_into_progressive_markdown(
                        existing_after or "",
                        new_pages,
                        page_count=eff_pages,
                        fallback_md=str(data.get("markdown") or ""),
                    )
                    if has_meaningful_markdown_content(merged_md):
                        _atomic_write_text(canonical_md_path, merged_md)
                    page_txt = slice_markdown_page(merged_md, pg)
                    if page_txt is None:
                        page_txt = str(new_pages[0].get("markdown") or "")
                    return {
                        "page_number": pg,
                        "page_count": eff_pages,
                        "text": page_txt,
                        "source": "mineru",
                    }

    fb = extract_pdf_page_text(pdf_path, pg)
    fb["source"] = "pymupdf_fallback"
    return fb


def resolve_pdf_qa_excerpt(
    settings: Settings,
    pdf_path: Path,
    *,
    page_number: int | None,
    quote: str = "",
    max_chars: int = 16000,
    transport: httpx.BaseTransport | None = None,
) -> tuple[int | None, str]:
    """Resolve PDF filing excerpt for Q&A: reuse sibling .md first, persist canonical .md when converting."""
    req_pg = int(page_number) if page_number else 0
    q_clean = (quote or "").strip()

    existing_md = _read_usable_markdown(_resolve_sibling_md_path(pdf_path))
    if existing_md is not None:
        if req_pg <= 0:
            if q_clean:
                located = locate_quote_in_markdown(existing_md, q_clean)
                if located is not None:
                    return located
            stripped = _HTML_COMMENT_STRIP_RE.sub("", existing_md)
            stripped = re.sub(r"\n{3,}", "\n\n", stripped).strip()
            if len(stripped) > max_chars:
                stripped = stripped[:max_chars] + "\n\n...(文本过长，已截断显示)"
            return None, stripped

        sliced = slice_markdown_page(existing_md, req_pg)
        if sliced is not None:
            return req_pg, sliced
        if q_clean:
            located = locate_quote_in_markdown(existing_md, q_clean)
            if located is not None:
                return located
        if not has_page_markers(existing_md):
            page_count = _extract_pdf_page_count(pdf_path)
            return req_pg, _slice_unmarked_markdown_for_page(pdf_path, existing_md, req_pg, page_count)

    if req_pg <= 0:
        res = ensure_filing_markdown(settings, pdf_path, force=False, prefer_queue=False, transport=transport)
        content = str(res.get("content") or "")
        if q_clean:
            located = locate_quote_in_markdown(content, q_clean)
            if located is not None:
                return located
        stripped = _HTML_COMMENT_STRIP_RE.sub("", content)
        stripped = re.sub(r"\n{3,}", "\n\n", stripped).strip()
        if len(stripped) > max_chars:
            stripped = stripped[:max_chars] + "\n\n...(文本过长，已截断显示)"
        return None, stripped

    info = extract_pdf_page_text_prefer_md(settings, pdf_path, req_pg, transport=transport)
    return int(info["page_number"]), str(info["text"])


def _merge_line_rects(rects: list[dict[str, float]]) -> list[dict[str, float]]:
    if not rects:
        return []
    ordered = sorted(rects, key=lambda r: (round(r["y"], 3), r["x"]))
    merged: list[dict[str, float]] = [dict(ordered[0])]
    for cur in ordered[1:]:
        prev = merged[-1]
        if abs(cur["y"] - prev["y"]) < 0.012 and abs(cur["h"] - prev["h"]) < 0.015 and cur["x"] <= prev["x"] + prev["w"] + 0.025:
            right = max(prev["x"] + prev["w"], cur["x"] + cur["w"])
            bottom = max(prev["y"] + prev["h"], cur["y"] + cur["h"])
            prev["x"] = min(prev["x"], cur["x"])
            prev["y"] = min(prev["y"], cur["y"])
            prev["w"] = round(right - prev["x"], 4)
            prev["h"] = round(bottom - prev["y"], 4)
        else:
            merged.append(dict(cur))
    return merged


def locate_quote_rects(pdf_path: Path, page_number: int, quote: str) -> dict[str, Any]:
    q_raw = (quote or "").strip()
    if not q_raw:
        return {"matched": False, "rects": []}

    with pymupdf.open(str(pdf_path)) as doc:
        page_count = int(doc.page_count)
        if page_number < 1 or page_number > page_count:
            return {"matched": False, "rects": []}
        page = doc[page_number - 1]
        w = float(page.rect.width or 1.0)
        h = float(page.rect.height or 1.0)

        collapsed = re.sub(r"\s+", " ", q_raw).strip()
        compact_cjk = re.sub(r"(?<=[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef])\s+(?=[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef])", "", collapsed)
        candidates: list[str] = []
        for base in (q_raw, collapsed, compact_cjk):
            if not base:
                continue
            for seg in (base, base[:64].strip(), base[:32].strip(), base[:18].strip(), base[-24:].strip(), base[-14:].strip()):
                if seg and len(seg) >= 4 and seg not in candidates:
                    candidates.append(seg)
            if len(base) >= 36:
                mid = len(base) // 2
                mid_seg = base[max(0, mid - 9) : mid + 9].strip()
                if len(mid_seg) >= 6 and mid_seg not in candidates:
                    candidates.append(mid_seg)

        raw_hits: list[pymupdf.Rect] = []
        for cand in candidates:
            hits = page.search_for(cand)
            if hits:
                raw_hits = list(hits)
                break

        if not raw_hits:
            # Multi-line segment fallback: collect matching chunks split on newlines/punctuation
            chunks = [
                re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", ln.strip())
                for ln in re.split(r"[\n\r]+|[。；;]", q_raw)
                if len(ln.strip()) >= 6
            ]
            for chunk in chunks[:6]:
                for probe in (chunk, chunk[:24].strip(), chunk[:14].strip()):
                    if len(probe) < 6:
                        continue
                    hits = page.search_for(probe)
                    if hits:
                        raw_hits.extend(hits)
                        break

        if not raw_hits:
            return {"matched": False, "rects": []}

        norm_rects: list[dict[str, float]] = []
        for r in raw_hits[:24]:
            nx = max(0.0, min(1.0, float(r.x0) / w))
            ny = max(0.0, min(1.0, float(r.y0) / h))
            nw = max(0.0, min(1.0 - nx, float(r.x1 - r.x0) / w))
            nh = max(0.0, min(1.0 - ny, float(r.y1 - r.y0) / h))
            if nw > 0.001 and nh > 0.001:
                norm_rects.append(
                    {
                        "x": round(nx, 4),
                        "y": round(ny, 4),
                        "w": round(nw, 4),
                        "h": round(nh, 4),
                    }
                )
        merged = _merge_line_rects(norm_rects)
        return {"matched": len(merged) > 0, "rects": merged}


def read_text_filing(filing_path: Path, max_chars: int = 250_000) -> str:
    raw = filing_path.read_text(encoding="utf-8", errors="replace")
    if len(raw) <= max_chars:
        return raw
    return raw[:max_chars] + "\n\n...(文本过长，已截断显示)"


def infer_entity_path_for_filing(snapshot: WikiIndexSnapshot, filing_path: str) -> tuple[str, str]:
    """Best-effort reverse match from an ir-materials rel_path to a Wiki entity/company page."""
    clean = (filing_path or "").strip().replace("\\", "/").lstrip("/")
    if not clean:
        return "", ""
    parts = clean.split("/", 1)
    code = parts[0].strip()
    fname = Path(clean).name
    code_pat = re.compile(rf"ir-materials/{re.escape(code)}(?:/|$|\b)", re.IGNORECASE) if code else None

    live_pages = [
        p
        for p in snapshot.pages.values()
        if not p.is_archived and not p.is_raw
    ]
    # Prioritize entity / company pages before research / other live pages
    ordered = sorted(
        live_pages,
        key=lambda p: (
            0 if p.rel_path.startswith(("entities/", "wiki/companies/")) else 1,
            p.rel_path,
        ),
    )
    for p in ordered:
        if code_pat:
            if any(code_pat.search(s) for s in p.sources) or code_pat.search(p.raw_markdown[:2500]):
                return p.rel_path, p.title
        if len(p.stem) >= 2 and p.stem in fname:
            return p.rel_path, p.title
    return "", ""
