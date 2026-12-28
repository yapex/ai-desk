"""Shared helpers and adapter dispatchers for inbox ingestion."""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import Any

from ..config import Settings
from ..db import DeskStore
from ..inbox_store import InboxStore
from ..writeback import (
    WritebackError,
    _apply_buffett_write_sync,
    _apply_generic_write_sync,
    _apply_native_wiki_write_sync,
    _apply_yapex_ob_write,
)

ENTITY_OVERSIZED_SOFT_LIMIT = 195
PERIOD_RE = re.compile(r"((?:FY)?20\d{2}(?:[HQ][1-4]|年报|中报|三季报|一季报)?)", re.IGNORECASE)
SYMBOL_PARENS_RE = re.compile(r"[（(]\s*([A-Za-z0-9.]{2,14})(?:\s+[^）)]*)?[）)]")
TICKER_NAME_RE = re.compile(r"^([^\s（(]+?)[（(]")


def resolve_default_wiki(
    store: DeskStore,
    doc: dict[str, Any],
    requested_wiki_id: str | None = None,
) -> dict[str, Any]:
    """Select the target Wiki from explicit argument, ingest_meta hint, yapex_ob, or first wiki."""
    req_id = (requested_wiki_id or "").strip()
    if req_id:
        wiki = store.get_wiki(req_id)
        if not wiki:
            raise WritebackError(f"未找到挂载的 Wiki：{req_id}")
        return wiki

    ingest_meta = doc.get("ingest_meta")
    if isinstance(ingest_meta, dict):
        for key in ("wiki_id", "suggested_wiki"):
            cand = str(ingest_meta.get(key) or "").strip()
            if cand:
                wiki = store.get_wiki(cand)
                if wiki:
                    return wiki

    ob = store.get_wiki("yapex_ob")
    if ob:
        return ob

    wikis = store.list_wikis()
    if not wikis:
        raise WritebackError("当前未挂载任何本地知识库，请先在设置中挂载 Wiki")
    return wikis[0]


def pick_unique_archive_path(archive_dir: Path, old_stem: str, today_compact: str) -> Path:
    base_name = f"{old_stem}_归档_{today_compact}"
    cand = archive_dir / f"{base_name}.md"
    if not cand.exists():
        return cand
    idx = 2
    while True:
        cand = archive_dir / f"{base_name}_{idx}.md"
        if not cand.exists():
            return cand
        idx += 1


def append_yapex_ob_log_sync(root: Path, lines: list[str]) -> bool:
    log_file = root / "log.md"
    if not log_file.is_file() or not lines:
        return False
    block = "\n".join(lines).rstrip() + "\n"
    existing = log_file.read_text(encoding="utf-8", errors="replace")
    sep = "" if (not existing or existing.endswith("\n")) else "\n"
    log_file.write_text(f"{existing}{sep}{block}", encoding="utf-8")
    return True


def format_entity_sources(
    settings: Settings,
    company: str,
    company_dir: str,
    doc_id: str,
) -> list[str]:
    sources = [f"raw/reports/{company}/", f"会话:ai-desk/inbox/{doc_id}"]
    default_ir = (Path.home() / "workspace" / "ir-materials").resolve()
    if company_dir and settings.ir_materials_dir == default_ir and (default_ir / company_dir).is_dir():
        sources.append(f"~/workspace/ir-materials/{company_dir}/")
    return sources


def market_stock_tag(symbol: str, company_dir: str) -> str:
    sym = (symbol or "").upper()
    cd = (company_dir or "").lower()
    if sym.endswith(".HK") or cd.startswith("hk"):
        return "hk-stock"
    if sym.endswith((".SH", ".SZ", ".BJ")) or cd.startswith(("sh", "sz", "bj")):
        return "a-stock"
    return "us-stock"


def extract_verdict(md_text: str, kind: str) -> str:
    patterns = (
        re.compile(r"^\s*[-*]?\s*\*\*摘要定级\*\*[：:]\s*(.+)$", re.MULTILINE),
        re.compile(r"^\s*[-*]?\s*\*\*综合判定[：:]\s*(.+?)\*\*\s*$", re.MULTILINE),
        re.compile(r"^\s*[-*]?\s*\*\*综合研判[：:]\s*(.+?)\*\*\s*$", re.MULTILINE),
        re.compile(r"^\s*[-*]?\s*\*\*综合判定\*\*[：:]\s*(.+)$", re.MULTILINE),
        re.compile(r"^\s*[-*]?\s*\*\*综合研判\*\*[：:]\s*(.+)$", re.MULTILINE),
    )
    for pat in patterns:
        m = pat.search(md_text or "")
        if m:
            clean = re.sub(r"\s+", " ", m.group(1)).strip().strip("*").strip()
            if clean:
                return clean[:180]
    for ln in (md_text or "").splitlines():
        s = ln.strip()
        if s and not s.startswith(("#", ">", "|", "---")):
            clean = re.sub(r"[*_`]+", "", s)
            return re.sub(r"\s+", " ", clean).strip()[:160]
    return f"{kind} 已完成并归档至 raw/reports/"


def is_within_any(path: Path, roots: list[Path]) -> bool:
    try:
        resolved = path.resolve()
    except OSError:
        return False
    return any(resolved.is_relative_to(r.resolve()) for r in roots if r)


def collect_inline_inbox_notes_markdown(store: DeskStore, doc_id: str) -> str:
    inline_notes = store.list_knowledge_card_notes(scope_type="inbox", target_id=doc_id, status="open", limit=50)
    if not inline_notes:
        return ""
    note_lines: list[str] = []
    for n in reversed(inline_notes):
        label = "反例核查" if n.get("note_kind") == "counter" else "补一句批注"
        stamp = str(n.get("created_at") or "")[:10]
        note_lines.append(f"- **[{label} · {stamp}]**：{str(n.get('content') or '').strip()}")
    return "\n\n## 审阅与反例批注\n\n" + "\n".join(note_lines)


def collect_qa_notes_markdown(store: DeskStore, doc_id: str) -> str:
    sections: list[str] = []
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
        sections.append("## 伴读讨论纪要\n\n" + "\n".join(qa_lines))

    inline_section = collect_inline_inbox_notes_markdown(store, doc_id).strip()
    if inline_section:
        sections.append(inline_section)

    if not sections:
        return ""
    return "\n\n" + "\n\n".join(sections)


def strip_heavy_fields_for_api(plan: dict[str, Any]) -> dict[str, Any]:
    cleaned = {k: v for k, v in plan.items() if k not in ("all_writes", "_verdicts")}
    cleaned_writes: list[dict[str, Any]] = []
    for item in plan.get("to_write") or []:
        c = {k: v for k, v in item.items() if k != "markdown"}
        cleaned_writes.append(c)
    cleaned["to_write"] = cleaned_writes
    return cleaned


def read_html_doc_if_html(inbox: InboxStore, doc: dict[str, Any]) -> str:
    if doc.get("format") != "html":
        return ""
    try:
        return inbox.get_raw_html_path(doc["doc_id"]).read_text(encoding="utf-8", errors="replace")
    except Exception:
        return ""


def inbox_source_ref(doc_id: str) -> str:
    return f"会话:ai-desk/inbox/{doc_id}"


async def write_item_via_adapter(
    settings: Settings,
    root: Path,
    wiki: dict[str, Any],
    adapter: str,
    *,
    intent: str,
    title: str,
    page_type: str,
    category: str,
    company: str,
    target_name: str,
    tags: list[str],
    sources: list[str],
    summary: str,
    markdown: str,
    fixed_name: str = "",
    description: str = "",
    stale_after: str = "",
    generated_by: str = "ai-desk/writeback",
    verified_by: str = "",
) -> list[str]:
    if adapter == "yapex_ob":
        return await _apply_yapex_ob_write(
            settings,
            root,
            intent=intent,
            title=title,
            page_type=page_type,
            category=category,
            company=company,
            target_name=target_name,
            tags=tags,
            sources=sources,
            summary=summary,
            markdown=markdown,
            fixed_name=fixed_name,
            description=description,
            stale_after=stale_after,
            generated_by=generated_by,
            verified_by=verified_by,
        )
    if adapter == "native_wiki":
        return await asyncio.to_thread(
            _apply_native_wiki_write_sync,
            root,
            intent=intent,
            title=title,
            page_type=page_type,
            category=category,
            company=company,
            target_name=target_name,
            tags=tags,
            sources=sources,
            summary=summary,
            markdown=markdown,
            fixed_name=fixed_name,
            description=description,
            stale_after=stale_after,
            verified_by=verified_by,
        )
    if adapter == "warren_buffett":
        return await asyncio.to_thread(
            _apply_buffett_write_sync,
            settings,
            root,
            intent=intent,
            title=title,
            page_type=page_type,
            target_name=target_name,
            tags=tags,
            sources=sources,
            markdown=markdown,
        )
    return await asyncio.to_thread(
        _apply_generic_write_sync,
        root,
        wiki,
        intent=intent,
        title=title,
        page_type=page_type,
        target_name=target_name,
        tags=tags,
        sources=sources,
        markdown=markdown,
        description=description,
        stale_after=stale_after,
        verified_by=verified_by,
    )
