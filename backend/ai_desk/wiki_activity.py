"""Read-only native wiki activity collector (today + deduped N-day recent items)."""

from __future__ import annotations

import datetime as dt
import hashlib
import re
import subprocess
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .wiki_index import MD_EXTS, WikiIndexSnapshot, WikiPageRecord

META_FILENAMES = frozenset(
    {
        "index.md",
        "log.md",
        "schema.md",
        "agents.md",
        "claude.md",
        "gemini.md",
        "readme.md",
        "maintenance.md",
        "sources.md",
        "overview.md",
        "_sync_status.md",
        "定时任务台账.md",
        "追踪台账.md",
    }
)

SKIP_LOG_ACTIONS = frozenset({"archive", "tidy", "asset", "maintenance"})

MAINTENANCE_COMMIT_RE = re.compile(
    r"^(?:chore\((?:fm|lint|frontmatter)\)|fix\(frontmatter\)):",
    re.I,
)

_STRUCTURED_LOG_RE = re.compile(r"^##\s+\[(\d{4}-\d{2}-\d{2})\]\s+([^|]+?)\s*\|\s*(.*)$")
_FREEFORM_DATE_RE = re.compile(r"^##\s+(\d{4}-\d{2}-\d{2})\b(.*)$")
_SUBHEADING_RE = re.compile(r"^###\s*(.*)$")
_SOURCES_SUBHEADING_RE = re.compile(r"^(?:来源|Sources|参考来源)(?:[\s:：]|$)", re.I)
_BULLET_CHANGE_RE = re.compile(r"^-\s*变更：\s*(.+)$")
_INLINE_MD_RE = re.compile(r"`([^`\n]+\.(?:md|markdown))`", re.I)
_WIKILINK_RE = re.compile(r"(?<!!)\[\[([^\[\]\n]+?)\]\]")
_WECHAT_URL_RE = re.compile(r"https://mp\.weixin\.qq\.com/s/([A-Za-z0-9_-]+)")
_CREATE_HINT_RE = re.compile(r"(?:新建|新增|写入|编译|\bcreate\b)", re.I)
_WORKTREE_PREFIX_RE = re.compile(r"^/.*?/\.t3/worktrees/[^/]+/[^/]+/")

_MIN_DUP_BODY_CHARS = 80
_CREATE_LOG_ACTIONS = frozenset({"create", "page", "report", "idea", "mp"})


@dataclass
class _ActivityEvent:
    rel_path: str
    date: str
    action: str  # "create" | "update"
    source: str  # "log" | "git" | "workspace" | "frontmatter"


def _parse_iso_date(raw: str) -> str | None:
    s = (raw or "").strip()
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", s)
    if not m:
        return None
    cand = m.group(1)
    try:
        dt.date.fromisoformat(cand)
    except ValueError:
        return None
    return cand


def _normalize_candidate_path(raw: str, snap: WikiIndexSnapshot) -> str | None:
    s = (raw or "").strip().strip("`\"'").strip()
    if not s:
        return None
    # Handle wikilink alias/anchor if passed raw
    s = re.split(r"\\\||\|", s, maxsplit=1)[0].strip()
    s = s.partition("#")[0].strip()
    if not s:
        return None

    s_norm = s.replace("\\", "/")
    root_str = str(snap.root_path).replace("\\", "/").rstrip("/") + "/"
    if s_norm.startswith(root_str):
        s_norm = s_norm[len(root_str) :]
    else:
        repo_name = snap.root_path.name
        if repo_name:
            for prefix in (
                f"/Users/yapex/workspace/{repo_name}/",
                f"/Users/Shared/workspace/{repo_name}/",
                f"/data/wikis/{repo_name}/",
                f"~/workspace/{repo_name}/",
            ):
                if s_norm.startswith(prefix):
                    s_norm = s_norm[len(prefix) :]
                    break
        wt_m = _WORKTREE_PREFIX_RE.match(s_norm)
        if wt_m:
            s_norm = s_norm[wt_m.end() :]

    if s_norm.startswith("./"):
        s_norm = s_norm[2:]
    s_norm = s_norm.lstrip("/")

    if s_norm in snap.pages:
        return s_norm
    lower_hit = snap.lower_path_index.get(s_norm.lower())
    if lower_hit:
        return lower_hit
    if Path(s_norm).suffix.lower() not in MD_EXTS:
        with_md = f"{s_norm}.md"
        if with_md in snap.pages:
            return with_md
        lower_md = snap.lower_path_index.get(with_md.lower())
        if lower_md:
            return lower_md
    resolved = snap.resolve_target(s_norm, "")
    if resolved and resolved in snap.pages:
        return resolved
    return None


def _is_excluded(
    rel_path: str,
    page: WikiPageRecord | None,
    *,
    entry_page: str,
    log_page: str,
) -> bool:
    if page is None or page.is_archived:
        return True
    rel_l = rel_path.replace("\\", "/").lower()
    if rel_l in {entry_page.replace("\\", "/").strip().lower(), log_page.replace("\\", "/").strip().lower()}:
        return True
    if Path(rel_path).name.lower() in META_FILENAMES:
        return True
    return False


def _merge_event(
    bucket: dict[str, _ActivityEvent],
    ev: _ActivityEvent,
) -> None:
    prev = bucket.get(ev.rel_path)
    if prev is None:
        bucket[ev.rel_path] = ev
        return
    if ev.date > prev.date:
        bucket[ev.rel_path] = ev
        return
    if ev.date == prev.date:
        # Prefer explicit log source on same day, and prefer "create" over "update"
        if prev.source != "log" and ev.source == "log":
            bucket[ev.rel_path] = ev
        elif prev.source == ev.source and prev.action != "create" and ev.action == "create":
            bucket[ev.rel_path] = ev


def _extract_paths_from_text(line: str) -> list[str]:
    found: list[str] = []
    for m in _INLINE_MD_RE.finditer(line):
        found.append(m.group(1).strip())
    for m in _WIKILINK_RE.finditer(line):
        found.append(m.group(1).strip())
    return found


def _resolve_log_file(snap: WikiIndexSnapshot, log_page: str) -> tuple[Path | None, str]:
    candidates = [log_page.strip()] if log_page and log_page.strip() else []
    for fallback in ("log.md", "wiki/log.md"):
        if fallback not in candidates:
            candidates.append(fallback)
    for rel in candidates:
        fp = (snap.root_path / rel).resolve()
        try:
            fp.relative_to(snap.root_path)
        except ValueError:
            continue
        if fp.is_file():
            return fp, rel
    return None, (log_page or "log.md").strip()


def _parse_log_events(
    snap: WikiIndexSnapshot,
    *,
    log_page: str,
    entry_page: str,
    since_str: str,
    today_str: str,
) -> tuple[dict[str, _ActivityEvent], str]:
    log_path, effective_log_rel = _resolve_log_file(snap, log_page)
    if log_path is None:
        return {}, effective_log_rel

    try:
        lines = log_path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return {}, effective_log_rel

    events: dict[str, _ActivityEvent] = {}
    mode: str | None = None  # "structured" | "freeform"
    cur_date = ""
    cur_action = "update"
    skip_entry = False
    in_sources_sub = False

    def _record(raw_paths: list[str], action: str) -> None:
        if not cur_date or not (since_str <= cur_date <= today_str):
            return
        for raw_p in raw_paths:
            rel = _normalize_candidate_path(raw_p, snap)
            if not rel:
                continue
            page = snap.pages.get(rel)
            if _is_excluded(rel, page, entry_page=entry_page, log_page=effective_log_rel):
                continue
            _merge_event(events, _ActivityEvent(rel_path=rel, date=cur_date, action=action, source="log"))

    for line in lines:
        ms = _STRUCTURED_LOG_RE.match(line)
        if ms:
            mode = "structured"
            cur_date = ms.group(1)
            raw_act = ms.group(2).strip().lower()
            title = ms.group(3).strip()
            skip_entry = raw_act in SKIP_LOG_ACTIONS or title.lower().startswith("frontmatter:")
            cur_action = "create" if raw_act in _CREATE_LOG_ACTIONS else "update"
            in_sources_sub = False
            if not skip_entry:
                _record(_extract_paths_from_text(title), cur_action)
            continue

        mf = _FREEFORM_DATE_RE.match(line)
        if mf:
            mode = "freeform"
            cur_date = mf.group(1)
            tail = mf.group(2).strip()
            skip_entry = False
            in_sources_sub = False
            cur_action = "create" if _CREATE_HINT_RE.search(tail) else "update"
            _record(_extract_paths_from_text(tail), cur_action)
            continue

        if mode == "structured":
            if skip_entry or not line.startswith("- "):
                continue
            mc = _BULLET_CHANGE_RE.match(line)
            if mc:
                payload = mc.group(1).strip()
                parts = re.split(r"[、,，]+", payload)
                raw_list: list[str] = []
                for part in parts:
                    inline_hits = _extract_paths_from_text(part)
                    if inline_hits:
                        raw_list.extend(inline_hits)
                    else:
                        cleaned = part.strip().strip("`")
                        if cleaned:
                            raw_list.append(cleaned)
                _record(raw_list, cur_action)
            else:
                raw_val = line[2:].strip()
                if raw_val:
                    _record([raw_val], cur_action)
        elif mode == "freeform":
            msub = _SUBHEADING_RE.match(line)
            if msub:
                sub_title = msub.group(1).strip()
                if _SOURCES_SUBHEADING_RE.match(sub_title):
                    in_sources_sub = True
                    continue
                in_sources_sub = False
                line_action = "create" if _CREATE_HINT_RE.search(sub_title) else cur_action
                _record(_extract_paths_from_text(sub_title), line_action)
                continue
            if in_sources_sub:
                continue
            line_action = "create" if _CREATE_HINT_RE.search(line) else cur_action
            _record(_extract_paths_from_text(line), line_action)

    return events, effective_log_rel


def _parse_git_events(
    snap: WikiIndexSnapshot,
    *,
    log_page: str,
    entry_page: str,
    since_date: dt.date,
    today_date: dt.date,
) -> tuple[dict[str, _ActivityEvent], bool]:
    if not (snap.root_path / ".git").exists():
        return {}, False

    since_str = since_date.isoformat()
    today_str = today_date.isoformat()
    # Subtract 1 day for git --since so timezone offsets never clip boundary-day commits
    git_since = (since_date - dt.timedelta(days=1)).isoformat()

    events: dict[str, _ActivityEvent] = {}
    git_ok = False
    try:
        proc = subprocess.run(
            [
                "git",
                "-C",
                str(snap.root_path),
                "-c",
                "core.quotepath=false",
                "log",
                "--no-merges",
                f"--since={git_since} 00:00:00",
                "--date=format:%Y-%m-%d",
                "--name-status",
                "--format=@@@%ad\t%s",
            ],
            capture_output=True,
            text=True,
            timeout=4,
            check=False,
        )
        if proc.returncode == 0:
            git_ok = True
            cur_date = ""
            skip_commit = False
            for raw_line in proc.stdout.splitlines():
                if raw_line.startswith("@@@"):
                    payload = raw_line[3:]
                    cdate, _, subj = payload.partition("\t")
                    cur_date = cdate.strip()
                    skip_commit = bool(MAINTENANCE_COMMIT_RE.match(subj.strip()))
                    continue
                if skip_commit or not cur_date or not (since_str <= cur_date <= today_str):
                    continue
                if not raw_line.strip():
                    continue
                cols = raw_line.split("\t")
                if len(cols) < 2:
                    continue
                status = cols[0].strip()
                if status.startswith("D"):
                    continue
                target_path = cols[-1].strip()
                if Path(target_path).suffix.lower() not in MD_EXTS:
                    continue
                rel = _normalize_candidate_path(target_path, snap)
                if not rel:
                    continue
                page = snap.pages.get(rel)
                if _is_excluded(rel, page, entry_page=entry_page, log_page=log_page):
                    continue
                action = "create" if status.startswith("A") else "update"
                _merge_event(events, _ActivityEvent(rel_path=rel, date=cur_date, action=action, source="git"))
    except (OSError, subprocess.TimeoutExpired):
        return {}, False

    return events, git_ok


def _parse_workspace_events(
    snap: WikiIndexSnapshot,
    *,
    log_page: str,
    entry_page: str,
    since_str: str,
    today_str: str,
    logged_paths: set[str],
) -> dict[str, _ActivityEvent]:
    if not (snap.root_path / ".git").exists():
        return {}
    events: dict[str, _ActivityEvent] = {}
    try:
        proc = subprocess.run(
            [
                "git",
                "-C",
                str(snap.root_path),
                "-c",
                "core.quotepath=false",
                "status",
                "--porcelain",
                "-uall",
            ],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        if proc.returncode != 0:
            return {}
    except (OSError, subprocess.TimeoutExpired):
        return {}

    for line in proc.stdout.splitlines():
        if len(line) < 4:
            continue
        code = line[:2]
        if "D" in code:
            continue
        path_part = line[3:].strip()
        if " -> " in path_part:
            path_part = path_part.split(" -> ", 1)[1].strip()
        path_part = path_part.strip('"')
        if Path(path_part).suffix.lower() not in MD_EXTS:
            continue
        rel = _normalize_candidate_path(path_part, snap)
        if not rel or rel in logged_paths:
            continue
        page = snap.pages.get(rel)
        if _is_excluded(rel, page, entry_page=entry_page, log_page=log_page):
            continue
        fm_date = _parse_iso_date(page.updated) or _parse_iso_date(page.created)
        mtime_date = dt.date.fromtimestamp(page.mtime_ns / 1_000_000_000).isoformat()
        chosen_date = fm_date if (fm_date and since_str <= fm_date <= today_str) else mtime_date
        if not (since_str <= chosen_date <= today_str):
            continue
        action = "create" if "?" in code or "A" in code else "update"
        _merge_event(events, _ActivityEvent(rel_path=rel, date=chosen_date, action=action, source="workspace"))
    return events


def _parse_frontmatter_fallback(
    snap: WikiIndexSnapshot,
    *,
    log_page: str,
    entry_page: str,
    since_str: str,
    today_str: str,
) -> dict[str, _ActivityEvent]:
    events: dict[str, _ActivityEvent] = {}
    for rel, page in snap.pages.items():
        if _is_excluded(rel, page, entry_page=entry_page, log_page=log_page):
            continue
        upd = _parse_iso_date(page.updated)
        cre = _parse_iso_date(page.created)
        chosen = upd or cre
        if not chosen or not (since_str <= chosen <= today_str):
            continue
        action = "create" if (cre and cre == chosen) else "update"
        _merge_event(events, _ActivityEvent(rel_path=rel, date=chosen, action=action, source="frontmatter"))
    return events


def _norm_body(body: str) -> str:
    return re.sub(r"\s+", "", body or "")


def _detect_today_duplicates(
    snap: WikiIndexSnapshot,
    today_paths: list[str],
) -> list[dict[str, Any]]:
    if not today_paths:
        return []

    hash_map: dict[str, list[str]] = defaultdict(list)
    url_map: dict[str, list[str]] = defaultdict(list)
    today_bodies: dict[str, tuple[str, list[str]]] = {}
    today_set = set(today_paths)

    for rel, page in snap.pages.items():
        if page.is_archived:
            continue
        nb = _norm_body(page.body_markdown)
        bh = hashlib.sha256(nb.encode("utf-8")).hexdigest() if len(nb) >= _MIN_DUP_BODY_CHARS else ""
        if bh:
            hash_map[bh].append(rel)
        urls = sorted(set(_WECHAT_URL_RE.findall(page.body_markdown or "")))
        for u in urls:
            url_map[u].append(rel)
        if rel in today_set:
            today_bodies[rel] = (bh, urls)

    duplicates: list[dict[str, Any]] = []
    for rel in today_paths:
        bh, urls = today_bodies.get(rel, ("", []))
        if bh:
            exact = sorted(x for x in hash_map.get(bh, []) if x != rel)
            if exact:
                duplicates.append(
                    {
                        "rel_path": rel,
                        "title": snap.pages[rel].title if rel in snap.pages else Path(rel).stem,
                        "kind": "body_identical",
                        "detail": "去空白正文与库内已有页面完全一致",
                        "matches": exact,
                    }
                )
        url_matches: list[str] = []
        matched_ids: list[str] = []
        for u in urls:
            others = [x for x in url_map.get(u, []) if x != rel]
            if others:
                matched_ids.append(u)
                url_matches.extend(others)
        if url_matches:
            deduped = sorted(set(url_matches))
            duplicates.append(
                {
                    "rel_path": rel,
                    "title": snap.pages[rel].title if rel in snap.pages else Path(rel).stem,
                    "kind": "wechat_url",
                    "detail": f"公众号短链重复（{', '.join(matched_ids)}）",
                    "matches": deduped,
                }
            )
    return duplicates


def _serialize_item(ev: _ActivityEvent, page: WikiPageRecord) -> dict[str, Any]:
    parent = Path(ev.rel_path).parent.as_posix()
    folder = "" if parent == "." else parent
    return {
        "rel_path": ev.rel_path,
        "title": page.title,
        "page_type": page.page_type,
        "folder": folder,
        "date": ev.date,
        "action": ev.action,
        "is_raw": page.is_raw,
        "source": ev.source,
    }


def collect_wiki_activity(
    snap: WikiIndexSnapshot,
    *,
    log_page: str = "log.md",
    entry_page: str = "index.md",
    today: dt.date | None = None,
    days: int = 14,
    max_today: int = 100,
    max_recent: int = 200,
) -> dict[str, Any]:
    """Compute today's outputs and deduped recent N-day outputs (excluding today)."""
    today_date = today or dt.date.today()
    win_days = max(1, min(60, int(days)))
    window_start_date = today_date - dt.timedelta(days=win_days)
    window_end_date = today_date - dt.timedelta(days=1)

    today_str = today_date.isoformat()
    since_str = window_start_date.isoformat()
    window_end_str = window_end_date.isoformat()

    sources_used: list[str] = []
    merged: dict[str, _ActivityEvent] = {}

    log_events, effective_log_rel = _parse_log_events(
        snap,
        log_page=log_page,
        entry_page=entry_page,
        since_str=since_str,
        today_str=today_str,
    )
    if log_events:
        sources_used.append("log")
        for ev in log_events.values():
            _merge_event(merged, ev)

    git_events, git_ok = _parse_git_events(
        snap,
        log_page=effective_log_rel,
        entry_page=entry_page,
        since_date=window_start_date,
        today_date=today_date,
    )
    if git_ok:
        sources_used.append("git")
        for ev in git_events.values():
            _merge_event(merged, ev)

    ws_events = _parse_workspace_events(
        snap,
        log_page=effective_log_rel,
        entry_page=entry_page,
        since_str=since_str,
        today_str=today_str,
        logged_paths=set(log_events.keys()),
    )
    if ws_events:
        sources_used.append("workspace")
        for ev in ws_events.values():
            _merge_event(merged, ev)

    if not log_events and not git_ok:
        fm_events = _parse_frontmatter_fallback(
            snap,
            log_page=effective_log_rel,
            entry_page=entry_page,
            since_str=since_str,
            today_str=today_str,
        )
        if fm_events:
            sources_used.append("frontmatter")
            for ev in fm_events.values():
                _merge_event(merged, ev)

    today_map = {p: ev for p, ev in merged.items() if ev.date == today_str}
    recent_map = {
        p: ev
        for p, ev in merged.items()
        if since_str <= ev.date < today_str and p not in today_map
    }

    def _sort_key(ev: _ActivityEvent) -> tuple[int, int, int, str]:
        page = snap.pages[ev.rel_path]
        date_ord = -dt.date.fromisoformat(ev.date).toordinal()
        return (date_ord, 1 if page.is_raw else 0, -page.mtime_ns, ev.rel_path)

    today_sorted = sorted(today_map.values(), key=_sort_key)
    recent_sorted = sorted(recent_map.values(), key=_sort_key)

    today_items = [_serialize_item(ev, snap.pages[ev.rel_path]) for ev in today_sorted[:max_today]]
    recent_items = [_serialize_item(ev, snap.pages[ev.rel_path]) for ev in recent_sorted[:max_recent]]
    today_duplicates = _detect_today_duplicates(snap, [ev.rel_path for ev in today_sorted])

    return {
        "today": today_str,
        "window_days": win_days,
        "window_start": since_str,
        "window_end": window_end_str,
        "today_total": len(today_sorted),
        "recent_total": len(recent_sorted),
        "today_items": today_items,
        "recent_items": recent_items,
        "today_duplicates": today_duplicates,
        "sources_used": sources_used,
    }
