"""Lightweight HTTP client for local unified mineru_service (trust_env=False, pytest-isolated)."""

from __future__ import annotations

import os
import re
import unicodedata
from pathlib import Path
from typing import Any, Sequence

import httpx

DEFAULT_MINERU_SERVICE_URL = "http://127.0.0.1:8792"

# Test hook: unit tests may monkeypatch this to inject httpx.MockTransport without touching live :8792.
_DEFAULT_TRANSPORT: httpx.BaseTransport | None = None

_PAGE_MARKER_RE = re.compile(r"^<!--\s*page:\s*(\d+)\s*-->\s*$", re.MULTILINE | re.IGNORECASE)
_DEFERRED_SECTION_RE = re.compile(
    r'^<!--\s*section-deferred:\s*id="([^"]+)"\s+pages="([^"]+)"\s+title="([^"]*)"\s+tier="([ABC])"\s*-->\s*$',
    re.MULTILINE,
)
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_BASE64_MD_IMG_RE = re.compile(
    r"!\[[^\]]*\]\(\s*data:image/[^)\s]+(?:\s+[^)]*)?\)",
    re.IGNORECASE,
)
_BASE64_HTML_IMG_RE = re.compile(
    r"<img\b[^>]*\bsrc\s*=\s*['\"]data:image/[^'\"]+['\"][^>]*/?>",
    re.IGNORECASE,
)
_MULTI_BLANK_RE = re.compile(r"\n{3,}")


def normalize_filing_markdown(text: str) -> str:
    """Apply canonical filing Markdown normalization (NFC, LF, strip inline base64, trim blanks)."""
    if not text:
        return ""
    out = text.replace("\r\n", "\n").replace("\r", "\n")
    out = unicodedata.normalize("NFC", out)
    if "data:image/" in out.lower():
        out = _BASE64_MD_IMG_RE.sub("", out)
        out = _BASE64_HTML_IMG_RE.sub("", out)
    lines = [line.rstrip() for line in out.split("\n")]
    joined = _MULTI_BLANK_RE.sub("\n\n", "\n".join(lines)).strip()
    return (joined + "\n") if joined else ""


def has_meaningful_markdown_content(md_text: str) -> bool:
    """Return True when Markdown contains non-whitespace content outside HTML comments."""
    if not md_text:
        return False
    stripped = _HTML_COMMENT_RE.sub("", md_text).strip()
    return bool(stripped)


def has_page_markers(md_text: str) -> bool:
    """Return True when Markdown contains at least one `<!-- page: N -->` marker."""
    return bool(md_text and _PAGE_MARKER_RE.search(md_text))


def has_unfinished_auto_sections(md_text: str) -> bool:
    """Return True when progressive Markdown still has unconverted Tier A or Tier B sections."""
    return any(sec.get("tier") in ("A", "B") for sec in parse_deferred_sections(md_text))


def parse_page_range_spec(page_range: str, page_count: int = 0) -> list[int]:
    """Expand a page range like '1-3, 5' into sorted 1-based page numbers."""
    raw = (page_range or "").strip()
    if not raw:
        return []
    pages: set[int] = set()
    for part in raw.split(","):
        tok = part.strip()
        if not tok:
            continue
        if "-" in tok:
            bounds = tok.split("-", 1)
            try:
                start = int(bounds[0].strip())
                end = int(bounds[1].strip())
            except ValueError:
                continue
            if end < start:
                start, end = end, start
            for pno in range(max(1, start), end + 1):
                if page_count <= 0 or pno <= page_count:
                    pages.add(pno)
        else:
            try:
                pno = int(tok)
            except ValueError:
                continue
            if pno >= 1 and (page_count <= 0 or pno <= page_count):
                pages.add(pno)
    return sorted(pages)


def parse_deferred_sections(md_text: str) -> list[dict[str, str]]:
    """Extract `<!-- section-deferred: ... -->` placeholders in document order."""
    if not md_text or "section-deferred:" not in md_text:
        return []
    return [
        {
            "id": m.group(1),
            "pages": m.group(2),
            "title": m.group(3),
            "tier": m.group(4),
        }
        for m in _DEFERRED_SECTION_RE.finditer(md_text)
    ]


def find_deferred_section_for_page(md_text: str, page_number: int) -> dict[str, str] | None:
    """Return the deferred section dict covering `page_number`, or None."""
    target = int(page_number)
    for sec in parse_deferred_sections(md_text):
        if target in parse_page_range_spec(sec.get("pages") or ""):
            return sec
    return None


def _parse_existing_pages(md_text: str) -> dict[int, str]:
    pages: dict[int, str] = {}
    if not md_text:
        return pages
    matches = list(_PAGE_MARKER_RE.finditer(md_text))
    for idx, m in enumerate(matches):
        pno = int(m.group(1))
        start = m.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(md_text)
        chunk = _DEFERRED_SECTION_RE.sub("", md_text[start:end]).strip()
        pages[pno] = chunk
    return pages


def _escape_deferred_attr(value: str) -> str:
    return (value or "").replace('"', "'").replace("-->", "—").replace("\n", " ").strip()


def merge_pages_into_progressive_markdown(
    existing_md: str,
    new_pages: Sequence[dict[str, Any]],
    *,
    page_count: int,
    fallback_md: str = "",
) -> str:
    """Merge newly converted pages into page-marked Markdown in strictly ascending page order."""
    merged = _parse_existing_pages(existing_md)
    deferred_meta: dict[int, tuple[str, str, str]] = {}
    for sec in parse_deferred_sections(existing_md):
        sec_id = sec.get("id") or ""
        title = sec.get("title") or ""
        tier = sec.get("tier") or "B"
        if tier not in ("A", "B", "C"):
            tier = "B"
        for pno in parse_page_range_spec(sec.get("pages") or ""):
            deferred_meta[pno] = (sec_id, title, tier)

    has_numbered_new = False
    for p in new_pages:
        pno = p.get("page_number")
        if pno is None:
            continue
        has_numbered_new = True
        merged[int(pno)] = str(p.get("markdown") or "").strip()

    if not has_numbered_new and not merged:
        cleaned = normalize_filing_markdown(fallback_md)
        return cleaned

    total_pages = max([int(page_count or 0), *merged.keys(), *deferred_meta.keys()], default=0)
    if total_pages <= 0:
        return join_pages_markdown(new_pages, fallback_md)

    orig_ranges_by_id: dict[str, set[int]] = {}
    for pno, (sec_id, _t, _tier) in deferred_meta.items():
        if sec_id:
            orig_ranges_by_id.setdefault(sec_id, set()).add(pno)

    parts: list[str] = []
    missing_run: list[int] = []

    def _flush_missing() -> None:
        if not missing_run:
            return
        groups: list[tuple[int, int, str, str, str]] = []
        run_start = run_end = missing_run[0]
        cur_meta = deferred_meta.get(run_start)
        for pno in missing_run[1:]:
            meta = deferred_meta.get(pno)
            if pno == run_end + 1 and meta == cur_meta:
                run_end = pno
                continue
            rs, re_ = run_start, run_end
            rng_str = f"{rs}-{re_}" if rs != re_ else str(rs)
            if cur_meta is not None:
                orig_id, title, tier = cur_meta
                orig_set = orig_ranges_by_id.get(orig_id, set())
                sec_id = orig_id if (orig_id and orig_set == set(range(rs, re_ + 1))) else f"{orig_id}-{rs}"
            else:
                sec_id = f"sec-deferred-{rng_str}"
                title = f"待转换页 (p.{rng_str})"
                tier = "B"
            groups.append((rs, re_, sec_id, title, tier))
            run_start = run_end = pno
            cur_meta = meta
        rs, re_ = run_start, run_end
        rng_str = f"{rs}-{re_}" if rs != re_ else str(rs)
        if cur_meta is not None:
            orig_id, title, tier = cur_meta
            orig_set = orig_ranges_by_id.get(orig_id, set())
            sec_id = orig_id if (orig_id and orig_set == set(range(rs, re_ + 1))) else f"{orig_id}-{rs}"
        else:
            sec_id = f"sec-deferred-{rng_str}"
            title = f"待转换页 (p.{rng_str})"
            tier = "B"
        groups.append((rs, re_, sec_id, title, tier))
        for g_s, g_e, g_id, g_title, g_tier in groups:
            g_rng = f"{g_s}-{g_e}" if g_s != g_e else str(g_s)
            parts.append(
                f'<!-- section-deferred: id="{_escape_deferred_attr(g_id)}" '
                f'pages="{g_rng}" title="{_escape_deferred_attr(g_title)}" tier="{g_tier}" -->'
            )
        missing_run.clear()

    for pno in range(1, total_pages + 1):
        if pno in merged:
            _flush_missing()
            body = merged[pno]
            parts.append(f"<!-- page: {pno} -->\n\n{body}" if body else f"<!-- page: {pno} -->")
        else:
            missing_run.append(pno)
    _flush_missing()

    return normalize_filing_markdown("\n\n".join(parts))


def splice_deferred_section(
    md_text: str,
    section_id: str,
    pages: Sequence[dict[str, Any]],
    fallback_md: str = "",
) -> str:
    """Replace the deferred placeholder matching `section_id` with newly converted Markdown."""
    replacement = join_pages_markdown(pages, fallback_md).strip()
    if not replacement:
        return md_text

    target_pat = re.compile(
        rf'^<!--\s*section-deferred:\s*id="{re.escape(section_id)}"\s+pages="[^"]+"\s+title="[^"]*"\s+tier="[ABC]"\s*-->\s*$',
        re.MULTILINE,
    )
    if target_pat.search(md_text):
        return normalize_filing_markdown(target_pat.sub(lambda _m: replacement, md_text, count=1))
    if has_page_markers(md_text) and any(p.get("page_number") is not None for p in pages):
        return merge_pages_into_progressive_markdown(
            md_text,
            pages,
            page_count=0,
            fallback_md=fallback_md,
        )
    return normalize_filing_markdown((md_text.rstrip() + "\n\n" + replacement) if md_text.strip() else replacement)


def get_mineru_queue_status(
    mineru_url: str,
    *,
    timeout: float = 3.0,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any] | None:
    """Fetch `/v1/queue/status` from local mineru_service; return dict or None if unavailable."""
    url = (mineru_url or "").strip().rstrip("/")
    eff_transport = transport if transport is not None else _DEFAULT_TRANSPORT
    if not url and eff_transport is None:
        return None
    base_url = url or DEFAULT_MINERU_SERVICE_URL
    try:
        with httpx.Client(base_url=base_url, timeout=timeout, trust_env=False, transport=eff_transport) as cli:
            resp = cli.get("/v1/queue/status")
            if resp.status_code != 200:
                return None
            data = resp.json()
            return data if isinstance(data, dict) else None
    except Exception:
        return None


def get_pdf_queue_tasks(
    mineru_url: str,
    pdf_path: Path,
    *,
    timeout: float = 5.0,
    transport: httpx.BaseTransport | None = None,
) -> list[dict[str, Any]] | None:
    """Query queue tasks matching `pdf_path`; return list or None if unavailable."""
    url = (mineru_url or "").strip().rstrip("/")
    eff_transport = transport if transport is not None else _DEFAULT_TRANSPORT
    if not url and eff_transport is None:
        return None
    base_url = url or DEFAULT_MINERU_SERVICE_URL
    try:
        with httpx.Client(base_url=base_url, timeout=timeout, trust_env=False, transport=eff_transport) as cli:
            resp = cli.get(
                "/v1/queue/tasks",
                params={"pdf_path": str(Path(pdf_path).expanduser().resolve()), "limit": 20},
            )
            if resp.status_code != 200:
                return None
            data = resp.json()
            return data if isinstance(data, list) else None
    except Exception:
        return None


def prioritize_pdf_in_mineru(
    mineru_url: str,
    pdf_path: Path,
    *,
    output_path: Path | None = None,
    enqueue_if_missing: bool = True,
    timeout: float = 15.0,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any] | None:
    """Promote (or urgently enqueue) `pdf_path` to the front of mineru_service's persistent queue."""
    url = (mineru_url or "").strip().rstrip("/")
    eff_transport = transport if transport is not None else _DEFAULT_TRANSPORT
    if not url and eff_transport is None:
        return None
    base_url = url or DEFAULT_MINERU_SERVICE_URL
    payload: dict[str, Any] = {
        "pdf_path": str(Path(pdf_path).expanduser().resolve()),
        "enqueue_if_missing": enqueue_if_missing,
        "promote_tier_b": True,
    }
    if output_path is not None:
        payload["output_path"] = str(Path(output_path).expanduser().resolve())
    try:
        with httpx.Client(base_url=base_url, timeout=timeout, trust_env=False, transport=eff_transport) as cli:
            resp = cli.post("/v1/queue/prioritize", json=payload)
            if resp.status_code != 200:
                return None
            data = resp.json()
            return data if isinstance(data, dict) else None
    except Exception:
        return None


def join_pages_markdown(pages: Sequence[dict[str, Any]], fallback_md: str = "") -> str:
    """Join per-page Markdown with stable ascending `<!-- page: N -->` markers and canonical normalization."""
    numbered: dict[int, str] = {}
    unnumbered: list[str] = []
    for p in pages:
        pno = p.get("page_number")
        md = str(p.get("markdown") or "").strip()
        if pno is not None:
            numbered[int(pno)] = md
        elif md:
            unnumbered.append(md)
    parts: list[str] = []
    for pno in sorted(numbered):
        md = numbered[pno]
        parts.append(f"<!-- page: {pno} -->\n\n{md}" if md else f"<!-- page: {pno} -->")
    parts.extend(unnumbered)
    if parts:
        return normalize_filing_markdown("\n\n".join(parts))
    return normalize_filing_markdown(fallback_md)


def slice_markdown_page(md_text: str, page_number: int) -> str | None:
    """Extract the Markdown body for a 1-based page from `<!-- page: N -->` markers."""
    if not md_text:
        return None
    matches = list(_PAGE_MARKER_RE.finditer(md_text))
    if not matches:
        return None
    target = int(page_number)
    for idx, m in enumerate(matches):
        if int(m.group(1)) != target:
            continue
        start = m.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(md_text)
        return md_text[start:end].strip()
    return None


def locate_quote_in_markdown(md_text: str, quote: str) -> tuple[int | None, str] | None:
    """Locate `quote` inside page-marked Markdown and return `(page_number, page_or_window_text)`."""
    q_raw = (quote or "").strip()
    if not md_text or not q_raw:
        return None

    match_pos: int | None = None
    candidates: list[str] = [q_raw]
    if len(q_raw) > 48:
        candidates.append(q_raw[:48].strip())
    if len(q_raw) > 24:
        candidates.append(q_raw[:24].strip())

    for cand in candidates:
        if not cand:
            continue
        idx = md_text.find(cand)
        if idx >= 0:
            match_pos = idx
            break

    if match_pos is None:
        collapsed_q = re.sub(r"\s+", " ", q_raw).strip()
        if collapsed_q:
            parts = [re.escape(tok) for tok in collapsed_q.split(" ") if tok]
            if parts:
                pat_text = r"\s+".join(parts[:16])
                try:
                    m = re.search(pat_text, md_text)
                    if m is not None:
                        match_pos = m.start()
                except re.error:
                    match_pos = None

    if match_pos is None:
        return None

    markers = list(_PAGE_MARKER_RE.finditer(md_text))
    if markers:
        prev_marker = None
        for mk in markers:
            if mk.start() <= match_pos:
                prev_marker = mk
            else:
                break
        if prev_marker is not None:
            pno = int(prev_marker.group(1))
            sliced = slice_markdown_page(md_text, pno) or ""
            return pno, sliced

    win_start = max(0, match_pos - 1500)
    win_end = min(len(md_text), match_pos + 3500)
    return None, md_text[win_start:win_end].strip()


def convert_pdf_via_mineru(
    mineru_url: str,
    pdf_path: Path,
    *,
    page_range: str = "",
    tier: str = "auto",
    priority: str = "high",
    timeout: float = 300.0,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any] | None:
    """Call local mineru_service POST /v1/convert (bypasses system proxy); return response dict or None."""
    url = (mineru_url or "").strip().rstrip("/")
    eff_transport = transport if transport is not None else _DEFAULT_TRANSPORT
    if not url and eff_transport is None:
        return None
    base_url = url or DEFAULT_MINERU_SERVICE_URL
    payload = {
        "path": str(Path(pdf_path).expanduser().resolve()),
        "tier": tier,
        "page_range": page_range,
        "parse_mode": "auto",
        "priority": priority,
        "include_pages": True,
        "include_blocks": False,
        "image_mode": "strip",
    }
    try:
        with httpx.Client(base_url=base_url, timeout=timeout, trust_env=False, transport=eff_transport) as cli:
            resp = cli.post("/v1/convert", json=payload)
            if resp.status_code != 200:
                return None
            data = resp.json()
            if not isinstance(data, dict):
                return None
            return data
    except Exception:
        return None
