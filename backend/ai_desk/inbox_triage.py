"""Inbox triage single-direction valve and counter-argument (devil's advocate) engine."""

from __future__ import annotations

import json
import re
from typing import Any, Awaitable, Callable

from .config import Settings
from .db import DeskStore, utc_now_iso
from .inbox_store import InboxStore
from .llm import complete_llm_prompt
from .rag_context import collect_federated_citations, collect_wiki_citations
from .wiki_index import WikiIndexManager

VALID_CHANNELS = ("sprout", "mature", "curate", "conflict", "primary_watch", "external")

_CLUSTER_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("护城河与竞争壁垒", ("护城河", "壁垒", "转换成本", "网络效应", "独占", "垄断", "moat", "竞争优势")),
    ("定价权与毛销差", ("定价权", "提价", "毛利率", "毛销差", "pricing", "议价", "提价权")),
    ("资本配置与回购", ("资本配置", "回购", "分红", "资本开支", "capex", "roiic", "roic", "再投资", "并购")),
    ("估值与安全边际", ("估值", "pe", "pb", "dcf", "安全边际", "g3", "买入区间", "隐含增速", "折现")),
    ("财务排雷与现金流", ("排雷", "现金流", "fcf", "ocf", "应收", "存货", "净现比", "减值", "造假", "债务", "折旧")),
    ("商业模式与规模效应", ("规模经济", "规模效应", "商业模式", "单位经济", "ue", "单店", "飞轮", "周转", "成本优势", "密度")),
    ("AI 与技术演进", ("ai", "大模型", "算力", "agent", "云", "maas", "gpu", "入口侵蚀", "自动化")),
    ("管理层与治理", ("管理层", "叙事漂移", "治理", "创始人", "关联交易", "审计", "诚实", "承诺", "激励", "言行")),
    ("心智模型与决策", ("心智模型", "二阶思维", "反脆弱", "逆向", "概率", "决策", "心理学", "哲学", "第一性原理", "利益攸关")),
)

_CONFLICT_CUES = ("冲突", "证伪", "反转", "矛盾", "下降", "转负", "推翻", "失效", "恶化", "风险", "下滑", "背离", "低于", "漂移", "反例")
_JSON_OBJ_RE = re.compile(r"\{[\s\S]*\}")
_TOKEN_RE = re.compile(r"[\u4e00-\u9fff]{2,}|[A-Za-z][A-Za-z0-9_-]{1,}")


def classify_inbox_channel(doc: dict[str, Any]) -> str:
    """Normalize an inbox document into one of: sprout/mature/curate/conflict/external."""
    return InboxStore.classify_channel(doc)


def infer_topic_cluster(text: str, tags: list[str] | None = None) -> str:
    """Deterministic keyword/tag cluster inference without calling any LLM."""
    hay = f"{' '.join(tags or [])} {text or ''}".lower()
    best_name = "待归类灵感"
    best_score = 0
    for name, keywords in _CLUSTER_RULES:
        score = sum(hay.count(kw.lower()) for kw in keywords)
        if score > best_score:
            best_score = score
            best_name = name
    return best_name


def _extract_json_dict(raw: str) -> dict[str, Any] | None:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    m = _JSON_OBJ_RE.search(text)
    if not m:
        return None
    try:
        parsed = json.loads(m.group(0))
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        return None


def _strip_noise_lines(text: str) -> list[str]:
    out: list[str] = []
    for raw in (text or "").splitlines():
        s = raw.strip()
        if not s or s.startswith(("---", "```", "|")):
            continue
        s = re.sub(r"^#+\s*", "", s)
        s = re.sub(r"\\?#[^\s]+", "", s).strip()
        s = re.sub(r"^[-*•>\d.]+\s*", "", s).strip()
        s = re.sub(r"\*\*([^*]+)\*\*", r"\1", s)
        if len(s) >= 8:
            out.append(s)
    return out


def _extract_propositions_heuristic(title: str, body: str) -> list[str]:
    lines = _strip_noise_lines(body)
    props: list[str] = []
    for ln in lines:
        if ln == title or ln.startswith(("来源", "出处", "created:", "updated:")):
            continue
        clean = ln[:120].rstrip("；;，,")
        if clean and clean not in props:
            props.append(clean)
        if len(props) >= 3:
            break
    if not props and title.strip():
        props.append(title.strip()[:120])
    return props


def _extract_bigrams(text: str) -> set[str]:
    t = (text or "").lower()
    tokens: set[str] = set()
    for m in _TOKEN_RE.findall(t):
        if re.match(r"^[a-z]", m):
            tokens.add(m)
        else:
            if len(m) == 2:
                tokens.add(m)
            else:
                for i in range(len(m) - 1):
                    tokens.add(m[i : i + 2])
    return tokens


def _match_open_questions(store: DeskStore, title: str, body: str, *, limit: int = 3) -> list[dict[str, Any]]:
    open_qs = store.list_knowledge_questions(status="open", limit=50)
    if not open_qs:
        return []
    doc_grams = _extract_bigrams(f"{title} {body[:2000]}")
    scored: list[tuple[int, dict[str, Any]]] = []
    for q in open_qs:
        q_grams = _extract_bigrams(f"{q['title']} {q['detail']} {q['company']}")
        overlap = len(doc_grams & q_grams)
        if q["company"] and q["company"] in f"{title} {body[:2000]}":
            overlap += 4
        if overlap >= 2:
            scored.append((overlap, q))
    scored.sort(key=lambda x: (-x[0], x[1]["updated_at"]))
    return [
        {
            "id": q["id"],
            "title": q["title"],
            "company": q["company"],
            "score": sc,
        }
        for sc, q in scored[:limit]
    ]


def _resolve_target_wiki(store: DeskStore, wiki_id: str) -> dict[str, Any] | None:
    wid = (wiki_id or "").strip()
    if wid:
        w = store.get_wiki(wid)
        if w and w.get("exists"):
            return w
    ob = store.get_wiki("yapex_ob")
    if ob and ob.get("exists"):
        return ob
    for w in store.list_wikis():
        if w.get("exists"):
            return w
    return None


def _resolve_linked_snapshots(store: DeskStore, index_mgr: WikiIndexManager, wiki: dict[str, Any]) -> list[tuple[dict[str, Any], Any]]:
    out: list[tuple[dict[str, Any], Any]] = []
    for lid in wiki.get("linked_wiki_ids") or []:
        lw = store.get_wiki(str(lid))
        if lw and lw.get("exists") and lw["id"] != wiki["id"]:
            try:
                out.append((lw, index_mgr.get_snapshot(lw)))
            except Exception:
                pass
    return out


async def triage_inbox_document(
    settings: Settings,
    store: DeskStore,
    inbox: InboxStore,
    index_mgr: WikiIndexManager,
    doc_id: str,
    *,
    wiki_id: str = "",
    llm_fn: Callable[[str], Awaitable[str]] | None = None,
) -> dict[str, Any]:
    """Run single-direction intake valve triage and persist result in ingest_meta.triage."""
    doc = inbox.get_doc(doc_id, touch=False)
    body = (inbox.read_source_markdown(doc_id) or inbox.read_context_text(doc_id) or doc["title"]).strip()
    title = str(doc.get("title") or "").strip()
    wiki = _resolve_target_wiki(store, wiki_id)

    full_cits: list[dict[str, Any]] = []
    pub_cits: list[dict[str, Any]] = []
    linked_cits: list[dict[str, Any]] = []
    if wiki is not None:
        snap = index_mgr.get_snapshot(wiki)
        query = f"{title} {body[:200]}"[:240]
        full_cits, pub_cits = await collect_wiki_citations(
            settings,
            wiki,
            snap,
            query=query,
            limit=5,
            snippet_limit=600,
        )
        linked_targets = _resolve_linked_snapshots(store, index_mgr, wiki)
        if linked_targets:
            _, linked_cits = await collect_federated_citations(
                settings,
                linked_targets,
                query=query,
                max_total=3,
                snippet_limit=500,
            )

    matched_questions = _match_open_questions(store, title, body, limit=3)

    # Heuristic baseline (always deterministic, zero-network safe)
    propositions = _extract_propositions_heuristic(title, body)
    topic_cluster = infer_topic_cluster(f"{title}\n{body[:2500]}")
    body_grams = _extract_bigrams(f"{title} {body[:1200]}")

    has_conflict_cue = any(cue in body for cue in _CONFLICT_CUES)
    top_overlap = 0.0
    related_pages: list[dict[str, Any]] = []
    for c in pub_cits:
        c_grams = _extract_bigrams(f"{c.get('title', '')} {c.get('snippet', '')}")
        denom = max(1, min(len(body_grams), len(c_grams)))
        ov = len(body_grams & c_grams) / denom if c_grams and body_grams else 0.0
        top_overlap = max(top_overlap, ov)
        rel = "conflict" if (has_conflict_cue and ov >= 0.15) else ("corroborate" if ov >= 0.25 else "extend")
        related_pages.append(
            {
                "wiki_id": wiki["id"] if wiki else "",
                "rel_path": c.get("rel_path", ""),
                "title": c.get("title", ""),
                "page_type": c.get("page_type", ""),
                "relation": rel,
                "snippet": str(c.get("snippet") or "")[:140],
            }
        )
    for c in linked_cits:
        related_pages.append(
            {
                "wiki_id": str(c.get("wiki_id") or ""),
                "rel_path": str(c.get("rel_path") or ""),
                "title": str(c.get("title") or ""),
                "page_type": str(c.get("page_type") or ""),
                "relation": "extend",
                "snippet": str(c.get("snippet") or "")[:140],
            }
        )

    if any(r["relation"] == "conflict" for r in related_pages):
        novelty = "conflict"
    elif top_overlap >= 0.72 and len(body) < 800:
        novelty = "duplicate"
    else:
        novelty = "incremental"

    live_match = next((r for r in related_pages if r["page_type"] in ("entity", "concept", "research") and r["wiki_id"] == (wiki["id"] if wiki else "")), None)
    if novelty == "duplicate":
        recommended_action = "discard"
        recommended_target = live_match["rel_path"] if live_match else ""
    elif novelty == "conflict" and live_match:
        recommended_action = "merge_live"
        recommended_target = live_match["rel_path"]
    elif live_match and top_overlap >= 0.22:
        recommended_action = "merge_live"
        recommended_target = live_match["rel_path"]
    elif len(body) >= 350 and topic_cluster != "待归类灵感":
        recommended_action = "new_concept"
        recommended_target = f"concepts/{topic_cluster}.md"
    else:
        recommended_action = "keep_raw"
        recommended_target = ""

    # Optional LLM refinement (injected llm_fn only by default when no configured LLM is forced;
    # callers may pass use_llm=True in HTTP handler if desired)
    llm_raw = ""
    if llm_fn is not None:
        prompt = (
            f"请作为知识库入口分诊编辑，输出严格 JSON：\n"
            f'{{"propositions":[2-3条核心命题字符串],"topic_cluster":"主题簇","novelty":"incremental|duplicate|conflict",'
            f'"recommended_action":"merge_live|new_concept|keep_raw|discard","recommended_target":"相对路径或空"}}\n\n'
            f"标题：{title}\n正文：\n{body[:3500]}\n\n"
            f"库内相关页：\n" + "\n".join(f"- {r['rel_path']} ({r['title']}): {r['snippet']}" for r in related_pages[:4])
        )
        try:
            llm_raw = await llm_fn(prompt)
        except Exception:
            llm_raw = ""

    parsed = _extract_json_dict(llm_raw) if llm_raw else None
    if parsed:
        if isinstance(parsed.get("propositions"), list) and parsed["propositions"]:
            propositions = [str(x).strip()[:140] for x in parsed["propositions"] if str(x).strip()][:3]
        if str(parsed.get("topic_cluster") or "").strip():
            topic_cluster = str(parsed["topic_cluster"]).strip()[:40]
        nv = str(parsed.get("novelty") or "").strip().lower()
        if nv in ("incremental", "duplicate", "conflict"):
            novelty = nv
        ra = str(parsed.get("recommended_action") or "").strip().lower()
        if ra in ("merge_live", "new_concept", "keep_raw", "discard"):
            recommended_action = ra
        if isinstance(parsed.get("recommended_target"), str):
            recommended_target = parsed["recommended_target"].strip()[:160]

    triage_result = {
        "propositions": propositions,
        "topic_cluster": topic_cluster,
        "novelty": novelty,
        "related_pages": related_pages[:6],
        "matched_questions": matched_questions,
        "recommended_action": recommended_action,
        "recommended_target": recommended_target,
        "checked_at": utc_now_iso(),
        "wiki_id": wiki["id"] if wiki else "",
    }
    updated_doc = inbox.update_ingest_meta(
        doc_id,
        {
            "triage": triage_result,
            "matched_question_ids": [q["id"] for q in matched_questions],
        },
    )
    return {"doc": updated_doc, "triage": triage_result}


def _build_heuristic_counter(title: str, content: str, quote: str, evidence: list[dict[str, Any]]) -> tuple[str, str]:
    focus = (quote or title or content[:120]).strip()[:120]
    ev_lines = (
        "\n".join(f"  - [[{e['rel_path']}|{e['title']}]]：{str(e.get('snippet') or '')[:100]}" for e in evidence[:3])
        if evidence
        else "  - 截至当前库内索引，尚未检出直接反例判例，待补充一手反面财报或同行失败样本。"
    )
    suggested_q = f"「{title[:32]}」在什么关键前提失效时会完全逆转？"
    md = (
        f"① **反面判例或冲突事实**：\n"
        f"- 针对「{focus}」，需要对照库内边界证据：\n{ev_lines}\n"
        f"② **成立前提与失效边界**：\n"
        f"- 若行业技术范式切换、供给无序扩张或客户转换成本下降，上述逻辑可能从优势转为负担。\n"
        f"- 警惕幸存者偏差：把阶段性景气或周期顺风误判为结构性护城河。\n"
        f"③ **可证伪追问**：\n"
        f"- {suggested_q}"
    )
    return md, suggested_q


async def generate_counter_argument(
    settings: Settings,
    store: DeskStore,
    inbox: InboxStore,
    index_mgr: WikiIndexManager,
    *,
    scope_type: str,
    wiki_id: str,
    target_id: str,
    quote: str = "",
    llm_fn: Callable[[str], Awaitable[str]] | None = None,
) -> dict[str, Any]:
    """Generate a 3-point devil's advocate counter-argument and persist it as a counter note."""
    st = (scope_type or "wiki").strip().lower()
    if st not in ("wiki", "inbox"):
        raise ValueError(f"Unsupported scope_type: {scope_type}")

    wiki = _resolve_target_wiki(store, wiki_id)
    eff_wiki_id = wiki["id"] if wiki else (wiki_id or "")
    title = ""
    body = ""
    if st == "inbox":
        doc = inbox.get_doc(target_id, touch=False)
        title = str(doc.get("title") or target_id)
        body = (inbox.read_source_markdown(target_id) or inbox.read_context_text(target_id) or title).strip()
    else:
        if wiki is None:
            raise ValueError("未找到可用的 Wiki")
        snap = index_mgr.get_snapshot(wiki)
        if target_id not in snap.pages:
            raise ValueError(f"Wiki 页面不存在：{target_id}")
        page = snap.pages[target_id]
        title = page.title
        body = page.body_markdown or page.plain_text

    evidence: list[dict[str, Any]] = []
    if wiki is not None:
        snap = index_mgr.get_snapshot(wiki)
        q_str = f"{title} 排雷 风险 失效 反例 {quote[:80]}"[:240]
        _, pub_cits = await collect_wiki_citations(
            settings,
            wiki,
            snap,
            query=q_str,
            exclude_paths={target_id} if st == "wiki" else set(),
            limit=4,
            snippet_limit=450,
        )
        evidence.extend(pub_cits)
        linked_targets = _resolve_linked_snapshots(store, index_mgr, wiki)
        if linked_targets:
            _, ref_cits = await collect_federated_citations(
                settings,
                linked_targets,
                query=f"{title} 风险 失败 {quote[:60]}"[:200],
                max_total=2,
                snippet_limit=400,
            )
            evidence.extend(ref_cits)

    counter_md = ""
    suggested_q = f"「{title[:32]}」在什么关键前提失效时会完全逆转？"
    if llm_fn is not None:
        prompt = (
            "你是冷静苛刻的投资与认知反驳官（反驳舱）。请围绕以下内容提出三点式反驳，严禁顺着赞美：\n"
            "① 反面判例或冲突事实\n② 成立前提与失效边界\n③ 可证伪追问（给出1个明确问题）\n\n"
            f"标题：{title}\n焦点片段：{quote or '全文'}\n内容摘要：\n{body[:2800]}\n\n"
            "参考证据：\n" + "\n".join(f"- {e.get('rel_path', '')} ({e.get('title', '')}): {str(e.get('snippet', ''))[:180]}" for e in evidence[:5])
        )
        try:
            counter_md = (await llm_fn(prompt)).strip()
        except Exception:
            counter_md = ""
    else:
        try:
            profile = store.resolve_llm_profile("qa")
            if profile and (profile.get("api_key") or not profile.get("requires_api_key", True)):
                if profile.get("protocol") in ("openai_compatible", "gemini", "anthropic"):
                    prompt = (
                        "你是冷静苛刻的投资与认知反驳官（反驳舱）。请用中文输出三点式反驳：\n"
                        "① 反面判例或冲突事实\n② 成立前提与失效边界\n③ 可证伪追问\n\n"
                        f"标题：{title}\n焦点片段：{quote or '全文'}\n内容摘要：\n{body[:2800]}\n\n"
                        "参考证据：\n" + "\n".join(f"- {e.get('rel_path', '')}: {str(e.get('snippet', ''))[:180]}" for e in evidence[:5])
                    )
                    counter_md = (
                        await complete_llm_prompt(
                            settings,
                            profile,
                            system_instruction="只做严谨反证与边界拆解，不迎合。",
                            prompt=prompt,
                            title=f"反驳舱 · {title[:24]}",
                            temperature=0.3,
                        )
                    ).strip()
        except Exception:
            counter_md = ""

    if not counter_md:
        counter_md, suggested_q = _build_heuristic_counter(title, body, quote, evidence)

    note = store.add_knowledge_card_note(
        scope_type=st,
        wiki_id=eff_wiki_id,
        target_id=target_id,
        note_kind="counter",
        content=counter_md,
        meta={
            "quote": (quote or "")[:300],
            "suggested_question": suggested_q,
            "evidence": [
                {
                    "rel_path": str(e.get("rel_path") or ""),
                    "title": str(e.get("title") or ""),
                    "wiki_id": str(e.get("wiki_id") or eff_wiki_id),
                }
                for e in evidence[:5]
            ],
        },
    )
    return {
        "note": note,
        "suggested_question": suggested_q,
        "evidence": note["meta"]["evidence"],
    }
