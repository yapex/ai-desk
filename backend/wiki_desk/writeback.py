"""Phase 2 compliant Wiki writeback engine, lint comparator, and git revert support."""

from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import sys
import uuid
from datetime import date
from pathlib import Path
from typing import Any, Awaitable, Callable

import httpx

from .config import Settings
from .db import DeskStore
from .llm import complete_llm_prompt, extract_json_from_llm
from .wiki_index import (
    WikiIndexManager,
    WikiIndexSnapshot,
    WikiSecurityError,
    parse_frontmatter,
    resolve_safe_relpath,
)

_WIKI_LOCKS: dict[str, asyncio.Lock] = {}

_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*(?:\n|$)", re.DOTALL)
_MD_LINK_RE = re.compile(r"\[([^\]]*)\]\(([^)]+)\)")
_WIKILINK_RE = re.compile(r"\[\[([^\]|]+?)(?:\|[^\]]+?)?\]\]")

_OB_PAGE_DIRS = {
    "entity": "entities",
    "concept": "concepts",
    "industry": "industries",
    "research": "research",
    "people": "people",
    "topic": "topics",
}

_VALID_INTENTS = frozenset({"raw", "update_live", "new_topic"})
_VALID_OB_CATEGORIES = ("对话产出", "随机概念", "随机漫步", "精读", "播客", "未分类")

_LINT_METRIC_DEFS: tuple[tuple[str, str, bool], ...] = (
    ("broken_wikilinks", "wikilink 断链", True),
    ("broken_md_links", "Markdown / 图片断链", True),
    ("orphans", "孤儿活页", True),
    ("not_in_index", "活页未入 index", True),
    ("index_links_missing_file", "index 指向空文件", True),
    ("frontmatter_issues", "Frontmatter 违规", True),
    ("duplicate_stems", "重复文件名 stem", True),
    ("stray_archives", "散落归档副本", True),
    ("oversized", "活页超长 (>200行)", True),
    ("sparse_outlinks", "活页出链 < 2", False),
    ("sources_path_missing", "sources 本地路径缺失", False),
    ("stale_frontmatter_updated", "updated 滞后", False),
    ("unmined", "未挖掘 raw 原料", False),
)


class WritebackError(Exception):
    """Domain error during writeback draft/apply/revert."""


class WritebackConflictError(WritebackError):
    """Git revert conflict error (HTTP 409)."""


def _get_wiki_lock(wiki_id: str) -> asyncio.Lock:
    lock = _WIKI_LOCKS.get(wiki_id)
    if lock is None:
        lock = asyncio.Lock()
        _WIKI_LOCKS[wiki_id] = lock
    return lock


def _sanitize_filename(name: str, fallback: str = "笔记沉淀") -> str:
    cleaned = (
        (name or "")
        .strip()
        .replace("/", "_")
        .replace(":", "_")
        .replace("#", "")
        .replace("\\", "")
    )
    cleaned = re.sub(r"\s+", " ", cleaned).rstrip("：,，。.、;；")[:80].strip()
    return cleaned or fallback


def _clean_sources(sources: Any, fallback_page_path: str = "") -> list[str]:
    out: list[str] = []
    if isinstance(sources, list):
        for item in sources:
            s = str(item or "").strip().strip("'\"").replace(",", " ")
            s = re.sub(r"\s+", " ", s).strip()
            if s and s not in out:
                out.append(s)
    if fallback_page_path and fallback_page_path.strip():
        fp = fallback_page_path.strip().replace(",", " ")
        if fp not in out and not fp.startswith(".."):
            out.append(fp)
    if not out:
        out.append("会话:wiki-desk")
    return out


def _clean_tags(tags: Any, default_tags: list[str] | None = None) -> list[str]:
    out: list[str] = []
    if isinstance(tags, list):
        for item in tags:
            t = str(item or "").strip().strip("'\"").replace(",", "")
            if t and t not in out:
                out.append(t)
    if not out and default_tags:
        return list(default_tags)
    return out


def _strip_frontmatter_clean(text: str) -> str:
    _, body = parse_frontmatter(text or "")
    return body.lstrip("\n")


def _bump_frontmatter_updated(text: str, today_iso: str) -> str:
    m = _FRONTMATTER_RE.match(text)
    if not m:
        return text
    fm = m.group(1)
    if re.search(r"^updated:\s*.*$", fm, flags=re.M):
        fm = re.sub(r"^updated:\s*.*$", f"updated: {today_iso}", fm, count=1, flags=re.M)
    else:
        fm = fm.rstrip("\n") + f"\nupdated: {today_iso}"
    return f"---\n{fm}\n---\n{text[m.end():]}"


def _build_frontmatter(
    *,
    title: str,
    ptype: str,
    tags: list[str],
    sources: list[str],
    today_iso: str | None = None,
) -> str:
    day = today_iso or date.today().isoformat()
    tag_str = ", ".join(tags)
    src_str = ", ".join(sources)
    return (
        "---\n"
        f"title: {title}\n"
        f"created: {day}\n"
        f"updated: {day}\n"
        f"type: {ptype}\n"
        f"tags: [{tag_str}]\n"
        f"sources: [{src_str}]\n"
        "---\n\n"
    )


def _run_cmd_sync(
    args: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    stdin_text: str | None = None,
    timeout: float = 60.0,
) -> tuple[int, str, str]:
    proc = subprocess.run(
        args,
        cwd=str(cwd) if cwd else None,
        env=env,
        input=stdin_text,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    return proc.returncode, proc.stdout, proc.stderr


async def _run_cmd(
    args: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    stdin_text: str | None = None,
    timeout: float = 60.0,
) -> tuple[int, str, str]:
    return await asyncio.to_thread(
        _run_cmd_sync,
        args,
        cwd=cwd,
        env=env,
        stdin_text=stdin_text,
        timeout=timeout,
    )


def _is_git_repo_sync(root: Path) -> bool:
    rc, out, _ = _run_cmd_sync(["git", "-C", str(root), "rev-parse", "--is-inside-work-tree"])
    return rc == 0 and out.strip().lower() == "true"


def detect_wiki_adapter(settings: Settings, wiki: dict[str, Any]) -> str:
    root = Path(wiki["root_path"]).expanduser().resolve()
    wid = str(wiki.get("id") or "").strip().lower()
    has_ob_cli = (settings.ob_wiki_scripts_dir / "wiki.py").is_file()
    if has_ob_cli:
        if wid == "yapex_ob":
            return "yapex_ob"
        agents_file = root / "AGENTS.md"
        if agents_file.is_file():
            try:
                agents_txt = agents_file.read_text(encoding="utf-8", errors="replace")
                if "ob-wiki" in agents_txt or "wiki.py" in agents_txt:
                    return "yapex_ob"
            except OSError:
                pass
    if wid == "warren_buffett_wiki" or (root / "wiki" / "log.md").is_file():
        return "warren_buffett"
    return "generic"


def _normalize_lint_extended(raw: dict[str, Any]) -> dict[str, Any]:
    details: dict[str, Any] = {}
    counts: dict[str, int] = {}
    for key, _, _ in _LINT_METRIC_DEFS:
        val = raw.get(key)
        if isinstance(val, dict):
            counts[key] = len(val)
            details[key] = list(val.items())[:10]
        elif isinstance(val, list):
            counts[key] = len(val)
            details[key] = val[:10]
        elif isinstance(val, int):
            counts[key] = val
            details[key] = []
        else:
            counts[key] = 0
            details[key] = []
    return {
        "engine": "lint_extended",
        "total_pages": int(raw.get("total_pages") or 0),
        "counts": counts,
        "details": details,
    }


def _run_builtin_lint_sync(root: Path, wiki: dict[str, Any]) -> dict[str, Any]:
    pages: dict[str, str] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [
            d
            for d in dirnames
            if d not in (".git", ".zvec-grep", ".obsidian", ".venv", "node_modules", "__pycache__")
            and not d.startswith(".sage")
        ]
        for fn in filenames:
            if not fn.endswith(".md"):
                continue
            full = Path(dirpath) / fn
            rel = full.relative_to(root).as_posix()
            try:
                pages[rel] = full.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue

    all_paths = set(pages.keys())

    def _norm(rel: str) -> str:
        return rel[:-3] if rel.endswith(".md") else rel

    def _is_archived(rel: str) -> bool:
        return "_archive/" in rel or "归档" in os.path.basename(rel)

    stem_map: dict[str, list[str]] = {}
    for rel in pages:
        stem_map.setdefault(Path(_norm(rel)).name, []).append(rel)

    def _resolve_wl(tgt: str) -> str | None:
        t = tgt.strip().split("#", 1)[0].strip()
        if not t:
            return None
        for cand in (t, f"{t}.md"):
            if cand in all_paths:
                return cand
        key = Path(t[:-3] if t.endswith(".md") else t).name
        hits = stem_map.get(key)
        return hits[0] if hits else None

    inbound: dict[str, int] = {}
    broken_wl: list[list[str]] = []
    broken_md: list[list[str]] = []
    for rel, content in pages.items():
        base_dir = (root / rel).parent
        for m in _WIKILINK_RE.finditer(content):
            tgt = m.group(1).strip()
            resolved = _resolve_wl(tgt)
            if resolved:
                inbound[resolved] = inbound.get(resolved, 0) + 1
            elif tgt != "wikilinks":
                broken_wl.append([rel, tgt])
        for m in _MD_LINK_RE.finditer(content):
            href = m.group(2).strip()
            if href.startswith(("http", "#", "mailto:")):
                continue
            href_clean = href.split("#", 1)[0].split("?", 1)[0]
            if href_clean and not (base_dir / href_clean).exists():
                if not _is_archived(rel):
                    broken_md.append([rel, href])

    entry_rel = str(wiki.get("entry_page") or "index.md").strip()
    index_txt = pages.get(entry_rel, "")
    index_targets = [_resolve_wl(m.group(1)) for m in _WIKILINK_RE.finditer(index_txt)]
    index_resolved_set = {x for x in index_targets if x}
    index_missing = [
        m.group(1)
        for m in _WIKILINK_RE.finditer(index_txt)
        if not _resolve_wl(m.group(1))
    ]

    root_meta = {"index.md", "SCHEMA.md", "log.md", "AGENTS.md", "CLAUDE.md", "GEMINI.md", "README.md", "wiki/log.md"}
    orphans: list[str] = []
    not_in_index: list[str] = []
    fm_issues: dict[str, str] = {}
    oversized: list[list[Any]] = []
    sparse_outlinks: list[list[Any]] = []
    stray_archives: list[str] = []

    for rel in sorted(pages):
        content = pages[rel]
        if "归档" in Path(rel).name and "_archive/" not in rel:
            stray_archives.append(rel)
        if rel in root_meta or _is_archived(rel) or rel.startswith(("raw/", "daily/", "docs/")):
            continue
        if index_txt and inbound.get(rel, 0) == 0:
            orphans.append(rel)
        if index_txt and rel not in index_resolved_set:
            not_in_index.append(rel)
        fm_m = _FRONTMATTER_RE.match(content)
        if not fm_m and rel.startswith(("entities/", "concepts/", "industries/", "research/", "people/", "topics/", "wiki/")):
            fm_issues[rel] = "NO_FRONTMATTER"
        n_lines = content.count("\n") + 1
        if n_lines > 220 and rel.startswith(("entities/", "concepts/", "industries/", "research/", "people/", "topics/")):
            oversized.append([rel, n_lines])
        own = Path(_norm(rel)).name
        out_n = len(
            [
                m.group(1)
                for m in _WIKILINK_RE.finditer(content)
                if m.group(1).strip().split("/")[-1] != own
            ]
        )
        if out_n < 2 and rel.startswith(("entities/", "concepts/", "industries/", "research/", "people/", "topics/")):
            sparse_outlinks.append([rel, out_n])

    dup_stems = {k: v for k, v in stem_map.items() if len(v) > 1}
    details: dict[str, Any] = {
        "broken_wikilinks": broken_wl[:10],
        "broken_md_links": broken_md[:10],
        "orphans": orphans[:10],
        "not_in_index": not_in_index[:10],
        "index_links_missing_file": index_missing[:10],
        "frontmatter_issues": list(fm_issues.items())[:10],
        "duplicate_stems": list(dup_stems.items())[:10],
        "stray_archives": stray_archives[:10],
        "oversized": oversized[:10],
        "sparse_outlinks": sparse_outlinks[:10],
        "sources_path_missing": [],
        "stale_frontmatter_updated": [],
        "unmined": [],
    }
    counts = {k: (len(v) if k != "frontmatter_issues" else len(fm_issues)) for k, v in details.items()}
    counts["broken_wikilinks"] = len(broken_wl)
    counts["broken_md_links"] = len(broken_md)
    counts["orphans"] = len(orphans)
    counts["not_in_index"] = len(not_in_index)
    counts["index_links_missing_file"] = len(index_missing)
    counts["duplicate_stems"] = len(dup_stems)
    counts["stray_archives"] = len(stray_archives)
    counts["oversized"] = len(oversized)
    counts["sparse_outlinks"] = len(sparse_outlinks)
    return {
        "engine": "builtin",
        "total_pages": len(pages),
        "counts": counts,
        "details": details,
    }


async def run_wiki_lint(settings: Settings, wiki: dict[str, Any], adapter: str) -> dict[str, Any]:
    root = Path(wiki["root_path"]).expanduser().resolve()
    lint_script = settings.ob_wiki_scripts_dir / "lint_extended.py"
    if adapter == "yapex_ob" and lint_script.is_file() and (root / "index.md").is_file():
        env = dict(os.environ)
        env["OBSIDIAN_VAULT_PATH"] = str(root)
        rc, out, err = await _run_cmd([sys.executable, str(lint_script)], cwd=root, env=env, timeout=45.0)
        if rc == 0 and out.strip():
            try:
                parsed = json.loads(out)
                if isinstance(parsed, dict):
                    return _normalize_lint_extended(parsed)
            except json.JSONDecodeError:
                pass
    return await asyncio.to_thread(_run_builtin_lint_sync, root, wiki)


def compare_lint_reports(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    b_counts = before.get("counts") or {}
    a_counts = after.get("counts") or {}
    deltas: list[dict[str, Any]] = []
    regressions: list[dict[str, Any]] = []
    for key, label, redline in _LINT_METRIC_DEFS:
        bv = int(b_counts.get(key, 0) or 0)
        av = int(a_counts.get(key, 0) or 0)
        diff = av - bv
        status = "regressed" if diff > 0 else ("improved" if diff < 0 else "ok")
        entry = {
            "key": key,
            "label": label,
            "redline": redline,
            "before": bv,
            "after": av,
            "delta": diff,
            "status": status,
        }
        deltas.append(entry)
        if redline and diff > 0:
            regressions.append(entry)

    return {
        "engine": str(after.get("engine") or before.get("engine") or "builtin"),
        "total_pages_before": int(before.get("total_pages") or 0),
        "total_pages_after": int(after.get("total_pages") or 0),
        "deltas": deltas,
        "regressed": len(regressions) > 0,
        "regressions": regressions,
        "details_after": after.get("details") or {},
    }


def _preview_target_relpath(
    adapter: str,
    *,
    intent: str,
    page_type: str,
    category: str,
    company: str,
    title: str,
    target_name: str,
) -> str:
    safe_title = _sanitize_filename(title)
    safe_target = _sanitize_filename(target_name or title)
    today_compact = date.today().strftime("%Y%m%d")
    today_iso = date.today().isoformat()

    if adapter == "yapex_ob":
        if intent == "raw":
            if page_type == "report" and company.strip():
                comp = _sanitize_filename(company)
                return f"raw/reports/{comp}/{comp}-{safe_title}-{today_compact}.md"
            cat = category if category in _OB_PAGE_DIRS_OR_IDEAS() else "对话产出"
            return f"raw/ideas/{cat}/{safe_title}.md"
        folder = _OB_PAGE_DIRS.get(page_type, "research")
        return f"{folder}/{safe_target}.md"

    if adapter == "warren_buffett":
        if intent == "raw":
            return f"raw/other/{today_iso}-{safe_title}.md"
        if intent == "update_live" and target_name.strip():
            cand = target_name.strip()
            if cand.endswith(".md"):
                return cand
            folder = "companies" if page_type == "entity" else ("concepts" if page_type == "concept" else "research")
            return f"wiki/{folder}/{safe_target}.md"
        folder = "concepts" if page_type == "concept" else ("companies" if page_type == "entity" else "research")
        return f"wiki/{folder}/{safe_target}.md"

    if intent == "raw":
        return f"raw/{today_iso}-{safe_title}.md"
    if intent == "update_live":
        return f"{safe_target}.md" if not safe_target.endswith(".md") else safe_target
    return f"research/{safe_target}.md"


def _OB_PAGE_DIRS_OR_IDEAS() -> tuple[str, ...]:
    return _VALID_OB_CATEGORIES


def _collect_draft_warnings(snapshot: WikiIndexSnapshot, markdown: str) -> list[str]:
    warnings: list[str] = []
    seen: set[str] = set()
    for m in _WIKILINK_RE.finditer(markdown or ""):
        raw = m.group(1).strip()
        if not raw or raw in seen:
            continue
        seen.add(raw)
        if not snapshot.resolve_target(raw):
            warnings.append(f"草稿中的双链 [[{raw}]] 在当前库中未解析到既有页面，可确认或补建。")
    return warnings[:8]


def compile_thread_for_writeback(
    thread: dict[str, Any],
    *,
    max_chars: int = 24000,
) -> tuple[str, list[dict[str, Any]], str]:
    """Compile a multi-turn research thread into writeback text, deduplicated citations, and title."""
    suggested_title = str(thread.get("title") or "").strip()[:80]
    messages = thread.get("messages") or []
    blocks: list[str] = []
    merged_citations: list[dict[str, Any]] = []
    seen_paths: set[str] = set()
    mode_labels = {
        "overview": "快模型预整合",
        "research": "🌐 外网深挖",
        "qa": "追问讨论",
    }

    for idx, msg in enumerate(messages, start=1):
        if not isinstance(msg, dict):
            continue
        if (msg.get("status") or "done") != "done":
            continue
        role = str(msg.get("role") or "")
        body = str(msg.get("content") or "").strip()
        if not body:
            continue
        mode = str(msg.get("mode") or "qa").strip().lower()
        mode_tag = mode_labels.get(mode, mode)
        quote = str(msg.get("quote") or "").strip()
        if role == "user":
            q_part = f"引用原文：{quote[:400]}\n" if quote else ""
            blocks.append(f"### 第 {idx} 条 · 用户（{mode_tag}）\n{q_part}{body}")
        else:
            lbl = str(msg.get("model_label") or "").strip()
            lbl_str = f" · {lbl}" if lbl else ""
            meta = msg.get("meta") if isinstance(msg.get("meta"), dict) else {}
            ir_codes = meta.get("ir_codes")
            ir_tag = ""
            if isinstance(ir_codes, list) and ir_codes:
                joined_ir = ", ".join(str(c) for c in ir_codes if str(c).strip())
                if joined_ir:
                    ir_tag = f" · 📄 已关联 {joined_ir}"
            blocks.append(f"### 第 {idx} 条 · AI（{mode_tag}{lbl_str}{ir_tag}）\n{body}")
            for cit in msg.get("citations") or []:
                if not isinstance(cit, dict):
                    continue
                rp = str(cit.get("rel_path") or cit.get("title") or "").strip()
                if rp and rp not in seen_paths:
                    seen_paths.add(rp)
                    merged_citations.append(cit)

    compiled = "\n\n".join(blocks).strip()
    if len(compiled) > max_chars:
        compiled = compiled[:max_chars].rstrip() + "\n...(内容过长已截断)"
    return compiled, merged_citations, suggested_title


async def generate_writeback_draft(
    settings: Settings,
    store: DeskStore,
    index_mgr: WikiIndexManager,
    *,
    wiki_id: str,
    intent: str = "raw",
    content: str = "",
    thread_id: str = "",
    page_path: str = "",
    quote: str = "",
    citations: list[dict[str, Any]] | None = None,
    target_page_path: str = "",
    page_type: str = "",
    category: str = "对话产出",
    company: str = "",
    user_instruction: str = "",
    profile_id: str | None = None,
    llm_transport: httpx.AsyncBaseTransport | None = None,
    t3_ask_fn: Callable[..., Awaitable[dict[str, Any]]] | None = None,
    gemini_dock_ask_fn: Callable[..., Awaitable[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    wiki = store.get_wiki(wiki_id)
    if not wiki:
        raise WritebackError(f"未找到挂载的 Wiki：{wiki_id}")
    eff_intent = intent if intent in _VALID_INTENTS else "raw"
    eff_content = (content or "").strip()
    eff_citations = list(citations or [])
    compiled_thread_title = ""
    if (thread_id or "").strip() and not eff_content:
        thread = store.get_qa_thread(thread_id.strip())
        if not thread:
            raise WritebackError(f"未找到研究会话：{thread_id}")
        eff_content, thread_cits, compiled_thread_title = compile_thread_for_writeback(thread)
        if not eff_citations:
            eff_citations = thread_cits
        if not page_path and thread.get("page_path"):
            page_path = str(thread["page_path"])
    if not eff_content:
        raise WritebackError("请提供待沉淀正文或有效的 thread_id")

    snap = index_mgr.get_snapshot(wiki)
    adapter = detect_wiki_adapter(settings, wiki)
    root = Path(wiki["root_path"]).expanduser().resolve()

    schema_txt = ""
    for rel in (wiki.get("schema_page") or "SCHEMA.md", wiki.get("agents_page") or "AGENTS.md"):
        p = root / rel if rel else None
        if p and p.is_file():
            try:
                schema_txt += f"\n### {rel}\n{p.read_text(encoding='utf-8', errors='replace')[:2200]}\n"
            except OSError:
                pass

    # Candidate live page stems so LLM produces valid [[wikilinks]]
    live_pages = [
        p
        for p in snap.pages.values()
        if not p.is_archived and not p.is_raw
    ][:80]
    page_catalog = "\n".join(f"- {p.rel_path} ([[{p.stem}]] · {p.title})" for p in live_pages)

    target_page = snap.pages.get(target_page_path or page_path)
    default_ptype = page_type.strip() or (
        target_page.page_type if (eff_intent == "update_live" and target_page and target_page.page_type in _OB_PAGE_DIRS) else (
            "research" if eff_intent == "new_topic" else ("entity" if eff_intent == "update_live" else "idea")
        )
    )
    default_target_name = target_page.stem if (eff_intent == "update_live" and target_page) else ""

    profile = store.resolve_llm_profile("writeback", profile_id_override=profile_id)
    system_instruction = (
        f"你是本地知识库「{wiki['name']}」（adapter={adapter}）的合规沉淀编审助手。\n"
        "请将用户的 AI 问答或精读笔记整理成可直接落盘的结构化 JSON 草稿，严格遵守库规范：\n"
        "1. 只能输出一个 JSON 对象，不要附加解释文字。\n"
        "2. JSON 字段：title (str), intent ('raw'|'update_live'|'new_topic'), page_type ('idea'|'report'|'entity'|'research'|'concept'|'industry'|'people'|'topic'), "
        "category (str, raw/ideas 用 '对话产出'|'随机概念'|'随机漫步'|'精读'|'播客'|'未分类'), company (str), target_name (str, 活页官方简称/专题名), "
        "tags (list[str]), sources (list[str], 遵循白名单如 '会话:wiki-desk' 或库内相对路径，禁止含英文逗号), summary (str, 一句话摘要), markdown (str, 正文不要写 YAML frontmatter)。\n"
        "3. 正文中引用的 [[wikilink]] 尽量匹配下方已有页面列表；活页类建议至少包含 2 个有效出链，且不编造未给出的财务数字。\n"
        "4. 若 intent='update_live'，markdown 只写本次追加的更新要点正文（不要重复原页旧内容和 YAML 头）。"
    )

    cit_summary = "\n".join(
        (
            f"- [[filing:{c.get('rel_path')}]]（{c.get('tier') or 'L1'}）：{str(c.get('snippet') or '')[:160]}"
            if c.get("kind") == "filing" and c.get("rel_path")
            else f"- [[{c.get('rel_path') or c.get('title')}]]：{str(c.get('snippet') or '')[:160]}"
        )
        for c in eff_citations[:12]
    )
    prompt_parts = [
        f"【目标意图】intent={eff_intent} | default_page_type={default_ptype} | category={category} | company={company}",
        f"【当前阅读页】{page_path or '(无)'}" + (f"（标题：{target_page.title}，目标活页：{target_page.rel_path}）" if target_page else ""),
    ]
    if compiled_thread_title:
        prompt_parts.append(
            f"【整场研究会话标题】{compiled_thread_title}\n"
            "注意：以下为整场多轮研究对话记录（可能包含快整合、追问、本机一手财报/电话会核实与外网查证）。"
            "请去重并结构化提炼为一篇完整、可直接落盘的综合笔记：\n"
            "1) 核心结论前置；\n"
            "2) 结构化论据/时间轴，严格区分【Wiki 既有】【L1 一手财报/invest-db】【L1.5 电话会】【外网查证】来源标注；\n"
            "3) 后轮修正或补齐前轮缺口时以最终核实结论为准，不堆砌中间试探过程；\n"
            "4) 列出遗留疑问或后续跟踪项；若 intent='update_live' 面向实体页，只提炼结论级增量更新，不把明细全塞进实体页。"
        )
    if target_page and eff_intent == "update_live":
        prompt_parts.append(f"【待更新活页现有开头】\n{target_page.raw_markdown[:1500]}")
    if quote.strip():
        prompt_parts.append(f"【划选原文】\n{quote.strip()[:1200]}")
    if cit_summary:
        prompt_parts.append(f"【问答引用笔记与一手材料】\n{cit_summary}")
    if user_instruction.strip():
        prompt_parts.append(f"【用户补充要求】\n{user_instruction.strip()}")
    prompt_parts.append(f"【待沉淀正文内容】\n{eff_content[:24000]}")
    if schema_txt:
        prompt_parts.append(f"【库规范摘要】\n{schema_txt[:2600]}")
    if page_catalog:
        prompt_parts.append(f"【库内已有页面参考（最多80条）】\n{page_catalog}")
    prompt_parts.append("请严格返回 JSON 对象。")

    raw_reply = await complete_llm_prompt(
        settings,
        profile,
        system_instruction=system_instruction,
        prompt="\n\n".join(prompt_parts),
        title=f"Wiki 沉淀草稿 · {wiki['name']}",
        temperature=0.2,
        transport=llm_transport,
        t3_ask_fn=t3_ask_fn,
        gemini_dock_ask_fn=gemini_dock_ask_fn,
    )

    parsed: dict[str, Any]
    try:
        obj = extract_json_from_llm(raw_reply)
        parsed = obj if isinstance(obj, dict) else {}
    except ValueError:
        parsed = {}

    fallback_title = _sanitize_filename(
        compiled_thread_title
        or (target_page.stem if target_page else "")
        or (eff_content.strip().splitlines()[0][:36] if eff_content.strip() else "对话沉淀"),
        fallback="对话沉淀",
    )
    out_title = _sanitize_filename(str(parsed.get("title") or fallback_title), fallback=fallback_title)
    out_intent = str(parsed.get("intent") or eff_intent).strip()
    if out_intent not in _VALID_INTENTS:
        out_intent = eff_intent
    out_ptype = str(parsed.get("page_type") or default_ptype).strip() or default_ptype
    out_cat = str(parsed.get("category") or category or "对话产出").strip()
    if out_cat not in _VALID_OB_CATEGORIES:
        out_cat = "对话产出"
    out_company = _sanitize_filename(str(parsed.get("company") or company or ""), fallback="")
    out_target = _sanitize_filename(
        str(parsed.get("target_name") or default_target_name or out_title),
        fallback=out_title,
    )
    out_tags = _clean_tags(parsed.get("tags"), default_tags=["methodology"] if out_intent != "update_live" else ["company"])
    out_sources = _clean_sources(parsed.get("sources"), fallback_page_path=page_path)
    out_summary = str(parsed.get("summary") or "").strip()[:160]
    out_markdown = _strip_frontmatter_clean(str(parsed.get("markdown") or eff_content).strip())

    preview_path = _preview_target_relpath(
        adapter,
        intent=out_intent,
        page_type=out_ptype,
        category=out_cat,
        company=out_company,
        title=out_title,
        target_name=out_target,
    )
    warnings = _collect_draft_warnings(snap, out_markdown)

    return {
        "adapter": adapter,
        "model_label": f"{profile['name']} · {profile.get('model') or profile['protocol']}",
        "draft": {
            "title": out_title,
            "intent": out_intent,
            "page_type": out_ptype,
            "category": out_cat,
            "company": out_company,
            "target_name": out_target,
            "tags": out_tags,
            "sources": out_sources,
            "summary": out_summary,
            "markdown": out_markdown,
            "preview_rel_path": preview_path,
        },
        "warnings": warnings,
    }


def _snapshot_file_texts(root: Path, rel_paths: tuple[str, ...]) -> dict[str, str | None]:
    snap: dict[str, str | None] = {}
    for rel in rel_paths:
        p = root / rel
        if p.is_file():
            try:
                snap[rel] = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                snap[rel] = None
        else:
            snap[rel] = None
    return snap


def _build_yapex_ob_env(settings: Settings, root: Path) -> dict[str, str]:
    env = dict(os.environ)
    env["OBSIDIAN_VAULT_PATH"] = str(root)
    prod_vault = Path("/Users/Shared/workspace/yapex_ob").resolve()
    if not settings.writeback_trigger_hooks or root.resolve() != prod_vault:
        iso_home = settings.data_dir / ".isolated_home"
        iso_home.mkdir(parents=True, exist_ok=True)
        env["HOME"] = str(iso_home)
    return env


def _snapshot_dir_relpaths(root: Path, rel_dir: str) -> set[str]:
    base = root / rel_dir
    if not base.is_dir():
        return set()
    return {
        p.relative_to(root).as_posix()
        for p in base.rglob("*")
        if p.is_file()
    }


async def _apply_yapex_ob_write(
    settings: Settings,
    root: Path,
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
) -> list[str]:
    wiki_py = settings.ob_wiki_scripts_dir / "wiki.py"
    if not wiki_py.is_file():
        raise WritebackError(f"找不到 ob-wiki 写入脚本：{wiki_py}")

    env = _build_yapex_ob_env(settings, root)
    meta_sources = f"sources=[{', '.join(sources)}]"
    body = _strip_frontmatter_clean(markdown)
    stdin_payload = body
    pre_meta = _snapshot_file_texts(root, ("index.md", "log.md"))
    report_dir_rel = f"raw/reports/{_sanitize_filename(company)}" if company.strip() else ""
    pre_report_files = _snapshot_dir_relpaths(root, report_dir_rel) if (intent == "raw" and page_type == "report" and report_dir_rel) else set()
    touched: list[str] = []

    if intent == "raw":
        if page_type == "mp":
            cmd = [
                sys.executable,
                str(wiki_py),
                "mp",
                "--title",
                title,
                "--file",
                "-",
                "--meta",
                meta_sources,
            ]
            if tags:
                cmd.extend(["--tags", *tags])
        elif page_type == "report" and company.strip():
            # `wiki.py report` writes --file verbatim without synthesizing YAML frontmatter.
            # Ensure compliant report frontmatter is always present for lint_extended.py.
            clean_rep_tags = _clean_tags(tags, default_tags=["company"])
            stdin_payload = (
                _build_frontmatter(
                    title=title,
                    ptype="report",
                    tags=clean_rep_tags,
                    sources=sources,
                )
                + body
                + "\n"
            )
            cmd = [
                sys.executable,
                str(wiki_py),
                "report",
                "--company",
                company.strip(),
                "--title",
                title,
                "--file",
                "-",
                "--meta",
                meta_sources,
            ]
            if fixed_name.strip():
                cmd.extend(["--name", fixed_name.strip()])
        else:
            cat = category if category in _VALID_OB_CATEGORIES else "对话产出"
            cmd = [
                sys.executable,
                str(wiki_py),
                "idea",
                "--category",
                cat,
                "--title",
                title,
                "--file",
                "-",
                "--meta",
                meta_sources,
            ]
            if tags:
                cmd.extend(["--tags", *tags])
    else:
        ptype = page_type if page_type in _OB_PAGE_DIRS else "research"
        tname = _sanitize_filename(target_name or title, fallback=title)
        cmd = [
            sys.executable,
            str(wiki_py),
            "page",
            "--type",
            ptype,
            "--name",
            tname,
            "--file",
            "-",
            "--meta",
            meta_sources,
        ]
        if tags:
            cmd.extend(["--tags", *tags])
        if summary.strip():
            cmd.extend(["--summary", summary.strip()])

    rc, out, err = await _run_cmd(cmd, cwd=root, env=env, stdin_text=stdin_payload, timeout=45.0)
    if rc != 0:
        raise WritebackError(f"wiki.py 写入失败 ({rc})：{err.strip() or out.strip()}")

    for line in out.strip().splitlines():
        cand = Path(line.strip())
        if cand.exists():
            try:
                rel = cand.resolve().relative_to(root.resolve()).as_posix()
                if rel not in touched:
                    touched.append(rel)
            except ValueError:
                pass

    if report_dir_rel:
        post_report_files = _snapshot_dir_relpaths(root, report_dir_rel)
        for new_rel in sorted(post_report_files - pre_report_files):
            if new_rel not in touched:
                touched.append(new_rel)

    post_meta = _snapshot_file_texts(root, ("index.md", "log.md"))
    for rel in ("index.md", "log.md"):
        if post_meta.get(rel) != pre_meta.get(rel) and (root / rel).is_file():
            if rel not in touched:
                touched.append(rel)
    return touched


async def commit_touched_paths(
    root: Path,
    git_paths: list[str],
    commit_msg: str,
) -> tuple[str, str]:
    """Stage specific repo-relative paths (including deletions/renames) and commit only those paths."""
    unique_paths = list(dict.fromkeys(p.strip() for p in git_paths if p and p.strip()))
    if not unique_paths:
        rc_head, out_head, _ = await _run_cmd(["git", "-C", str(root), "rev-parse", "HEAD"])
        return (out_head.strip() if rc_head == 0 else ""), ""

    rc_add, _, err_add = await _run_cmd(
        ["git", "-C", str(root), "add", "-A", "--", *unique_paths],
        timeout=30.0,
    )
    if rc_add != 0:
        raise WritebackError(f"git add 失败：{err_add.strip()}")

    _, staged_out, _ = await _run_cmd(
        ["git", "-C", str(root), "diff", "--cached", "--name-only", "--", *unique_paths]
    )
    if not staged_out.strip():
        rc_head, out_head, _ = await _run_cmd(["git", "-C", str(root), "rev-parse", "HEAD"])
        return (out_head.strip() if rc_head == 0 else ""), ""

    rc_cm, out_cm, err_cm = await _run_cmd(
        ["git", "-C", str(root), "commit", "--only", "-m", commit_msg, "--", *unique_paths],
        timeout=30.0,
    )
    if rc_cm != 0:
        raise WritebackError(f"git commit 失败：{err_cm.strip() or out_cm.strip()}")
    rc_head, out_head, _ = await _run_cmd(["git", "-C", str(root), "rev-parse", "HEAD"])
    commit_after = out_head.strip() if rc_head == 0 else ""
    diff_summary = ""
    if commit_after:
        _, patch_out, _ = await _run_cmd(
            ["git", "-C", str(root), "show", "--stat", "--patch", "--no-color", commit_after],
            timeout=30.0,
        )
        diff_summary = patch_out[:60000]
    return commit_after, diff_summary


def _apply_buffett_write_sync(
    settings: Settings,
    root: Path,
    *,
    intent: str,
    title: str,
    page_type: str,
    target_name: str,
    tags: list[str],
    sources: list[str],
    markdown: str,
) -> list[str]:
    today_iso = date.today().isoformat()
    body = _strip_frontmatter_clean(markdown)
    safe_title = _sanitize_filename(title)
    safe_target = _sanitize_filename(target_name or title, fallback=safe_title)
    touched: list[str] = []

    if intent == "raw":
        target = root / "raw" / "other" / f"{today_iso}-{safe_title}.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            target = target.with_name(f"{target.stem}-{uuid.uuid4().hex[:6]}.md")
        content = _build_frontmatter(title=title, ptype="raw", tags=tags, sources=sources, today_iso=today_iso) + body + "\n"
        target.write_text(content, encoding="utf-8")
        touched.append(target.relative_to(root).as_posix())
        op_kind = "ingest"
    elif intent == "update_live":
        cand_rel = target_name.strip()
        target: Path | None = None
        if cand_rel.endswith(".md") and not cand_rel.startswith("raw/"):
            p = (root / cand_rel).resolve()
            if p.is_relative_to(root.resolve()) and p.is_file():
                target = p
        if target is None:
            folder = "companies" if page_type == "entity" else ("concepts" if page_type == "concept" else "research")
            target = root / "wiki" / folder / f"{safe_target}.md"
            if not target.exists():
                for sub in ("companies", "concepts", "research", "people", "letters", "interviews", "partnership"):
                    alt = root / "wiki" / sub / f"{safe_target}.md"
                    if alt.is_file():
                        target = alt
                        break
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_file():
            old_txt = _bump_frontmatter_updated(target.read_text(encoding="utf-8"), today_iso)
            target.write_text(
                f"{old_txt.rstrip()}\n\n---\n\n## 更新 {today_iso}\n\n{body}\n",
                encoding="utf-8",
            )
            op_kind = "update"
        else:
            content = _build_frontmatter(title=safe_target, ptype=page_type or "research", tags=tags, sources=sources, today_iso=today_iso) + body + "\n"
            target.write_text(content, encoding="utf-8")
            op_kind = "query"
        touched.append(target.relative_to(root).as_posix())
    else:
        folder = "concepts" if page_type == "concept" else ("companies" if page_type == "entity" else "research")
        target = root / "wiki" / folder / f"{safe_target}.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        content = _build_frontmatter(title=safe_target, ptype=page_type or "research", tags=tags, sources=sources, today_iso=today_iso) + body + "\n"
        target.write_text(content, encoding="utf-8")
        touched.append(target.relative_to(root).as_posix())
        op_kind = "query"

    log_file = root / "wiki" / "log.md"
    log_file.parent.mkdir(parents=True, exist_ok=True)
    log_entry = (
        f"\n## {today_iso}\n"
        f"**操作**: {op_kind}\n"
        f"### 完成的工作: 写入 `{touched[0]}`（{title}）\n"
        f"### 来源: wiki-desk 问答沉淀（{', '.join(sources)}）\n"
    )
    with open(log_file, "a", encoding="utf-8") as fh:
        fh.write(log_entry)
    touched.append(log_file.relative_to(root).as_posix())

    if settings.writeback_trigger_hooks:
        rag_script = root / ".rag" / "query.py"
        if rag_script.is_file():
            try:
                subprocess.Popen(
                    [sys.executable, str(rag_script), "rebuild"],
                    cwd=str(root),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
            except OSError:
                pass
        elif (root / ".zvec-grep").is_dir() and settings.zg_bin:
            try:
                subprocess.Popen(
                    [settings.zg_bin, "--index"],
                    cwd=str(root),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
            except OSError:
                pass

    return touched


def _apply_generic_write_sync(
    root: Path,
    wiki: dict[str, Any],
    *,
    intent: str,
    title: str,
    page_type: str,
    target_name: str,
    tags: list[str],
    sources: list[str],
    markdown: str,
) -> list[str]:
    today_iso = date.today().isoformat()
    body = _strip_frontmatter_clean(markdown)
    safe_title = _sanitize_filename(title)
    safe_target = _sanitize_filename(target_name or title, fallback=safe_title)
    touched: list[str] = []

    if intent == "raw":
        target = root / "raw" / f"{today_iso}-{safe_title}.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            _build_frontmatter(title=title, ptype="raw", tags=tags, sources=sources, today_iso=today_iso) + body + "\n",
            encoding="utf-8",
        )
    elif intent == "update_live":
        raw_rel = target_name.strip() if target_name.strip().endswith(".md") else f"{safe_target}.md"
        try:
            cand = resolve_safe_relpath(root.resolve(), raw_rel)
        except WikiSecurityError as exc:
            raise WritebackError(f"非法写入路径：{exc}") from exc
        cand.parent.mkdir(parents=True, exist_ok=True)
        if cand.is_file():
            old_txt = _bump_frontmatter_updated(cand.read_text(encoding="utf-8"), today_iso)
            cand.write_text(f"{old_txt.rstrip()}\n\n---\n\n## 更新 {today_iso}\n\n{body}\n", encoding="utf-8")
        else:
            cand.write_text(
                _build_frontmatter(title=safe_target, ptype=page_type or "note", tags=tags, sources=sources, today_iso=today_iso) + body + "\n",
                encoding="utf-8",
            )
        target = cand
    else:
        target = root / "research" / f"{safe_target}.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            _build_frontmatter(title=safe_target, ptype=page_type or "research", tags=tags, sources=sources, today_iso=today_iso) + body + "\n",
            encoding="utf-8",
        )
    touched.append(target.relative_to(root).as_posix())

    log_rel = str(wiki.get("log_page") or "").strip()
    if log_rel:
        try:
            log_p = resolve_safe_relpath(root.resolve(), log_rel)
        except WikiSecurityError:
            log_p = None
        if log_p is not None and log_p.is_file():
            with open(log_p, "a", encoding="utf-8") as fh:
                fh.write(f"## [{today_iso}] {intent} | {title}\n- {touched[0]}\n")
            touched.append(log_p.relative_to(root.resolve()).as_posix())
    return touched


async def apply_writeback(
    settings: Settings,
    store: DeskStore,
    index_mgr: WikiIndexManager,
    *,
    wiki_id: str,
    intent: str = "raw",
    title: str,
    markdown: str,
    page_type: str = "research",
    category: str = "对话产出",
    company: str = "",
    target_name: str = "",
    tags: list[str] | None = None,
    sources: list[str] | None = None,
    summary: str = "",
    thread_id: str = "",
    message_id: str = "",
) -> dict[str, Any]:
    wiki = store.get_wiki(wiki_id)
    if not wiki:
        raise WritebackError(f"未找到挂载的 Wiki：{wiki_id}")
    root = Path(wiki["root_path"]).expanduser().resolve()
    if not root.is_dir():
        raise WritebackError(f"Wiki 根目录不存在：{root}")
    eff_intent = intent if intent in _VALID_INTENTS else "raw"
    clean_title = _sanitize_filename(title, fallback="问答沉淀")
    clean_tags = _clean_tags(tags, default_tags=["methodology"])
    clean_sources = _clean_sources(sources)
    clean_body = (markdown or "").strip()
    if not clean_body:
        raise WritebackError("写入正文不能为空")

    draft_snapshot = {
        "title": clean_title,
        "intent": eff_intent,
        "page_type": page_type,
        "category": category,
        "company": company,
        "target_name": target_name or clean_title,
        "tags": clean_tags,
        "sources": clean_sources,
        "summary": summary,
    }

    lock = _get_wiki_lock(wiki_id)
    async with lock:
        adapter = detect_wiki_adapter(settings, wiki)
        is_git = await asyncio.to_thread(_is_git_repo_sync, root)
        commit_before = ""
        if is_git:
            rc, out, _ = await _run_cmd(["git", "-C", str(root), "rev-parse", "HEAD"])
            if rc == 0:
                commit_before = out.strip()

        lint_before = await run_wiki_lint(settings, wiki, adapter)
        run = store.create_writeback_run(
            wiki_id=wiki_id,
            thread_id=thread_id,
            message_id=message_id,
            intent=eff_intent,
            title=clean_title,
            commit_before=commit_before,
            draft=draft_snapshot,
            status="running",
        )

        try:
            if adapter == "yapex_ob":
                touched = await _apply_yapex_ob_write(
                    settings,
                    root,
                    intent=eff_intent,
                    title=clean_title,
                    page_type=page_type,
                    category=category,
                    company=company,
                    target_name=target_name or clean_title,
                    tags=clean_tags,
                    sources=clean_sources,
                    summary=summary,
                    markdown=clean_body,
                )
            elif adapter == "warren_buffett":
                touched = await asyncio.to_thread(
                    _apply_buffett_write_sync,
                    settings,
                    root,
                    intent=eff_intent,
                    title=clean_title,
                    page_type=page_type,
                    target_name=target_name or clean_title,
                    tags=clean_tags,
                    sources=clean_sources,
                    markdown=clean_body,
                )
            else:
                touched = await asyncio.to_thread(
                    _apply_generic_write_sync,
                    root,
                    wiki,
                    intent=eff_intent,
                    title=clean_title,
                    page_type=page_type,
                    target_name=target_name or clean_title,
                    tags=clean_tags,
                    sources=clean_sources,
                    markdown=clean_body,
                )

            lint_after = await run_wiki_lint(settings, wiki, adapter)
            lint_cmp = compare_lint_reports(lint_before, lint_after)

            commit_after = commit_before
            diff_summary = ""
            if is_git and touched:
                commit_msg = (
                    f"wiki-desk: {eff_intent} {clean_title}\n\n"
                    f"Wiki-Desk-Run-Id: {run['id']}\n"
                    f"Wiki-Desk-Thread-Id: {thread_id or 'none'}\n"
                    f"Wiki-Desk-Intent: {eff_intent}\n"
                )
                commit_after, diff_summary = await commit_touched_paths(root, touched, commit_msg)

            index_mgr.invalidate(wiki_id)
            updated = store.update_writeback_run(
                run["id"],
                commit_after=commit_after,
                target_paths=touched,
                diff_summary=diff_summary,
                lint_report=lint_cmp,
                status="committed" if (not is_git or commit_after != commit_before or touched) else "no_changes",
            )
            return updated or run
        except Exception as exc:
            store.update_writeback_run(
                run["id"],
                status="failed",
                error=str(exc),
            )
            if isinstance(exc, WritebackError):
                raise
            raise WritebackError(str(exc)) from exc


async def revert_writeback_run(
    settings: Settings,
    store: DeskStore,
    index_mgr: WikiIndexManager,
    *,
    run_id: str,
) -> dict[str, Any]:
    run = store.get_writeback_run(run_id)
    if not run:
        raise WritebackError(f"未找到写回记录：{run_id}")
    if run["status"] == "reverted":
        return run
    if run["status"] != "committed" or not run["commit_after"]:
        raise WritebackError("该记录尚未提交 Git commit，无法执行回滚。")

    wiki = store.get_wiki(run["wiki_id"])
    if not wiki:
        raise WritebackError(f"未找到关联 Wiki：{run['wiki_id']}")
    root = Path(wiki["root_path"]).expanduser().resolve()
    if not await asyncio.to_thread(_is_git_repo_sync, root):
        raise WritebackError("目标 Wiki 不是 Git 仓库，无法执行 git revert。")

    lock = _get_wiki_lock(run["wiki_id"])
    async with lock:
        rc, out, err = await _run_cmd(
            ["git", "-C", str(root), "revert", "--no-edit", run["commit_after"]],
            timeout=45.0,
        )
        if rc != 0:
            await _run_cmd(["git", "-C", str(root), "revert", "--abort"], timeout=15.0)
            raise WritebackConflictError(
                f"Git 回滚遇到冲突，已自动中止 revert（工作区未受破坏）：{(err or out).strip()[:240]}"
            )

        rc_head, out_head, _ = await _run_cmd(["git", "-C", str(root), "rev-parse", "HEAD"])
        revert_commit = out_head.strip() if rc_head == 0 else ""

        adapter = detect_wiki_adapter(settings, wiki)
        lint_after_rev = await run_wiki_lint(settings, wiki, adapter)
        lint_report = dict(run.get("lint_report") or {})
        lint_report["after_revert"] = lint_after_rev

        index_mgr.invalidate(run["wiki_id"])
        updated = store.update_writeback_run(
            run["id"],
            revert_commit=revert_commit,
            lint_report=lint_report,
            status="reverted",
        )
        return updated or run


async def quick_save_thread_to_wiki(
    settings: Settings,
    store: DeskStore,
    index_mgr: WikiIndexManager,
    *,
    wiki_id: str,
    thread_id: str,
    intent: str = "new_topic",
    page_type: str = "research",
    category: str = "对话产出",
    user_instruction: str = "",
    profile_id: str | None = None,
    llm_transport: httpx.AsyncBaseTransport | None = None,
    t3_ask_fn: Callable[..., Awaitable[dict[str, Any]]] | None = None,
    gemini_dock_ask_fn: Callable[..., Awaitable[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """One-click summarize an entire multi-turn Q&A thread and commit it into the target Wiki."""
    draft_res = await generate_writeback_draft(
        settings,
        store,
        index_mgr,
        wiki_id=wiki_id,
        intent=intent,
        content="",
        thread_id=thread_id,
        page_type=page_type,
        category=category,
        user_instruction=user_instruction,
        profile_id=profile_id,
        llm_transport=llm_transport,
        t3_ask_fn=t3_ask_fn,
        gemini_dock_ask_fn=gemini_dock_ask_fn,
    )
    d = draft_res["draft"]
    run = await apply_writeback(
        settings,
        store,
        index_mgr,
        wiki_id=wiki_id,
        intent=d["intent"],
        title=d["title"],
        markdown=d["markdown"],
        page_type=d["page_type"],
        category=d["category"],
        company=d["company"],
        target_name=d["target_name"],
        tags=d["tags"],
        sources=d["sources"],
        summary=d["summary"],
        thread_id=thread_id,
        message_id="",
    )
    return {
        "run": run,
        "draft": d,
        "warnings": draft_res["warnings"],
        "model_label": draft_res["model_label"],
    }
