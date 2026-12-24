"""Read-only incremental indexer, wikilink resolver, backlinks engine, and Obsidian Markdown preprocessor."""

from __future__ import annotations

import datetime as dt
import os
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote, unquote

import yaml

IGNORED_DIRS = frozenset(
    {
        ".git",
        ".obsidian",
        ".zvec-grep",
        ".venv",
        ".pi",
        ".claude",
        ".sage",
        "node_modules",
        "__pycache__",
        ".pytest_cache",
    }
)

IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp", ".ico"})
HTML_ASSET_EXTS = frozenset({".html", ".htm"})
DATA_ASSET_EXTS = frozenset({".json", ".txt", ".csv"})
ALLOWED_ASSET_EXTS = IMAGE_EXTS | frozenset({".pdf"}) | HTML_ASSET_EXTS | DATA_ASSET_EXTS
MD_EXTS = frozenset({".md", ".markdown"})

_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*(?:\n|$)", re.S)
_FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")
_HEADING_RE = re.compile(r"^\s*(#{1,4})\s+(.+?)\s*#*\s*$")
_EMBED_RE = re.compile(r"!\[\[([^\[\]\n]+?)\]\]")
_WIKILINK_RE = re.compile(r"(?<!!)\[\[([^\[\]\n]+?)\]\]")
_MD_IMG_RE = re.compile(r"!\[([^\]]*)\]\(([^)\n]+)\)")
_MD_LINK_RE = re.compile(r"(?<!!)\[([^\]]+)\]\(([^)\n]+)\)")
_INLINE_CODE_RE = re.compile(r"(`+)(.+?)\1")

_DIR_PRIORITY: dict[str, int] = {
    "entities": 0,
    "research": 1,
    "concepts": 2,
    "industries": 3,
    "people": 4,
    "topics": 5,
    "wiki": 6,
    "docs": 20,
    "raw": 30,
    "_archive": 90,
}

_ROOT_PIN_PRIORITY: dict[str, int] = {
    "index.md": 0,
    "追踪台账.md": 1,
    "定时任务台账.md": 2,
    "SCHEMA.md": 3,
    "AGENTS.md": 4,
    "README.md": 5,
    "log.md": 6,
}


class WikiSecurityError(Exception):
    """Raised when a requested wiki path escapes containment or has a blocked type."""


class WikiPageNotFoundError(Exception):
    """Raised when a requested wiki page or asset does not exist."""


def _is_ignored_filename(name: str) -> bool:
    lower = name.lower()
    if name.startswith("."):
        return True
    if ".bak" in lower:
        return True
    return False


def _json_safe(val: Any) -> Any:
    if isinstance(val, (dt.datetime, dt.date)):
        return val.isoformat()
    if isinstance(val, dict):
        return {str(k): _json_safe(v) for k, v in val.items()}
    if isinstance(val, (list, tuple, set)):
        return [_json_safe(v) for v in val]
    if isinstance(val, (str, int, float, bool)) or val is None:
        return val
    return str(val)


def parse_frontmatter(raw_text: str) -> tuple[dict[str, Any], str]:
    """Parse YAML frontmatter safely, returning (metadata_dict, body_markdown)."""
    text = (raw_text or "").lstrip("\ufeff").replace("\r\n", "\n")
    m = _FRONTMATTER_RE.match(text)
    if not m:
        return {}, text
    yaml_block = m.group(1)
    body = text[m.end() :]
    parsed: Any = None
    try:
        parsed = yaml.safe_load(yaml_block)
    except yaml.YAMLError:
        parsed = None

    if isinstance(parsed, dict):
        return _json_safe(parsed), body

    # Fallback lightweight line parser when YAML contains unquoted colons/brackets
    meta: dict[str, Any] = {}
    for line in yaml_block.splitlines():
        mm = re.match(r"^([A-Za-z_][\w-]*):\s*(.*)$", line.strip())
        if not mm:
            continue
        k = mm.group(1).strip()
        v = mm.group(2).strip()
        if v.startswith("[") and v.endswith("]"):
            inner = v[1:-1].strip()
            meta[k] = [x.strip().strip("\"'") for x in inner.split(",") if x.strip()] if inner else []
        else:
            meta[k] = v.strip("\"'")
    return meta, body


def _strip_md_for_slug(text: str) -> str:
    s = re.sub(r"!\[\[[^\]]+\]\]", "", text)
    s = re.sub(r"\[\[([^|\]]+)(?:\\?\|([^\]]+))?\]\]", lambda m: m.group(2) or m.group(1), s)
    s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)
    s = re.sub(r"[`*_~]", "", s)
    return s.strip()


def slugify_heading(text: str) -> str:
    plain = _strip_md_for_slug(text).lower()
    slug = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", plain).strip("-")
    return slug or "section"


def _clean_snippet(line: str, limit: int = 140) -> str:
    s = re.sub(r"\s+", " ", line).strip()
    if len(s) <= limit:
        return s
    return s[: limit - 1].rstrip() + "…"


def _transform_outside_inline_code(line: str, fn: Callable[[str], str]) -> str:
    out: list[str] = []
    pos = 0
    for m in _INLINE_CODE_RE.finditer(line):
        if m.start() > pos:
            out.append(fn(line[pos : m.start()]))
        out.append(m.group(0))
        pos = m.end()
    if pos < len(line):
        out.append(fn(line[pos:]))
    return "".join(out)


def _iter_non_code_lines(body: str):
    """Yield (line_no_1based, line_text, plain_outside_inline_code) skipping fenced code blocks."""
    in_fence = False
    fence_char = ""
    for idx, line in enumerate(body.splitlines(), start=1):
        fm = _FENCE_RE.match(line)
        if fm:
            marker = fm.group(1)[0]
            if not in_fence:
                in_fence = True
                fence_char = marker
            elif marker == fence_char:
                in_fence = False
                fence_char = ""
            continue
        if in_fence:
            continue
        plain = _INLINE_CODE_RE.sub(" ", line)
        yield idx, line, plain


def _is_pipe_row(line: str) -> bool:
    s = line.strip()
    return bool(s) and "|" in s and (s.startswith("|") or not s.startswith((">", "#", "-", "*", "+")))


def _ensure_gfm_table_spacing(body: str) -> str:
    lines = body.replace("\r\n", "\n").split("\n")
    out: list[str] = []
    in_fence = False
    fence_char = ""
    i = 0
    while i < len(lines):
        line = lines[i]
        fm = _FENCE_RE.match(line)
        if fm:
            marker = fm.group(1)[0]
            if not in_fence:
                in_fence = True
                fence_char = marker
            elif marker == fence_char:
                in_fence = False
                fence_char = ""
            out.append(line)
            i += 1
            continue
        if in_fence:
            out.append(line)
            i += 1
            continue
        if (
            not line.strip()
            and out
            and _is_pipe_row(out[-1])
            and i + 1 < len(lines)
            and _is_pipe_row(lines[i + 1])
        ):
            i += 1
            continue
        stripped = line.lstrip()
        if (
            i > 0
            and "|" in line
            and not stripped.startswith("|")
            and i + 1 < len(lines)
            and re.match(r"^\s*\|?[\s:-]+\|[\s|:-]*$", lines[i + 1])
            and out
            and out[-1].strip()
        ):
            out.append("")
        elif (
            i > 0
            and stripped.startswith("|")
            and out
            and out[-1].strip()
            and "|" not in out[-1]
            and not out[-1].lstrip().startswith(("#", ">", "`", "~"))
        ):
            out.append("")
        out.append(line)
        i += 1
    return "\n".join(out)


def resolve_safe_relpath(root_resolved: Path, raw_rel: str) -> Path:
    """Validate and resolve a relative path strictly inside root_resolved."""
    cleaned = unquote((raw_rel or "").strip()).replace("\\", "/")
    if not cleaned or "\x00" in cleaned or cleaned.startswith("/"):
        raise WikiSecurityError("非法或越界的路径")
    parts = [p for p in cleaned.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        raise WikiSecurityError("禁止目录穿越路径")
    candidate = (root_resolved / Path(*parts)).resolve()
    if not candidate.is_relative_to(root_resolved):
        raise WikiSecurityError("目标路径超出 Wiki 根目录范围")
    return candidate


def _page_priority(rel_path: str) -> int:
    parts = Path(rel_path).parts
    if any(p == "_archive" for p in parts) or "归档" in Path(rel_path).stem:
        return 2
    if parts and parts[0] == "raw":
        return 1
    return 0


@dataclass
class OutlinkRef:
    raw_target: str
    anchor: str
    display: str
    snippet: str
    kind: str  # "wikilink" | "mdlink" | "related" | "embed"


@dataclass
class WikiPageRecord:
    rel_path: str
    stem: str
    title: str
    page_type: str
    tags: list[str]
    created: str
    updated: str
    sources: list[str]
    related_to: list[str]
    frontmatter: dict[str, Any]
    headings: list[dict[str, Any]]
    outlinks: list[OutlinkRef]
    plain_text: str
    body_markdown: str
    raw_markdown: str
    mtime_ns: int
    size: int
    is_archived: bool
    is_raw: bool


@dataclass
class WikiIndexSnapshot:
    wiki_id: str
    root_path: Path
    include_top: tuple[str, ...]
    pages: dict[str, WikiPageRecord] = field(default_factory=dict)
    assets_by_name: dict[str, list[str]] = field(default_factory=dict)
    stem_index: dict[str, list[str]] = field(default_factory=dict)
    title_index: dict[str, list[str]] = field(default_factory=dict)
    lower_path_index: dict[str, str] = field(default_factory=dict)
    resolved_outlinks: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    backlinks: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    last_checked_at: float = 0.0

    def resolve_target(self, raw_target: str, from_rel: str = "") -> str | None:
        target = (raw_target or "").strip().replace("\\", "/")
        if not target:
            return None
        if target.startswith("./"):
            target = target[2:]

        # Direct relative resolution from current page parent
        if from_rel and (target.startswith("../") or "/" in target or target.lower().endswith((".md", ".markdown"))):
            base_dir = Path(from_rel).parent
            cand_rel = os.path.normpath(str(base_dir / target)).replace("\\", "/")
            if not cand_rel.startswith(".."):
                for ext_cand in (cand_rel, f"{cand_rel}.md", f"{cand_rel}.markdown"):
                    if ext_cand in self.pages:
                        return ext_cand
                    hit_ci = self.lower_path_index.get(ext_cand.lower())
                    if hit_ci:
                        return hit_ci

        no_ext = re.sub(r"\.(md|markdown)$", "", target, flags=re.I)

        if "/" in no_ext:
            for ext_cand in (f"{no_ext}.md", f"{no_ext}.markdown", target):
                if ext_cand in self.pages:
                    return ext_cand
                hit_ci = self.lower_path_index.get(ext_cand.lower())
                if hit_ci:
                    return hit_ci
            suffix_matches = [
                p
                for p in self.pages
                if p.lower().endswith(f"/{no_ext.lower()}.md")
                or p.lower().endswith(f"/{no_ext.lower()}.markdown")
            ]
            if suffix_matches:
                suffix_matches.sort(key=lambda p: (_page_priority(p), len(p), p))
                return suffix_matches[0]

        stem_key = Path(no_ext).name.lower()
        cands = self.stem_index.get(stem_key)
        if cands:
            return cands[0]

        title_cands = self.title_index.get(no_ext.lower())
        if title_cands:
            return title_cands[0]

        return None

    def resolve_asset(self, raw_url: str, from_rel: str = "") -> str | None:
        cleaned = unquote((raw_url or "").strip()).split("#", 1)[0].split("?", 1)[0].strip()
        if not cleaned or cleaned.startswith(("http://", "https://", "data:", "mailto:", "/api/")):
            return None
        cleaned = cleaned.strip("<>").replace("\\", "/")
        if " " in cleaned and not (self.root_path / cleaned).exists():
            cleaned = cleaned.split(" ", 1)[0]

        candidates: list[Path] = []
        if from_rel:
            candidates.append(self.root_path / Path(from_rel).parent / cleaned)
        candidates.append(self.root_path / cleaned)
        fname = Path(cleaned).name
        candidates.append(self.root_path / "assets" / fname)
        candidates.append(self.root_path / "wiki" / "assets" / fname)

        for cand in candidates:
            try:
                resolved = cand.resolve()
            except OSError:
                continue
            if resolved.is_relative_to(self.root_path) and resolved.is_file():
                if resolved.suffix.lower() in ALLOWED_ASSET_EXTS:
                    return resolved.relative_to(self.root_path).as_posix()

        # Fallback: indexed asset map by exact filename
        by_name = self.assets_by_name.get(fname.lower())
        if by_name:
            return by_name[0]
        return None


def _parse_page(rel_path: str, file_path: Path, stat_res: os.stat_result) -> WikiPageRecord:
    raw_text = file_path.read_text(encoding="utf-8", errors="replace").lstrip("\ufeff")
    fm, body = parse_frontmatter(raw_text)
    stem = file_path.stem

    headings: list[dict[str, Any]] = []
    heading_counts: dict[str, int] = {}
    first_h1 = ""
    outlinks: list[OutlinkRef] = []

    for _ln, line, plain in _iter_non_code_lines(body):
        hm = _HEADING_RE.match(line)
        if hm:
            lvl = len(hm.group(1))
            htxt = _strip_md_for_slug(hm.group(2))
            if lvl == 1 and not first_h1 and htxt:
                first_h1 = htxt
            base_slug = slugify_heading(htxt)
            cnt = heading_counts.get(base_slug, 0) + 1
            heading_counts[base_slug] = cnt
            hid = base_slug if cnt == 1 else f"{base_slug}-{cnt}"
            headings.append({"level": lvl, "text": htxt, "id": hid})

        snippet = _clean_snippet(line)

        for em in _EMBED_RE.finditer(plain):
            inner = em.group(1).strip()
            parts = re.split(r"\\\||\|", inner, maxsplit=1)
            raw_t = parts[0].strip()
            alias = parts[1].strip() if len(parts) > 1 else ""
            base_t, _, anc = raw_t.partition("#")
            ext = Path(base_t.strip()).suffix.lower()
            if ext not in IMAGE_EXTS and base_t.strip():
                outlinks.append(
                    OutlinkRef(
                        raw_target=base_t.strip(),
                        anchor=anc.strip(),
                        display=alias or Path(base_t).name,
                        snippet=snippet,
                        kind="embed",
                    )
                )

        for wm in _WIKILINK_RE.finditer(plain):
            inner = wm.group(1).strip()
            parts = re.split(r"\\\||\|", inner, maxsplit=1)
            raw_t = parts[0].strip()
            alias = parts[1].strip() if len(parts) > 1 else ""
            base_t, _, anc = raw_t.partition("#")
            base_t = base_t.strip()
            if base_t:
                outlinks.append(
                    OutlinkRef(
                        raw_target=base_t,
                        anchor=anc.strip(),
                        display=alias or base_t.split("/")[-1],
                        snippet=snippet,
                        kind="wikilink",
                    )
                )

        for ml in _MD_LINK_RE.finditer(plain):
            label = ml.group(1).strip()
            href = ml.group(2).strip().strip("<>")
            if href.startswith(("http://", "https://", "mailto:", "#")):
                continue
            path_part, _, anc = href.partition("#")
            path_part = unquote(path_part.strip())
            if path_part.lower().endswith((".md", ".markdown")):
                outlinks.append(
                    OutlinkRef(
                        raw_target=path_part,
                        anchor=anc.strip(),
                        display=label,
                        snippet=snippet,
                        kind="mdlink",
                    )
                )

    raw_related = fm.get("related_to")
    related_list: list[str] = []
    if isinstance(raw_related, list):
        related_list = [str(x).strip() for x in raw_related if str(x).strip()]
    elif isinstance(raw_related, str) and raw_related.strip():
        related_list = [x.strip() for x in raw_related.split(",") if x.strip()]

    for r_item in related_list:
        outlinks.append(
            OutlinkRef(
                raw_target=r_item,
                anchor="",
                display=r_item,
                snippet=f"related_to: {r_item}",
                kind="related",
            )
        )

    title = str(fm.get("title") or "").strip() or first_h1 or stem
    page_type = str(fm.get("type") or "").strip()
    if not page_type:
        top = Path(rel_path).parts[0] if Path(rel_path).parts else ""
        if top in ("entities", "concepts", "industries", "people", "topics", "research", "raw"):
            page_type = top

    raw_tags = fm.get("tags")
    tags: list[str] = []
    if isinstance(raw_tags, list):
        tags = [str(t).strip() for t in raw_tags if str(t).strip()]
    elif isinstance(raw_tags, str) and raw_tags.strip():
        tags = [t.strip() for t in raw_tags.split(",") if t.strip()]

    raw_sources = fm.get("sources")
    sources: list[str] = []
    if isinstance(raw_sources, list):
        sources = [str(s).strip() for s in raw_sources if str(s).strip()]
    elif isinstance(raw_sources, str) and raw_sources.strip():
        sources = [raw_sources.strip()]

    created = str(fm.get("created") or "").strip()
    updated = str(fm.get("updated") or fm.get("first_appeared") or "").strip()

    parts = Path(rel_path).parts
    is_archived = any(p == "_archive" for p in parts) or "归档" in stem
    is_raw = bool(parts and parts[0] == "raw")

    plain_text = re.sub(r"[#*_`>\[\]]+", " ", body)
    plain_text = re.sub(r"\s+", " ", plain_text).strip()

    return WikiPageRecord(
        rel_path=rel_path,
        stem=stem,
        title=title,
        page_type=page_type,
        tags=tags,
        created=created,
        updated=updated,
        sources=sources,
        related_to=related_list,
        frontmatter=fm,
        headings=headings,
        outlinks=outlinks,
        plain_text=plain_text,
        body_markdown=body,
        raw_markdown=raw_text,
        mtime_ns=stat_res.st_mtime_ns,
        size=stat_res.st_size,
        is_archived=is_archived,
        is_raw=is_raw,
    )


def _apply_host_path_aliases(s_norm: str) -> str:
    """Rewrite configured host path prefixes (AI_DESK_HOST_PATH_MAP='host=container;...') into container paths."""
    raw_map = os.environ.get("AI_DESK_HOST_PATH_MAP", "").strip()
    if not raw_map:
        return s_norm
    for pair in raw_map.split(";"):
        if "=" not in pair:
            continue
        src_p, dst_p = pair.split("=", 1)
        src_clean = src_p.strip().replace("\\", "/").rstrip("/")
        dst_clean = dst_p.strip().replace("\\", "/").rstrip("/")
        if not src_clean or not dst_clean:
            continue
        if s_norm == src_clean:
            return dst_clean
        if s_norm.startswith(src_clean + "/"):
            return dst_clean + s_norm[len(src_clean) :]
    return s_norm


def _relative_under_dir(raw_path: str, base_dir: Path, *, allow_workspace_alias: bool = False) -> str | None:
    s = unquote((raw_path or "").strip()).strip("<>")
    if s.lower().startswith("file://"):
        s = s[7:]
        if s.startswith("localhost/"):
            s = s[len("localhost"):]
    s_norm = _apply_host_path_aliases(s.replace("\\", "/"))
    base_res = base_dir.expanduser().resolve()

    if s_norm.startswith("~/") or s_norm.startswith("/"):
        try:
            cand_res = Path(s_norm).expanduser().resolve()
            if cand_res.is_relative_to(base_res):
                rel = cand_res.relative_to(base_res).as_posix()
                if rel and rel != ".":
                    return rel
        except OSError:
            pass

    if allow_workspace_alias:
        bname = base_res.name
        if bname:
            for prefix in (
                f"~/workspace/{bname}/",
                f"/Users/Shared/workspace/{bname}/",
                str(Path.home() / "workspace" / bname) + "/",
            ):
                if s_norm.startswith(prefix):
                    rel = s_norm[len(prefix):].lstrip("/")
                    if rel and ".." not in rel.split("/"):
                        return rel
    return None


def resolve_local_external_ref(
    raw_path: str,
    *,
    current_root: Path,
    ir_materials_dir: Path | None = None,
    other_wikis: list[tuple[str, str, Path]] | None = None,
) -> tuple[str, str, str] | None:
    """Classify a file:// or ~/workspace/ path as current wiki, ir-materials filing, or cross-wiki ref."""
    cleaned = unquote((raw_path or "").strip()).split("#", 1)[0].split("?", 1)[0].strip()
    if not cleaned:
        return None
    if not (cleaned.lower().startswith("file://") or cleaned.startswith("~/") or cleaned.startswith("/")):
        return None

    rel_cur = _relative_under_dir(cleaned, current_root, allow_workspace_alias=True)
    if rel_cur:
        ext = Path(rel_cur).suffix.lower()
        if ext in MD_EXTS:
            return ("current_md", "", rel_cur)
        if ext in ALLOWED_ASSET_EXTS:
            return ("current_asset", "", rel_cur)

    if ir_materials_dir is not None:
        rel_ir = _relative_under_dir(cleaned, ir_materials_dir, allow_workspace_alias=True)
        if rel_ir:
            return ("filing", "", rel_ir)

    for other_wid, _other_name, other_root in other_wikis or ():
        rel_other = _relative_under_dir(cleaned, other_root, allow_workspace_alias=True)
        if rel_other and Path(rel_other).suffix.lower() in MD_EXTS:
            return ("cross_wiki", other_wid, rel_other)

    return None


_BACKTICK_WS_PATH_RE = re.compile(r"`((?:~/workspace/|file:///)[^`\n]+)`")


def preprocess_markdown_for_client(
    snapshot: WikiIndexSnapshot,
    page: WikiPageRecord,
    *,
    ir_materials_dir: Path | None = None,
    other_wikis: list[tuple[str, str, Path]] | None = None,
) -> str:
    """Rewrite Obsidian wikilinks, embeds, external filing/cross-wiki refs, and local asset links."""
    wiki_id = snapshot.wiki_id
    body = _ensure_gfm_table_spacing(page.body_markdown)
    lines = body.splitlines()
    out_lines: list[str] = []
    in_fence = False
    fence_char = ""

    def _rewrite_backtick_external(line: str) -> str:
        def _repl(m: re.Match[str]) -> str:
            raw_p = m.group(1).strip()
            ref = resolve_local_external_ref(
                raw_p,
                current_root=snapshot.root_path,
                ir_materials_dir=ir_materials_dir,
                other_wikis=other_wikis,
            )
            if not ref:
                return m.group(0)
            kind, ref_wid, rel = ref
            base_name = Path(rel).name
            if kind == "filing":
                return f"[📄 {base_name}](#filing-open/{quote(rel, safe='/')})"
            if kind == "cross_wiki":
                disp = Path(rel).stem or base_name
                return f"[↗ {disp}](#cross-wiki/{quote(ref_wid)}/{quote(rel, safe='/')})"
            if kind == "current_md":
                resolved = snapshot.resolve_target(rel, page.rel_path)
                disp = Path(rel).stem or base_name
                if resolved:
                    return f"[{disp}](#wikilink/{quote(resolved, safe='/')})"
                return f"[{disp}](#wikilink-missing/{quote(rel, safe='/')})"
            if kind == "current_asset":
                asset_rel = snapshot.resolve_asset(rel, page.rel_path)
                if asset_rel:
                    asset_url = f"/api/wikis/{quote(wiki_id)}/asset?path={quote(asset_rel, safe='/')}"
                    if Path(asset_rel).suffix.lower() in HTML_ASSET_EXTS:
                        return f"[📊 {Path(asset_rel).stem}](#wiki-visual/{quote(asset_url, safe='')})"
                    return f"[{base_name}]({asset_url})"
            return m.group(0)

        return _BACKTICK_WS_PATH_RE.sub(_repl, line)

    def _rewrite_segment(seg: str) -> str:
        def _repl_embed(m: re.Match[str]) -> str:
            inner = m.group(1).strip()
            parts = re.split(r"\\\||\|", inner, maxsplit=1)
            raw_t = parts[0].strip()
            meta = parts[1].strip() if len(parts) > 1 else ""
            base_t, _, _anc = raw_t.partition("#")
            base_t = base_t.strip()
            ext = Path(base_t).suffix.lower()
            if ext in IMAGE_EXTS:
                asset_rel = snapshot.resolve_asset(base_t, page.rel_path)
                alt = Path(base_t).stem if (not meta or re.match(r"^\d+(x\d+)?$", meta)) else meta
                if asset_rel:
                    return f"![{alt}](/api/wikis/{quote(wiki_id)}/asset?path={quote(asset_rel, safe='/')})"
                return f"[🖼️ 未找到图片：{base_t}]"
            if ext in HTML_ASSET_EXTS:
                asset_rel = snapshot.resolve_asset(base_t, page.rel_path)
                display = meta or Path(base_t).stem or base_t.split("/")[-1]
                if asset_rel:
                    asset_url = f"/api/wikis/{quote(wiki_id)}/asset?path={quote(asset_rel, safe='/')}"
                    return f"[📊 {display}](#wiki-visual/{quote(asset_url, safe='')})"
                return f"[📊 未找到图表：{base_t}]"
            resolved = snapshot.resolve_target(base_t, page.rel_path)
            display = meta or base_t.split("/")[-1]
            if resolved:
                return f"[📄 {display}](#wikilink/{quote(resolved, safe='/')})"
            return f"[📄 {display}](#wikilink-missing/{quote(base_t, safe='/')})"

        def _repl_md_img(m: re.Match[str]) -> str:
            alt = m.group(1)
            raw_url = m.group(2).strip()
            if raw_url.startswith(("http://", "https://", "data:", "/api/")):
                return m.group(0)
            asset_rel = snapshot.resolve_asset(raw_url, page.rel_path)
            if asset_rel:
                return f"![{alt}](/api/wikis/{quote(wiki_id)}/asset?path={quote(asset_rel, safe='/')})"
            return m.group(0)

        def _repl_md_link(m: re.Match[str]) -> str:
            label = m.group(1)
            raw_url = m.group(2).strip().strip("<>")
            if raw_url.startswith(("http://", "https://", "mailto:", "#")):
                return m.group(0)
            if raw_url.startswith("/api/"):
                return m.group(0)
            path_part, _, anc = raw_url.partition("#")
            frag = f"#{quote(slugify_heading(anc))}" if anc.strip() else ""
            if raw_url.lower().startswith("file://") or path_part.startswith("~/"):
                ref = resolve_local_external_ref(
                    raw_url,
                    current_root=snapshot.root_path,
                    ir_materials_dir=ir_materials_dir,
                    other_wikis=other_wikis,
                )
                if ref:
                    kind, ref_wid, rel = ref
                    if kind == "filing":
                        return f"[📄 {label}](#filing-open/{quote(rel, safe='/')})"
                    if kind == "cross_wiki":
                        return f"[↗ {label}](#cross-wiki/{quote(ref_wid)}/{quote(rel, safe='/')}{frag})"
                    if kind == "current_md":
                        resolved = snapshot.resolve_target(rel, page.rel_path)
                        if resolved:
                            return f"[{label}](#wikilink/{quote(resolved, safe='/')}{frag})"
                        return f"[{label}](#wikilink-missing/{quote(rel, safe='/')}{frag})"
                    if kind == "current_asset":
                        asset_rel = snapshot.resolve_asset(rel, page.rel_path)
                        if asset_rel:
                            asset_url = f"/api/wikis/{quote(wiki_id)}/asset?path={quote(asset_rel, safe='/')}"
                            if Path(asset_rel).suffix.lower() in HTML_ASSET_EXTS:
                                return f"[{label}](#wiki-visual/{quote(asset_url, safe='')})"
                            return f"[{label}]({asset_url})"
                return m.group(0)

            path_clean = unquote(path_part.strip())
            ext = Path(path_clean).suffix.lower()
            if ext in HTML_ASSET_EXTS:
                asset_rel = snapshot.resolve_asset(path_clean, page.rel_path)
                if asset_rel:
                    asset_url = f"/api/wikis/{quote(wiki_id)}/asset?path={quote(asset_rel, safe='/')}"
                    return f"[{label}](#wiki-visual/{quote(asset_url, safe='')})"
                return m.group(0)
            if ext in (DATA_ASSET_EXTS | frozenset({".pdf"})):
                asset_rel = snapshot.resolve_asset(path_clean, page.rel_path)
                if asset_rel:
                    return f"[{label}](/api/wikis/{quote(wiki_id)}/asset?path={quote(asset_rel, safe='/')})"
                return m.group(0)
            if ext not in MD_EXTS:
                return m.group(0)
            resolved = snapshot.resolve_target(path_clean, page.rel_path)
            if resolved:
                return f"[{label}](#wikilink/{quote(resolved, safe='/')}{frag})"
            return f"[{label}](#wikilink-missing/{quote(path_clean, safe='/')}{frag})"

        def _repl_wikilink(m: re.Match[str]) -> str:
            inner = m.group(1).strip()
            parts = re.split(r"\\\||\|", inner, maxsplit=1)
            raw_t = parts[0].strip()
            alias = parts[1].strip() if len(parts) > 1 else ""
            base_t, _, anc = raw_t.partition("#")
            base_t = base_t.strip()
            anc = anc.strip()
            if not base_t and anc:
                display = alias or anc
                return f"[{display}](#{quote(slugify_heading(anc))})"
            if base_t.lower().startswith("filing:"):
                filing_rel = base_t[len("filing:"):].strip()
                base_name = Path(filing_rel).name
                display = alias or re.sub(r"\.(md|txt|pdf)$", "", base_name, flags=re.I) or filing_rel
                return f"[📄 {display}](#filing-open/{quote(filing_rel, safe='/')})"
            if base_t.lower().startswith("wiki:"):
                spec = base_t[len("wiki:"):].strip()
                if "/" in spec:
                    ref_wid, ref_rel = spec.split("/", 1)
                    ref_wid = ref_wid.strip()
                    ref_rel = ref_rel.strip()
                    if ref_wid and ref_rel:
                        base_name = Path(ref_rel).name
                        display = alias or re.sub(r"\.(md|markdown)$", "", base_name, flags=re.I) or ref_rel
                        frag = f"#{quote(slugify_heading(anc))}" if anc else ""
                        return f"[↗ {display}](#cross-wiki/{quote(ref_wid)}/{quote(ref_rel, safe='/')}{frag})"
            display = alias or base_t.split("/")[-1]
            resolved = snapshot.resolve_target(base_t, page.rel_path)
            frag = f"#{quote(slugify_heading(anc))}" if anc else ""
            if resolved:
                return f"[{display}](#wikilink/{quote(resolved, safe='/')}{frag})"
            return f"[{display}](#wikilink-missing/{quote(base_t, safe='/')}{frag})"

        seg = _EMBED_RE.sub(_repl_embed, seg)
        seg = _MD_IMG_RE.sub(_repl_md_img, seg)
        seg = _MD_LINK_RE.sub(_repl_md_link, seg)
        seg = _WIKILINK_RE.sub(_repl_wikilink, seg)
        return seg

    for line in lines:
        fm = _FENCE_RE.match(line)
        if fm:
            marker = fm.group(1)[0]
            if not in_fence:
                in_fence = True
                fence_char = marker
            elif marker == fence_char:
                in_fence = False
                fence_char = ""
            out_lines.append(line)
            continue
        if in_fence:
            out_lines.append(line)
            continue
        line_ext = _rewrite_backtick_external(line)
        out_lines.append(_transform_outside_inline_code(line_ext, _rewrite_segment))

    return "\n".join(out_lines)


def build_tree_nodes(snapshot: WikiIndexSnapshot) -> list[dict[str, Any]]:
    """Build a sorted hierarchical directory tree for the sidebar."""
    root_dir: dict[str, Any] = {"dirs": {}, "files": []}

    for rel_path, page in snapshot.pages.items():
        parts = Path(rel_path).parts
        cur = root_dir
        for d in parts[:-1]:
            if d not in cur["dirs"]:
                cur["dirs"][d] = {"dirs": {}, "files": []}
            cur = cur["dirs"][d]
        cur["files"].append(page)

    def _dir_sort_key(name: str, depth: int) -> tuple[int, str]:
        if depth == 0:
            prio = _DIR_PRIORITY.get(name, 15)
            return (prio, name.lower())
        if name == "_archive":
            return (90, name.lower())
        return (10, name.lower())

    def _file_sort_key(page: WikiPageRecord, depth: int) -> tuple[int, str]:
        fname = Path(page.rel_path).name
        if depth == 0 and fname in _ROOT_PIN_PRIORITY:
            return (_ROOT_PIN_PRIORITY[fname], fname.lower())
        if fname.lower() == "index.md":
            return (0, fname.lower())
        return (10, page.title.lower())

    def _emit(node: dict[str, Any], prefix: str, depth: int) -> tuple[list[dict[str, Any]], int]:
        children: list[dict[str, Any]] = []
        total_count = 0

        for dname in sorted(node["dirs"].keys(), key=lambda n: _dir_sort_key(n, depth)):
            sub_prefix = f"{prefix}/{dname}" if prefix else dname
            sub_children, sub_count = _emit(node["dirs"][dname], sub_prefix, depth + 1)
            if sub_count == 0:
                continue
            total_count += sub_count
            children.append(
                {
                    "kind": "dir",
                    "name": dname,
                    "path": sub_prefix,
                    "count": sub_count,
                    "collapsed_by_default": dname == "_archive" or dname == "raw",
                    "children": sub_children,
                }
            )

        for page in sorted(node["files"], key=lambda p: _file_sort_key(p, depth)):
            total_count += 1
            children.append(
                {
                    "kind": "file",
                    "name": Path(page.rel_path).name,
                    "title": page.title,
                    "path": page.rel_path,
                    "page_type": page.page_type,
                    "updated": page.updated,
                    "is_archived": page.is_archived,
                }
            )

        return children, total_count

    tree, _ = _emit(root_dir, "", 0)
    return tree


class WikiIndexManager:
    """Thread-safe incremental cache manager across all registered Wiki profiles."""

    def __init__(self, ttl_sec: float = 2.0) -> None:
        self._lock = threading.RLock()
        self._snapshots: dict[str, WikiIndexSnapshot] = {}
        self._ttl_sec = ttl_sec

    def invalidate(self, wiki_id: str) -> None:
        with self._lock:
            self._snapshots.pop(wiki_id, None)

    def get_snapshot(self, profile: dict[str, Any], *, force: bool = False) -> WikiIndexSnapshot:
        wiki_id = str(profile["id"])
        root = Path(str(profile["root_path"])).expanduser().resolve()
        if not root.is_dir():
            raise WikiPageNotFoundError(f"Wiki 目录不存在：{root}")
        include_top = tuple(profile.get("include_top") or [])

        with self._lock:
            snap = self._snapshots.get(wiki_id)
            now = time.monotonic()
            if (
                snap is not None
                and not force
                and snap.root_path == root
                and snap.include_top == include_top
                and (now - snap.last_checked_at) < self._ttl_sec
            ):
                return snap

            if snap is None or snap.root_path != root or snap.include_top != include_top:
                snap = WikiIndexSnapshot(wiki_id=wiki_id, root_path=root, include_top=include_top)

            changed = self._refresh_snapshot(snap)
            if changed or not snap.stem_index and snap.pages:
                self._rebuild_link_graph(snap)
            snap.last_checked_at = now
            self._snapshots[wiki_id] = snap
            return snap

    def _refresh_snapshot(self, snap: WikiIndexSnapshot) -> bool:
        root = snap.root_path
        include_set = set(snap.include_top)
        seen_md: set[str] = set()
        assets_by_name: dict[str, list[str]] = {}
        changed = False

        for dirpath, dirnames, filenames in os.walk(root):
            rel_dir = Path(dirpath).relative_to(root)
            # Prune ignored directories in place
            pruned_dirs: list[str] = []
            for d in dirnames:
                if d in IGNORED_DIRS or d.startswith("."):
                    continue
                if rel_dir == Path(".") and include_set and d not in include_set:
                    continue
                pruned_dirs.append(d)
            dirnames[:] = pruned_dirs

            for fname in filenames:
                if _is_ignored_filename(fname):
                    continue
                if rel_dir == Path(".") and include_set and fname not in include_set:
                    continue
                fpath = Path(dirpath) / fname
                rel = fpath.relative_to(root).as_posix()
                ext = fpath.suffix.lower()
                if ext in ALLOWED_ASSET_EXTS:
                    assets_by_name.setdefault(fname.lower(), []).append(rel)
                    continue
                if ext not in MD_EXTS:
                    continue
                try:
                    st = fpath.stat()
                except OSError:
                    continue
                seen_md.add(rel)
                existing = snap.pages.get(rel)
                if existing and existing.mtime_ns == st.st_mtime_ns and existing.size == st.st_size:
                    continue
                try:
                    snap.pages[rel] = _parse_page(rel, fpath, st)
                    changed = True
                except OSError:
                    continue

        removed = [k for k in snap.pages if k not in seen_md]
        if removed:
            for k in removed:
                snap.pages.pop(k, None)
            changed = True

        for k in assets_by_name:
            assets_by_name[k].sort()
        snap.assets_by_name = assets_by_name
        return changed

    @staticmethod
    def _rebuild_link_graph(snap: WikiIndexSnapshot) -> None:
        stem_index: dict[str, list[str]] = {}
        title_index: dict[str, list[str]] = {}
        lower_path_index: dict[str, str] = {}

        for rel_path, page in snap.pages.items():
            lower_path_index[rel_path.lower()] = rel_path
            stem_index.setdefault(page.stem.lower(), []).append(rel_path)
            if page.title:
                title_index.setdefault(page.title.lower(), []).append(rel_path)

        for k in stem_index:
            stem_index[k].sort(key=lambda p: (_page_priority(p), len(p), p))
        for k in title_index:
            title_index[k].sort(key=lambda p: (_page_priority(p), len(p), p))

        snap.stem_index = stem_index
        snap.title_index = title_index
        snap.lower_path_index = lower_path_index

        backlinks: dict[str, list[dict[str, Any]]] = {}
        resolved_outlinks: dict[str, list[dict[str, Any]]] = {}

        for src_rel, page in snap.pages.items():
            out_items: list[dict[str, Any]] = []
            seen_out_targets: set[str] = set()
            seen_back_pair: set[str] = set()

            for ref in page.outlinks:
                target_rel = snap.resolve_target(ref.raw_target, src_rel)
                target_title = snap.pages[target_rel].title if target_rel and target_rel in snap.pages else ref.display
                out_key = target_rel or f"missing:{ref.raw_target}"
                if out_key not in seen_out_targets:
                    seen_out_targets.add(out_key)
                    out_items.append(
                        {
                            "raw_target": ref.raw_target,
                            "resolved_path": target_rel,
                            "title": target_title,
                            "anchor": ref.anchor,
                            "kind": ref.kind,
                            "exists": target_rel is not None,
                        }
                    )
                if target_rel and target_rel != src_rel and target_rel not in seen_back_pair:
                    seen_back_pair.add(target_rel)
                    backlinks.setdefault(target_rel, []).append(
                        {
                            "source_path": src_rel,
                            "source_title": page.title,
                            "source_type": page.page_type,
                            "snippet": ref.snippet,
                            "is_archived": page.is_archived,
                            "is_raw": page.is_raw,
                        }
                    )

            resolved_outlinks[src_rel] = out_items

        for target_rel in backlinks:
            backlinks[target_rel].sort(
                key=lambda item: (
                    1 if item["is_archived"] else (2 if item["is_raw"] else 0),
                    item["source_path"],
                )
            )

        snap.resolved_outlinks = resolved_outlinks
        snap.backlinks = backlinks


_GENERIC_ENTITY_KEYS = frozenset(
    {"index", "readme", "schema", "agents", "log", "maintenance", "sources", "overview"}
)
_PAREN_SUFFIX_RE = re.compile(r"\s*[（(][^（）()]{1,40}[）)]\s*$")


def _normalize_match_key(raw: str) -> str:
    return re.sub(r"\s+", " ", (raw or "").strip()).lower()


def _extract_entity_match_keys(page: WikiPageRecord) -> set[str]:
    if page.is_archived or page.is_raw:
        return set()
    stem_l = _normalize_match_key(page.stem)
    if stem_l in _GENERIC_ENTITY_KEYS:
        return set()
    candidates: list[str] = [page.stem, page.title]
    fm = page.frontmatter if isinstance(page.frontmatter, dict) else {}
    for field_name in ("name", "english_name", "aliases"):
        val = fm.get(field_name)
        if isinstance(val, str) and val.strip():
            if field_name == "aliases":
                candidates.extend(x.strip() for x in re.split(r"[,，]", val) if x.strip())
            else:
                candidates.append(val.strip())
        elif isinstance(val, list):
            candidates.extend(str(x).strip() for x in val if str(x).strip())

    keys: set[str] = set()
    for raw in candidates:
        norm = _normalize_match_key(raw)
        if len(norm) >= 2 and norm not in _GENERIC_ENTITY_KEYS:
            keys.add(norm)
        stripped = _normalize_match_key(_PAREN_SUFFIX_RE.sub("", raw))
        if len(stripped) >= 2 and stripped not in _GENERIC_ENTITY_KEYS:
            keys.add(stripped)
    return keys


def _norm_rel_for_compare(rel: str) -> str:
    cleaned = unquote((rel or "").strip()).replace("\\", "/")
    if cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return re.sub(r"\.(md|markdown)$", "", cleaned, flags=re.I).lower()


def _is_research_path(rel_path: str) -> bool:
    norm = rel_path.replace("\\", "/").lower()
    return norm.startswith(("research/", "wiki/research/"))


def _same_entity_priority(rel_path: str) -> int:
    norm = rel_path.replace("\\", "/").lower()
    if norm.startswith(("entities/", "wiki/companies/", "companies/")):
        return 0
    if norm.startswith(("concepts/", "wiki/concepts/", "people/", "wiki/people/")):
        return 1
    return 2


def collect_cross_wiki_links(
    current_wiki_id: str,
    page: WikiPageRecord,
    *,
    linked_targets: list[tuple[dict[str, Any], WikiIndexSnapshot]],
    all_other_targets: list[tuple[dict[str, Any], WikiIndexSnapshot]],
    max_total: int = 12,
) -> list[dict[str, Any]]:
    """Collect explicit cross-wiki backlinks, exact same-entity matches, and related research."""
    results: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    target_norm = _norm_rel_for_compare(page.rel_path)

    def _add(item: dict[str, Any]) -> None:
        if len(results) >= max_total:
            return
        k = (item["wiki_id"], item["rel_path"])
        if k in seen:
            return
        seen.add(k)
        results.append(item)

    # 1. Explicit cross-wiki backlinks across all mounted other wikis
    for other_prof, other_snap in all_other_targets:
        other_wid = str(other_prof["id"])
        other_wname = str(other_prof.get("name") or other_wid)
        for src_rel, src_page in other_snap.pages.items():
            if src_page.is_archived:
                continue
            for ref in src_page.outlinks:
                raw_t = (ref.raw_target or "").strip()
                if not raw_t.lower().startswith("wiki:"):
                    continue
                spec = raw_t[len("wiki:") :].strip()
                ref_wid, sep, ref_rel = spec.partition("/")
                if not sep or ref_wid.strip() != current_wiki_id:
                    continue
                if _norm_rel_for_compare(ref_rel) == target_norm:
                    _add(
                        {
                            "wiki_id": other_wid,
                            "wiki_name": other_wname,
                            "rel_path": src_rel,
                            "title": src_page.title,
                            "page_type": src_page.page_type,
                            "match_kind": "explicit_backlink",
                            "snippet": (ref.snippet or src_page.plain_text)[:160],
                        }
                    )
                    break

    # 2. Exact same-entity matches strictly within linked reference wikis
    keys = _extract_entity_match_keys(page)
    matched_entities_by_wiki: list[tuple[dict[str, Any], WikiIndexSnapshot, list[str]]] = []
    if keys:
        for ref_prof, ref_snap in linked_targets:
            ref_wid = str(ref_prof["id"])
            ref_wname = str(ref_prof.get("name") or ref_wid)
            matches: list[tuple[int, str, WikiPageRecord]] = []
            for r_rel, r_page in ref_snap.pages.items():
                if r_page.is_archived or r_page.is_raw:
                    continue
                if _extract_entity_match_keys(r_page) & keys:
                    matches.append((_same_entity_priority(r_rel), r_rel, r_page))
            matches.sort(key=lambda item: (item[0], item[1]))
            matched_rels: list[str] = []
            for _, r_rel, r_page in matches:
                matched_rels.append(r_rel)
                _add(
                    {
                        "wiki_id": ref_wid,
                        "wiki_name": ref_wname,
                        "rel_path": r_rel,
                        "title": r_page.title,
                        "page_type": r_page.page_type,
                        "match_kind": "same_entity",
                        "snippet": r_page.plain_text[:160],
                    }
                )
            if matched_rels:
                matched_entities_by_wiki.append((ref_prof, ref_snap, matched_rels))

    # 3. Related research pages citing those matched entities inside linked reference wikis
    for ref_prof, ref_snap, matched_rels in matched_entities_by_wiki:
        ref_wid = str(ref_prof["id"])
        ref_wname = str(ref_prof.get("name") or ref_wid)
        added_for_ref = 0
        for ent_rel in matched_rels:
            for bl in ref_snap.backlinks.get(ent_rel, []):
                if added_for_ref >= 3 or len(results) >= max_total:
                    break
                if bl.get("is_archived") or bl.get("is_raw"):
                    continue
                bl_rel = str(bl.get("source_path") or "")
                if not bl_rel or not _is_research_path(bl_rel):
                    continue
                if (ref_wid, bl_rel) in seen:
                    continue
                bl_page = ref_snap.pages.get(bl_rel)
                _add(
                    {
                        "wiki_id": ref_wid,
                        "wiki_name": ref_wname,
                        "rel_path": bl_rel,
                        "title": str(bl.get("source_title") or (bl_page.title if bl_page else bl_rel)),
                        "page_type": str(bl.get("source_type") or (bl_page.page_type if bl_page else "")),
                        "match_kind": "related_research",
                        "snippet": str(bl.get("snippet") or (bl_page.plain_text if bl_page else ""))[:160],
                    }
                )
                added_for_ref += 1

    return results
