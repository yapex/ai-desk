"""Capture, snapshot, retroactively match, and serve T3 html_render visuals for Q&A messages."""

from __future__ import annotations

import hashlib
import html
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import Settings
from .db import DeskStore

VISUAL_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,80}$")
_SAFE_PREFIX_RE = re.compile(r"[^A-Za-z0-9_-]+")
_HTML_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
_WS_RE = re.compile(r"\s+")


def sanitize_t3_thread_prefix(t3_thread_id: str) -> str:
    return _SAFE_PREFIX_RE.sub("-", (t3_thread_id or "").strip()).strip("-")


def _parse_iso_ts(raw: Any) -> float | None:
    s = str(raw or "").strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _iso_from_mtime(mtime: float) -> str:
    return datetime.fromtimestamp(mtime, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def list_t3_html_attachment_paths(settings: Settings, t3_thread_id: str) -> list[Path]:
    att_dir = settings.t3_attachments_dir
    if not att_dir or not att_dir.is_dir():
        return []
    prefix = sanitize_t3_thread_prefix(t3_thread_id)
    if not prefix:
        return []
    pattern = f"{prefix}-*-html.html"
    matched: list[tuple[float, str, Path]] = []
    for p in att_dir.glob(pattern):
        if not p.is_file():
            continue
        try:
            st = p.stat()
        except OSError:
            continue
        matched.append((st.st_mtime, p.name, p))
    matched.sort(key=lambda item: (item[0], item[1]))
    return [item[2] for item in matched]


def list_t3_html_attachment_names(settings: Settings, t3_thread_id: str) -> set[str]:
    return {p.name for p in list_t3_html_attachment_paths(settings, t3_thread_id)}


def extract_html_title(html_text: str) -> str:
    m = _HTML_TITLE_RE.search(html_text or "")
    if not m:
        return "交互图表"
    cleaned = _WS_RE.sub(" ", html.unescape(m.group(1))).strip()
    if not cleaned:
        return "交互图表"
    return cleaned[:120]


def snapshot_t3_html_visual(settings: Settings, src_path: Path) -> dict[str, Any]:
    raw = src_path.read_bytes()
    st = src_path.stat()
    visual_id = f"vis_{hashlib.sha256(src_path.name.encode('utf-8')).hexdigest()[:16]}"
    dest_dir = settings.qa_visuals_dir
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_path = dest_dir / f"{visual_id}.html"
    needs_write = True
    if dest_path.is_file():
        try:
            needs_write = dest_path.stat().st_size != len(raw)
        except OSError:
            needs_write = True
    if needs_write:
        tmp_path = dest_dir / f".{visual_id}.tmp"
        tmp_path.write_bytes(raw)
        tmp_path.replace(dest_path)
    title = extract_html_title(raw.decode("utf-8", errors="replace"))
    return {
        "id": visual_id,
        "kind": "html",
        "title": title,
        "url": f"/api/qa/visuals/{visual_id}",
        "source_name": src_path.name,
        "created_at": _iso_from_mtime(st.st_mtime),
    }


def capture_t3_visuals(
    settings: Settings,
    t3_thread_id: str,
    *,
    exclude_names: set[str] | None = None,
    min_mtime: float | None = None,
) -> list[dict[str, Any]]:
    excluded = exclude_names or set()
    captured: list[dict[str, Any]] = []
    for p in list_t3_html_attachment_paths(settings, t3_thread_id):
        if p.name in excluded:
            continue
        if min_mtime is not None:
            try:
                if p.stat().st_mtime < min_mtime:
                    continue
            except OSError:
                continue
        captured.append(snapshot_t3_html_visual(settings, p))
    return captured


def match_visual_to_message(mtime_ts: float, messages: list[dict[str, Any]]) -> dict[str, Any] | None:
    candidates: list[tuple[float, float, dict[str, Any], str]] = []
    for msg in messages:
        if msg.get("role") != "assistant" or msg.get("status") != "done":
            continue
        meta = msg.get("meta") if isinstance(msg.get("meta"), dict) else {}
        proto = str(meta.get("protocol") or "").strip().lower()
        if proto not in ("t3", ""):
            continue
        start_ts = _parse_iso_ts(meta.get("started_at") or msg.get("created_at"))
        if start_ts is None:
            continue
        end_ts = _parse_iso_ts(meta.get("finished_at")) or (start_ts + 600.0)
        candidates.append((start_ts, end_ts, msg, proto))

    if not candidates:
        return None

    in_window = [
        (abs(end_ts - mtime_ts), msg)
        for start_ts, end_ts, msg, _proto in candidates
        if (start_ts - 10.0) <= mtime_ts <= (end_ts + 30.0)
    ]
    if in_window:
        in_window.sort(key=lambda item: item[0])
        return in_window[0][1]

    fallback = [
        (abs(end_ts - mtime_ts), msg)
        for _start_ts, end_ts, msg, proto in candidates
        if proto == "t3" and abs(end_ts - mtime_ts) <= 300.0
    ]
    if fallback:
        fallback.sort(key=lambda item: item[0])
        return fallback[0][1]
    return None


def sync_thread_t3_visuals(
    settings: Settings,
    store: DeskStore,
    thread: dict[str, Any],
) -> dict[str, Any]:
    t3_tid = str(thread.get("t3_thread_id") or "").strip()
    if not t3_tid:
        return thread
    messages = thread.get("messages") or []
    if not messages:
        return thread

    attached_names: set[str] = set()
    for msg in messages:
        meta = msg.get("meta") if isinstance(msg.get("meta"), dict) else {}
        vis_list = meta.get("visuals")
        if isinstance(vis_list, list):
            for item in vis_list:
                if isinstance(item, dict) and item.get("source_name"):
                    attached_names.add(str(item["source_name"]))

    unattached = [
        p for p in list_t3_html_attachment_paths(settings, t3_tid) if p.name not in attached_names
    ]
    if not unattached:
        return thread

    updates_by_msg: dict[str, list[dict[str, Any]]] = {}
    for p in unattached:
        try:
            mtime = p.stat().st_mtime
        except OSError:
            continue
        target = match_visual_to_message(mtime, messages)
        if not target:
            continue
        mid = str(target.get("id") or "")
        if not mid:
            continue
        vis_meta = snapshot_t3_html_visual(settings, p)
        if mid not in updates_by_msg:
            t_meta = target.get("meta") if isinstance(target.get("meta"), dict) else {}
            existing = t_meta.get("visuals") if isinstance(t_meta.get("visuals"), list) else []
            updates_by_msg[mid] = [dict(x) for x in existing if isinstance(x, dict)]
        if not any(x.get("id") == vis_meta["id"] for x in updates_by_msg[mid]):
            updates_by_msg[mid].append(vis_meta)

    if not updates_by_msg:
        return thread

    for mid, vis_list in updates_by_msg.items():
        store.update_qa_message(mid, meta={"visuals": vis_list})

    return store.get_qa_thread(str(thread["id"])) or thread


def read_qa_visual_html(settings: Settings, visual_id: str) -> bytes | None:
    vid = (visual_id or "").strip()
    if not VISUAL_ID_RE.match(vid):
        return None
    root = settings.qa_visuals_dir.resolve()
    target = (root / f"{vid}.html").resolve()
    if target.parent != root or not target.is_file():
        return None
    return target.read_bytes()
