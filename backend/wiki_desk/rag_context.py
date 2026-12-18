"""Context assembly & prompt engineering for Wiki-grounded Q&A and Inbox document Q&A."""

from __future__ import annotations

from typing import Any

from .config import Settings
from .search import search_wiki
from .wiki_index import WikiIndexSnapshot

WIKI_PRESETS: dict[str, dict[str, str]] = {
    "distill_core": {
        "label": "核心判定提炼",
        "prompt": "提炼当前页面（及选中片段）的核心判定、关键依据、证伪条件与潜在薄弱点；若库内存在关联笔记，请一并串联。",
    },
    "conflict_scan": {
        "label": "全库冲突与缺口排查",
        "prompt": "结合当前 Wiki 里的相关笔记，排查当前页是否存在口径前后冲突、过期未更新的假设，或缺少的一手验证材料。",
    },
    "mine_extensions": {
        "label": "延伸问题与概念挖掘",
        "prompt": "基于当前内容，提出 3 个值得继续深挖的研究问题，并指出哪些新概念/跨页关联值得在后续沉淀为新笔记。",
    },
    "schema_check": {
        "label": "对照 SCHEMA 体检",
        "prompt": "对照当前 Wiki 的 SCHEMA 规范，检查本页在定位、出链、出处标注、结构清晰度上有哪些可改进之处。",
    },
}

MAX_ACTIVE_PAGE_CHARS = 14000
MAX_SCHEMA_CHARS = 2400
MAX_INBOX_CONTEXT_CHARS = 16000
MAX_SNIPPET_CHARS = 1200


def _truncate(text: str, limit: int) -> str:
    s = (text or "").strip()
    if len(s) <= limit:
        return s
    return s[:limit].rstrip() + "\n...(已截断)"


def resolve_question(question: str | None, preset: str | None) -> str:
    q = (question or "").strip()
    if q:
        return q
    if preset and preset in WIKI_PRESETS:
        return WIKI_PRESETS[preset]["prompt"]
    return "请结合上下文总结重点并给出可继续挖掘的研究方向。"


async def build_wiki_qa_context(
    settings: Settings,
    profile: dict[str, Any],
    snapshot: WikiIndexSnapshot,
    *,
    question: str,
    page_path: str = "",
    quote: str = "",
    include_current_page: bool = True,
) -> tuple[str, str, list[dict[str, Any]]]:
    """Assemble (system_instruction, user_prompt_with_context, citations) for a Wiki Q&A turn."""
    wiki_name = str(profile.get("name") or profile.get("id") or "LLM Wiki")
    schema_rel = str(profile.get("schema_page") or "").strip()
    schema_page = snapshot.pages.get(schema_rel) if schema_rel else None

    system_parts = [
        f"你是挂载于本地知识库「{wiki_name}」的投研与认知案头助手（wiki-desk）。",
        "输出原则：\n"
        "1. 中文回答，结论前置；一句一个论点，后跟事实或出处。\n"
        "2. 严格区分【库内既有判断】（必须注明出自哪页，用 `[[页面标题或相对路径]]` 标注，以便前端直接跳转）与【AI 补充推演/挖掘建议】。\n"
        "3. 严禁编造任何未在给定材料中出现的财务数字、时间点或引文；材料未覆盖之处直接说明「库内未见记录」。\n"
        "4. 若用户问题涉及跨页联系，优先从参考笔记片段中交叉引用。",
    ]

    if schema_page:
        system_parts.append(f"【当前知识库 SCHEMA 摘要（{schema_rel}）】\n{_truncate(schema_page.raw_markdown, MAX_SCHEMA_CHARS)}")

    system_instruction = "\n\n".join(system_parts)

    # Retrieve relevant notes from the active Wiki
    search_query_parts = [question]
    active_page = snapshot.pages.get(page_path) if page_path else None
    if quote.strip():
        search_query_parts.append(quote.strip()[:120])
    elif active_page:
        search_query_parts.append(active_page.title)
    combined_query = " ".join(p for p in search_query_parts if p.strip())[:240]

    citations: list[dict[str, Any]] = []
    seen_paths: set[str] = set()
    if active_page and include_current_page:
        seen_paths.add(active_page.rel_path)

    search_res = await search_wiki(
        settings,
        profile,
        snapshot,
        combined_query,
        mode="auto",
        limit=10,
    )

    # Collect top-6 distinct cited pages (excluding active page if already included in full)
    for hit in search_res.get("content_hits", []):
        rp = str(hit.get("rel_path") or "")
        if not rp or rp in seen_paths or rp not in snapshot.pages:
            continue
        seen_paths.add(rp)
        p = snapshot.pages[rp]
        citations.append(
            {
                "rel_path": rp,
                "title": p.title,
                "page_type": p.page_type,
                "heading": str(hit.get("heading") or ""),
                "snippet": _truncate(str(hit.get("snippet") or p.plain_text), MAX_SNIPPET_CHARS),
                "engine": str(hit.get("engine") or "lexical"),
            }
        )
        if len(citations) >= 6:
            break

    if len(citations) < 6:
        for hit in search_res.get("page_hits", []):
            rp = str(hit.get("rel_path") or "")
            if not rp or rp in seen_paths or rp not in snapshot.pages:
                continue
            seen_paths.add(rp)
            p = snapshot.pages[rp]
            citations.append(
                {
                    "rel_path": rp,
                    "title": p.title,
                    "page_type": p.page_type,
                    "heading": "",
                    "snippet": _truncate(p.plain_text, 600),
                    "engine": "metadata",
                }
            )
            if len(citations) >= 6:
                break

    ctx_sections: list[str] = []
    if active_page and include_current_page:
        ctx_sections.append(
            f"【当前正在精读的页面】\n路径：{active_page.rel_path}\n标题：{active_page.title}\n"
            f"---\n{_truncate(active_page.raw_markdown, MAX_ACTIVE_PAGE_CHARS)}"
        )

    if quote.strip():
        quoted = "\n".join(f"> {ln}" for ln in quote.strip().splitlines())
        ctx_sections.append(f"【用户划选的原文片段】\n{quoted}")

    if citations:
        cit_blocks: list[str] = []
        for idx, c in enumerate(citations, start=1):
            head_str = f" · 章节：{c['heading']}" if c["heading"] else ""
            cit_blocks.append(
                f"[{idx}] [[{c['rel_path']}]]（标题：{c['title']}{head_str}）\n{c['snippet']}"
            )
        ctx_sections.append("【全库检索关联片段（Top-6）】\n" + "\n\n".join(cit_blocks))

    ctx_sections.append(f"【用户问题】\n{question.strip()}")

    # Public citations returned to UI (trim bulky snippet to concise preview)
    public_citations = [
        {
            "rel_path": c["rel_path"],
            "title": c["title"],
            "page_type": c["page_type"],
            "heading": c["heading"],
            "snippet": _truncate(c["snippet"], 220),
            "engine": c["engine"],
        }
        for c in citations
    ]
    return system_instruction, "\n\n".join(ctx_sections), public_citations


def build_inbox_qa_context(
    doc: dict[str, Any],
    context_text: str,
    *,
    question: str,
    quote: str = "",
) -> tuple[str, str]:
    title = str(doc.get("title") or "未命名报告")
    system_instruction = (
        f"你是挂载于个人案头收件箱的报告伴读助手（wiki-desk），正在伴读报告《{title}》。\n"
        "请基于报告原文与划选片段，中文回答、结论前置，严禁编造原文中不存在的数字或引文。"
    )
    parts: list[str] = [
        f"【报告标题】{title}",
        f"【报告正文节选】\n{_truncate(context_text, MAX_INBOX_CONTEXT_CHARS)}",
    ]
    if quote.strip():
        quoted = "\n".join(f"> {ln}" for ln in quote.strip().splitlines())
        parts.append(f"【用户划选原文】\n{quoted}")
    parts.append(f"【用户问题】\n{question.strip()}")
    return system_instruction, "\n\n".join(parts)
