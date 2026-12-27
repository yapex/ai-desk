"""Hybrid search across a Wiki: instant page metadata search + zg semantic search + lexical fallback."""

from __future__ import annotations

import asyncio
import os
import re
import time
from pathlib import Path
from typing import Any

from .config import Settings
from .wiki_index import WikiIndexSnapshot, _is_ignored_filename

_ZG_HEADER_RE = re.compile(r"^#\d+\s+(.+?):(\d+)(?:-(\d+))?\s*$")


def parse_zg_output(raw_stdout: str, snapshot: WikiIndexSnapshot) -> list[dict[str, Any]]:
    """Parse `zg <query> --color never` output blocks into structured content hits."""
    if not (raw_stdout or "").strip():
        return []
    hits: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    snippet_lines: list[str] = []

    def _flush() -> None:
        nonlocal cur, snippet_lines
        if not cur:
            return
        rel = cur["rel_path"]
        fname = Path(rel).name
        if not _is_ignored_filename(fname) and rel.lower().endswith((".md", ".markdown")):
            page = snapshot.pages.get(rel)
            if page is not None or (snapshot.root_path / rel).is_file():
                snippet = "\n".join(snippet_lines).strip()
                hits.append(
                    {
                        "rel_path": rel,
                        "title": page.title if page else Path(rel).stem,
                        "page_type": page.page_type if page else "",
                        "line_start": cur["line_start"],
                        "line_end": cur["line_end"],
                        "heading": cur["heading"],
                        "snippet": snippet[:500] if snippet else "",
                        "engine": "zg",
                    }
                )
        cur = None
        snippet_lines = []

    for line in raw_stdout.splitlines():
        hm = _ZG_HEADER_RE.match(line.strip())
        if hm:
            _flush()
            rel_raw = hm.group(1).strip().replace("\\", "/")
            if rel_raw.startswith("./"):
                rel_raw = rel_raw[2:]
            l_start = int(hm.group(2))
            l_end = int(hm.group(3) or hm.group(2))
            cur = {
                "rel_path": rel_raw,
                "line_start": l_start,
                "line_end": l_end,
                "heading": "",
            }
            continue
        if cur is None:
            continue
        stripped = line.strip()
        if stripped.startswith("heading:"):
            cur["heading"] = stripped[len("heading:") :].strip()
        elif stripped.startswith("scope:"):
            if not cur["heading"]:
                cur["heading"] = stripped[len("scope:") :].strip()
        elif stripped.startswith(("heading_level:", "tags:", "score:")):
            continue
        else:
            cleaned = re.sub(r"^\s*\d+:\s?", "", line)
            if cleaned.strip() and cleaned.strip() != "…":
                snippet_lines.append(cleaned.rstrip())

    _flush()
    return hits


async def _run_zg_search(
    zg_bin: str,
    root_path: Path,
    query: str,
    *,
    limit: int = 15,
    timeout: float = 6.0,
) -> tuple[int, str, str]:
    env = dict(os.environ)
    env["NO_COLOR"] = "1"
    proc = await asyncio.create_subprocess_exec(
        zg_bin,
        query,
        "--color",
        "never",
        "--limit",
        str(max(1, min(limit, 30))),
        cwd=str(root_path),
        env=env,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return -1, "", "zg timeout"
    return (
        proc.returncode or 0,
        out_b.decode("utf-8", errors="replace"),
        err_b.decode("utf-8", errors="replace"),
    )


def search_pages_metadata(
    snapshot: WikiIndexSnapshot,
    query: str,
    *,
    limit: int = 12,
) -> list[dict[str, Any]]:
    """Score and return fast metadata/title/tag matches from in-memory snapshot."""
    q_clean = (query or "").strip().lower()
    if not q_clean:
        return []
    tag_filter = ""
    if q_clean.startswith("tag:"):
        tag_filter = q_clean[4:].strip()
    tokens = [t for t in re.split(r"\s+", q_clean) if t]

    scored: list[tuple[int, str, dict[str, Any]]] = []
    for rel_path, page in snapshot.pages.items():
        if tag_filter:
            if any(tag_filter == t.lower() or tag_filter in t.lower() for t in page.tags):
                scored.append(
                    (
                        90 if not page.is_archived else 40,
                        rel_path,
                        {
                            "rel_path": rel_path,
                            "title": page.title,
                            "stem": page.stem,
                            "page_type": page.page_type,
                            "tags": page.tags,
                            "updated": page.updated,
                            "is_archived": page.is_archived,
                            "description": page.description,
                        },
                    )
                )
            continue

        title_l = page.title.lower()
        stem_l = page.stem.lower()
        desc_l = page.description.lower()
        path_l = rel_path.lower()
        tags_l = [t.lower() for t in page.tags]

        score = 0
        if stem_l == q_clean or title_l == q_clean:
            score += 120
        elif title_l.startswith(q_clean) or stem_l.startswith(q_clean):
            score += 90
        elif q_clean in title_l or q_clean in stem_l:
            score += 70
        elif desc_l and q_clean in desc_l:
            score += 50
        elif q_clean in path_l:
            score += 45
        elif any(q_clean in t for t in tags_l):
            score += 55
        elif len(tokens) > 1 and all(
            tok in title_l or tok in stem_l or tok in desc_l or tok in path_l or any(tok in t for t in tags_l)
            for tok in tokens
        ):
            score += 50

        if score > 0:
            if page.is_archived:
                score -= 30
            elif page.is_raw:
                score -= 10
            scored.append(
                (
                    score,
                    rel_path,
                    {
                        "rel_path": rel_path,
                        "title": page.title,
                        "stem": page.stem,
                        "page_type": page.page_type,
                        "tags": page.tags,
                        "updated": page.updated,
                        "is_archived": page.is_archived,
                        "description": page.description,
                    },
                )
            )

    scored.sort(key=lambda item: (-item[0], len(item[1]), item[1]))
    return [item[2] for item in scored[:limit]]


_CJK_STOP_WORDS = (
    "为什么",
    "怎么样",
    "是什么",
    "有没有",
    "有哪些",
    "什么",
    "怎么",
    "如何",
    "哪些",
    "请问",
    "一下",
    "是否",
    "可以",
    "需要",
    "影响",
    "关于",
    "结合",
    "分析",
    "的",
    "了",
    "吗",
    "呢",
    "吧",
    "啊",
    "是",
    "有",
    "在",
    "和",
    "与",
    "对",
    "把",
    "被",
)


def _extract_fuzzy_terms(query: str) -> list[str]:
    """Extract ASCII words and overlapping CJK bigrams/chunks for natural-language lexical matching."""
    q = (query or "").strip().lower()
    terms: list[str] = []
    seen: set[str] = set()

    def _add(t: str) -> None:
        if t and t not in seen:
            seen.add(t)
            terms.append(t)

    for m in re.finditer(r"[a-z0-9._-]{2,}", q):
        _add(m.group(0))

    cleaned_cjk = q
    for sw in _CJK_STOP_WORDS:
        cleaned_cjk = cleaned_cjk.replace(sw, " ")

    for chunk in re.findall(r"[\u4e00-\u9fff]+", cleaned_cjk):
        if len(chunk) <= 3:
            _add(chunk)
        if len(chunk) >= 2:
            for i in range(len(chunk) - 1):
                _add(chunk[i : i + 2])
    return terms


def lexical_search_content(
    snapshot: WikiIndexSnapshot,
    query: str,
    *,
    limit: int = 15,
) -> list[dict[str, Any]]:
    """In-memory multi-token lexical search with natural-language bigram fallback."""
    q_clean = (query or "").strip()
    if not q_clean:
        return []
    if q_clean.lower().startswith("tag:"):
        return []
    tokens = [t.lower() for t in re.split(r"\s+", q_clean) if t]
    if not tokens:
        return []

    def _best_line_excerpt(page, match_terms: list[str]) -> tuple[int, int, str, str, int]:
        lines = page.body_markdown.splitlines()
        best_line_idx = 0
        best_line_score = -1
        current_heading = ""
        best_heading = ""
        for idx, line in enumerate(lines, start=1):
            hm = re.match(r"^\s*#{1,4}\s+(.+?)\s*$", line)
            if hm:
                current_heading = hm.group(1).strip()
            low = line.lower()
            line_hits = sum(1 for tok in match_terms if tok in low)
            if line_hits > best_line_score:
                best_line_score = line_hits
                best_line_idx = idx
                best_heading = current_heading
        if best_line_idx <= 0:
            return 1, 1, "", page.plain_text[:220], 0
        start_i = max(0, best_line_idx - 2)
        end_i = min(len(lines), best_line_idx + 2)
        snippet = "\n".join(lines[start_i:end_i]).strip()[:420]
        return start_i + 1, end_i, best_heading, snippet, best_line_score

    scored: list[tuple[int, str, dict[str, Any]]] = []
    for rel_path, page in snapshot.pages.items():
        hay_all = f"{page.title}\n{page.body_markdown}".lower()
        if not all(tok in hay_all for tok in tokens):
            continue
        l_start, l_end, best_heading, snippet, best_line_score = _best_line_excerpt(page, tokens)
        total_score = best_line_score * 25 + (15 if q_clean.lower() in hay_all else 0)
        if page.is_archived:
            total_score -= 20
        elif page.is_raw:
            total_score -= 5
        scored.append(
            (
                total_score,
                rel_path,
                {
                    "rel_path": rel_path,
                    "title": page.title,
                    "page_type": page.page_type,
                    "line_start": l_start,
                    "line_end": l_end,
                    "heading": best_heading,
                    "snippet": snippet,
                    "engine": "lexical",
                },
            )
        )

    if not scored:
        fuzzy_terms = _extract_fuzzy_terms(q_clean)
        if fuzzy_terms:
            min_hits = 1 if len(fuzzy_terms) <= 2 else 2
            for rel_path, page in snapshot.pages.items():
                title_l = page.title.lower()
                hay_all = f"{title_l}\n{page.body_markdown}".lower()
                matched_terms = [t for t in fuzzy_terms if t in hay_all]
                if len(matched_terms) < min_hits:
                    continue
                l_start, l_end, best_heading, snippet, best_line_score = _best_line_excerpt(
                    page, matched_terms
                )
                title_bonus = sum(15 for t in matched_terms if t in title_l)
                total_score = len(matched_terms) * 18 + best_line_score * 10 + title_bonus
                if page.is_archived:
                    total_score -= 20
                elif page.is_raw:
                    total_score -= 5
                scored.append(
                    (
                        total_score,
                        rel_path,
                        {
                            "rel_path": rel_path,
                            "title": page.title,
                            "page_type": page.page_type,
                            "line_start": l_start,
                            "line_end": l_end,
                            "heading": best_heading,
                            "snippet": snippet,
                            "engine": "lexical",
                        },
                    )
                )

    scored.sort(key=lambda item: (-item[0], item[1]))
    return [item[2] for item in scored[:limit]]


async def search_wiki(
    settings: Settings,
    profile: dict[str, Any],
    snapshot: WikiIndexSnapshot,
    query: str,
    *,
    mode: str = "auto",
    limit: int = 15,
) -> dict[str, Any]:
    """Run hybrid page + content search across the active Wiki."""
    t0 = time.monotonic()
    q_clean = (query or "").strip()
    eff_mode = (mode or "auto").strip().lower()
    if eff_mode not in ("auto", "zg", "lexical"):
        eff_mode = "auto"

    page_hits = search_pages_metadata(snapshot, q_clean, limit=min(12, limit))
    content_hits: list[dict[str, Any]] = []
    engine_used = "lexical"

    has_zg_dir = (snapshot.root_path / ".zvec-grep").is_dir()
    zg_path = Path(settings.zg_bin)
    can_try_zg = (
        bool(q_clean)
        and not q_clean.lower().startswith("tag:")
        and eff_mode in ("auto", "zg")
        and has_zg_dir
        and (zg_path.is_file() or bool(os.access(settings.zg_bin, os.X_OK)))
    )

    if can_try_zg:
        try:
            rc, stdout, _stderr = await _run_zg_search(
                settings.zg_bin,
                snapshot.root_path,
                q_clean,
                limit=limit,
            )
            if rc == 0:
                parsed = parse_zg_output(stdout, snapshot)
                if parsed:
                    content_hits = parsed[:limit]
                    engine_used = "zg"
        except OSError:
            pass

    if not content_hits and eff_mode != "zg":
        content_hits = lexical_search_content(snapshot, q_clean, limit=limit)
        engine_used = "lexical"
    elif eff_mode == "zg" and not content_hits:
        engine_used = "zg"

    elapsed_ms = max(0, int((time.monotonic() - t0) * 1000))
    return {
        "query": q_clean,
        "mode": eff_mode,
        "engine": engine_used,
        "elapsed_ms": elapsed_ms,
        "page_hits": page_hits,
        "content_hits": content_hits,
    }


async def search_wiki_federated(
    settings: Settings,
    primary_profile: dict[str, Any],
    primary_snapshot: WikiIndexSnapshot,
    query: str,
    *,
    linked_targets: list[tuple[dict[str, Any], WikiIndexSnapshot]],
    mode: str = "auto",
    limit: int = 15,
    linked_limit: int = 6,
) -> dict[str, Any]:
    """Run primary Wiki search concurrently with read-only federated reference Wiki searches."""
    async def _search_one_ref(
        ref_prof: dict[str, Any],
        ref_snap: WikiIndexSnapshot,
    ) -> dict[str, Any] | None:
        try:
            res = await search_wiki(
                settings,
                ref_prof,
                ref_snap,
                query,
                mode=mode,
                limit=linked_limit,
            )
            return {
                "wiki_id": str(ref_prof["id"]),
                "wiki_name": str(ref_prof.get("name") or ref_prof["id"]),
                "engine": res["engine"],
                "elapsed_ms": res["elapsed_ms"],
                "page_hits": res["page_hits"][:linked_limit],
                "content_hits": res["content_hits"][:linked_limit],
            }
        except Exception:
            return None

    if not linked_targets:
        primary_res = await search_wiki(
            settings,
            primary_profile,
            primary_snapshot,
            query,
            mode=mode,
            limit=limit,
        )
        primary_res["federated_results"] = []
        return primary_res

    results = await asyncio.gather(
        search_wiki(
            settings,
            primary_profile,
            primary_snapshot,
            query,
            mode=mode,
            limit=limit,
        ),
        *(_search_one_ref(rp, rs) for rp, rs in linked_targets),
    )
    primary_res = results[0]
    federated_groups = [grp for grp in results[1:] if grp is not None]
    primary_res["federated_results"] = federated_groups
    return primary_res
