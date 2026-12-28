"""Context assembly & prompt engineering for Wiki-grounded Q&A and Inbox document Q&A."""

from __future__ import annotations

import asyncio
from typing import Any

from .config import Settings
from .ir_materials_qa import collect_firsthand_context
from .search import search_wiki
from .wiki_index import WikiIndexSnapshot
from .wiki_metadata import extract_okf_metadata, format_okf_prompt_annotation

_OKF_RISK_RULE = (
    "注意：若当前页面或引用片段标有「到期」或「日期异常」，"
    "回答时必须显式提示该页数据可能已过时（建议用最新一期财报/材料重跑更新），不得当作最新定稿。"
)


def _has_okf_risk(items: list[dict[str, Any]]) -> bool:
    return any(
        bool(it.get("is_stale"))
        for it in items
        if isinstance(it, dict)
    )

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


async def collect_wiki_citations(
    settings: Settings,
    profile: dict[str, Any],
    snapshot: WikiIndexSnapshot,
    *,
    query: str,
    exclude_paths: set[str] | None = None,
    limit: int = 6,
    snippet_limit: int = MAX_SNIPPET_CHARS,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Search Wiki and return (full_citations, public_citations) deduplicated up to limit."""
    seen_paths: set[str] = set(exclude_paths or ())
    citations: list[dict[str, Any]] = []
    search_res = await search_wiki(
        settings,
        profile,
        snapshot,
        query[:240],
        mode="auto",
        limit=max(limit + 4, 8),
    )

    for hit in search_res.get("content_hits", []):
        rp = str(hit.get("rel_path") or "")
        if not rp or rp in seen_paths or rp not in snapshot.pages:
            continue
        seen_paths.add(rp)
        p = snapshot.pages[rp]
        okf = extract_okf_metadata(p.frontmatter)
        okf_note = format_okf_prompt_annotation(okf)
        citations.append(
            {
                "rel_path": rp,
                "title": p.title,
                "page_type": p.page_type,
                "heading": str(hit.get("heading") or ""),
                "snippet": _truncate(str(hit.get("snippet") or p.plain_text), snippet_limit),
                "engine": str(hit.get("engine") or "lexical"),
                "okf_note": okf_note,
                "trust_tier": okf["trust_tier"],
                "is_stale": okf["is_stale"],
                "verified_stale_after_edit": okf["verified_stale_after_edit"],
                "stale_after": okf["stale_after"],
            }
        )
        if len(citations) >= limit:
            break

    if len(citations) < limit:
        for hit in search_res.get("page_hits", []):
            rp = str(hit.get("rel_path") or "")
            if not rp or rp in seen_paths or rp not in snapshot.pages:
                continue
            seen_paths.add(rp)
            p = snapshot.pages[rp]
            okf = extract_okf_metadata(p.frontmatter)
            okf_note = format_okf_prompt_annotation(okf)
            citations.append(
                {
                    "rel_path": rp,
                    "title": p.title,
                    "page_type": p.page_type,
                    "heading": "",
                    "snippet": _truncate(p.plain_text, 600),
                    "engine": "metadata",
                    "okf_note": okf_note,
                    "trust_tier": okf["trust_tier"],
                    "is_stale": okf["is_stale"],
                    "verified_stale_after_edit": okf["verified_stale_after_edit"],
                    "stale_after": okf["stale_after"],
                }
            )
            if len(citations) >= limit:
                break

    public_citations = [
        {
            "rel_path": c["rel_path"],
            "title": c["title"],
            "page_type": c["page_type"],
            "heading": c["heading"],
            "snippet": _truncate(c["snippet"], 220),
            "engine": c["engine"],
            "trust_tier": c["trust_tier"],
            "is_stale": c["is_stale"],
            "verified_stale_after_edit": c["verified_stale_after_edit"],
        }
        for c in citations
    ]
    return citations, public_citations


def detect_overview_gap(reply_text: str, citations: list[dict[str, Any]]) -> bool:
    """Detect whether an overview pre-integration indicates a knowledge gap worth web research."""
    text = (reply_text or "").strip()
    if any(k in text for k in ("库内已完整覆盖", "无明显缺口", "已完整覆盖")):
        return False
    gap_markers = ("知识缺口", "缺口", "未见记录", "缺少", "不足以", "尚未收录", "没有记录", "未收录")
    if any(k in text for k in gap_markers):
        return True
    return len(citations) <= 2


async def collect_federated_citations(
    settings: Settings,
    linked_wikis: list[tuple[dict[str, Any], WikiIndexSnapshot]],
    *,
    query: str,
    max_total: int = 4,
    snippet_limit: int = 900,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Collect cross-wiki reference citations round-robin across linked wikis."""
    ref_targets = list(linked_wikis or ())
    if not ref_targets or not (query or "").strip():
        return [], []

    async def _collect_ref(
        ref_prof: dict[str, Any],
        ref_snap: WikiIndexSnapshot,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        try:
            full_cits, pub_cits = await collect_wiki_citations(
                settings,
                ref_prof,
                ref_snap,
                query=query,
                exclude_paths=None,
                limit=4,
                snippet_limit=snippet_limit,
            )
            wid = str(ref_prof["id"])
            wname = str(ref_prof.get("name") or wid)
            for item in full_cits:
                item["kind"] = "cross_wiki"
                item["wiki_id"] = wid
                item["wiki_name"] = wname
            for item in pub_cits:
                item["kind"] = "cross_wiki"
                item["wiki_id"] = wid
                item["wiki_name"] = wname
            return full_cits, pub_cits
        except Exception:
            return [], []

    ref_batches = await asyncio.gather(*(_collect_ref(rp, rs) for rp, rs in ref_targets))
    ref_full_all: list[dict[str, Any]] = []
    ref_pub_all: list[dict[str, Any]] = []
    max_len = max((len(fb) for fb, _ in ref_batches), default=0)
    for i in range(max_len):
        for fb, pb in ref_batches:
            if i < len(fb) and len(ref_full_all) < max_total:
                ref_full_all.append(fb[i])
                ref_pub_all.append(pb[i])
    return ref_full_all, ref_pub_all


def _append_federated_prompt_sections(
    system_instruction: str,
    ctx_sections: list[str],
    ref_full_all: list[dict[str, Any]],
) -> str:
    if not ref_full_all:
        return system_instruction
    ref_rules_lines = [
        "【跨库联邦参照规则】",
        "1. 主库内容代表当前决策口径，请标为【主库既有判断】并用 [[相对路径或标题]] 标注（不加反引号）。",
        "2. 下方参考库仅作历史案例/方法论参照，不得覆盖主库判断；引用时必须标为【参考库·库名】并使用以下跨库双链格式（不加反引号）：",
    ]
    seen_ref_ids: set[str] = set()
    for rc in ref_full_all:
        rw_id = rc["wiki_id"]
        if rw_id not in seen_ref_ids:
            seen_ref_ids.add(rw_id)
            ref_rules_lines.append(
                f"   - {rc['wiki_name']}：[[wiki:{rw_id}/相对路径|标题]]"
            )
    ref_blocks: list[str] = []
    for idx, c in enumerate(ref_full_all, start=1):
        head_str = f" · 章节：{c['heading']}" if c["heading"] else ""
        note_str = f" · {c['okf_note']}" if c.get("okf_note") else ""
        ref_blocks.append(
            f"[R{idx}] [[wiki:{c['wiki_id']}/{c['rel_path']}|{c['title']}]]"
            f"（来源：{c['wiki_name']}{head_str}{note_str}）\n{c['snippet']}"
        )
    ctx_sections.append(
        "【挂载参考库对照片段（跨库参照，非主库判定）】\n" + "\n\n".join(ref_blocks)
    )
    return system_instruction + "\n\n" + "\n".join(ref_rules_lines)


async def build_wiki_qa_context(
    settings: Settings,
    profile: dict[str, Any],
    snapshot: WikiIndexSnapshot,
    *,
    question: str,
    page_path: str = "",
    quote: str = "",
    include_current_page: bool = True,
    mode: str = "qa",
    ir_codes: list[str] | None = None,
    linked_wikis: list[tuple[dict[str, Any], WikiIndexSnapshot]] | None = None,
) -> tuple[str, str, list[dict[str, Any]]]:
    """Assemble (system_instruction, user_prompt_with_context, citations) for a Wiki Q&A turn."""
    wiki_name = str(profile.get("name") or profile.get("id") or "LLM Wiki")
    schema_rel = str(profile.get("schema_page") or "").strip()
    schema_page = snapshot.pages.get(schema_rel) if schema_rel else None
    eff_mode = (mode or "qa").strip().lower()

    if eff_mode == "overview":
        system_parts = [
            f"你是挂载于本地知识库「{wiki_name}」的快速预整合助手（AI Desk）。",
            "请仅依据下方给出的【库内检索关联片段】与【当前页面】，在极短篇幅内输出两段：\n"
            "【库内已有整合】先一句话给结论，再用 2–4 个要点浓缩库内已有信息，所有出处用 [[页面标题或相对路径]] 标注（不要加反引号）。\n"
            "【知识缺口】明确列出库内缺失、过期或不足以回答用户问题的关键维度；如果库内材料已经足够完整回答，请明确写「库内已完整覆盖」。\n"
            "严禁编造任何未在给定库内材料中出现的数字、时间点或外部事实。",
        ]
    elif eff_mode == "research":
        system_parts = [
            f"你是挂载于本地知识库「{wiki_name}」的投研外网深挖助手（AI Desk）。",
            "本轮允许并鼓励使用联网检索查证公开一手资料（如 SEC 13F、年报、股东信、财报公告、官方问答）。\n"
            "输出原则：\n"
            "1. 中文回答，结论前置；一句一个论点，后跟事实与精确出处。\n"
            "2. 严格区分【库内既有】（用 [[页面标题或相对路径]] 标注，不要加反引号）与【外网查证】（必须标注来源名称、机构或链接与日期）。\n"
            "3. 若前序对话已指出库内知识缺口，请优先补齐完整时间轴、关键数据与背景逻辑；查不到的事实直接说明未核实，严禁编造。",
        ]
    else:
        system_parts = [
            f"你是挂载于本地知识库「{wiki_name}」的投研与认知案头助手（AI Desk）。",
            "输出原则：\n"
            "1. 中文回答，结论前置；一句一个论点，后跟事实或出处。\n"
            "2. 严格区分【库内既有判断】（必须注明出自哪页，用 [[页面标题或相对路径]] 标注，不要加反引号，以便前端直接跳转）与【AI 补充推演/挖掘建议】。\n"
            "3. 严禁编造任何未在给定材料中出现的财务数字、时间点或引文；材料未覆盖之处直接说明「库内未见记录」。\n"
            "4. 若用户问题涉及跨页联系，优先从参考笔记片段中交叉引用。",
        ]

    if schema_page:
        system_parts.append(f"【当前知识库 SCHEMA 摘要（{schema_rel}）】\n{_truncate(schema_page.raw_markdown, MAX_SCHEMA_CHARS)}")

    system_instruction = "\n\n".join(system_parts)

    search_query_parts = [question]
    active_page = snapshot.pages.get(page_path) if page_path else None
    if quote.strip():
        search_query_parts.append(quote.strip()[:120])
    elif active_page:
        search_query_parts.append(active_page.title)
    combined_query = " ".join(p for p in search_query_parts if p.strip())[:240]

    exclude = {active_page.rel_path} if (active_page and include_current_page) else set()
    ref_targets = list(linked_wikis or ())
    if ref_targets and combined_query:
        (citations, public_citations), (ref_full_all, ref_pub_all) = await asyncio.gather(
            collect_wiki_citations(
                settings,
                profile,
                snapshot,
                query=combined_query,
                exclude_paths=exclude,
                limit=6,
                snippet_limit=MAX_SNIPPET_CHARS,
            ),
            collect_federated_citations(
                settings,
                ref_targets,
                query=combined_query,
                max_total=4,
                snippet_limit=900,
            ),
        )
        public_citations.extend(ref_pub_all)
    else:
        citations, public_citations = await collect_wiki_citations(
            settings,
            profile,
            snapshot,
            query=combined_query,
            exclude_paths=exclude,
            limit=6,
            snippet_limit=MAX_SNIPPET_CHARS,
        )
        ref_full_all = []

    ctx_sections: list[str] = []
    risk_items: list[dict[str, Any]] = list(citations) + list(ref_full_all)
    if active_page and include_current_page:
        active_okf = extract_okf_metadata(active_page.frontmatter)
        active_note = format_okf_prompt_annotation(active_okf)
        risk_items.append(active_okf)
        status_line = f"\n状态：{active_note}" if active_note else ""
        ctx_sections.append(
            f"【当前正在精读的页面】\n路径：{active_page.rel_path}\n标题：{active_page.title}{status_line}\n"
            f"---\n{_truncate(active_page.raw_markdown, MAX_ACTIVE_PAGE_CHARS)}"
        )

    if quote.strip():
        quoted = "\n".join(f"> {ln}" for ln in quote.strip().splitlines())
        ctx_sections.append(f"【用户划选的原文片段】\n{quoted}")

    if citations:
        cit_blocks: list[str] = []
        for idx, c in enumerate(citations, start=1):
            head_str = f" · 章节：{c['heading']}" if c["heading"] else ""
            note_str = f" · {c['okf_note']}" if c.get("okf_note") else ""
            cit_blocks.append(
                f"[{idx}] [[{c['rel_path']}]]（标题：{c['title']}{head_str}{note_str}）\n{c['snippet']}"
            )
        ctx_sections.append("【全库检索关联片段（Top-6）】\n" + "\n\n".join(cit_blocks))

    system_instruction = _append_federated_prompt_sections(
        system_instruction,
        ctx_sections,
        ref_full_all,
    )
    if _has_okf_risk(risk_items):
        system_instruction = system_instruction + "\n\n" + _OKF_RISK_RULE

    approved_codes = [str(c).strip() for c in (ir_codes or []) if str(c).strip()][:2]
    if approved_codes:
        system_instruction += (
            "\n\n【一手财报与三层取数纪律（用户已授权关联本机资料库）】\n"
            "1. 严格区分三类出处：\n"
            "   - 【Wiki 既有判断】：用 [[页面相对路径或标题]] 标注（不要加反引号）。\n"
            "   - 【L1 财报正文/附注与 invest-db 标准数】：用 [[filing:公司代码/文件名]] 标注（不要加反引号），币种使用代码（USD/HKD/CNY）。\n"
            "   - 【L1.5 电话会/管理层口径】：管理层原话若未在财报正文或附注中印证，必须显式标为「二手·管理层口径」，不得混同为 L1 财报事实。\n"
            "2. 禁止照抄未经验证的二次计算比率；若需提及某期缺失原件或某期电话会缺失，请明确指出。"
        )
        ir_blocks: list[str] = []
        db_blocks: list[str] = []
        for code in approved_codes:
            fh = await collect_firsthand_context(settings, code, question, limit=4)
            for s in fh["snippets"]:
                head_txt = f" · {s['heading']}" if s.get("heading") else ""
                ir_blocks.append(
                    f"[{s['tier']}] [[filing:{s['rel_path']}]]（{s['title']}{head_txt} · L{s['line_start']}）\n{s['snippet']}"
                )
            if fh["structured_text"]:
                db_blocks.append(fh["structured_text"])
            public_citations.extend(fh["citations"])
        if ir_blocks:
            ctx_sections.append("【本机一手财报与电话会原文片段（用户已授权关联）】\n" + "\n\n".join(ir_blocks))
        if db_blocks:
            ctx_sections.append("【本机 invest-db 结构化财务与补充披露摘要】\n" + "\n\n".join(db_blocks))

    ctx_sections.append(f"【用户问题】\n{question.strip()}")
    return system_instruction, "\n\n".join(ctx_sections), public_citations


def build_inbox_qa_context(
    doc: dict[str, Any],
    context_text: str,
    *,
    question: str,
    quote: str = "",
    wiki_name: str = "",
    wiki_citations: list[dict[str, Any]] | None = None,
    linked_citations: list[dict[str, Any]] | None = None,
    mode: str = "qa",
) -> tuple[str, str]:
    title = str(doc.get("title") or "未命名报告")
    cits = [c for c in (wiki_citations or []) if isinstance(c, dict)]
    eff_mode = (mode or "qa").strip().lower()
    if eff_mode == "research":
        system_instruction = (
            f"你是挂载于个人案头收件箱的外网查证助手（AI Desk），正在核查待审阅稿件《{title}》"
            + (f" 与知识库「{wiki_name or 'Wiki'}」。\n" if cits else "。\n")
            + "本轮允许联网查证外部一手资料（官方公告、财报、监管披露），请严格区分【稿件原文披露】【Wiki 既有判断】【外网查证（标明出处与日期）】，严禁编造。"
        )
    elif cits:
        wiki_hint = f"并可对照已挂载知识库「{wiki_name or 'Wiki'}」的既有判断"
        system_instruction = (
            f"你是挂载于个人案头收件箱的报告伴读助手（AI Desk），正在伴读待审阅稿件《{title}》，{wiki_hint}。\n"
            "输出原则：\n"
            "1. 基于稿件原文与划选片段中文回答、结论前置；严格区分【稿件原文披露】与【Wiki 既有判断】。\n"
            "2. 引用 Wiki 笔记时用 [[页面路径或标题]] 标注（不要加反引号）以便前端直跳。\n"
            "3. 严禁编造原文或库内未出现过的数字与引文。"
        )
    else:
        system_instruction = (
            f"你是挂载于个人案头收件箱的报告伴读助手（AI Desk），正在伴读报告《{title}》。\n"
            "请基于报告原文与划选片段，中文回答、结论前置，严禁编造原文中不存在的数字或引文。"
        )

    parts: list[str] = [
        f"【报告标题】{title}",
        f"【报告正文节选】\n{_truncate(context_text, MAX_INBOX_CONTEXT_CHARS)}",
    ]
    if quote.strip():
        quoted = "\n".join(f"> {ln}" for ln in quote.strip().splitlines())
        parts.append(f"【用户划选原文】\n{quoted}")
    if cits:
        cit_blocks = []
        for idx, c in enumerate(cits, start=1):
            head_str = f" · {c['heading']}" if c.get("heading") else ""
            note_str = f" · {c['okf_note']}" if c.get("okf_note") else ""
            cit_blocks.append(
                f"[{idx}] [[{c['rel_path']}]]（{c.get('title') or c['rel_path']}{head_str}{note_str}）\n{c.get('snippet') or ''}"
            )
        parts.append(f"【知识库（{wiki_name or 'Wiki'}）关联既有笔记对照】\n" + "\n\n".join(cit_blocks))
    if linked_citations:
        system_instruction = _append_federated_prompt_sections(
            system_instruction,
            parts,
            linked_citations,
        )
    if _has_okf_risk(cits + list(linked_citations or ())):
        system_instruction = system_instruction + "\n\n" + _OKF_RISK_RULE
    parts.append(f"【用户问题】\n{question.strip()}")
    return system_instruction, "\n\n".join(parts)


def build_filing_qa_context(
    *,
    filing_path: str,
    page_number: int | None,
    page_text: str,
    entity_title: str,
    entity_path: str,
    entity_markdown: str,
    question: str,
    quote: str = "",
    mode: str = "qa",
    linked_citations: list[dict[str, Any]] | None = None,
    linked_public_citations: list[dict[str, Any]] | None = None,
) -> tuple[str, str, list[dict[str, Any]]]:
    """Assemble (system_instruction, user_prompt, citations) for Phase 3 filing Q&A."""
    page_label = f"第 {page_number} 页" if page_number else "全文节选"
    eff_mode = (mode or "qa").strip().lower()
    web_extra = (
        "\n4. 本轮为外网深挖查证模式，允许检索外部一手公开资料交叉核验，并明确区分【外网查证（标明出处与日期）】。"
        if eff_mode == "research"
        else ""
    )
    system_instruction = (
        f"你是挂载于原始财报精读台（AI Desk Phase 3）的投研对账助手，正在对比原始财报《{filing_path}》（{page_label}）"
        + (f" 与知识库活页 [[{entity_path}]]（{entity_title}）。\n" if entity_path else "。\n")
        + "输出原则：\n"
        "1. 中文回答，结论前置；明确判断该原文片段是「印证 / 证伪 / 口径漂移 / 新风险」。\n"
        "2. 严格区分【原始财报披露】与【Wiki 既有判断】，引用活页时使用 [[页面路径或名称]] 标注（不要加反引号）以便前端回跳与沉淀。\n"
        "3. 严禁编造未在给定材料中出现的数字或引文。"
        + web_extra
    )
    parts: list[str] = [f"【原始财报片段】{filing_path} · {page_label}\n{_truncate(page_text, MAX_ACTIVE_PAGE_CHARS)}"]
    citations: list[dict[str, Any]] = []
    if entity_path and entity_markdown.strip():
        parts.append(f"【关联 Wiki 活页】[[{entity_path}]]（{entity_title}）\n{_truncate(entity_markdown, 6000)}")
        citations.append(
            {
                "rel_path": entity_path,
                "title": entity_title or entity_path,
                "page_type": "entity",
                "heading": "",
                "snippet": _truncate(entity_markdown, 220),
                "engine": "filing_link",
            }
        )
    if quote.strip():
        quoted = "\n".join(f"> {ln}" for ln in quote.strip().splitlines())
        parts.append(f"【用户划选财报原文】\n{quoted}")
    if linked_citations:
        system_instruction = _append_federated_prompt_sections(
            system_instruction,
            parts,
            linked_citations,
        )
    if linked_public_citations:
        citations.extend(linked_public_citations)
    parts.append(f"【用户问题】\n{question.strip()}")
    return system_instruction, "\n\n".join(parts), citations


async def build_research_qa_context(
    settings: Settings,
    *,
    run_id: str,
    company_name: str,
    symbol: str,
    period: str,
    reports: list[dict[str, Any]],
    question: str,
    quote: str = "",
    yapex_wiki: dict[str, Any] | None = None,
    yapex_snap: WikiSnapshot | None = None,
    buffett_wiki: dict[str, Any] | None = None,
    buffett_snap: WikiSnapshot | None = None,
) -> tuple[str, str, list[dict[str, Any]]]:
    """Assemble four-source context: (1) research reports, (2) IR/invest-db, (3) yapex_ob, (4) Buffett Wiki."""
    citations: list[dict[str, Any]] = []
    parts: list[str] = []

    # 1) Current research reports (3R / Risk / Teardown)
    rep_blocks: list[str] = []
    for rep in reports[:4]:
        content = str(rep.get("content") or "").strip()
        if not content:
            continue
        label = str(rep.get("label") or rep.get("key") or "报告")
        fname = str(rep.get("filename") or label)
        budget = 4500 if rep.get("key") in ("teardown", "3r") else 2800
        rep_blocks.append(f"### 【本次投研报告 · {label}】({fname})\n{_truncate(content, budget)}")
        citations.append(
            {
                "rel_path": fname,
                "title": f"{company_name} {label}",
                "page_type": "research",
                "heading": period,
                "snippet": _truncate(content, 200),
                "kind": "research_report",
                "tier": "REPORT",
            }
        )
    if rep_blocks:
        parts.append("\n\n".join(rep_blocks))

    # 2) Firsthand IR materials & invest-db
    if symbol:
        try:
            fh = await collect_firsthand_context(settings, symbol, f"{company_name} {question}", limit=3)
            if fh.get("structured_text"):
                parts.append(f"【一手结构化数据（invest-db）】\n{_truncate(str(fh['structured_text']), 2600)}")
            for s in fh.get("snippets") or []:
                parts.append(
                    f"【一手原件 {s.get('tier', 'L1')}】{s.get('rel_path')}:{s.get('line_start')}\n"
                    f"{_truncate(str(s.get('snippet') or ''), 700)}"
                )
            citations.extend(fh.get("citations") or [])
        except Exception:
            pass

    # 3) yapex_ob historical notes
    risk_cits: list[dict[str, Any]] = []
    if yapex_wiki and yapex_snap:
        try:
            full_c, short_c = await collect_wiki_citations(
                settings, yapex_wiki, yapex_snap, query=f"{company_name} {question}", limit=3, snippet_limit=700
            )
            if full_c:
                risk_cits.extend(full_c)
                y_blocks = [
                    f"- [[{c['rel_path']}]]（{c['title']}{' · ' + c['okf_note'] if c.get('okf_note') else ''}）：{c['snippet']}"
                    for c in full_c
                ]
                parts.append("【yapex_ob 历史沉淀】\n" + "\n".join(y_blocks))
                citations.extend(short_c)
        except Exception:
            pass

    # 4) Warren Buffett Wiki mental models
    if buffett_wiki and buffett_snap:
        try:
            full_b, short_b = await collect_wiki_citations(
                settings, buffett_wiki, buffett_snap, query=question, limit=2, snippet_limit=700
            )
            if full_b:
                risk_cits.extend(full_b)
                b_blocks = [
                    f"- [[wiki:warren_buffett_wiki/{c['rel_path']}|{c['title']}]]"
                    f"{'（' + c['okf_note'] + '）' if c.get('okf_note') else ''}：{c['snippet']}"
                    for c in full_b
                ]
                parts.append("【巴菲特 Wiki 思想参照】\n" + "\n".join(b_blocks))
                citations.extend(short_b)
        except Exception:
            pass

    if quote.strip():
        quoted = "\n".join(f"> {ln}" for ln in quote.strip().splitlines())
        parts.append(f"【用户划选原文】\n{quoted}")
    parts.append(f"【用户问题】\n{question.strip()}")

    system_instruction = (
        f"你是 AI Desk 专属投研深度伴读助手，正在围绕「{company_name}」（`{symbol}` {period}，`run_id={run_id}`）回答问题。\n"
        "你同时掌握四源上下文：【本次投研报告】、【一手原件与 invest-db】、【yapex_ob 历史沉淀】与【巴菲特 Wiki】。\n"
        "回答原则：\n"
        "1. 中文回答，结论前置，严谨克制；严禁编造给定材料之外的数字或引文。\n"
        "2. 引用库内笔记时使用 [[页面名称]] 标注，明确区分「报告结论 / 原件事实 / 巴菲特原则对照」。\n"
        "3. 严禁给出买卖结论，只给判据、区间与可观察证伪条件。"
    )
    if _has_okf_risk(risk_cits):
        system_instruction = system_instruction + "\n\n" + _OKF_RISK_RULE
    return system_instruction, "\n\n".join(parts), citations
