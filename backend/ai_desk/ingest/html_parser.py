"""Multi-page HTML tab/panel extractor and planner for inbox ingestion."""

from __future__ import annotations

import re
from datetime import date
from html.parser import HTMLParser
from typing import Any

from ..writeback import _sanitize_filename

_HTML_SKIP_DEFAULT_KEYWORDS = (
    "index",
    "nav",
    "toc",
    "overview",
    "summary",
    "filings",
    "transcript",
    "raw",
    "appendix",
    "log",
    "审阅总台",
    "总览",
    "目录",
    "财报原文",
    "电话会议",
    "逐字稿",
    "原始",
    "附录",
    "日志",
)
_HTML_IGNORE_TAGS = frozenset({"script", "style", "svg", "noscript", "nav", "template"})
_HTML_BLOCK_TAGS = frozenset({"p", "div", "section", "article", "blockquote", "tr", "table", "ul", "ol"})
_HTML_HEADING_TAGS = {"h1": "#", "h2": "##", "h3": "###", "h4": "####"}


class _MultiPageHTMLParser(HTMLParser):
    """Lightweight stdlib parser extracting tab/panel or data-page sections as Markdown."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tabs: list[dict[str, str]] = []
        self._tab_stack: list[dict[str, Any]] = []
        self.panels: list[dict[str, Any]] = []
        self._panel_stack: list[dict[str, Any]] = []
        self._ignore_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        ad = {k.lower(): (v or "").strip() for k, v in attrs if k}

        # Track tab buttons (data-tab or role="tab") before ignoring <nav>
        if t in ("button", "a") and (ad.get("data-tab") or ad.get("role") == "tab"):
            tab_key = ad.get("data-tab") or ad.get("aria-controls") or ad.get("id") or ""
            if tab_key and "data-tab-jump" not in ad:
                self._tab_stack.append(
                    {
                        "tab_id": tab_key,
                        "aria_controls": ad.get("aria-controls", ""),
                        "depth": 1,
                        "text": [],
                    }
                )
        elif self._tab_stack:
            self._tab_stack[-1]["depth"] += 1

        # Track panel containers (data-panel / role="tabpanel" / data-page)
        panel_key = ad.get("data-panel") or ad.get("data-page") or ""
        panel_dom_id = ad.get("id", "")
        is_panel = bool(panel_key) or ad.get("role") == "tabpanel"
        if is_panel and not self._panel_stack:
            self._panel_stack.append(
                {
                    "tag": t,
                    "depth": 1,
                    "panel_id": panel_key or panel_dom_id,
                    "dom_id": panel_dom_id,
                    "label_hint": ad.get("data-title") or ad.get("aria-label") or "",
                    "chunks": [],
                    "first_h1": "",
                    "in_h1": False,
                    "h1_buf": [],
                }
            )
            return

        if self._panel_stack:
            top = self._panel_stack[-1]
            top["depth"] += 1
            if t in _HTML_IGNORE_TAGS:
                self._ignore_depth += 1
                return
            if self._ignore_depth > 0:
                return
            if t in _HTML_HEADING_TAGS:
                top["chunks"].append(f"\n\n{_HTML_HEADING_TAGS[t]} ")
                if t == "h1" and not top["first_h1"]:
                    top["in_h1"] = True
                    top["h1_buf"] = []
            elif t == "li":
                top["chunks"].append("\n- ")
            elif t == "br":
                top["chunks"].append("\n")
            elif t in ("td", "th"):
                top["chunks"].append(" | ")
            elif t in _HTML_BLOCK_TAGS:
                top["chunks"].append("\n\n" if t in ("p", "blockquote", "table", "ul", "ol") else "\n")
        elif t in _HTML_IGNORE_TAGS:
            self._ignore_depth += 1

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if self._tab_stack:
            top_tab = self._tab_stack[-1]
            top_tab["depth"] -= 1
            if top_tab["depth"] <= 0:
                self._tab_stack.pop()
                lbl = re.sub(r"\s+", " ", "".join(top_tab["text"])).strip()
                if top_tab["tab_id"]:
                    self.tabs.append(
                        {
                            "tab_id": top_tab["tab_id"],
                            "aria_controls": top_tab["aria_controls"],
                            "label": lbl,
                        }
                    )

        if self._panel_stack:
            top = self._panel_stack[-1]
            if self._ignore_depth > 0 and t in _HTML_IGNORE_TAGS:
                self._ignore_depth -= 1
            elif self._ignore_depth == 0:
                if t == "h1" and top["in_h1"]:
                    top["in_h1"] = False
                    top["first_h1"] = re.sub(r"\s+", " ", "".join(top["h1_buf"])).strip()
                if t in _HTML_HEADING_TAGS:
                    top["chunks"].append("\n\n")
                elif t == "li":
                    top["chunks"].append("\n")
                elif t in _HTML_BLOCK_TAGS:
                    top["chunks"].append("\n\n" if t in ("p", "blockquote", "table") else "\n")
            top["depth"] -= 1
            if top["depth"] <= 0:
                self._panel_stack.pop()
                raw_md = "".join(top["chunks"])
                cleaned_lines = [ln.rstrip() for ln in raw_md.splitlines()]
                md = "\n".join(cleaned_lines)
                md = re.sub(r"\n{3,}", "\n\n", md).strip()
                self.panels.append(
                    {
                        "panel_id": top["panel_id"],
                        "dom_id": top["dom_id"],
                        "label_hint": top["label_hint"] or top["first_h1"],
                        "markdown": md,
                    }
                )
        elif self._ignore_depth > 0 and t in _HTML_IGNORE_TAGS:
            self._ignore_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._tab_stack:
            self._tab_stack[-1]["text"].append(data)
        if self._panel_stack and self._ignore_depth == 0:
            txt = re.sub(r"[ \t\r\n]+", " ", data)
            if txt.strip():
                top = self._panel_stack[-1]
                top["chunks"].append(txt)
                if top["in_h1"]:
                    top["h1_buf"].append(data)


def should_default_select_html_page(page_id: str, label: str) -> bool:
    hay = f"{page_id} {label}".lower()
    return not any(kw in hay for kw in _HTML_SKIP_DEFAULT_KEYWORDS)


def extract_html_pages(html_text: str) -> list[dict[str, Any]]:
    if not html_text or "<" not in html_text:
        return []
    parser = _MultiPageHTMLParser()
    try:
        parser.feed(html_text)
        parser.close()
    except Exception:
        return []

    if len(parser.panels) < 2:
        return []

    panel_by_id: dict[str, dict[str, Any]] = {}
    panel_by_dom: dict[str, dict[str, Any]] = {}
    for p in parser.panels:
        if p["panel_id"]:
            panel_by_id.setdefault(p["panel_id"], p)
        if p["dom_id"]:
            panel_by_dom.setdefault(p["dom_id"], p)

    ordered: list[dict[str, Any]] = []
    seen_panel_ids: set[int] = set()

    for tab in parser.tabs:
        matched = panel_by_id.get(tab["tab_id"]) or (
            panel_by_dom.get(tab["aria_controls"]) if tab["aria_controls"] else None
        )
        if matched is None or id(matched) in seen_panel_ids:
            continue
        seen_panel_ids.add(id(matched))
        md = matched["markdown"]
        if not md:
            continue
        page_id = tab["tab_id"]
        label = tab["label"] or matched["label_hint"] or page_id
        ordered.append(
            {
                "id": page_id,
                "label": label,
                "markdown": md,
                "char_count": len(md),
                "default_selected": should_default_select_html_page(page_id, label),
            }
        )

    for idx, p in enumerate(parser.panels):
        if id(p) in seen_panel_ids:
            continue
        md = p["markdown"]
        if not md:
            continue
        page_id = p["panel_id"] or p["dom_id"] or f"page-{idx + 1}"
        label = p["label_hint"] or page_id
        ordered.append(
            {
                "id": page_id,
                "label": label,
                "markdown": md,
                "char_count": len(md),
                "default_selected": should_default_select_html_page(page_id, label),
            }
        )

    if len(ordered) < 2:
        return []
    if not any(pg["default_selected"] for pg in ordered):
        ordered[0]["default_selected"] = True
    return ordered


def plan_html_multipage_auto(
    doc: dict[str, Any],
    wiki: dict[str, Any],
    adapter: str,
    html_pages: list[dict[str, Any]],
) -> dict[str, Any]:
    doc_title = _sanitize_filename(str(doc.get("title") or "多页HTML"))
    today_iso = date.today().isoformat()
    items_out: list[dict[str, Any]] = []
    to_write: list[dict[str, Any]] = []
    skipped_items: list[dict[str, str]] = []
    used_titles: set[str] = set()

    for idx, pg in enumerate(html_pages):
        raw_label = str(pg["label"] or pg["id"]).strip()
        safe_label = _sanitize_filename(raw_label, fallback=f"第{idx + 1}页")
        page_title = safe_label if doc_title in safe_label else _sanitize_filename(f"{doc_title}-{safe_label}")
        if page_title in used_titles:
            page_title = _sanitize_filename(f"{page_title}-{idx + 1}")
        used_titles.add(page_title)

        if adapter in ("yapex_ob", "native_wiki"):
            target_rel = f"raw/ideas/精读/{page_title}.md"
        elif adapter == "warren_buffett":
            target_rel = f"raw/other/{today_iso}-{page_title}.md"
        else:
            target_rel = f"raw/{today_iso}-{page_title}.md"

        def_sel = bool(pg["default_selected"])
        reason = (
            "正文页面，默认选入"
            if def_sel
            else "识别为导览/目录/附录或原料页，默认不入库，可勾选加入"
        )
        items_out.append(
            {
                "id": pg["id"],
                "label": raw_label,
                "title": page_title,
                "kind": "page",
                "default_selected": def_sel,
                "selectable": True,
                "target_rel_path": target_rel,
                "archive_from_path": "",
                "archive_to_path": "",
                "reason": reason,
                "char_count": int(pg["char_count"]),
            }
        )
        tw_entry = {
            "id": pg["id"],
            "action": "write_idea",
            "intent": "raw",
            "page_type": "idea",
            "category": "精读",
            "company": "",
            "target_name": page_title,
            "fixed_name": "",
            "title": page_title,
            "target_rel_path": target_rel,
            "description": reason,
            "tags": ["review"],
            "markdown": pg["markdown"],
        }
        to_write.append(tw_entry)
        if not def_sel:
            skipped_items.append({"label": raw_label, "reason": reason})

    default_cnt = sum(1 for it in items_out if it["default_selected"])
    return {
        "doc_id": doc["doc_id"],
        "wiki_id": wiki["id"],
        "wiki_name": wiki["name"],
        "adapter": adapter,
        "strategy": "html_multipage_auto",
        "strategy_label": f"多页 HTML 智能拆解（共 {len(items_out)} 页）",
        "mode": "multipage_html",
        "company": "",
        "period": "",
        "summary_text": f"共识别 {len(items_out)} 个分页，默认勾选 {default_cnt} 项正文，其余 {len(items_out) - default_cnt} 项待你确认",
        "can_customize_single": False,
        "items": items_out,
        "to_archive": [],
        "to_write": [tw for tw, it in zip(to_write, items_out) if it["default_selected"]],
        "all_writes": to_write,
        "skipped_items": skipped_items,
    }
