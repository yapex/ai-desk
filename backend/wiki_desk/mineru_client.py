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
        return target_pat.sub(lambda _m: replacement, md_text, count=1).strip() + "\n"
    return (md_text.rstrip() + "\n\n" + replacement + "\n") if md_text.strip() else (replacement + "\n")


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
    """Join per-page Markdown with stable `<!-- page: N -->` markers for instant page slicing."""
    parts: list[str] = []
    for p in pages:
        pno = p.get("page_number")
        md = str(p.get("markdown") or "").strip()
        if pno is not None:
            parts.append(f"<!-- page: {int(pno)} -->\n\n{md}" if md else f"<!-- page: {int(pno)} -->")
        elif md:
            parts.append(md)
    if parts:
        return unicodedata.normalize("NFC", "\n\n".join(parts)).strip() + "\n"
    cleaned = unicodedata.normalize("NFC", (fallback_md or "").strip())
    return (cleaned + "\n") if cleaned else ""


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
