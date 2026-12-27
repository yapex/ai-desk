"""Knowledge cards projection, topic clusters, outlet density, safe spark archival, and question extraction."""

from __future__ import annotations

import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import Settings
from .db import DeskStore, utc_now_iso
from .inbox_store import InboxStore
from .inbox_triage import infer_topic_cluster
from .wiki_index import (
    WikiIndexManager,
    WikiIndexSnapshot,
    WikiPageNotFoundError,
    WikiSecurityError,
    resolve_safe_relpath,
)
from .wiki_metadata import compute_freshness, compute_trust_tier

_META_ROOT_FILES = frozenset(
    {
        "index.md",
        "log.md",
        "schema.md",
        "agents.md",
        "readme.md",
        "追踪台账.md",
        "定时任务台账.md",
        "maintenance.md",
    }
)

_NOISE_TAG_RE = re.compile(r"\\?#[^\s]+")
_MD_LINK_CLEAN_RE = re.compile(r"\[\[([^|\]]+)(?:\\?\|([^\]]+))?\]\]")
_VERDICT_HEADING_RE = re.compile(r"^#{1,3}\s*(?:①\s*)?当前判定.*$", re.MULTILINE)
_DEF_HEADING_RE = re.compile(r"^#{1,3}\s*(?:定义|核心结论|核心命题|摘要).*$", re.MULTILINE)
_SEED_LINE_RE = re.compile(r"\*\*(?:🌱\s*种子|📌\s*Aha[^*]*|核心判断|核心结论)\*\*[：:]\s*(.+)")
_QUESTION_CUE_RE = re.compile(
    r"(?:^|\n)\s*(?:[-*•]\s*)?(?:未答之问|待查|待验证|核心追问|CONFLICT)\s*[：:]\s*(.+)",
    re.IGNORECASE,
)


def _clean_summary_text(raw: str, limit: int = 160) -> str:
    s = _MD_LINK_CLEAN_RE.sub(lambda m: m.group(2) or m.group(1), raw or "")
    s = _NOISE_TAG_RE.sub("", s)
    s = re.sub(r"[*_`>]+", "", s)
    s = re.sub(r"\s+", " ", s).strip().lstrip("-•:： ").strip()
    if len(s) > limit:
        return s[: limit - 1].rstrip() + "…"
    return s


def _extract_section_text(body: str, heading_re: re.Pattern[str]) -> str:
    m = heading_re.search(body or "")
    if not m:
        return ""
    rest = body[m.end() :]
    lines: list[str] = []
    for ln in rest.splitlines():
        s = ln.strip()
        if s.startswith("## "):
            break
        if not s or s.startswith(("---", "|", "```")):
            continue
        lines.append(s)
        if len(" ".join(lines)) >= 180:
            break
    return " ".join(lines)


def _extract_card_summary(rec: Any, override: str = "") -> str:
    if override.strip():
        return _clean_summary_text(override, 180)
    desc = str(getattr(rec, "description", "") or "").strip()
    if desc:
        return _clean_summary_text(desc, 170)
    body = rec.body_markdown or ""

    if rec.page_type == "entity" or "当前判定" in body:
        sec = _extract_section_text(body, _VERDICT_HEADING_RE)
        cleaned = _clean_summary_text(sec, 170)
        if cleaned:
            return cleaned

    m_seed = _SEED_LINE_RE.search(body)
    if m_seed:
        cleaned = _clean_summary_text(m_seed.group(1), 170)
        if cleaned:
            return cleaned

    sec_def = _extract_section_text(body, _DEF_HEADING_RE)
    if sec_def:
        cleaned = _clean_summary_text(sec_def, 170)
        if cleaned:
            return cleaned

    # First substantive paragraph stripping headings & tag noise
    chunks: list[str] = []
    for ln in body.splitlines():
        s = ln.strip()
        if not s or s.startswith(("# ", "## ", "### ", "---", "|", "```", "> 原始笔记", "> 活状态页")):
            continue
        cleaned_ln = _clean_summary_text(s, 180)
        if len(cleaned_ln) >= 6:
            chunks.append(cleaned_ln)
        if len(" ".join(chunks)) >= 150:
            break
    if chunks:
        return _clean_summary_text(" ".join(chunks), 170)
    return _clean_summary_text(rec.plain_text or rec.title, 170)


def _classify_card_kind(rel_path: str, page_type: str) -> str | None:
    rp_norm = rel_path.replace("\\", "/").lstrip("./")
    lower = rp_norm.lower()
    fname_lower = Path(rp_norm).name.lower()
    if "/" not in rp_norm and fname_lower in _META_ROOT_FILES:
        return None
    if "/_archive/" in f"/{lower}" or lower.startswith("_archive/") or "归档" in Path(rp_norm).stem:
        return None
    if lower.startswith("raw/reports/") or "/raw/reports/" in lower:
        return None
    if lower.startswith(("concepts/", "wiki/concepts/")) or page_type == "concept":
        return "concept"
    if lower.startswith(("entities/", "wiki/companies/")) or page_type == "entity":
        return "entity_verdict"
    if lower.startswith(("research/", "wiki/research/")) or page_type == "research":
        return "research"
    if lower.startswith(("topics/", "people/", "industries/", "wiki/people/", "wiki/munger/")) or page_type in ("topic", "people", "industry"):
        return "topic_people"
    if lower.startswith(("raw/ideas/", "raw/公众号文章/", "raw/mp/", "raw/daily/")):
        return "unmined_spark"
    return None


def _project_snapshot_cards(
    wiki: dict[str, Any],
    snap: WikiIndexSnapshot,
    states: dict[tuple[str, str], dict[str, Any]],
    entity_names: set[str],
    open_note_counts: dict[tuple[str, str], int],
    *,
    is_linked: bool,
) -> list[dict[str, Any]]:
    wid = str(wiki["id"])
    wname = str(wiki.get("name") or wid)
    cards: list[dict[str, Any]] = []

    for rp, rec in snap.pages.items():
        if rec.is_archived:
            continue
        kind = _classify_card_kind(rp, rec.page_type)
        if kind is None:
            continue
        st = states.get((wid, rp)) or {}
        summary = _extract_card_summary(rec, override=str(st.get("summary_override") or ""))
        cluster = str(st.get("topic_cluster") or "").strip() or infer_topic_cluster(
            f"{rec.title}\n{summary}\n{rec.plain_text[:800]}",
            rec.tags,
        )
        manual_uses = int(st.get("manual_use_count") or 0)
        rag_hits = int(st.get("rag_hit_count") or 0)
        bl_count = len(snap.backlinks.get(rp) or ())
        outlet_score = manual_uses * 3 + rag_hits * 2 + bl_count

        applicable_targets: list[str] = list(st.get("used_targets") or [])
        if kind == "entity_verdict" and rec.title not in applicable_targets:
            applicable_targets.append(rec.title)
        for out_ref in snap.resolved_outlinks.get(rp) or ():
            tp = str(out_ref.get("target_path") or "")
            if tp in snap.pages and snap.pages[tp].page_type == "entity":
                ename = snap.pages[tp].title
                if ename not in applicable_targets:
                    applicable_targets.append(ename)
        for ename in entity_names:
            if len(ename) >= 2 and ename in f"{rec.title} {summary}" and ename not in applicable_targets:
                applicable_targets.append(ename)
            if len(applicable_targets) >= 5:
                break

        trust = compute_trust_tier(
            getattr(rec, "generated", None),
            getattr(rec, "verified", ()),
        )
        fresh = compute_freshness(getattr(rec, "stale_after", ""))
        cards.append(
            {
                "wiki_id": wid,
                "wiki_name": wname,
                "is_linked": is_linked,
                "rel_path": rp,
                "title": rec.title,
                "kind": kind,
                "page_type": rec.page_type,
                "is_unclassified": rp.replace("\\", "/").startswith("raw/ideas/未分类/"),
                "updated": rec.updated or rec.created or "",
                "created": rec.created or "",
                "description": str(getattr(rec, "description", "") or ""),
                "summary": summary,
                "tags": list(rec.tags or ())[:6],
                "topic_cluster": cluster,
                "verdict": str(st.get("verdict") or "normal"),
                "manual_use_count": manual_uses,
                "rag_hit_count": rag_hits,
                "backlink_count": bl_count,
                "outlet_score": outlet_score,
                "applicable_targets": applicable_targets[:5],
                "last_sprouted_at": str(st.get("last_sprouted_at") or ""),
                "last_used_at": str(st.get("last_used_at") or ""),
                "open_note_count": open_note_counts.get((wid, rp), 0),
                "trust_tier": trust["trust_tier"],
                "has_trust_metadata": trust["has_trust_metadata"],
                "verified_stale_after_edit": trust["verified_stale_after_edit"],
                "stale_after": fresh["stale_after"],
                "stale_state": fresh["stale_state"],
                "is_stale": fresh["is_stale"],
                "days_until_stale": fresh["days_until_stale"],
            }
        )
    return cards


def _collect_all_cards_for_wiki(
    store: DeskStore,
    index_mgr: WikiIndexManager,
    wiki_id: str,
    *,
    include_linked: bool = True,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    wiki = store.get_wiki(wiki_id)
    if not wiki or not wiki.get("exists"):
        raise WikiPageNotFoundError(f"Wiki 不存在或路径无效：{wiki_id}")
    snap = index_mgr.get_snapshot(wiki)
    states = store.list_knowledge_card_states()
    open_notes = store.list_knowledge_card_notes(scope_type="wiki", status="open", limit=500)
    open_note_counts: dict[tuple[str, str], int] = {}
    for n in open_notes:
        key = (str(n.get("wiki_id") or ""), str(n.get("target_id") or ""))
        open_note_counts[key] = open_note_counts.get(key, 0) + 1

    entity_names = {
        rec.title
        for rec in snap.pages.values()
        if not rec.is_archived and rec.page_type == "entity" and len(rec.title) >= 2
    }

    all_cards = _project_snapshot_cards(
        wiki,
        snap,
        states,
        entity_names,
        open_note_counts,
        is_linked=False,
    )
    if include_linked:
        for lid in wiki.get("linked_wiki_ids") or []:
            lw = store.get_wiki(str(lid))
            if not lw or not lw.get("exists") or lw["id"] == wiki["id"]:
                continue
            try:
                lsnap = index_mgr.get_snapshot(lw)
            except Exception:
                continue
            all_cards.extend(
                _project_snapshot_cards(
                    lw,
                    lsnap,
                    states,
                    entity_names,
                    open_note_counts,
                    is_linked=True,
                )
            )

    cluster_counts: dict[str, int] = {}
    for c in all_cards:
        if c["verdict"] == "dismissed":
            continue
        cl = c["topic_cluster"]
        cluster_counts[cl] = cluster_counts.get(cl, 0) + 1
    return all_cards, cluster_counts


def build_wiki_cards(
    settings: Settings,
    store: DeskStore,
    index_mgr: WikiIndexManager,
    wiki_id: str,
    *,
    include_linked: bool = True,
    cluster: str = "",
    kind: str = "all",
    verdict: str = "all",
    sort: str = "outlet",
    q: str = "",
    limit: int = 120,
) -> dict[str, Any]:
    """Synchronously project Wiki snapshot + SQLite sidecar state into actionable cards."""
    _ = settings
    all_cards, cluster_counts = _collect_all_cards_for_wiki(
        store,
        index_mgr,
        wiki_id,
        include_linked=include_linked,
    )
    unclassified_count = sum(
        1 for c in all_cards if c["is_unclassified"] and c["verdict"] != "dismissed"
    )
    total_non_dismissed = sum(1 for c in all_cards if c["verdict"] != "dismissed")

    filtered = list(all_cards)
    cl_clean = (cluster or "").strip()
    if cl_clean and cl_clean != "all":
        filtered = [c for c in filtered if c["topic_cluster"] == cl_clean]
    kind_clean = (kind or "all").strip().lower()
    if kind_clean and kind_clean != "all":
        if kind_clean == "unclassified":
            filtered = [c for c in filtered if c["is_unclassified"]]
        else:
            filtered = [c for c in filtered if c["kind"] == kind_clean]
    verdict_clean = (verdict or "all").strip().lower()
    if verdict_clean == "active":
        filtered = [c for c in filtered if c["verdict"] != "dismissed"]
    elif verdict_clean in ("normal", "useful", "dismissed"):
        filtered = [c for c in filtered if c["verdict"] == verdict_clean]
    q_norm = (q or "").strip().lower()
    if q_norm:
        filtered = [
            c
            for c in filtered
            if q_norm in f"{c['title']} {c['summary']} {c['topic_cluster']} {' '.join(c['tags'])} {' '.join(c['applicable_targets'])}".lower()
        ]

    sort_key = (sort or "outlet").strip().lower()
    if sort_key == "recent":
        filtered.sort(key=lambda c: (c["updated"] or "0000-00-00", c["outlet_score"]), reverse=True)
    elif sort_key == "dormant":
        filtered.sort(key=lambda c: (c["outlet_score"], c["updated"] or "9999-99-99"))
    else:
        filtered.sort(key=lambda c: (c["outlet_score"], c["verdict"] == "useful", c["updated"] or ""), reverse=True)

    clusters = [
        {"name": name, "count": cnt}
        for name, cnt in sorted(cluster_counts.items(), key=lambda x: (-x[1], x[0]))
    ]
    eff_limit = max(1, min(int(limit), 500))
    return {
        "wiki_id": wiki_id,
        "total_cards": len(filtered),
        "total_active": total_non_dismissed,
        "unclassified_spark_count": unclassified_count,
        "clusters": clusters,
        "cards": filtered[:eff_limit],
    }


def get_related_cards(
    settings: Settings,
    store: DeskStore,
    index_mgr: WikiIndexManager,
    wiki_id: str,
    rel_path: str,
    *,
    limit: int = 8,
) -> list[dict[str, Any]]:
    """Combine backlinks, outlinks, cross-wiki links, and high-outlet same-cluster cards."""
    _ = settings
    wiki = store.get_wiki(wiki_id)
    if not wiki or not wiki.get("exists"):
        raise WikiPageNotFoundError(f"Wiki 不存在：{wiki_id}")
    snap = index_mgr.get_snapshot(wiki)
    all_cards, _ = _collect_all_cards_for_wiki(store, index_mgr, wiki_id, include_linked=True)
    by_key = {(c["wiki_id"], c["rel_path"]): c for c in all_cards}
    cur_card = by_key.get((wiki_id, rel_path))
    cur_cluster = cur_card["topic_cluster"] if cur_card else ""

    related: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = {(wiki_id, rel_path)}

    def _add(wid: str, rp: str, reason: str) -> None:
        key = (wid, rp)
        if key in seen or key not in by_key:
            return
        seen.add(key)
        item = dict(by_key[key])
        item["relation_reason"] = reason
        related.append(item)

    for bl in snap.backlinks.get(rel_path) or ():
        _add(wiki_id, str(bl.get("source_path") or ""), "反向链接")
    for ol in snap.resolved_outlinks.get(rel_path) or ():
        _add(wiki_id, str(ol.get("target_path") or ""), "本页出链")

    if cur_card:
        same_cluster = [
            c
            for c in all_cards
            if (c["wiki_id"], c["rel_path"]) not in seen
            and c["verdict"] != "dismissed"
            and c["topic_cluster"] == cur_cluster
        ]
        same_cluster.sort(key=lambda c: (c["is_linked"], c["outlet_score"], c["updated"]), reverse=True)
        for c in same_cluster:
            reason = "跨库同簇" if c["is_linked"] else "同主题簇"
            _add(c["wiki_id"], c["rel_path"], reason)
            if len(related) >= limit:
                break

    return related[:limit]


def record_rag_citations_usage(
    store: DeskStore,
    wiki_id: str,
    citations: list[dict[str, Any]],
    *,
    context_target: str = "",
) -> int:
    """Increment rag_hit_count for each cited Wiki card during Q&A."""
    updated = 0
    seen: set[tuple[str, str]] = set()
    for c in citations or ():
        if not isinstance(c, dict):
            continue
        c_wid = str(c.get("wiki_id") or wiki_id or "").strip()
        rp = str(c.get("rel_path") or "").strip()
        if not c_wid or not rp or (c_wid, rp) in seen:
            continue
        seen.add((c_wid, rp))
        try:
            store.upsert_knowledge_card_state(
                wiki_id=c_wid,
                rel_path=rp,
                increment_rag_hit=True,
                used_target=context_target,
            )
            updated += 1
        except Exception:
            continue
    return updated


def promote_card_notes_to_inbox(
    settings: Settings,
    store: DeskStore,
    inbox: InboxStore,
    index_mgr: WikiIndexManager,
    *,
    wiki_id: str,
    rel_path: str,
) -> dict[str, Any]:
    """Bundle open inline notes for a Wiki card into an Inbox update draft with lineage."""
    _ = settings
    notes = store.list_knowledge_card_notes(
        scope_type="wiki",
        wiki_id=wiki_id,
        target_id=rel_path,
        status="open",
        limit=100,
    )
    if not notes:
        raise ValueError("当前卡片没有可送回收件箱的未合并批注")

    wiki = store.get_wiki(wiki_id)
    title_stem = Path(rel_path).stem
    if wiki and wiki.get("exists"):
        try:
            snap = index_mgr.get_snapshot(wiki)
            if rel_path in snap.pages:
                title_stem = snap.pages[rel_path].title
        except Exception:
            pass

    lines = [
        f"- **[{('反例核查' if n['note_kind'] == 'counter' else '补一句')} · {n['created_at'][:10]}]**：{n['content']}"
        for n in reversed(notes)
    ]
    md = (
        f"# [沉淀] {title_stem} · 批注汇总\n\n"
        f"> 来源卡片：`{wiki_id}` / `{rel_path}`（共 {len(notes)} 条微批注）\n\n"
        f"## 新增批注与反例\n\n" + "\n".join(lines) + "\n"
    )
    doc = inbox.submit_document(
        content=md,
        format="markdown",
        title=f"[沉淀] {title_stem} 批注汇总",
        source_key=f"promote-notes:{wiki_id}:{rel_path}:{len(notes)}:{notes[0]['id']}",
        source_hint="夜间自动沉淀",
        ingest_meta={
            "loop_channel": "curate",
            "origin_wiki_id": wiki_id,
            "origin_rel_path": rel_path,
            "target_wiki_id": wiki_id,
            "intent": "update_live",
            "page_type": "concept" if rel_path.startswith("concepts/") else "research",
            "target_name": title_stem,
        },
    )
    store.mark_knowledge_card_notes_status(
        note_ids=[n["id"] for n in notes],
        to_status="merged",
    )
    return {"doc": doc, "promoted_count": len(notes)}


def archive_legacy_spark(
    settings: Settings,
    store: DeskStore,
    index_mgr: WikiIndexManager,
    *,
    wiki_id: str,
    rel_path: str,
) -> dict[str, Any]:
    """Safely archive ONLY raw/ideas/* or raw/daily/* files into _archive/raw_ideas/."""
    _ = settings
    cleaned = (rel_path or "").strip().replace("\\", "/")
    if not cleaned or ".." in cleaned.split("/") or cleaned.startswith("/"):
        raise WikiSecurityError("非法路径：禁止目录穿越或绝对路径")
    if not (cleaned.startswith("raw/ideas/") or cleaned.startswith("raw/daily/")):
        raise ValueError("安全限制：仅允许归档 raw/ideas/ 或 raw/daily/ 下的旧碎片，禁止操作活页或报告")

    wiki = store.get_wiki(wiki_id)
    if not wiki or not wiki.get("exists"):
        raise WikiPageNotFoundError(f"Wiki 不存在：{wiki_id}")
    root = Path(wiki["root_path"]).expanduser().resolve()
    src = resolve_safe_relpath(root, cleaned)
    if not src.is_file():
        raise WikiPageNotFoundError(f"文件不存在：{cleaned}")

    dest_dir = root / "_archive" / "raw_ideas"
    dest_dir.mkdir(parents=True, exist_ok=True)
    stem = src.stem
    suffix = src.suffix or ".md"
    dest = dest_dir / f"{stem}{suffix}"
    if dest.exists():
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        dest = dest_dir / f"{stem}_{stamp}{suffix}"
    shutil.move(str(src), str(dest))
    archived_rel = dest.relative_to(root).as_posix()

    state = store.upsert_knowledge_card_state(
        wiki_id=wiki_id,
        rel_path=cleaned,
        verdict="dismissed",
    )
    index_mgr.invalidate(wiki_id)
    return {"archived_path": archived_rel, "state": state}


def extract_open_questions_from_wiki(
    store: DeskStore,
    index_mgr: WikiIndexManager,
    wiki_id: str,
) -> dict[str, Any]:
    """Scan entities/ and research/ for 未答之问 / 待查 / CONFLICT: entries and deduplicate into Question Tank."""
    wiki = store.get_wiki(wiki_id)
    if not wiki or not wiki.get("exists"):
        raise WikiPageNotFoundError(f"Wiki 不存在：{wiki_id}")
    snap = index_mgr.get_snapshot(wiki)
    existing = store.list_knowledge_questions(limit=300)
    existing_keys = {q["title"].strip().lower()[:60] for q in existing}

    created: list[dict[str, Any]] = []
    for rp, rec in snap.pages.items():
        if rec.is_archived or not rp.startswith(("entities/", "research/")):
            continue
        company = rec.title if rec.page_type == "entity" else ""
        for m in _QUESTION_CUE_RE.finditer(rec.body_markdown or ""):
            raw_line = _clean_summary_text(m.group(1), 160)
            if len(raw_line) < 6:
                continue
            dedup_key = raw_line.lower()[:60]
            if dedup_key in existing_keys:
                continue
            existing_keys.add(dedup_key)
            q = store.create_knowledge_question(
                title=raw_line,
                detail=f"自动提取自 {wiki.get('name', wiki_id)} / {rp}",
                source_type="extracted",
                source_ref=rp,
                company=company,
                topic_cluster=infer_topic_cluster(raw_line, rec.tags),
            )
            created.append(q)
            if len(created) >= 20:
                break
    return {"created_count": len(created), "questions": created}


def collect_stale_wiki_pages(
    store: DeskStore,
    index_mgr: WikiIndexManager,
    *,
    limit: int = 20,
    now: datetime | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Scan all mounted wikis for stale/malformed `stale_after` pages and post-edit unverified count."""
    stale_items: list[dict[str, Any]] = []
    reverify_needed_count = 0
    seen_keys: set[tuple[str, str]] = set()

    for wiki in store.list_wikis():
        if not wiki.get("exists"):
            continue
        wid = str(wiki["id"])
        wname = str(wiki.get("name") or wid)
        try:
            snap = index_mgr.get_snapshot(wiki)
        except Exception:
            continue
        for rp, rec in snap.pages.items():
            if rec.is_archived or (wid, rp) in seen_keys:
                continue
            seen_keys.add((wid, rp))
            trust = compute_trust_tier(
                getattr(rec, "generated", None),
                getattr(rec, "verified", ()),
            )
            if trust["verified_stale_after_edit"]:
                reverify_needed_count += 1
            fresh = compute_freshness(getattr(rec, "stale_after", ""), now=now)
            if not fresh["is_stale"]:
                continue
            stale_items.append(
                {
                    "wiki_id": wid,
                    "wiki_name": wname,
                    "rel_path": rp,
                    "title": rec.title,
                    "page_type": rec.page_type,
                    "description": str(getattr(rec, "description", "") or ""),
                    "stale_after": fresh["stale_after"],
                    "stale_state": fresh["stale_state"],
                    "days_until_stale": fresh["days_until_stale"],
                    "trust_tier": trust["trust_tier"],
                    "verified_stale_after_edit": trust["verified_stale_after_edit"],
                    "updated": rec.updated or rec.created or "",
                }
            )

    stale_items.sort(
        key=lambda item: (
            0 if item["stale_state"] == "malformed" else 1,
            item["days_until_stale"] if isinstance(item["days_until_stale"], int) else -999999,
            item["rel_path"],
        )
    )
    eff_limit = max(1, min(int(limit), 500))
    return stale_items[:eff_limit], reverify_needed_count


def build_knowledge_loop_radar_summary(
    settings: Settings,
    store: DeskStore,
    inbox: InboxStore,
    index_mgr: WikiIndexManager,
    *,
    wiki_id: str = "yapex_ob",
) -> dict[str, Any]:
    """Compact summary injected into /api/desk/radar for DeskHomeView."""
    open_qs = store.list_knowledge_questions(status="open", limit=12)
    channel_counts = inbox.count_by_channel(status="pending")
    daily_cards: list[dict[str, Any]] = []
    unclassified_count = 0

    wiki = store.get_wiki(wiki_id)
    if not wiki or not wiki.get("exists"):
        for w in store.list_wikis():
            if w.get("exists"):
                wiki = w
                break
    if wiki and wiki.get("exists"):
        try:
            proj = build_wiki_cards(
                settings,
                store,
                index_mgr,
                wiki["id"],
                include_linked=True,
                verdict="active",
                sort="dormant",
                limit=60,
            )
            unclassified_count = int(proj.get("unclassified_spark_count") or 0)
            cards = proj.get("cards") or []
            pick_spark = next((c for c in cards if c["is_unclassified"]), None)
            pick_concept = next((c for c in cards if c["is_linked"] and c["kind"] == "concept"), None)
            pick_entity = next((c for c in cards if not c["is_linked"] and c["kind"] in ("entity_verdict", "concept")), None)
            for p in (pick_spark, pick_concept, pick_entity):
                if p and p not in daily_cards:
                    daily_cards.append(p)
            if len(daily_cards) < 3:
                for c in cards:
                    if c not in daily_cards:
                        daily_cards.append(c)
                    if len(daily_cards) >= 3:
                        break
        except Exception:
            pass

    all_stale_pages, reverify_needed_count = collect_stale_wiki_pages(
        store,
        index_mgr,
        limit=500,
    )

    return {
        "open_questions": open_qs,
        "daily_cards": daily_cards[:3],
        "inbox_channel_counts": channel_counts,
        "unclassified_spark_count": unclassified_count,
        "scheduler_enabled": bool(store.get_loop_scheduler_prefs().get("enabled")),
        "stale_pages": all_stale_pages[:12],
        "stale_page_count": len(all_stale_pages),
        "reverify_needed_count": reverify_needed_count,
    }
