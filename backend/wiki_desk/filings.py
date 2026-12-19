"""Phase 3 ir-materials discovery, PyMuPDF PDF inspection, text extraction, and bounding-box quote locator."""

from __future__ import annotations

import os
import re
import threading
from pathlib import Path
from typing import Any

import pymupdf

from .config import Settings
from .wiki_index import WikiIndexSnapshot, WikiPageNotFoundError, WikiPageRecord, WikiSecurityError

ALLOWED_FILING_EXTS = frozenset({".pdf", ".md", ".txt", ".html", ".htm"})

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
            collected.append((entry, ext))

    items: list[dict[str, Any]] = []
    for entry, ext in collected:
        if ext == ".txt" and entry.stem in pdf_stems_by_dir.get(entry.parent, set()):
            continue
        rel_posix = entry.relative_to(ir_root).as_posix()
        st = entry.stat()
        kind = _classify_material_file(rel_posix)
        items.append(
            {
                "rel_path": rel_posix,
                "name": entry.name,
                "title": entry.stem,
                "code": code_dir.name,
                "kind": kind,
                "ext": ext,
                "size_bytes": int(st.st_size),
                "mtime": float(st.st_mtime),
            }
        )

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
