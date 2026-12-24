"""Editorial Markdown renderer and HTML visible-text extractor for Inbox documents (compatible with ask-ai-inline)."""

from __future__ import annotations

import datetime
import html as html_lib
import re
from html.parser import HTMLParser

import markdown

EDITORIAL_CSS = """
:root {
  --paper-bg: #f6f4ef;
  --sheet-bg: #ffffff;
  --ink: #1b1f24;
  --ink-sub: #5c6470;
  --ink-faint: #8c949e;
  --hairline: #e7e1d7;
  --accent: #184a80;
  --accent-soft: #f2f6fb;
  --quote-border: #2b649f;
  --table-head: #f4f1ea;
  --table-stripe: #faf8f4;
  --code-bg: #f3efe8;
  --sans: "PingFang SC", "Hiragino Sans GB", "Noto Sans SC", -apple-system, BlinkMacSystemFont, "Helvetica Neue", sans-serif;
  --mono: ui-monospace, "SF Mono", Menlo, Monaco, Consolas, monospace;
}
*, *::before, *::after { box-sizing: border-box; }
html, body {
  margin: 0; padding: 0;
  background: var(--paper-bg); color: var(--ink);
  font-family: var(--sans); font-size: 16px; line-height: 1.82;
  -webkit-font-smoothing: antialiased;
}
.doc-shell { padding: 28px 18px 64px; }
.article-sheet {
  max-width: 820px; margin: 0 auto;
  background: var(--sheet-bg); border: 1px solid var(--hairline);
  border-radius: 14px; padding: 40px 46px 48px;
  box-shadow: 0 12px 36px rgba(24, 30, 38, 0.05);
}
.doc-masthead { padding-bottom: 20px; margin-bottom: 24px; border-bottom: 1px solid var(--hairline); }
.doc-kicker {
  display: inline-flex; align-items: center; gap: 6px;
  font-size: 11.5px; font-weight: 700; letter-spacing: 0.06em;
  color: var(--accent); background: var(--accent-soft);
  padding: 3px 10px; border-radius: 999px; margin-bottom: 12px;
}
.doc-masthead h1 { margin: 0; font-size: clamp(22px, 3vw, 29px); line-height: 1.32; font-weight: 700; color: #111418; }
.doc-subtitle { margin: 8px 0 0; font-size: 15px; line-height: 1.55; color: var(--ink-sub); }
.doc-meta-strip { margin-top: 12px; display: flex; flex-wrap: wrap; gap: 8px 18px; font-size: 12.5px; color: var(--ink-sub); }
.doc-meta-strip span b { font-weight: 600; color: var(--ink); }
.doc-toc { margin: 0 0 26px; padding: 12px 16px; border: 1px solid var(--hairline); border-radius: 10px; background: #fbfaf7; }
.doc-toc summary { cursor: pointer; font-size: 13px; font-weight: 700; color: var(--ink-sub); }
.doc-toc ol { margin: 10px 0 2px; padding-left: 18px; display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 5px 18px; font-size: 13px; }
.doc-toc a { color: var(--accent); text-decoration: none; }
.article-body > :first-child { margin-top: 0; }
.article-body h2 { margin: 34px 0 12px; padding-bottom: 7px; border-bottom: 1px solid var(--hairline); font-size: 20px; line-height: 1.4; font-weight: 700; color: #13171d; }
.article-body h3 { margin: 24px 0 10px; font-size: 16.5px; line-height: 1.45; font-weight: 700; color: #1e242c; }
.article-body p { margin: 0 0 14px; }
.article-body ul, .article-body ol { margin: 8px 0 16px; padding-left: 24px; }
.article-body blockquote { margin: 16px 0; padding: 12px 16px; border-left: 3.5px solid var(--quote-border); background: var(--accent-soft); border-radius: 0 9px 9px 0; color: #26313f; font-size: 15px; }
.article-body pre { margin: 16px 0; padding: 14px 16px; border-radius: 10px; background: var(--code-bg); border: 1px solid var(--hairline); overflow-x: auto; font-family: var(--mono); font-size: 13px; }
.article-body code { font-family: var(--mono); font-size: 0.87em; background: var(--code-bg); padding: 2px 5px; border-radius: 4px; }
.article-body pre code { background: none; padding: 0; }
.table-scroll { margin: 16px 0; overflow-x: auto; border: 1px solid var(--hairline); border-radius: 10px; background: var(--sheet-bg); }
.article-body table { width: 100%; border-collapse: collapse; font-size: 13.5px; line-height: 1.55; font-variant-numeric: tabular-nums; }
.article-body th, .article-body td { padding: 9px 12px; border-bottom: 1px solid var(--hairline); text-align: left; vertical-align: top; }
.article-body th { background: var(--table-head); font-weight: 700; white-space: nowrap; }
.article-body tbody tr:nth-child(even) td { background: var(--table-stripe); }
.figure-card { margin: 20px 0; padding: 12px; border: 1px solid var(--hairline); border-radius: 10px; background: #fcfbf8; text-align: center; }
.figure-card img, .article-body img { max-width: 100%; height: auto; border-radius: 6px; }
.doc-footer { margin-top: 34px; padding-top: 14px; border-top: 1px solid var(--hairline); font-size: 12px; color: var(--ink-faint); display: flex; justify-content: space-between; }
@media (max-width: 680px) {
  .doc-shell { padding: 0; }
  .article-sheet { border: none; border-radius: 0; padding: 22px 16px 40px; box-shadow: none; }
}
"""

_FRONTMATTER_RE = re.compile(r"^---\n(.*?)\n---\n?", re.S)
_LEADING_H1_RE = re.compile(r"^[ \t]*#[ \t]+(.+?)[ \t]*#*[ \t]*(?:\n|$)")
_ATX_H1_H3_RE = re.compile(r"^[ \t]*#{1,3}[ \t]+(.+?)[ \t]*#*[ \t]*$")
_FENCE_RE = re.compile(r"^[ \t]*(`{3,}|~{3,})")
_HR_ONLY_RE = re.compile(r"^[ \t]*(?:[-_*—─━═][ \t]*){3,}$")
_BARE_URL_ONLY_RE = re.compile(r"^[ \t]*<?https?://\S+>?[ \t]*$", re.I)
_IMAGE_ONLY_RE = re.compile(r"^[ \t]*!\[[^\]]*\]\([^)]+\)[ \t]*$")
_LEADING_TITLE_PREFIX_RE = re.compile(r"^(?:TITLE|title|标题|报告名称|报告标题)\s*[:：]\s*")
_LEADING_MARKER_RE = re.compile(
    r"^(?:>{1,3}\s*|[-*+•●▪▸▹►◆◇○◦‣⁃∙·⚬]\s+|\d+[.、)）]\s+)"
)
_READABLE_CHAR_RE = re.compile(r"[A-Za-z0-9\u4e00-\u9fff]")
_SENTENCE_SPLIT_RE = re.compile(r"[。！？!?]")
_CLAUSE_SPLIT_RE = re.compile(r"[，,；;：:]")
PLACEHOLDER_TITLES = frozenset(
    {
        "未命名报告",
        "未命名文档",
        "无标题",
        "未命名",
        "untitled",
        "untitled document",
        "untitled report",
    }
)
_HTML_SIGNATURES = re.compile(
    r"^\s*(?:<!DOCTYPE\s+html|<html\b|<head\b|<body\b|<article\b|<main\b|<section\b|<div\b|<table\b|<style\b|<script\b)",
    re.I,
)


def is_placeholder_title(title: str | None) -> bool:
    cleaned = re.sub(r"\s+", " ", (title or "")).strip().lower()
    return not cleaned or cleaned in PLACEHOLDER_TITLES


def sanitize_generated_title(raw_title: str) -> str:
    t = (raw_title or "").replace("\r", " ").replace("\n", " ").strip()
    if not t:
        return ""
    t = _LEADING_TITLE_PREFIX_RE.sub("", t).strip()
    # Strip surrounding paired markdown bold/quotes while preserving 《...》 entities
    for _ in range(3):
        if len(t) >= 4 and t.startswith("**") and t.endswith("**"):
            t = t[2:-2].strip()
        elif len(t) >= 2 and t[0] == t[-1] and t[0] in ("`", '"', "'", "“", "”"):
            t = t[1:-1].strip()
        elif len(t) >= 2 and t[0] == "“" and t[-1] == "”":
            t = t[1:-1].strip()
        elif len(t) >= 2 and t[0] == "‘" and t[-1] == "’":
            t = t[1:-1].strip()
        else:
            break
    t = t.replace("/", "·").replace("\\", "·")
    t = re.sub(r"\s+", " ", t).strip()
    t = t.rstrip("。；;，,、")
    t = t.strip()
    if len(t) > 80:
        t = t[:79].rstrip("，,；;：:·- ") + "…"
    if len(t) < 2 or is_placeholder_title(t) or not _READABLE_CHAR_RE.search(t):
        return ""
    return t


def _strip_inline_md_for_title(line: str) -> str:
    s = line.strip()
    s = _LEADING_MARKER_RE.sub("", s)
    s = re.sub(r"!\[([^\]]*)\]\([^)]+\)", r"\1", s)
    s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)
    s = re.sub(r"`([^`]+)`", r"\1", s)
    s = re.sub(r"\*\*([^*]+)\*\*", r"\1", s)
    s = re.sub(r"__([^_]+)__", r"\1", s)
    s = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"\1", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _clip_heuristic_title(text: str) -> str:
    cleaned = _strip_inline_md_for_title(text)
    if not _READABLE_CHAR_RE.search(cleaned):
        return ""
    if len(cleaned) <= 48:
        cand = cleaned.rstrip("。！？!?；;，,：:、")
        return sanitize_generated_title(cand) if len(cand) >= 2 else ""

    # Prefer a natural sentence boundary within 16..48 chars
    sent_match = _SENTENCE_SPLIT_RE.search(cleaned)
    if sent_match and 16 <= sent_match.start() <= 48:
        cand = cleaned[: sent_match.start()].strip()
        res = sanitize_generated_title(cand)
        if res:
            return res

    # Otherwise try a clause boundary in 16..48 chars
    best_clause = ""
    for cm in _CLAUSE_SPLIT_RE.finditer(cleaned):
        if cm.start() > 48:
            break
        if cm.start() >= 16:
            best_clause = cleaned[: cm.start()].strip()
    if best_clause:
        res = sanitize_generated_title(best_clause)
        if res:
            return res

    clipped = cleaned[:47].rstrip("，,；;：:·- ") + "…"
    return sanitize_generated_title(clipped)


def infer_title_heuristic(md_text: str) -> str:
    normalized = (md_text or "").lstrip("\ufeff").replace("\r\n", "\n")
    meta, body_md = _extract_frontmatter(normalized)
    fm_title = sanitize_generated_title(meta.get("title", ""))
    if fm_title:
        return fm_title

    stripped_body = body_md.lstrip("\n")
    h1_match = _LEADING_H1_RE.match(stripped_body)
    if h1_match:
        h1_title = sanitize_generated_title(h1_match.group(1))
        if h1_title:
            return h1_title

    lines = stripped_body.split("\n")
    in_fence = False
    fence_char = ""
    non_empty_seen: list[str] = []
    for raw_ln in lines:
        s = raw_ln.strip()
        if not s:
            continue
        fm = _FENCE_RE.match(raw_ln)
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
        if (
            _HR_ONLY_RE.match(s)
            or _BARE_URL_ONLY_RE.match(s)
            or _IMAGE_ONLY_RE.match(s)
            or s.startswith("<!--")
        ):
            continue
        non_empty_seen.append(raw_ln)
        if len(non_empty_seen) >= 12:
            break

    for ln in non_empty_seen:
        hm = _ATX_H1_H3_RE.match(ln)
        if hm:
            cand = sanitize_generated_title(_strip_inline_md_for_title(hm.group(1)))
            if cand:
                return cand

    for ln in non_empty_seen:
        cand = _clip_heuristic_title(ln)
        if cand:
            return cand

    return "未命名报告"


def detect_format(content: str, requested_format: str = "auto") -> str:
    fmt = (requested_format or "auto").strip().lower()
    if fmt == "md":
        fmt = "markdown"
    elif fmt == "htm":
        fmt = "html"
    if fmt in {"html", "markdown"}:
        return fmt
    if fmt != "auto":
        raise ValueError(f"Unsupported document format: {requested_format!r}")

    sample = (content or "").lstrip("\ufeff").lstrip()
    if _HTML_SIGNATURES.match(sample):
        return "html"
    if "</html>" in sample.lower() or "<body" in sample.lower():
        return "html"
    return "markdown"


def _is_pipe_row(line: str) -> bool:
    s = line.strip()
    return bool(s) and "|" in s and (s.startswith("|") or not s.startswith((">", "#", "-", "*", "+")))


def fix_table_blank_lines(md_text: str) -> str:
    lines = md_text.replace("\r\n", "\n").split("\n")
    out: list[str] = []
    in_fence = False
    fence_char = ""
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.lstrip()
        fence_match = re.match(r"^(`{3,}|~{3,})", stripped)
        if fence_match:
            marker = fence_match.group(1)[0]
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
        if (
            i > 0
            and "|" in line
            and not stripped.startswith("|")
            and i + 1 < len(lines)
            and re.match(r"^\s*\|?[\s:-]+\|[\s|:-]*$", lines[i + 1])
        ):
            if out and out[-1].strip():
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


def _extract_frontmatter(raw: str) -> tuple[dict[str, str], str]:
    meta: dict[str, str] = {}
    match = _FRONTMATTER_RE.match(raw)
    if not match:
        return meta, raw
    for line in match.group(1).split("\n"):
        mm = re.match(r"^([A-Za-z_][\w-]*):\s*(.+)$", line.strip())
        if mm:
            meta[mm.group(1).strip()] = mm.group(2).strip().strip("\"'")
    return meta, raw[match.end() :]


def _build_toc_and_anchors(body_html: str) -> str:
    headings: list[tuple[str, str]] = []
    counter = 0

    def _add_anchor(match: re.Match[str]) -> str:
        nonlocal counter
        counter += 1
        sec_id = f"sec-{counter}"
        inner = match.group(1)
        plain = html_lib.unescape(re.sub(r"<[^>]+>", "", inner)).strip()
        headings.append((sec_id, plain))
        return f'<h2 id="{sec_id}">{inner}</h2>'

    anchored = re.sub(r"<h2(?:\s+[^>]*)?>(.*?)</h2>", _add_anchor, body_html, flags=re.S)
    if len(headings) < 3:
        return anchored
    items = "".join(
        f'<li><a href="#{sec_id}">{html_lib.escape(label)}</a></li>'
        for sec_id, label in headings
    )
    toc_html = f'<details class="doc-toc" open><summary>目录索引（{len(headings)} 节）</summary><ol>{items}</ol></details>'
    return f"{toc_html}\n{anchored}"


def _wrap_tables_and_figures(body_html: str) -> str:
    wrapped = re.sub(
        r"(<table\b.*?</table>)",
        r'<div class="table-scroll">\1</div>',
        body_html,
        flags=re.S,
    )

    def _fig_repl(match: re.Match[str]) -> str:
        img_tag = match.group(1)
        alt_match = re.search(r'alt="([^"]*)"', img_tag)
        alt_text = alt_match.group(1).strip() if alt_match else ""
        caption = f"<figcaption>{alt_text}</figcaption>" if alt_text else ""
        return f'<figure class="figure-card">{img_tag}{caption}</figure>'

    return re.sub(r"<p>\s*(<img\b[^>]+>)\s*</p>", _fig_repl, wrapped, flags=re.S)


def render_markdown_text(md_text: str, *, title: str | None = None) -> tuple[str, str]:
    normalized = (md_text or "").lstrip("\ufeff").replace("\r\n", "\n")
    meta, body_md = _extract_frontmatter(normalized)

    stripped_body = body_md.lstrip("\n")
    h1_match = _LEADING_H1_RE.match(stripped_body)
    resolved_title = (
        (title or "").strip()
        or meta.get("title")
        or (h1_match.group(1).strip() if h1_match else "")
        or infer_title_heuristic(body_md)
        or "未命名报告"
    )
    heading_text = (h1_match.group(1).strip() if h1_match else "") or resolved_title

    if h1_match:
        body_md = stripped_body[h1_match.end() :].lstrip("\n")

    body_md = fix_table_blank_lines(body_md)
    body_html = markdown.markdown(
        body_md,
        extensions=["tables", "fenced_code", "sane_lists"],
        output_format="html5",
    )
    body_html = _build_toc_and_anchors(body_html)
    body_html = _wrap_tables_and_figures(body_html)

    kicker_parts = ["伴读文稿"]
    if meta.get("framework"):
        kicker_parts.append(meta["framework"])
    if meta.get("company"):
        kicker_parts.append(meta["company"])
    kicker = " · ".join(kicker_parts)

    subtitle_val = (meta.get("subtitle") or "").strip()
    subtitle_html = f'<p class="doc-subtitle">{html_lib.escape(subtitle_val)}</p>' if subtitle_val else ""

    meta_items: list[str] = []
    for label, key in [
        ("时点", "as_of"),
        ("日期", "date"),
        ("更新", "updated"),
        ("数据截至", "data_through"),
        ("作者", "author"),
    ]:
        val = meta.get(key)
        if val:
            meta_items.append(f"<span>{label} <b>{html_lib.escape(val)}</b></span>")
    meta_html = f'<div class="doc-meta-strip">{"".join(meta_items)}</div>' if meta_items else ""

    masthead = (
        '<header class="doc-masthead">'
        f'<div class="doc-kicker">{html_lib.escape(kicker)}</div>'
        f"<h1>{html_lib.escape(heading_text)}</h1>"
        f"{subtitle_html}"
        f"{meta_html}"
        "</header>"
    )

    rendered = (
        "<!DOCTYPE html>\n"
        '<html lang="zh-CN">\n<head>\n'
        '  <meta charset="UTF-8">\n'
        '  <meta name="viewport" content="width=device-width, initial-scale=1.0">\n'
        '  <meta name="referrer" content="no-referrer">\n'
        f"  <title>{html_lib.escape(resolved_title)}</title>\n"
        f"  <style>{EDITORIAL_CSS}</style>\n"
        "</head>\n<body>\n"
        '  <div class="doc-shell">\n'
        '    <article class="article-sheet">\n'
        f"      {masthead}\n"
        f'      <div class="article-body">\n{body_html}\n      </div>\n'
        f'      <footer class="doc-footer"><span>AI Desk · AI 案头收件箱</span><span>{datetime.datetime.now():%Y-%m-%d %H:%M}</span></footer>\n'
        "    </article>\n"
        "  </div>\n"
        "</body>\n</html>\n"
    )
    return rendered, resolved_title


def infer_title_from_html(html_text: str, fallback: str = "未命名文档") -> str:
    raw = html_text or ""
    for pattern in (r"<title[^>]*>(.*?)</title>", r"<h1[^>]*>(.*?)</h1>"):
        match = re.search(pattern, raw, flags=re.I | re.S)
        if match:
            cleaned = html_lib.unescape(re.sub(r"<[^>]+>", " ", match.group(1)))
            cleaned = re.sub(r"\s+", " ", cleaned).strip()
            if cleaned:
                return cleaned[:160]
    return fallback


class _VisibleTextExtractor(HTMLParser):
    _SKIP_TAGS = {"script", "style", "svg", "noscript", "template"}
    _BLOCK_TAGS = {
        "p",
        "div",
        "section",
        "article",
        "header",
        "footer",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "li",
        "tr",
        "blockquote",
        "pre",
        "br",
    }

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        t = tag.lower()
        if t in self._SKIP_TAGS:
            self._skip_depth += 1
        elif self._skip_depth == 0:
            if t in ("td", "th"):
                self._chunks.append("\t")
            elif t in self._BLOCK_TAGS:
                self._chunks.append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in self._SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
        elif self._skip_depth == 0 and t in self._BLOCK_TAGS:
            self._chunks.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0 and data:
            self._chunks.append(data)

    def get_text(self) -> str:
        joined = "".join(self._chunks).replace("\r\n", "\n")
        lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in joined.split("\n")]
        cleaned_lines: list[str] = []
        blank_run = 0
        for ln in lines:
            if not ln:
                blank_run += 1
                if blank_run == 1 and cleaned_lines:
                    cleaned_lines.append("")
            else:
                blank_run = 0
                cleaned_lines.append(ln)
        return "\n".join(cleaned_lines).strip()


def extract_text_from_html(html_text: str) -> str:
    parser = _VisibleTextExtractor()
    parser.feed(html_text or "")
    parser.close()
    return parser.get_text()
