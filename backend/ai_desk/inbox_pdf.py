"""Native PDF to clean Markdown extractor for AI Desk Inbox uploads.

Fast path: PyMuPDF structured extraction (font-size headings, CJK reflow, page markers).
Quality gate: escalates scanned or ToUnicode-garbled PDFs to local mineru_service.
"""

from __future__ import annotations

import re
import statistics
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pymupdf

from .config import Settings
from .inbox_store import InvalidDocumentError
from .mineru_client import (
    convert_pdf_via_mineru,
    has_meaningful_markdown_content,
    join_pages_markdown,
)

_PAGE_COMMENT_RE = re.compile(r"<!--\s*page:\s*\d+\s*-->")
_WS_RE = re.compile(r"\s+")
_ISOLATED_PAGE_NUM_RE = re.compile(
    r"^(?:"
    r"\d{1,4}"
    r"|\d{1,4}\s*/\s*\d{1,4}"
    r"|[-—–]\s*\d{1,4}\s*[-—–]"
    r"|第\s*\d{1,4}\s*页(?:\s*/\s*共\s*\d{1,4}\s*页)?"
    r"|page\s*\d{1,4}(?:\s*of\s*\d{1,4})?"
    r")$",
    re.IGNORECASE,
)
_LIST_ITEM_RE = re.compile(
    r"^(?:[-•·●▪▸*]\s+|\d+[.、)）]\s*|[一二三四五六七八九十]+[、.．]\s*|[（(]\d+[)）]\s*)"
)
_CJK_CHAR_RE = re.compile(
    r"[\u2e80-\u2eff\u3000-\u303f\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff00-\uffef]"
)


def is_pdf_bytes(raw: bytes) -> bool:
    """Return True if leading bytes (after optional BOM/whitespace) start with %PDF-."""
    head = raw[:1024]
    if head.startswith(b"\xef\xbb\xbf"):
        head = head[3:]
    return head.lstrip().startswith(b"%PDF-")


def _is_cjk(ch: str) -> bool:
    return bool(ch) and bool(_CJK_CHAR_RE.match(ch))


def _join_wrapped_lines(lines: list[str]) -> str:
    """Reflow wrapped lines inside a single text block while keeping list items separate."""
    if not lines:
        return ""
    out_paragraphs: list[str] = []
    cur = ""
    for raw_ln in lines:
        ln = raw_ln.strip()
        if not ln:
            continue
        if _LIST_ITEM_RE.match(ln):
            if cur:
                out_paragraphs.append(cur)
            cur = ln
            continue
        if not cur:
            cur = ln
            continue
        if cur.endswith("-") and len(cur) >= 2 and cur[-2].isascii() and cur[-2].isalpha() and ln[0].isascii() and ln[0].isalpha():
            cur = cur[:-1] + ln
        elif _is_cjk(cur[-1]) or _is_cjk(ln[0]):
            cur = cur + ln
        else:
            cur = f"{cur} {ln}"
    if cur:
        out_paragraphs.append(cur)
    return "\n".join(out_paragraphs)


def _extract_with_pymupdf(pdf_bytes: bytes) -> tuple[str, str, int]:
    """Extract structured Markdown, optional PDF title, and page count via PyMuPDF."""
    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
        page_count = int(doc.page_count)
        meta_title = str((doc.metadata or {}).get("title") or "").strip()

        raw_pages: list[dict[str, Any]] = []
        body_sizes: list[float] = []

        for idx in range(page_count):
            page_dict = doc[idx].get_text("dict", sort=True)
            raw_pages.append(page_dict)
            for blk in page_dict.get("blocks") or []:
                if blk.get("type") != 0:
                    continue
                for line in blk.get("lines") or []:
                    spans = line.get("spans") or []
                    for sp in spans:
                        txt = str(sp.get("text") or "").strip()
                        sz = float(sp.get("size") or 0.0)
                        if not txt or sz <= 0:
                            continue
                        weight = min(len(txt), 120)
                        if weight >= 4:
                            body_sizes.append(sz)

        body_size = float(statistics.median(body_sizes)) if body_sizes else 11.0
        if body_size <= 0:
            body_size = 11.0

        page_chunks: list[str] = []
        for idx, page_dict in enumerate(raw_pages):
            blocks_md: list[str] = []
            for blk in page_dict.get("blocks") or []:
                if blk.get("type") != 0:
                    continue
                line_texts: list[str] = []
                line_max_sizes: list[float] = []
                for line in blk.get("lines") or []:
                    spans = line.get("spans") or []
                    if not spans:
                        continue
                    txt = "".join(str(sp.get("text") or "") for sp in spans).strip()
                    if not txt:
                        continue
                    if _ISOLATED_PAGE_NUM_RE.match(txt):
                        continue
                    max_sz = max(float(sp.get("size") or 0.0) for sp in spans)
                    line_texts.append(txt)
                    line_max_sizes.append(max_sz)

                if not line_texts:
                    continue

                joined = _join_wrapped_lines(line_texts).strip()
                if not joined:
                    continue
                if _ISOLATED_PAGE_NUM_RE.match(joined):
                    continue

                avg_top = max(line_max_sizes) if line_max_sizes else body_size
                single_line = "\n" not in joined
                if single_line and len(joined) <= 100:
                    if avg_top >= body_size * 1.65:
                        blocks_md.append(f"# {joined}")
                        continue
                    if avg_top >= body_size * 1.28:
                        blocks_md.append(f"## {joined}")
                        continue

                blocks_md.append(joined)

            body = "\n\n".join(blocks_md).strip()
            if page_count > 1:
                header = f"<!-- page: {idx + 1} -->"
                page_chunks.append(f"{header}\n\n{body}" if body else header)
            elif body:
                page_chunks.append(body)

        md_text = "\n\n".join(page_chunks).strip()
        if md_text:
            md_text += "\n"
        return md_text, meta_title, page_count


def _assess_pdf_text_quality(text: str, page_count: int) -> dict[str, Any]:
    """Assess whether extracted PDF text is readable or needs OCR/MinerU escalation."""
    stripped = _PAGE_COMMENT_RE.sub("", text or "")
    compact = _WS_RE.sub("", stripped)
    non_ws_len = len(compact)
    eff_pages = max(1, int(page_count or 1))
    chars_per_page = non_ws_len / eff_pages

    bad_chars = 0
    for ch in compact:
        code = ord(ch)
        if (
            ch == "\ufffd"
            or (code < 32 and ch not in "\n\r\t")
            or (0xE000 <= code <= 0xF8FF)
        ):
            bad_chars += 1

    garble_ratio = (bad_chars / non_ws_len) if non_ws_len > 0 else 1.0
    usable = (
        non_ws_len >= 40
        and (chars_per_page >= 35 or non_ws_len >= 200)
        and garble_ratio <= 0.05
    )
    return {
        "usable": usable,
        "chars": non_ws_len,
        "chars_per_page": chars_per_page,
        "garble_ratio": round(garble_ratio, 4),
    }


def _extract_with_mineru(
    pdf_bytes: bytes,
    *,
    settings: Settings,
    mineru_transport: httpx.BaseTransport | None = None,
) -> tuple[str, int] | None:
    tmp_dir = Path(settings.data_dir) / ".tmp_pdf_parse"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    tmp_pdf = tmp_dir / f"{uuid4().hex}.pdf"
    try:
        tmp_pdf.write_bytes(pdf_bytes)
        data = convert_pdf_via_mineru(
            settings.mineru_service_url,
            tmp_pdf,
            tier="auto",
            priority="high",
            timeout=180.0,
            transport=mineru_transport,
        )
        if data is None:
            return None
        md_text = join_pages_markdown(data.get("pages") or [], str(data.get("markdown") or ""))
        if not has_meaningful_markdown_content(md_text):
            return None
        meta = data.get("meta") or {}
        page_count = int(meta.get("page_count") or 0)
        return md_text.strip() + "\n", page_count
    finally:
        try:
            if tmp_pdf.exists():
                tmp_pdf.unlink()
        except OSError:
            pass


def extract_pdf_bytes_to_markdown(
    pdf_bytes: bytes,
    *,
    filename: str,
    settings: Settings,
    parse_mode: str = "auto",
    mineru_transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """Convert raw PDF bytes into clean Markdown with PyMuPDF fast path and MinerU fallback."""
    if not is_pdf_bytes(pdf_bytes):
        raise InvalidDocumentError("上传文件不是有效的 PDF 文档")

    mode = (parse_mode or "auto").strip().lower()
    if mode not in {"auto", "pymupdf", "mineru"}:
        mode = "auto"

    stem_title = Path(filename or "document.pdf").stem.strip() or "未命名 PDF"
    pymupdf_md = ""
    meta_title = ""
    page_count = 0
    pymupdf_err: Exception | None = None

    try:
        pymupdf_md, meta_title, page_count = _extract_with_pymupdf(pdf_bytes)
    except Exception as exc:
        pymupdf_err = exc

    quality = _assess_pdf_text_quality(pymupdf_md, page_count)
    resolved_title = stem_title if stem_title and stem_title != "document" else (meta_title or stem_title)

    # Try MinerU when explicitly requested or when PyMuPDF fails the readability gate in auto mode
    should_try_mineru = mode == "mineru" or (mode == "auto" and not quality["usable"])
    if should_try_mineru and (settings.mineru_service_url or mineru_transport is not None):
        mineru_res = _extract_with_mineru(
            pdf_bytes,
            settings=settings,
            mineru_transport=mineru_transport,
        )
        if mineru_res is not None:
            m_md, m_pages = mineru_res
            eff_pages = m_pages or page_count or 1
            m_quality = _assess_pdf_text_quality(m_md, eff_pages)
            return {
                "markdown": m_md,
                "title": resolved_title,
                "page_count": eff_pages,
                "engine": "mineru",
                "chars": m_quality["chars"],
                "garble_ratio": m_quality["garble_ratio"],
                "source_hint_suffix": f"PDF {eff_pages} 页 · MinerU 解析",
            }

    if quality["usable"]:
        eff_pages = page_count or 1
        return {
            "markdown": pymupdf_md,
            "title": resolved_title,
            "page_count": eff_pages,
            "engine": "pymupdf",
            "chars": quality["chars"],
            "garble_ratio": quality["garble_ratio"],
            "source_hint_suffix": f"PDF {eff_pages} 页 · PyMuPDF 提取",
        }

    if pymupdf_err is not None:
        raise InvalidDocumentError(f"无法读取该 PDF 文档：{pymupdf_err}") from pymupdf_err
    raise InvalidDocumentError(
        "未能从该 PDF 提取到可读正文（可能为纯扫描件且 MinerU 暂不可用，请确认后重试）"
    )
