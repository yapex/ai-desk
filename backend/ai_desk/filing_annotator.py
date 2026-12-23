"""Phase 3 AI sliding-window pre-pass, full-document scan & on-demand PDF filing annotator with Wiki echo links."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any, Awaitable, Callable

import httpx

from .config import Settings
from .db import DeskStore, utc_now_iso
from .filings import (
    extract_pdf_page_text_prefer_md,
    inspect_pdf,
    locate_quote_rects,
    require_existing_filing_path,
)
from .llm import complete_llm_prompt, extract_json_from_llm
from .wiki_index import WikiIndexSnapshot

logger = logging.getLogger(__name__)

VALID_CATEGORIES = ("corroborate", "falsify", "drift", "risk")

_CATEGORY_LINES = {
    "corroborate": "- corroborate（印证）：财报数字或陈述直接印证了 Wiki 的核心判断/跟踪读数。",
    "falsify": "- falsify（证伪）：财报数字或陈述触及或逼近 Wiki 证伪条件/风险红线。",
    "drift": "- drift（口径漂移）：管理层解释、会计口径或资本开支/指引表述相比前文发生明显切换。",
    "risk": "- risk（风险提示）：新出现的潜在风险、关联交易、现金流/应收异常或审计提示。",
}

_CATEGORY_ALIASES = {
    "corroborate": "corroborate",
    "confirm": "corroborate",
    "evidence": "corroborate",
    "印证": "corroborate",
    "falsify": "falsify",
    "refute": "falsify",
    "证伪": "falsify",
    "drift": "drift",
    "narrative_drift": "drift",
    "口径漂移": "drift",
    "risk": "risk",
    "warning": "risk",
    "风险提示": "risk",
}


def build_entity_wiki_context(
    snapshot: WikiIndexSnapshot,
    entity_path: str,
) -> tuple[str, list[str]]:
    """Collect entity judgment + directly linked research/report pages for filing cross-checking."""
    sections: list[str] = []
    valid_paths: list[str] = []

    ent_page = snapshot.pages.get(entity_path) if entity_path else None
    if ent_page:
        valid_paths.append(ent_page.rel_path)
        sections.append(
            f"### [[{ent_page.rel_path}]]（{ent_page.title}）\n{ent_page.raw_markdown[:4500]}"
        )
        for out in snapshot.resolved_outlinks.get(ent_page.rel_path, []):
            rp = out.get("resolved_path")
            if not rp or rp in valid_paths or rp not in snapshot.pages:
                continue
            if not rp.startswith(("research/", "raw/reports/", "entities/", "wiki/")):
                continue
            linked = snapshot.pages[rp]
            valid_paths.append(rp)
            sections.append(f"### [[{rp}]]（{linked.title}）\n{linked.raw_markdown[:1200]}")
            if len(valid_paths) >= 4:
                break

    return "\n\n".join(sections), valid_paths


def _normalize_category(raw: Any) -> str:
    s = str(raw or "").strip().lower()
    if s in _CATEGORY_ALIASES:
        return _CATEGORY_ALIASES[s]
    for k, v in _CATEGORY_ALIASES.items():
        if k in s:
            return v
    return "corroborate"


def _resolve_echo_paths(
    snapshot: WikiIndexSnapshot,
    raw_echoes: Any,
    entity_path: str,
) -> list[str]:
    out: list[str] = []
    if isinstance(raw_echoes, list):
        for item in raw_echoes:
            s = str(item or "").strip().strip("[]")
            if not s:
                continue
            resolved = snapshot.resolve_target(s, entity_path)
            if resolved and resolved not in out:
                out.append(resolved)
    if not out and entity_path and entity_path in snapshot.pages:
        out.append(entity_path)
    return out[:6]


class FilingAnnotationManager:
    """Manages bounded concurrent sliding-window pre-pass, full-document scans, and on-demand PDF page annotations."""

    def __init__(
        self,
        settings: Settings,
        store: DeskStore,
        *,
        llm_transport: httpx.AsyncBaseTransport | None = None,
        t3_ask_fn: Callable[..., Awaitable[dict[str, Any]]] | None = None,
        pi_ask_fn: Callable[..., Awaitable[dict[str, Any]]] | None = None,
        gemini_dock_ask_fn: Callable[..., Awaitable[dict[str, Any]]] | None = None,
    ) -> None:
        self.settings = settings
        self.store = store
        self.llm_transport = llm_transport
        self.t3_ask_fn = t3_ask_fn
        self.pi_ask_fn = pi_ask_fn
        self.gemini_dock_ask_fn = gemini_dock_ask_fn
        self._global_sem = asyncio.Semaphore(8)
        self._doc_sems: dict[tuple[str, str, str], tuple[int, asyncio.Semaphore]] = {}
        self._inflight: dict[tuple[str, str, str, int], asyncio.Task[list[dict[str, Any]]]] = {}
        self._jobs: dict[tuple[str, str, str], dict[str, Any]] = {}
        self._job_tasks: dict[tuple[str, str, str], asyncio.Task[None]] = {}

    def _get_doc_sem(self, doc_key: tuple[str, str, str], concurrency: int) -> asyncio.Semaphore:
        existing = self._doc_sems.get(doc_key)
        if existing is not None and existing[0] == concurrency:
            return existing[1]
        sem = asyncio.Semaphore(concurrency)
        self._doc_sems[doc_key] = (concurrency, sem)
        return sem

    def get_inflight_pages(self, *, wiki_id: str, entity_path: str, filing_path: str) -> list[int]:
        pages: list[int] = []
        ep = (entity_path or "").strip()
        fp = filing_path.strip()
        for (wid, e, f, pg), task in list(self._inflight.items()):
            if wid == wiki_id and e == ep and f == fp and not task.done():
                pages.append(pg)
        return sorted(pages)

    def get_job_status(self, *, wiki_id: str, entity_path: str, filing_path: str) -> dict[str, Any] | None:
        key = (wiki_id.strip(), (entity_path or "").strip(), filing_path.strip())
        job = self._jobs.get(key)
        return dict(job) if job else None

    async def annotate_page(
        self,
        snapshot: WikiIndexSnapshot,
        *,
        wiki_id: str,
        entity_path: str,
        filing_path: str,
        page_number: int,
        source_mode: str = "on_demand",
        force: bool = True,
        profile_id: str | None = None,
    ) -> list[dict[str, Any]]:
        pdf_path = require_existing_filing_path(self.settings, filing_path)
        ep = (entity_path or "").strip()
        fp = filing_path.strip()
        pg = int(page_number)

        if not force:
            scanned = self.store.get_scanned_filing_pages(
                wiki_id=wiki_id,
                entity_path=ep,
                filing_path=fp,
            )
            if pg in scanned:
                return self.store.list_filing_annotations(
                    wiki_id=wiki_id,
                    filing_path=fp,
                    entity_path=ep or None,
                    page_number=pg,
                )

        prefs = self.store.get_filing_prefs()
        min_chars = int(prefs.get("min_page_chars", 60))
        max_anns = int(prefs.get("max_annotations_per_page", 4))
        enabled_cats = [
            c for c in (prefs.get("default_categories") or VALID_CATEGORIES) if c in VALID_CATEGORIES
        ] or list(VALID_CATEGORIES)

        page_info = await asyncio.to_thread(extract_pdf_page_text_prefer_md, self.settings, pdf_path, pg)
        pg = int(page_info["page_number"])
        page_text = (page_info.get("text") or "").strip()

        profile = self.store.resolve_llm_profile("annotate", profile_id_override=profile_id)
        model_label = f"{profile['name']} · {profile.get('model') or profile['protocol']}"

        if len(page_text) < min_chars:
            saved = self.store.replace_page_filing_annotations(
                wiki_id=wiki_id,
                entity_path=ep,
                filing_path=fp,
                page_number=pg,
                annotations=[],
                source_mode=source_mode,
            )
            self.store.record_filing_page_scan(
                wiki_id=wiki_id,
                entity_path=ep,
                filing_path=fp,
                page_number=pg,
                source_mode=source_mode,
                model_label=model_label,
                annotation_count=0,
                status="empty",
                error_msg="",
            )
            return saved

        wiki_ctx, valid_echo_paths = build_entity_wiki_context(snapshot, ep)
        cat_desc = "\n".join(_CATEGORY_LINES[c] for c in enabled_cats)
        cat_enum = "|".join(enabled_cats)

        system_instruction = (
            "你是投研原始财报 AI 划线助手（AI Desk Phase 3）。\n"
            f"任务：逐句比对当前财报页原文与知识库（Wiki）既有判断，挑出最具实质价值的 0–{max_anns} 条关键披露，返回严格 JSON。\n"
            f"类别定义：\n{cat_desc}\n"
            "输出要求：\n"
            f"1. 只能输出一个 JSON 对象：{{\"annotations\": [{{\"quote\": \"...\", \"category\": \"{cat_enum}\", \"reason\": \"...\", \"echoes_wiki_paths\": [\"...\"]}}]}}\n"
            "2. `quote` 必须是从下方【财报本页原文】**完全逐字原样摘录**的连续短句（12–65字；若原文为繁体字则必须保留繁体，不可转简体），以便 PDF 精确高亮定位。\n"
            "3. 本页若无值得标注的财务/经营实质信息（如纯封面/目录/免责声明/纯签字页），返回 {\"annotations\": []}。"
        )

        prompt_parts = [
            f"【财报文件】{fp} · 第 {pg} 页 / 共 {page_info['page_count']} 页",
        ]
        if wiki_ctx:
            prompt_parts.append(f"【关联 Wiki 判断与研究活页】\n{wiki_ctx}")
        if valid_echo_paths:
            prompt_parts.append(f"【可回跳的 Wiki 路径白名单】\n{', '.join(valid_echo_paths)}")
        prompt_parts.append(f"【财报本页原文（第 {pg} 页）】\n{page_text[:7000]}")
        prompt_parts.append("请严格返回 JSON 对象。")

        try:
            raw_reply = await complete_llm_prompt(
                self.settings,
                profile,
                system_instruction=system_instruction,
                prompt="\n\n".join(prompt_parts),
                title=f"财报划重点 · {Path(fp).name} p.{pg}",
                temperature=0.15,
                transport=self.llm_transport,
                t3_ask_fn=self.t3_ask_fn,
                pi_ask_fn=self.pi_ask_fn,
                gemini_dock_ask_fn=self.gemini_dock_ask_fn,
                store=self.store,
            )

            try:
                parsed = extract_json_from_llm(raw_reply)
            except ValueError as json_exc:
                raise ValueError(f"第 {pg} 页模型输出非合法 JSON，可稍后重试") from json_exc

            if isinstance(parsed, list):
                raw_items = parsed
            elif isinstance(parsed, dict):
                if not isinstance(parsed.get("annotations"), list):
                    raise ValueError(f"第 {pg} 页模型 JSON 缺少 annotations 列表")
                raw_items = parsed["annotations"]
            else:
                raise ValueError(f"第 {pg} 页模型 JSON 结构异常")

            prepared: list[dict[str, Any]] = []
            for item in raw_items[:max_anns]:
                if not isinstance(item, dict):
                    continue
                quote = str(item.get("quote") or "").strip()
                reason = str(item.get("reason") or "").strip()
                if not quote or not reason:
                    continue
                cat = _normalize_category(item.get("category"))
                if cat not in enabled_cats:
                    continue
                echoes = _resolve_echo_paths(snapshot, item.get("echoes_wiki_paths"), ep)
                locator = await asyncio.to_thread(locate_quote_rects, pdf_path, pg, quote)
                prepared.append(
                    {
                        "quote": quote,
                        "category": cat,
                        "reason": reason,
                        "echoes_wiki_paths": echoes,
                        "locator": locator,
                        "source_mode": source_mode,
                    }
                )

            saved = self.store.replace_page_filing_annotations(
                wiki_id=wiki_id,
                entity_path=ep,
                filing_path=fp,
                page_number=pg,
                annotations=prepared,
                source_mode=source_mode,
            )
            self.store.record_filing_page_scan(
                wiki_id=wiki_id,
                entity_path=ep,
                filing_path=fp,
                page_number=pg,
                source_mode=source_mode,
                model_label=model_label,
                annotation_count=len(saved),
                status="ok" if saved else "empty",
                error_msg="",
            )
            return saved
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            err_str = str(exc).strip() or exc.__class__.__name__
            logger.warning("Filing annotation failed (%s p.%d): %s", fp, pg, err_str)
            self.store.record_filing_page_scan(
                wiki_id=wiki_id,
                entity_path=ep,
                filing_path=fp,
                page_number=pg,
                source_mode=source_mode,
                model_label=model_label,
                annotation_count=0,
                status="error",
                error_msg=err_str[:300],
            )
            raise

    async def schedule_prepass(
        self,
        snapshot: WikiIndexSnapshot,
        *,
        wiki_id: str,
        entity_path: str,
        filing_path: str,
        current_page: int = 1,
        window_ahead: int | None = None,
        include_core: bool | None = None,
        profile_id: str | None = None,
    ) -> dict[str, Any]:
        pdf_path = require_existing_filing_path(self.settings, filing_path)
        meta = await asyncio.to_thread(inspect_pdf, pdf_path)
        page_count = int(meta["page_count"])
        if page_count <= 0:
            return {"queued_pages": [], "inflight_pages": [], "scanned_pages": []}

        prefs = self.store.get_filing_prefs()
        eff_ahead = prefs["lookahead_pages"] if window_ahead is None else int(window_ahead)
        eff_include_core = prefs["include_core_sections"] if include_core is None else bool(include_core)
        eff_concurrency = max(1, min(int(prefs.get("concurrency", 4)), 8))

        ep = (entity_path or "").strip()
        fp = filing_path.strip()
        clamped_cur = max(1, min(int(current_page), page_count))
        clamped_ahead = max(1, min(eff_ahead, 15))

        # Priority 1: current page + lookahead window [P, P+1, ..., P+lookahead]
        targets: list[int] = list(range(clamped_cur, min(page_count, clamped_cur + clamped_ahead) + 1))
        # Priority 2: core sections outside the immediate window
        if eff_include_core:
            for p in meta.get("recommended_prepass_pages") or []:
                pg_int = int(p)
                if 1 <= pg_int <= page_count and pg_int not in targets:
                    targets.append(pg_int)

        scanned = set(
            self.store.get_scanned_filing_pages(
                wiki_id=wiki_id,
                entity_path=ep,
                filing_path=fp,
            )
        )
        doc_key = (wiki_id.strip(), ep, fp)
        local_sem = self._get_doc_sem(doc_key, eff_concurrency)
        queued: list[int] = []

        for pg in targets:
            key = (wiki_id, ep, fp, pg)
            existing_task = self._inflight.get(key)
            if pg in scanned or (existing_task is not None and not existing_task.done()):
                continue

            async def _runner(page_num: int = pg, k: tuple[str, str, str, int] = key) -> list[dict[str, Any]]:
                try:
                    async with local_sem, self._global_sem:
                        return await self.annotate_page(
                            snapshot,
                            wiki_id=wiki_id,
                            entity_path=ep,
                            filing_path=fp,
                            page_number=page_num,
                            source_mode="pre_pass",
                            force=False,
                            profile_id=profile_id,
                        )
                except asyncio.CancelledError:
                    raise
                except Exception:
                    return []
                finally:
                    self._inflight.pop(k, None)

            task = asyncio.create_task(_runner())
            self._inflight[key] = task
            queued.append(pg)

        return {
            "queued_pages": queued,
            "inflight_pages": self.get_inflight_pages(wiki_id=wiki_id, entity_path=ep, filing_path=fp),
            "scanned_pages": sorted(scanned),
        }

    async def start_full_scan(
        self,
        snapshot: WikiIndexSnapshot,
        *,
        wiki_id: str,
        entity_path: str,
        filing_path: str,
        force: bool = False,
        retry_failed_only: bool = False,
        concurrency: int | None = None,
        profile_id: str | None = None,
    ) -> dict[str, Any]:
        pdf_path = require_existing_filing_path(self.settings, filing_path)
        meta = await asyncio.to_thread(inspect_pdf, pdf_path)
        page_count = int(meta["page_count"])

        wid = wiki_id.strip()
        ep = (entity_path or "").strip()
        fp = filing_path.strip()
        doc_key = (wid, ep, fp)

        existing_job_task = self._job_tasks.get(doc_key)
        existing_job = self._jobs.get(doc_key)
        if not force and not retry_failed_only and existing_job_task and not existing_job_task.done() and existing_job:
            return dict(existing_job)

        if (force or retry_failed_only) and existing_job_task and not existing_job_task.done():
            await self.cancel_scan(wiki_id=wid, entity_path=ep, filing_path=fp)

        prefs = self.store.get_filing_prefs()
        eff_concurrency = max(
            1,
            min(int(concurrency if concurrency is not None else prefs.get("concurrency", 4)), 8),
        )

        scans = self.store.list_filing_page_scans(wiki_id=wid, entity_path=ep, filing_path=fp)
        scan_by_pg = {int(s["page_number"]): s for s in scans}

        if retry_failed_only:
            targets = [
                pg
                for pg in range(1, page_count + 1)
                if scan_by_pg.get(pg, {}).get("status") == "error"
            ]
        elif force:
            targets = list(range(1, page_count + 1))
        else:
            targets = [
                pg
                for pg in range(1, page_count + 1)
                if scan_by_pg.get(pg, {}).get("status") not in ("ok", "empty")
            ]

        now_iso = utc_now_iso()
        job: dict[str, Any] = {
            "wiki_id": wid,
            "entity_path": ep,
            "filing_path": fp,
            "total_pages": page_count,
            "target_pages": len(targets),
            "completed_pages": 0,
            "failed_pages": 0,
            "annotations_added": 0,
            "running": bool(targets),
            "cancelled": False,
            "force": bool(force),
            "retry_failed_only": bool(retry_failed_only),
            "concurrency": eff_concurrency,
            "last_error": "",
            "started_at": now_iso,
            "finished_at": None if targets else now_iso,
        }
        self._jobs[doc_key] = job
        if not targets:
            return dict(job)

        local_sem = self._get_doc_sem(doc_key, eff_concurrency)

        async def _job_runner() -> None:
            page_tasks: list[asyncio.Task[Any]] = []
            try:
                for pg in targets:
                    k = (wid, ep, fp, pg)
                    old_task = self._inflight.get(k)
                    if old_task is not None and not old_task.done():
                        if force or retry_failed_only:
                            old_task.cancel()
                            await asyncio.gather(old_task, return_exceptions=True)
                        else:
                            async def _await_existing(p: int = pg, task: asyncio.Task[Any] = old_task) -> None:
                                try:
                                    anns = await task
                                    job["completed_pages"] += 1
                                    if isinstance(anns, list):
                                        job["annotations_added"] += len(anns)
                                except asyncio.CancelledError:
                                    raise
                                except Exception as exc:
                                    job["completed_pages"] += 1
                                    job["failed_pages"] += 1
                                    job["last_error"] = (str(exc).strip() or f"第 {p} 页扫描失败")[:300]

                            page_tasks.append(asyncio.create_task(_await_existing()))
                            continue

                    async def _run_page(page_num: int = pg, key_tuple: tuple[str, str, str, int] = k) -> list[dict[str, Any]]:
                        try:
                            async with local_sem, self._global_sem:
                                anns = await self.annotate_page(
                                    snapshot,
                                    wiki_id=wid,
                                    entity_path=ep,
                                    filing_path=fp,
                                    page_number=page_num,
                                    source_mode="full_scan",
                                    force=bool(force or retry_failed_only),
                                    profile_id=profile_id,
                                )
                                job["completed_pages"] += 1
                                job["annotations_added"] += len(anns)
                                return anns
                        except asyncio.CancelledError:
                            raise
                        except Exception as exc:
                            job["completed_pages"] += 1
                            job["failed_pages"] += 1
                            job["last_error"] = (str(exc).strip() or exc.__class__.__name__)[:300]
                            return []
                        finally:
                            self._inflight.pop(key_tuple, None)

                    pt = asyncio.create_task(_run_page())
                    self._inflight[k] = pt
                    page_tasks.append(pt)

                await asyncio.gather(*page_tasks)
                job["running"] = False
                job["finished_at"] = utc_now_iso()
            except asyncio.CancelledError:
                for pt in page_tasks:
                    if not pt.done():
                        pt.cancel()
                if page_tasks:
                    await asyncio.gather(*page_tasks, return_exceptions=True)
                job["cancelled"] = True
                job["running"] = False
                job["finished_at"] = utc_now_iso()
                raise
            finally:
                if self._job_tasks.get(doc_key) is asyncio.current_task():
                    self._job_tasks.pop(doc_key, None)

        jt = asyncio.create_task(_job_runner())
        self._job_tasks[doc_key] = jt
        return dict(job)

    async def cancel_scan(self, *, wiki_id: str, entity_path: str, filing_path: str) -> dict[str, Any]:
        wid = wiki_id.strip()
        ep = (entity_path or "").strip()
        fp = filing_path.strip()
        doc_key = (wid, ep, fp)

        to_cancel: list[asyncio.Task[Any]] = []
        jt = self._job_tasks.pop(doc_key, None)
        if jt is not None and not jt.done():
            jt.cancel()
            to_cancel.append(jt)

        for k, task in list(self._inflight.items()):
            if k[0] == wid and k[1] == ep and k[2] == fp and not task.done():
                task.cancel()
                to_cancel.append(task)

        if to_cancel:
            await asyncio.gather(*to_cancel, return_exceptions=True)

        job = self._jobs.get(doc_key)
        if job is not None:
            job["cancelled"] = True
            job["running"] = False
            job["finished_at"] = utc_now_iso()
        return {"ok": True, "job": dict(job) if job else None}

    async def shutdown(self) -> None:
        tasks: list[asyncio.Task[Any]] = [t for t in self._job_tasks.values() if not t.done()]
        tasks.extend(t for t in self._inflight.values() if not t.done())
        for t in tasks:
            t.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._job_tasks.clear()
        self._inflight.clear()
        self._doc_sems.clear()

