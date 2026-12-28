"""Atomic planner & executor orchestrating all tiered inbox ingestion strategies."""

from __future__ import annotations

import asyncio
from datetime import date
from pathlib import Path
from typing import Any, Callable

from ..config import Settings
from ..db import DeskStore
from ..inbox_store import InboxStore
from ..wiki_index import WikiIndexManager
from ..writeback import (
    WritebackError,
    _bump_frontmatter_updated,
    _clean_sources,
    _get_wiki_lock,
    _is_git_repo_sync,
    _run_cmd,
    _sanitize_filename,
    _strip_frontmatter_clean,
    commit_touched_paths,
    compare_lint_reports,
    detect_wiki_adapter,
    run_wiki_lint,
)
from .common import (
    collect_inline_inbox_notes_markdown,
    collect_qa_notes_markdown,
    format_entity_sources,
    inbox_source_ref,
    read_html_doc_if_html,
    resolve_default_wiki,
    strip_heavy_fields_for_api,
    write_item_via_adapter,
)
from .html_parser import extract_html_pages, plan_html_multipage_auto
from .planners import plan_declared_manifest, plan_single_doc_auto
from .workup import (
    archive_legacy_files_sync,
    build_workup_plan_sync,
    locate_workup_sources,
    repair_moved_report_references_sync,
)


async def plan_inbox_ingest(
    settings: Settings,
    store: DeskStore,
    inbox: InboxStore,
    index_mgr: WikiIndexManager,
    *,
    doc_id: str,
    wiki_id: str | None = None,
    include_qa_notes: bool = False,
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    doc = inbox.get_doc(doc_id, touch=False)
    wiki = resolve_default_wiki(store, doc, wiki_id)
    adapter = detect_wiki_adapter(settings, wiki)

    ingest_meta = doc.get("ingest_meta")
    if isinstance(ingest_meta, dict) and isinstance(ingest_meta.get("items"), list) and ingest_meta["items"]:
        return strip_heavy_fields_for_api(plan_declared_manifest(settings, inbox, doc, wiki, adapter))

    if locate_workup_sources(settings, doc) is not None:
        raw_plan = build_workup_plan_sync(
            settings,
            store,
            inbox,
            index_mgr,
            doc=doc,
            wiki=wiki,
            adapter=adapter,
            include_qa_notes=include_qa_notes,
        )
        return strip_heavy_fields_for_api(raw_plan)

    if doc.get("format") == "html":
        html_pages = extract_html_pages(read_html_doc_if_html(inbox, doc))
        if html_pages:
            return strip_heavy_fields_for_api(plan_html_multipage_auto(doc, wiki, adapter, html_pages))

    raw_body = (inbox.read_source_markdown(doc_id) or inbox.read_context_text(doc_id) or doc["title"]).strip()
    return strip_heavy_fields_for_api(plan_single_doc_auto(doc, wiki, adapter, raw_body, overrides=overrides))


async def _execute_workup_strategy(
    settings: Settings,
    root: Path,
    wiki: dict[str, Any],
    adapter: str,
    *,
    doc_id: str,
    full_plan: dict[str, Any],
    selected_set: set[str],
    base_source: str,
    today_iso: str,
    record_paths: Callable[[list[str]], None],
    primary_outputs: list[str],
) -> None:
    pool_writes = full_plan.get("all_writes") or full_plan["to_write"]
    legacy_moves = [
        a
        for a in full_plan["to_archive"]
        if a["method"] == "legacy_move" and a["kind"] in selected_set
    ]
    if legacy_moves:
        moved_touched = await asyncio.to_thread(archive_legacy_files_sync, root, legacy_moves)
        record_paths(moved_touched)

    # Step 1: Write selected reports BEFORE entity page so entity wikilinks resolve cleanly
    written_report_refs: list[tuple[str, str, str]] = []
    verdicts = full_plan.get("_verdicts") or {}
    for item in pool_writes:
        if item["kind"] == "entity" or item["id"] not in selected_set:
            continue
        touched = await write_item_via_adapter(
            settings,
            root,
            wiki,
            adapter,
            intent="raw",
            title=item["title"],
            page_type="report",
            category="",
            company=item["company"],
            target_name=item["title"],
            tags=item["tags"],
            sources=[base_source],
            summary="",
            markdown=item["markdown"],
            fixed_name=item.get("fixed_name", ""),
        )
        record_paths(touched)
        written_rel = ""
        for p in touched:
            if p not in ("index.md", "log.md", "wiki/log.md") and "_archive/" not in p and "归档" not in Path(p).name:
                if not written_rel:
                    written_rel = p
                if p not in primary_outputs:
                    primary_outputs.append(p)
        if written_rel:
            if item["kind"] == "3r":
                written_report_refs.append(("3R 分析", written_rel, verdicts.get("3r", "已完成 3R 分析")))
            elif item["kind"] == "risk-scan":
                written_report_refs.append(("排雷报告", written_rel, verdicts.get("risk-scan", "已完成排雷报告")))
            elif item["kind"] == "teardown":
                per = full_plan.get("period") or ""
                lbl = f"{per} 财报拆解" if per else "财报拆解"
                written_report_refs.append((lbl, written_rel, verdicts.get("teardown", "已完成财报拆解")))
            elif item["kind"] == "summary":
                written_report_refs.append(("三环总览", written_rel, "三环分析总览快照"))
            elif item["kind"] == "transcript":
                written_report_refs.append((item["title"], written_rel, "电话会议纪要存档"))

    # Step 2: Repair broken wikilinks & frontmatter sources ONLY for actually moved legacy reports
    if legacy_moves:
        repaired = await asyncio.to_thread(
            repair_moved_report_references_sync,
            root,
            moves=legacy_moves,
            today_iso=today_iso,
        )
        record_paths(repaired)

    # Step 3: Create or safely update entity page ONLY if selected, linking only written reports
    if "entity" in selected_set:
        ent_item = next(i for i in pool_writes if i["kind"] == "entity")
        ent_rel = ent_item["target_rel_path"]
        ent_exists = bool(ent_item.get("entity_exists"))
        company_name = full_plan["company"]
        period = full_plan.get("period") or ""
        as_of = full_plan.get("as_of") or today_iso
        currency = full_plan.get("currency") or "CNY"
        if not ent_exists:
            v_lines = [f"- **{lbl}**：{vd}" for lbl, _, vd in written_report_refs] or ["- **状态**：已建档，待补充报告"]
            n_lines = [
                f"- [[{rp[:-3]}|{company_name} {lbl}]] · {period}（{as_of}）"
                for lbl, rp, _ in written_report_refs
            ] or ["- （当前仅建档实体页，暂未勾选报告正文）"]
            ent_md = (
                f"# {company_name}（{full_plan.get('symbol') or company_name}）\n\n"
                f"> 活状态页：由三环投研整包入库建档（{period} · {as_of} · 币种 {currency}）。\n\n"
                f"## ① 当前判定（{today_iso}）\n\n"
                + "\n".join(v_lines)
                + "\n\n## ② 产出物导航\n\n"
                + "\n".join(n_lines)
                + f"\n\n## ③ 更新日志\n\n- {today_iso}：从 AI Desk 收件箱导入三环投研整包（`{doc_id}`）首次建档。\n"
            )
        else:
            v_lines = [f"- **{lbl}**：{vd}" for lbl, _, vd in written_report_refs]
            nav_parts = [f"[[{rp[:-3]}|{lbl}]]" for lbl, rp, _ in written_report_refs]
            parts = [f"### 三环投研整包更新（{period} · {as_of}）\n"]
            if v_lines:
                parts.extend(v_lines)
            if nav_parts:
                parts.append(f"- 新版产出：{' · '.join(nav_parts)}")
            ent_md = "\n".join(parts) + "\n"

        ent_sources = format_entity_sources(
            settings,
            company_name,
            full_plan.get("company_dir", ""),
            doc_id,
        )
        if ent_item.get("append_allowed", True):
            touched = await write_item_via_adapter(
                settings,
                root,
                wiki,
                adapter,
                intent="new_topic" if not ent_exists else "update_live",
                title=ent_item["title"],
                page_type="entity",
                category="",
                company=ent_item["company"],
                target_name=ent_item["target_name"],
                tags=ent_item["tags"],
                sources=ent_sources,
                summary=ent_item.get("summary", ""),
                markdown=ent_md,
                description=ent_item.get("okf_description") or ent_item.get("summary", ""),
                stale_after=ent_item.get("stale_after", ""),
                generated_by="ai-desk/workup",
                verified_by=ent_item.get("verified_by", ""),
            )
            record_paths(touched)
        elif (root / ent_rel).is_file():
            from ..wiki_metadata import patch_frontmatter_metadata, utc_now_rfc3339

            cur_txt = (root / ent_rel).read_text(encoding="utf-8", errors="replace")
            bumped = _bump_frontmatter_updated(cur_txt, today_iso)
            eff_desc = str(ent_item.get("okf_description") or "").strip()
            eff_stale = str(ent_item.get("stale_after") or "").strip()
            eff_ver_by = str(ent_item.get("verified_by") or "").strip()
            ts = utc_now_rfc3339()
            bumped = patch_frontmatter_metadata(
                bumped,
                description=eff_desc if eff_desc else None,
                generated={"by": "ai-desk/workup", "at": ts},
                add_verified={"by": eff_ver_by, "at": ts} if eff_ver_by else None,
                stale_after=eff_stale if eff_stale else None,
                default_title=ent_item["title"],
                default_type="entity",
            )
            if bumped != cur_txt:
                (root / ent_rel).write_text(bumped, encoding="utf-8")
            record_paths([ent_rel])

        if (root / ent_rel).is_file() and ent_rel not in primary_outputs:
            primary_outputs.insert(0, ent_rel)
        elif ent_rel in primary_outputs:
            primary_outputs.remove(ent_rel)
            primary_outputs.insert(0, ent_rel)


async def execute_inbox_ingest(
    settings: Settings,
    store: DeskStore,
    inbox: InboxStore,
    index_mgr: WikiIndexManager,
    *,
    doc_id: str,
    wiki_id: str | None = None,
    include_qa_notes: bool = False,
    overrides: dict[str, Any] | None = None,
    selected_item_ids: list[str] | None = None,
) -> dict[str, Any]:
    doc = inbox.get_doc(doc_id, touch=False)
    wiki = resolve_default_wiki(store, doc, wiki_id)
    target_wiki_id = wiki["id"]
    root = Path(wiki["root_path"]).expanduser().resolve()
    if not root.is_dir():
        raise WritebackError(f"Wiki 根目录不存在：{root}")

    if selected_item_ids is not None:
        cleaned_sel = list(dict.fromkeys(str(s).strip() for s in selected_item_ids if str(s).strip()))
        if not cleaned_sel:
            raise WritebackError("请至少选择 1 项要入库的内容")
    else:
        cleaned_sel = None

    ingest_meta = doc.get("ingest_meta")
    adapter = detect_wiki_adapter(settings, wiki)
    today_iso = date.today().isoformat()

    lock = _get_wiki_lock(target_wiki_id)
    async with lock:
        if isinstance(ingest_meta, dict) and isinstance(ingest_meta.get("items"), list) and ingest_meta["items"]:
            full_plan = plan_declared_manifest(settings, inbox, doc, wiki, adapter)
        elif locate_workup_sources(settings, doc) is not None:
            full_plan = build_workup_plan_sync(
                settings,
                store,
                inbox,
                index_mgr,
                doc=doc,
                wiki=wiki,
                adapter=adapter,
                include_qa_notes=include_qa_notes,
            )
        elif doc.get("format") == "html" and (html_pages := extract_html_pages(read_html_doc_if_html(inbox, doc))):
            full_plan = plan_html_multipage_auto(doc, wiki, adapter, html_pages)
        else:
            raw_body = (inbox.read_source_markdown(doc_id) or inbox.read_context_text(doc_id) or doc["title"]).strip()
            if include_qa_notes:
                raw_body = f"{raw_body}{collect_qa_notes_markdown(store, doc_id)}".strip()
            else:
                raw_body = f"{raw_body}{collect_inline_inbox_notes_markdown(store, doc_id)}".strip()
            full_plan = plan_single_doc_auto(doc, wiki, adapter, raw_body, overrides=overrides)
            full_plan["to_write"][0]["markdown"] = _strip_frontmatter_clean(raw_body) or raw_body

        selectable_ids = {it["id"] for it in full_plan.get("items") or [] if it.get("selectable")}
        if cleaned_sel is None:
            selected_set = {
                it["id"]
                for it in full_plan.get("items") or []
                if it.get("selectable") and it.get("default_selected")
            }
        else:
            selected_set = {sid for sid in cleaned_sel if sid in selectable_ids}
        if not selected_set:
            raise WritebackError("未包含可入库的有效选中项")

        strategy = full_plan["strategy"]
        run_title = _sanitize_filename(
            f"{full_plan.get('company') or doc.get('title') or '收件箱入库'}",
            fallback="收件箱入库",
        )

        is_git = await asyncio.to_thread(_is_git_repo_sync, root)
        commit_before = ""
        if is_git:
            rc, out, _ = await _run_cmd(["git", "-C", str(root), "rev-parse", "HEAD"])
            if rc == 0:
                commit_before = out.strip()

        lint_before = await run_wiki_lint(settings, wiki, adapter)
        run = store.create_writeback_run(
            wiki_id=target_wiki_id,
            thread_id=f"inbox:{doc_id}",
            message_id="",
            intent=strategy,
            title=run_title,
            commit_before=commit_before,
            draft=strip_heavy_fields_for_api(full_plan),
            status="running",
        )

        try:
            all_git_paths: list[str] = []
            primary_outputs: list[str] = []
            archive_outputs: list[str] = []
            meta_outputs: list[str] = []

            def _record_paths(paths: list[str]) -> None:
                for p in paths:
                    if p not in all_git_paths:
                        all_git_paths.append(p)
                    if p in ("index.md", "log.md", "wiki/log.md"):
                        if p not in meta_outputs:
                            meta_outputs.append(p)
                    elif "_archive/" in p or "归档" in Path(p).name:
                        if p not in archive_outputs:
                            archive_outputs.append(p)

            base_source = inbox_source_ref(doc_id)

            if strategy == "invest_workup_bundle":
                await _execute_workup_strategy(
                    settings,
                    root,
                    wiki,
                    adapter,
                    doc_id=doc_id,
                    full_plan=full_plan,
                    selected_set=selected_set,
                    base_source=base_source,
                    today_iso=today_iso,
                    record_paths=_record_paths,
                    primary_outputs=primary_outputs,
                )
            elif strategy in ("declared_manifest", "html_multipage_auto"):
                pool_writes = full_plan.get("all_writes") or full_plan["to_write"]
                for item in pool_writes:
                    if item.get("id") not in selected_set:
                        continue
                    body = (item.get("markdown") or "").strip()
                    if not body:
                        raise WritebackError(f"选中项目缺少正文内容：{item.get('title')}")
                    touched = await write_item_via_adapter(
                        settings,
                        root,
                        wiki,
                        adapter,
                        intent=item["intent"],
                        title=item["title"],
                        page_type=item["page_type"],
                        category=item.get("category", "精读"),
                        company=item.get("company", ""),
                        target_name=item.get("target_name", item["title"]),
                        tags=item.get("tags", ["review"]),
                        sources=[base_source],
                        summary="",
                        markdown=body,
                        fixed_name=item.get("fixed_name", ""),
                        description=item.get("okf_description", ""),
                        stale_after=item.get("stale_after", ""),
                    )
                    _record_paths(touched)
                    for p in touched:
                        if p not in ("index.md", "log.md", "wiki/log.md") and "_archive/" not in p and p not in primary_outputs:
                            primary_outputs.append(p)
            else:
                item = full_plan["to_write"][0]
                body = (item.get("markdown") or "").strip()
                if not body:
                    raise WritebackError("入库正文不能为空")
                raw_source_url = str((doc.get("ingest_meta") or {}).get("source_url") or "").strip()
                src_list = (
                    [raw_source_url, base_source]
                    if raw_source_url.startswith(("http://", "https://"))
                    else [base_source]
                )
                sources = _clean_sources(src_list)
                touched = await write_item_via_adapter(
                    settings,
                    root,
                    wiki,
                    adapter,
                    intent=item["intent"],
                    title=item["title"],
                    page_type=item["page_type"],
                    category=item.get("category", "精读"),
                    company=item.get("company", ""),
                    target_name=item.get("target_name", item["title"]),
                    tags=item.get("tags", ["review"]),
                    sources=sources,
                    summary=full_plan.get("single_defaults", {}).get("summary", ""),
                    markdown=body,
                    description=item.get("okf_description", ""),
                    stale_after=item.get("stale_after", ""),
                )
                _record_paths(touched)
                for p in touched:
                    if p not in ("index.md", "log.md", "wiki/log.md") and "_archive/" not in p and p not in primary_outputs:
                        primary_outputs.append(p)

            ordered_targets = primary_outputs + archive_outputs + meta_outputs
            lint_after = await run_wiki_lint(settings, wiki, adapter)
            lint_cmp = compare_lint_reports(lint_before, lint_after)

            commit_after = commit_before
            diff_summary = ""
            if is_git and all_git_paths:
                commit_msg = (
                    f"ai-desk: {strategy} {run_title}\n\n"
                    f"Wiki-Desk-Run-Id: {run['id']}\n"
                    f"Wiki-Desk-Inbox-Doc: {doc_id}\n"
                    f"Wiki-Desk-Strategy: {strategy}\n"
                )
                commit_after, diff_summary = await commit_touched_paths(root, all_git_paths, commit_msg)

            index_mgr.invalidate(target_wiki_id)
            run_status = "committed" if (not is_git or commit_after != commit_before or ordered_targets) else "no_changes"
            updated_run = store.update_writeback_run(
                run["id"],
                commit_after=commit_after,
                target_paths=ordered_targets or all_git_paths,
                diff_summary=diff_summary,
                lint_report=lint_cmp,
                status=run_status,
            ) or run

            updated_doc = doc
            if run_status == "committed":
                updated_doc = inbox.mark_ingested(
                    doc_id,
                    wiki_id=target_wiki_id,
                    run_id=updated_run["id"],
                    target_paths=primary_outputs or ordered_targets,
                )
                store.mark_knowledge_card_notes_status(
                    scope_type="inbox",
                    target_id=doc_id,
                    from_status="open",
                    to_status="merged",
                )
                meta_dict = doc.get("ingest_meta") or {}
                triage_obj = meta_dict.get("triage") if isinstance(meta_dict, dict) else None
                matched_qs = []
                if isinstance(triage_obj, dict):
                    for q in triage_obj.get("matched_questions") or []:
                        if isinstance(q, dict) and q.get("id"):
                            matched_qs.append(str(q["id"]))
                        elif isinstance(q, str) and q.strip():
                            matched_qs.append(q.strip())
                if isinstance(meta_dict, dict):
                    for qid in meta_dict.get("matched_question_ids") or []:
                        if str(qid).strip() and str(qid).strip() not in matched_qs:
                            matched_qs.append(str(qid).strip())
                for qid in matched_qs:
                    store.update_knowledge_question(qid, add_linked_doc=doc_id)
            return {
                "doc": updated_doc,
                "run": updated_run,
                "plan": strip_heavy_fields_for_api(full_plan),
            }
        except Exception as exc:
            store.update_writeback_run(
                run["id"],
                status="failed",
                error=str(exc),
            )
            if isinstance(exc, WritebackError):
                raise
            raise WritebackError(str(exc)) from exc
