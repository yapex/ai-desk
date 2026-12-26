"""Declared-manifest and single-document ingestion planners."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

from ..config import Settings
from ..inbox_store import InboxStore
from ..writeback import _clean_tags, _preview_target_relpath, _sanitize_filename
from .common import is_within_any


def plan_declared_manifest(
    settings: Settings,
    inbox: InboxStore,
    doc: dict[str, Any],
    wiki: dict[str, Any],
    adapter: str,
) -> dict[str, Any]:
    ingest_meta = doc.get("ingest_meta") or {}
    raw_items = ingest_meta.get("items") or []
    to_write: list[dict[str, Any]] = []
    to_archive: list[dict[str, Any]] = []
    skipped_items: list[dict[str, str]] = []

    for s in ingest_meta.get("skipped") or []:
        if isinstance(s, dict):
            skipped_items.append(
                {
                    "label": str(s.get("label") or "跳过项"),
                    "reason": str(s.get("reason") or "上游清单声明跳过"),
                }
            )

    for idx, item in enumerate(raw_items):
        if not isinstance(item, dict):
            continue
        act = str(item.get("action") or "write_idea").strip()
        title = _sanitize_filename(str(item.get("title") or f"条目标题_{idx + 1}"))
        company = _sanitize_filename(str(item.get("company") or ""), fallback="")
        category = str(item.get("category") or "精读").strip()
        page_type = str(
            item.get("page_type")
            or ("report" if act == "write_report" else ("entity" if act == "write_page" else "idea"))
        ).strip()
        target_name = _sanitize_filename(str(item.get("target_name") or title), fallback=title)
        fixed_name = str(item.get("fixed_name") or "").strip()

        if act == "write_report" and company:
            intent = "raw"
            if adapter in ("yapex_ob", "native_wiki") and fixed_name:
                target_rel = f"raw/reports/{company}/{company}-{_sanitize_filename(fixed_name)}.md"
            else:
                target_rel = _preview_target_relpath(
                    adapter,
                    intent="raw",
                    page_type="report",
                    category=category,
                    company=company,
                    title=title,
                    target_name=target_name,
                )
        elif act == "write_mp":
            intent = "raw"
            if adapter == "yapex_ob":
                target_rel = f"raw/公众号文章/{title}.md"
            elif adapter == "native_wiki":
                target_rel = f"raw/mp/{date.today().strftime('%Y%m%d')}_{title}.md"
            else:
                target_rel = _preview_target_relpath(
                    adapter,
                    intent="raw",
                    page_type="idea",
                    category=category,
                    company=company,
                    title=title,
                    target_name=target_name,
                )
        elif act == "write_page":
            intent = str(item.get("intent") or "new_topic")
            target_rel = _preview_target_relpath(
                adapter,
                intent=intent,
                page_type=page_type,
                category=category,
                company=company,
                title=title,
                target_name=target_name,
            )
        else:
            intent = "raw"
            target_rel = _preview_target_relpath(
                adapter,
                intent="raw",
                page_type="idea",
                category=category,
                company=company,
                title=title,
                target_name=target_name,
            )

        body = str(item.get("markdown") or "").strip()
        if not body and isinstance(item.get("file_path"), str):
            fp = Path(item["file_path"]).expanduser()
            allowed_bases = [settings.gemini_dock_archive_dir, inbox.docs_dir]
            backend_meta = doc.get("backend_meta") or {}
            if isinstance(backend_meta, dict) and backend_meta.get("case_dir"):
                allowed_bases.append(Path(str(backend_meta["case_dir"])).expanduser())
            if fp.is_file() and is_within_any(fp, allowed_bases):
                body = fp.read_text(encoding="utf-8", errors="replace").strip()

        tags = _clean_tags(item.get("tags"), default_tags=["company" if company else "review"])
        to_write.append(
            {
                "action": act,
                "intent": intent,
                "page_type": page_type,
                "category": category,
                "company": company,
                "target_name": target_name,
                "fixed_name": fixed_name,
                "title": title,
                "target_rel_path": target_rel,
                "description": str(item.get("description") or f"按清单写入 {target_rel}"),
                "tags": tags,
                "markdown": body,
            }
        )

    items_out: list[dict[str, Any]] = []
    for idx, tw in enumerate(to_write):
        raw_entry = raw_items[idx] if idx < len(raw_items) and isinstance(raw_items[idx], dict) else {}
        item_id = str(raw_entry.get("id") or f"item-{idx + 1}").strip()
        tw["id"] = item_id
        items_out.append(
            {
                "id": item_id,
                "label": tw["title"],
                "title": tw["title"],
                "kind": tw["page_type"],
                "default_selected": True,
                "selectable": bool(tw.get("markdown")),
                "target_rel_path": tw["target_rel_path"],
                "archive_from_path": "",
                "archive_to_path": "",
                "reason": tw["description"],
                "char_count": len(tw.get("markdown") or ""),
            }
        )
    for idx, sk in enumerate(skipped_items):
        items_out.append(
            {
                "id": f"skipped-{idx + 1}",
                "label": sk["label"],
                "title": sk["label"],
                "kind": "skipped",
                "default_selected": False,
                "selectable": False,
                "target_rel_path": "",
                "archive_from_path": "",
                "archive_to_path": "",
                "reason": sk["reason"],
                "char_count": 0,
            }
        )

    return {
        "doc_id": doc["doc_id"],
        "wiki_id": wiki["id"],
        "wiki_name": wiki["name"],
        "adapter": adapter,
        "strategy": "declared_manifest",
        "strategy_label": "声明式整包清单入库",
        "mode": "manifest",
        "company": str(ingest_meta.get("company") or ""),
        "period": str(ingest_meta.get("period") or ""),
        "summary_text": str(ingest_meta.get("summary") or f"共 {len(to_write)} 项待写入，跳过 {len(skipped_items)} 项附属文件"),
        "can_customize_single": False,
        "items": items_out,
        "to_archive": to_archive,
        "to_write": to_write,
        "skipped_items": skipped_items,
    }


def plan_single_doc_auto(
    doc: dict[str, Any],
    wiki: dict[str, Any],
    adapter: str,
    raw_body: str,
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    ov = overrides or {}
    meta = doc.get("ingest_meta") or {}
    source_hint = str(doc.get("source_hint") or "")
    title = _sanitize_filename(str(ov.get("title") or meta.get("title") or doc.get("title") or "收件箱稿件"))
    company = _sanitize_filename(str(ov.get("company") or meta.get("company") or ""), fallback="")

    looks_like_mp = (
        meta.get("site_kind") == "wechat_mp"
        or "mp.weixin.qq.com" in raw_body
        or "mp.weixin.qq.com" in source_hint
        or "公众号" in source_hint
        or title.startswith("公众号-")
    )
    default_intent = str(ov.get("intent") or meta.get("intent") or "raw").strip()
    if default_intent not in ("raw", "update_live", "new_topic"):
        default_intent = "raw"

    if default_intent == "raw":
        if ov.get("page_type"):
            page_type = str(ov["page_type"]).strip()
        elif company:
            page_type = "report"
        elif looks_like_mp and adapter in ("yapex_ob", "native_wiki"):
            page_type = "mp"
        else:
            page_type = "idea"
    else:
        page_type = str(ov.get("page_type") or meta.get("page_type") or "research").strip()

    category = str(ov.get("category") or meta.get("category") or "精读").strip()
    target_name = _sanitize_filename(
        str(ov.get("target_name") or meta.get("target_name") or title),
        fallback=title,
    )
    summary = str(ov.get("summary") or meta.get("summary") or "").strip()

    if adapter in ("yapex_ob", "native_wiki") and default_intent == "raw" and page_type == "mp":
        clean_mp_title = _sanitize_filename(title[4:].strip() if title.startswith("公众号-") else title)
        if adapter == "yapex_ob":
            target_rel = f"raw/公众号文章/{clean_mp_title}.md"
            desc = "识别为公众号文章，自动归档至 raw/公众号文章/"
        else:
            target_rel = f"raw/mp/{date.today().strftime('%Y%m%d')}_{clean_mp_title}.md"
            desc = "识别为网页/公众号文章，自动归档至 raw/mp/"
        title = clean_mp_title
    elif default_intent == "raw" and page_type == "report" and company:
        target_rel = _preview_target_relpath(
            adapter,
            intent="raw",
            page_type="report",
            category=category,
            company=company,
            title=title,
            target_name=target_name,
        )
        desc = f"公司分析快照，写入 {company} 报告目录"
    else:
        target_rel = _preview_target_relpath(
            adapter,
            intent=default_intent,
            page_type=page_type,
            category=category,
            company=company,
            title=title,
            target_name=target_name,
        )
        desc = "单页文稿自动归档，合规写入并留存来源"

    tags = _clean_tags(
        ov.get("tags") or meta.get("tags"),
        default_tags=["company"] if company else ["review"],
    )

    return {
        "doc_id": doc["doc_id"],
        "wiki_id": wiki["id"],
        "wiki_name": wiki["name"],
        "adapter": adapter,
        "strategy": "single_doc_auto",
        "strategy_label": "单页文稿自动入库",
        "mode": "single_doc",
        "company": company,
        "period": "",
        "summary_text": f"自动路由至 `{target_rel}`，确认后直接合规提交",
        "can_customize_single": True,
        "items": [
            {
                "id": "single_doc",
                "label": title,
                "title": title,
                "kind": page_type,
                "default_selected": True,
                "selectable": True,
                "target_rel_path": target_rel,
                "archive_from_path": "",
                "archive_to_path": "",
                "reason": desc,
                "char_count": len(raw_body or ""),
            }
        ],
        "to_archive": [],
        "to_write": [
            {
                "id": "single_doc",
                "action": "write_mp" if page_type == "mp" else ("write_page" if default_intent != "raw" else "write_idea"),
                "intent": default_intent,
                "page_type": page_type,
                "category": category,
                "company": company,
                "target_name": target_name,
                "fixed_name": "",
                "title": title,
                "target_rel_path": target_rel,
                "description": desc,
                "tags": tags,
            }
        ],
        "skipped_items": [],
        "single_defaults": {
            "intent": default_intent,
            "page_type": page_type,
            "category": category,
            "company": company,
            "title": title,
            "target_name": target_name,
            "tags": tags,
            "summary": summary,
        },
    }
