"""Nightly automatic Q&A insight curator (inbox_review default or auto_apply with git revert)."""

from __future__ import annotations

import json
import re
from typing import Any, Awaitable, Callable

from .config import Settings
from .db import DeskStore
from .inbox_store import InboxStore
from .llm import complete_llm_prompt
from .wiki_index import WikiIndexManager
from .writeback import apply_writeback

MIN_SUBSTANTIVE_CHARS = 120
_JSON_BLOCK_RE = re.compile(r"\{[\s\S]*\}")


def _extract_json_obj(raw: str) -> dict[str, Any] | None:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    m = _JSON_BLOCK_RE.search(text)
    if not m:
        return None
    try:
        parsed = json.loads(m.group(0))
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        return None


def _build_transcript_text(thread: dict[str, Any]) -> tuple[str, int]:
    lines: list[str] = []
    total_chars = 0
    for msg in thread.get("messages") or []:
        role = str(msg.get("role") or "")
        status = str(msg.get("status") or "done")
        content = str(msg.get("content") or "").strip()
        if role not in ("user", "assistant") or status != "done" or not content:
            continue
        label = "用户" if role == "user" else "助手"
        lines.append(f"### {label}\n{content}")
        total_chars += len(content)
    return "\n\n".join(lines), total_chars


def _fallback_extract(thread: dict[str, Any], transcript: str) -> dict[str, Any]:
    title = str(thread.get("title") or "研究问答沉淀").strip()[:48]
    return {
        "worthy": True,
        "title": title,
        "intent": "new_topic",
        "page_type": "research",
        "company": "",
        "tags": ["qa-curated"],
        "summary": f"自动提炼自多轮会话《{title}》",
        "markdown": f"# {title}\n\n> 夜间自动沉淀草稿（待人工 5 秒复核放行）\n\n{transcript[:6000]}",
    }


async def run_nightly_curation(
    settings: Settings,
    store: DeskStore,
    inbox: InboxStore,
    index_mgr: WikiIndexManager,
    *,
    trigger: str = "manual",
    mode_override: str | None = None,
    llm_fn: Callable[[dict[str, Any], str], Awaitable[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Scan uncurated multi-turn QA threads, filter chit-chat, and curate into inbox or wiki."""
    prefs = store.get_curator_prefs()
    eff_mode = (mode_override or prefs.get("mode") or "inbox_review").strip().lower()
    if eff_mode not in ("inbox_review", "auto_apply"):
        eff_mode = "inbox_review"
    target_wiki_id = str(prefs.get("target_wiki_id") or "yapex_ob").strip()
    min_messages = int(prefs.get("min_messages") or 2)

    threads = store.list_uncurated_qa_threads(min_messages=min_messages, limit=30)
    items: list[dict[str, Any]] = []
    extracted_count = 0

    for thread in threads:
        tid = str(thread["id"])
        msg_count = int(thread.get("message_count") or len(thread.get("messages") or []))
        transcript, char_count = _build_transcript_text(thread)

        if char_count < MIN_SUBSTANTIVE_CHARS:
            store.mark_thread_curated(tid, msg_count)
            items.append(
                {
                    "thread_id": tid,
                    "title": thread.get("title") or tid,
                    "action": "skipped_short",
                    "char_count": char_count,
                }
            )
            continue

        proposal: dict[str, Any] | None = None
        if llm_fn is not None:
            proposal = await llm_fn(thread, transcript)
        else:
            try:
                profile = store.resolve_llm_profile("writeback")
                sys_ins = (
                    "你是知识库夜间沉淀编辑。请评估以下多轮研究对话是否包含值得长期归档的新事实、判断、反证或概念。"
                    "只输出 JSON：{\"worthy\": bool, \"title\": str, \"intent\": \"new_topic\"|\"raw\"|\"update_live\", "
                    "\"page_type\": str, \"company\": str, \"tags\": [str], \"summary\": str, \"markdown\": str}。"
                    "纯寒暄或重复查询返回 worthy=false。"
                )
                raw = await complete_llm_prompt(
                    settings,
                    profile,
                    system_instruction=sys_ins,
                    prompt=transcript[:12000],
                    title=f"AI Desk 夜间萃取 · {thread.get('title', tid)[:24]}",
                    temperature=0.2,
                )
                proposal = _extract_json_obj(raw)
            except Exception as exc:
                items.append(
                    {
                        "thread_id": tid,
                        "title": thread.get("title") or tid,
                        "action": "error",
                        "error": str(exc)[:200],
                    }
                )
                continue

        if not proposal or not proposal.get("worthy"):
            store.mark_thread_curated(tid, msg_count)
            items.append(
                {
                    "thread_id": tid,
                    "title": thread.get("title") or tid,
                    "action": "skipped_unworthy",
                    "char_count": char_count,
                }
            )
            continue

        title = str(proposal.get("title") or thread.get("title") or "研究问答沉淀").strip()[:80]
        intent = str(proposal.get("intent") or "new_topic").strip()
        if intent not in ("raw", "update_live", "new_topic"):
            intent = "new_topic"
        md_body = str(proposal.get("markdown") or "").strip() or transcript[:6000]
        summary = str(proposal.get("summary") or f"自动提炼自《{thread.get('title', tid)}》").strip()
        tags = [str(t).strip() for t in (proposal.get("tags") or ["qa-curated"]) if str(t).strip()]
        company = str(proposal.get("company") or "").strip()
        page_type = str(proposal.get("page_type") or "research").strip()

        if eff_mode == "auto_apply":
            wb_run = await apply_writeback(
                settings,
                store,
                index_mgr,
                wiki_id=target_wiki_id,
                intent=intent,
                title=title,
                markdown=md_body,
                page_type=page_type,
                category="对话产出",
                company=company,
                tags=tags,
                sources=[f"会话:ai-desk/curate/{tid}"],
                summary=summary,
                thread_id=tid,
            )
            store.mark_thread_curated(tid, msg_count)
            extracted_count += 1
            items.append(
                {
                    "thread_id": tid,
                    "title": title,
                    "action": "auto_applied",
                    "wiki_id": target_wiki_id,
                    "writeback_run_id": wb_run.get("id", ""),
                    "target_paths": wb_run.get("target_paths") or [],
                }
            )
        else:
            source_key = f"curate:{tid}:{msg_count}"
            doc = inbox.submit_document(
                content=md_body,
                format="markdown",
                title=f"[沉淀] {title}",
                source_key=source_key,
                source_hint="夜间自动沉淀",
                ingest_meta={
                    "loop_channel": "curate",
                    "curator_thread_id": tid,
                    "intent": intent,
                    "target_wiki_id": target_wiki_id,
                    "summary": summary,
                    "tags": tags,
                    "company": company,
                    "page_type": page_type,
                },
            )
            store.mark_thread_curated(tid, msg_count)
            extracted_count += 1
            items.append(
                {
                    "thread_id": tid,
                    "title": title,
                    "action": "queued_inbox",
                    "doc_id": doc.get("doc_id", ""),
                    "source_key": source_key,
                }
            )

    return store.create_curation_run(
        trigger=trigger,
        mode=eff_mode,
        scanned_threads=len(threads),
        extracted_count=extracted_count,
        items=items,
        status="done",
    )
