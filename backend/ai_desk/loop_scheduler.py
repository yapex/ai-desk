"""Built-in serial asyncio loop scheduler & night-shift jobs (disabled by default)."""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable

from .config import Settings
from .db import DeskStore, utc_now_iso
from .inbox_store import InboxStore
from .inbox_triage import infer_topic_cluster, triage_inbox_document
from .llm import complete_llm_prompt
from .nightly_curator import run_nightly_curation
from .primary_watch import run_primary_watch
from .rag_context import collect_federated_citations, collect_wiki_citations
from .wiki_index import WikiIndexManager, WikiIndexSnapshot

logger = logging.getLogger(__name__)

VALID_JOB_KEYS = ("daily_sprout", "nightly_curate", "cluster_mature", "conflict_scan", "primary_watch")
SCHEDULE_FAILURE_COOLDOWN_MIN = 30
SCHEDULE_MAX_DAILY_RETRIES = 3


def _parse_iso_dt(raw: str) -> datetime | None:
    s = (raw or "").strip()
    if not s:
        return None
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _is_in_cooldown(last_sprouted_at: str, cooldown_days: int, now_dt: datetime) -> bool:
    prev = _parse_iso_dt(last_sprouted_at)
    if prev is None:
        return False
    cur = now_dt if now_dt.tzinfo is not None else now_dt.replace(tzinfo=timezone.utc)
    return (cur - prev) < timedelta(days=max(1, cooldown_days))


def _resolve_main_wiki(store: DeskStore, target_wiki_id: str) -> dict[str, Any] | None:
    wid = (target_wiki_id or "").strip()
    if wid:
        w = store.get_wiki(wid)
        if w and w.get("exists"):
            return w
    ob = store.get_wiki("yapex_ob")
    if ob and ob.get("exists"):
        return ob
    for w in store.list_wikis():
        if w.get("exists"):
            return w
    return None


def _pick_sprout_candidates(
    store: DeskStore,
    index_mgr: WikiIndexManager,
    wiki: dict[str, Any],
    *,
    cooldown_days: int,
    now_dt: datetime,
    max_items: int,
) -> list[tuple[dict[str, Any], WikiIndexSnapshot, str]]:
    """Priority: (1) unmined raw/ideas/未分类 -> (2) other raw/ideas & daily -> (3) stale concepts/entities -> (4) linked buffett concepts."""
    states = store.list_knowledge_card_states()
    snap = index_mgr.get_snapshot(wiki)
    wid = wiki["id"]

    tier1: list[tuple[str, dict[str, Any], WikiIndexSnapshot, str]] = []
    tier2: list[tuple[str, dict[str, Any], WikiIndexSnapshot, str]] = []
    tier3: list[tuple[str, dict[str, Any], WikiIndexSnapshot, str]] = []
    tier4: list[tuple[str, dict[str, Any], WikiIndexSnapshot, str]] = []

    for rp, rec in snap.pages.items():
        if rec.is_archived or "归档" in rp:
            continue
        st = states.get((wid, rp)) or {}
        if st.get("verdict") == "dismissed":
            continue
        if _is_in_cooldown(str(st.get("last_sprouted_at") or ""), cooldown_days, now_dt):
            continue
        sort_key = f"{rec.updated or rec.created or '0000-00-00'}:{rp}"
        if rp.startswith("raw/ideas/未分类/"):
            tier1.append((sort_key, wiki, snap, rp))
        elif rp.startswith(("raw/ideas/", "raw/daily/")):
            tier2.append((sort_key, wiki, snap, rp))
        elif rec.page_type in ("concept", "entity", "topic") and not rec.is_raw:
            tier3.append((sort_key, wiki, snap, rp))

    for lid in wiki.get("linked_wiki_ids") or []:
        lw = store.get_wiki(str(lid))
        if not lw or not lw.get("exists") or lw["id"] == wid:
            continue
        try:
            lsnap = index_mgr.get_snapshot(lw)
        except Exception:
            continue
        for rp, rec in lsnap.pages.items():
            if rec.is_archived or not (rp.startswith(("wiki/concepts/", "concepts/"))):
                continue
            st = states.get((lw["id"], rp)) or {}
            if st.get("verdict") == "dismissed":
                continue
            if _is_in_cooldown(str(st.get("last_sprouted_at") or ""), cooldown_days, now_dt):
                continue
            sort_key = f"{rec.updated or rec.created or '0000-00-00'}:{rp}"
            tier4.append((sort_key, lw, lsnap, rp))

    ordered: list[tuple[dict[str, Any], WikiIndexSnapshot, str]] = []
    for bucket in (tier1, tier2, tier3, tier4):
        bucket.sort(key=lambda x: x[0])
        for _, w, s, rp in bucket:
            ordered.append((w, s, rp))
            if len(ordered) >= max_items:
                return ordered
    return ordered


def _heuristic_sprout_markdown(
    *,
    title: str,
    rel_path: str,
    wiki_name: str,
    body: str,
    related_lines: list[str],
    cluster: str,
) -> str:
    excerpt = re.sub(r"\s+", " ", body).strip()[:320]
    rel_block = "\n".join(related_lines) if related_lines else "- 暂无直接命中关联页，建议入库时手工补 2 条出链。"
    return (
        f"# [发芽] {title}\n\n"
        f"> 唤醒来源：`{wiki_name}` / `{rel_path}` · 主题簇：`{cluster}`\n\n"
        f"## 原文核心摘录\n\n{excerpt}\n\n"
        f"## 一、正向发散\n\n"
        f"- **种子命题**：围绕「{title}」提炼可跨案例复用的底层机制，而不是停留在单次案例。\n"
        f"- **纵深类比**：可对照历史上的网络迁移、渠道密度切换或资本周期扩张，核验该规律是否跨周期成立。\n\n"
        f"## 二、逆向拆解（边界与失效区）\n\n"
        f"- **它不是什么**：区分「结果指标（如短期份额/高利润）」与「结构性原因（成本结构/转换成本）」。\n"
        f"- **失效边界**：当技术前提、监管框架或供给结构发生剧变时，原逻辑可能失效。\n"
        f"- **反直觉追问**：如果把这条结论反过来想，反面在什么场景下反而更有效？\n\n"
        f"## 三、本库实证与历史回看\n\n"
        f"{rel_block}\n\n"
        f"## 四、织网建议\n\n"
        f"- 建议落位：评估是否合并至主题簇「{cluster}」对应活页，或丢弃清零存量。\n"
    )


class LoopSchedulerManager:
    """Single-threaded serial asyncio loop scheduler running inside FastAPI lifespan."""

    def __init__(
        self,
        settings: Settings,
        store: DeskStore,
        inbox: InboxStore,
        index_mgr: WikiIndexManager,
        *,
        research_orch: Any | None = None,
        llm_fn: Callable[[str], Awaitable[str]] | None = None,
        tick_interval_sec: float = 60.0,
    ) -> None:
        self.settings = settings
        self.store = store
        self.inbox = inbox
        self.index_mgr = index_mgr
        self.research_orch = research_orch
        self.llm_fn = llm_fn
        self.tick_interval_sec = max(5.0, float(tick_interval_sec))
        self._lock = asyncio.Lock()
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._task = asyncio.create_task(self._loop(), name="ai-desk-loop-scheduler")

    async def shutdown(self) -> None:
        if self._task is None:
            return
        self._task.cancel()
        try:
            await self._task
        except asyncio.CancelledError:
            pass
        self._task = None

    async def _loop(self) -> None:
        while True:
            try:
                await self.tick_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Loop scheduler tick failed: %s", exc)
            await asyncio.sleep(self.tick_interval_sec)

    def _has_active_research_run(self) -> bool:
        if self.research_orch is None:
            return False
        try:
            runs = self.store.list_research_runs(limit=10)
            return any(str(r.get("status") or "") == "running" for r in runs)
        except Exception:
            return False

    def _should_backoff_scheduled_job(
        self,
        job_key: str,
        today_str: str,
        cur: datetime,
    ) -> bool:
        """Prevent tight 60s retry storms when a scheduled job fails without advancing last_run_date."""
        try:
            recent = self.store.list_loop_job_runs(job_key=job_key, limit=20)
        except Exception:
            return False
        today_sched_errors = [
            r
            for r in recent
            if str(r.get("run_date") or "") == today_str
            and str(r.get("trigger") or "") == "schedule"
            and str(r.get("status") or "") == "error"
        ]
        if not today_sched_errors:
            return False
        if len(today_sched_errors) >= SCHEDULE_MAX_DAILY_RETRIES:
            return True
        latest_ts = _parse_iso_dt(
            str(today_sched_errors[0].get("finished_at") or today_sched_errors[0].get("started_at") or "")
        )
        if latest_ts is None:
            return False
        cur_utc = cur.astimezone(timezone.utc) if cur.tzinfo is not None else cur.replace(tzinfo=timezone.utc)
        return (cur_utc - latest_ts) < timedelta(minutes=SCHEDULE_FAILURE_COOLDOWN_MIN)

    async def tick_once(self, *, now: datetime | None = None) -> list[dict[str, Any]]:
        """Evaluate scheduled jobs for current local time; strictly enforces daily watermark and failure backoff."""
        prefs = self.store.get_loop_scheduler_prefs()
        if not prefs.get("enabled"):
            return []
        if self._has_active_research_run():
            return []
        cur = now or datetime.now()
        today_str = cur.strftime("%Y-%m-%d")
        cur_hhmm = cur.strftime("%H:%M")

        executed: list[dict[str, Any]] = []
        for job_key in VALID_JOB_KEYS:
            job_cfg = (prefs.get("jobs") or {}).get(job_key) or {}
            if not job_cfg.get("enabled"):
                continue
            target_time = str(job_cfg.get("time") or "07:30")
            if cur_hhmm < target_time:
                continue
            if str(job_cfg.get("last_run_date") or "") == today_str:
                continue
            if self._should_backoff_scheduled_job(job_key, today_str, cur):
                continue
            run_rec = await self.run_job(job_key, trigger="schedule", now=cur)
            executed.append(run_rec)
        return executed

    async def _invoke_llm(self, prompt: str, title: str) -> str:
        if self.llm_fn is not None:
            try:
                return (await self.llm_fn(prompt)).strip()
            except Exception:
                return ""
        try:
            profile = self.store.resolve_llm_profile("qa")
            if profile and profile.get("protocol") in ("openai_compatible", "gemini", "anthropic"):
                if profile.get("api_key") or not profile.get("requires_api_key", True):
                    return (
                        await complete_llm_prompt(
                            self.settings,
                            profile,
                            system_instruction="你是严谨的投资与认知知识库夜班编辑，结论前置、注重反证边界。",
                            prompt=prompt,
                            title=title,
                            temperature=0.35,
                        )
                    ).strip()
        except Exception:
            pass
        return ""

    async def run_job(
        self,
        job_key: str,
        *,
        trigger: str = "manual",
        now: datetime | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        if job_key not in VALID_JOB_KEYS:
            raise ValueError(f"Unknown loop job: {job_key}")
        cur = now or datetime.now()
        today_str = cur.strftime("%Y-%m-%d")
        started_at = utc_now_iso()

        async with self._lock:
            try:
                prefs = self.store.get_loop_scheduler_prefs()
                if job_key == "daily_sprout":
                    res = await self._run_daily_sprout(prefs, cur, today_str)
                elif job_key == "nightly_curate":
                    res = await self._run_nightly_curate(prefs, trigger)
                elif job_key == "cluster_mature":
                    res = await self._run_cluster_mature(prefs, today_str)
                elif job_key == "primary_watch":
                    res = await self._run_primary_watch(prefs, today_str, dry_run=dry_run)
                else:
                    res = await self._run_conflict_scan(prefs, today_str)

                job_status = str(res.get("status") or "done")
                advance_date = bool(res.get("advance_run_date", True)) and not dry_run
                if advance_date:
                    self.store.save_loop_scheduler_prefs(
                        {"jobs": {job_key: {"last_run_date": today_str}}}
                    )
                err_text = ""
                errs = res.get("errors") or []
                if isinstance(errs, list) and errs:
                    err_text = "; ".join(
                        f"{e.get('code', 'ERR')}:{e.get('message', '')}"
                        for e in errs[:5]
                        if isinstance(e, dict)
                    )[:400]
                run_summary = str(res["summary"])
                if dry_run and not run_summary.startswith("[dry-run]"):
                    run_summary = f"[dry-run] {run_summary}"
                return self.store.create_loop_job_run(
                    job_key=job_key,
                    trigger=trigger,
                    run_date=today_str,
                    status=job_status,
                    summary=run_summary,
                    created_count=0 if dry_run else res["created_count"],
                    items=res["items"],
                    error=err_text,
                    started_at=started_at,
                )
            except Exception as exc:
                logger.exception("Loop job %s failed", job_key)
                return self.store.create_loop_job_run(
                    job_key=job_key,
                    trigger=trigger,
                    run_date=today_str,
                    status="error",
                    summary=f"任务失败：{str(exc)[:180]}",
                    created_count=0,
                    items=[],
                    error=str(exc)[:400],
                    started_at=started_at,
                )

    async def _run_primary_watch(
        self,
        prefs: dict[str, Any],
        today_str: str,
        *,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        job_cfg = (prefs.get("jobs") or {}).get("primary_watch") or {}
        target_wiki_id = str(prefs.get("target_wiki_id") or "yapex_ob")
        return await run_primary_watch(
            self.settings,
            self.store,
            self.inbox,
            self.index_mgr,
            job_cfg=job_cfg,
            target_wiki_id=target_wiki_id,
            dry_run=dry_run,
            today=today_str,
            summary_llm_fn=self.llm_fn,
            triage_fn=self._best_effort_triage,
        )

    async def _best_effort_triage(self, doc_id: str, wiki_id: str) -> None:
        if not doc_id:
            return
        try:
            await triage_inbox_document(
                self.settings,
                self.store,
                self.inbox,
                self.index_mgr,
                doc_id,
                wiki_id=wiki_id,
            )
        except Exception as exc:
            logger.debug("Auto triage skipped for %s: %s", doc_id, exc)

    async def _run_daily_sprout(
        self,
        prefs: dict[str, Any],
        now_dt: datetime,
        today_str: str,
    ) -> dict[str, Any]:
        main_wiki = _resolve_main_wiki(self.store, str(prefs.get("target_wiki_id") or "yapex_ob"))
        if main_wiki is None:
            return {"summary": "未找到可用 Wiki", "created_count": 0, "items": []}
        job_cfg = (prefs.get("jobs") or {}).get("daily_sprout") or {}
        max_items = max(1, min(int(job_cfg.get("max_items") or 1), 5))
        cooldown_days = int(prefs.get("cooldown_days") or 90)

        candidates = _pick_sprout_candidates(
            self.store,
            self.index_mgr,
            main_wiki,
            cooldown_days=cooldown_days,
            now_dt=now_dt,
            max_items=max_items,
        )
        if not candidates:
            return {"summary": "当前无冷却期外可唤醒的卡片", "created_count": 0, "items": []}

        items: list[dict[str, Any]] = []
        created_count = 0
        main_snap = self.index_mgr.get_snapshot(main_wiki)

        for src_wiki, src_snap, rel_path in candidates:
            rec = src_snap.pages[rel_path]
            body = (rec.body_markdown or rec.plain_text or rec.title).strip()
            cluster = infer_topic_cluster(f"{rec.title}\n{body[:2000]}", rec.tags)

            _, pub_cits = await collect_wiki_citations(
                self.settings,
                main_wiki,
                main_snap,
                query=f"{rec.title} {cluster}"[:200],
                exclude_paths={rel_path} if src_wiki["id"] == main_wiki["id"] else set(),
                limit=3,
                snippet_limit=300,
            )
            linked_targets: list[tuple[dict[str, Any], WikiIndexSnapshot]] = []
            for lid in main_wiki.get("linked_wiki_ids") or []:
                lw = self.store.get_wiki(str(lid))
                if lw and lw.get("exists") and lw["id"] != main_wiki["id"]:
                    try:
                        linked_targets.append((lw, self.index_mgr.get_snapshot(lw)))
                    except Exception:
                        pass
            if linked_targets:
                _, ref_cits = await collect_federated_citations(
                    self.settings,
                    linked_targets,
                    query=rec.title[:160],
                    max_total=2,
                    snippet_limit=260,
                )
            else:
                ref_cits = []

            related_lines = [
                f"- [[{c['rel_path']}|{c['title']}]]：{str(c.get('snippet') or '')[:100]}"
                for c in [*pub_cits, *ref_cits][:5]
            ]

            prompt = (
                "请对以下知识库旧笔记做四段式发芽（正向发散 / 逆向拆解 / 本库实证与历史回看 / 织网建议），"
                "严禁虚构财务数字，直接输出 Markdown 正文。\n\n"
                f"来源：{src_wiki['name']} / {rel_path}\n标题：{rec.title}\n正文：\n{body[:3000]}\n\n"
                "库内相关条目：\n" + ("\n".join(related_lines) or "无")
            )
            llm_md = await self._invoke_llm(prompt, f"夜班发芽 · {rec.title[:24]}")
            final_md = llm_md if llm_md else _heuristic_sprout_markdown(
                title=rec.title,
                rel_path=rel_path,
                wiki_name=src_wiki["name"],
                body=body,
                related_lines=related_lines,
                cluster=cluster,
            )
            if not final_md.startswith("#"):
                final_md = f"# [发芽] {rec.title}\n\n> 唤醒来源：`{src_wiki['name']}` / `{rel_path}`\n\n{final_md}"

            source_key = f"sprout:{src_wiki['id']}:{rel_path}:{today_str}"
            doc = self.inbox.submit_document(
                content=final_md,
                format="markdown",
                title=f"[发芽] {rec.title}",
                source_key=source_key,
                source_hint="夜班发芽",
                ingest_meta={
                    "loop_channel": "sprout",
                    "origin_wiki_id": src_wiki["id"],
                    "origin_rel_path": rel_path,
                    "topic_cluster": cluster,
                    "target_wiki_id": main_wiki["id"],
                    "intent": "raw",
                    "page_type": "idea",
                    "category": "随机漫步",
                },
            )
            self.store.upsert_knowledge_card_state(
                wiki_id=src_wiki["id"],
                rel_path=rel_path,
                last_sprouted_at=utc_now_iso(),
            )
            await self._best_effort_triage(doc["doc_id"], main_wiki["id"])
            created_count += 1
            items.append(
                {
                    "doc_id": doc["doc_id"],
                    "title": doc["title"],
                    "origin_wiki_id": src_wiki["id"],
                    "origin_rel_path": rel_path,
                }
            )
        return {
            "summary": f"已唤醒并生成 {created_count} 篇发芽稿件投递收件箱",
            "created_count": created_count,
            "items": items,
        }

    async def _run_nightly_curate(self, prefs: dict[str, Any], trigger: str) -> dict[str, Any]:
        from .knowledge_cards import promote_card_notes_to_inbox

        c_rec = await run_nightly_curation(
            self.settings,
            self.store,
            self.inbox,
            self.index_mgr,
            trigger=trigger,
            mode_override="inbox_review",
        )
        items = list(c_rec.get("items") or [])
        created_count = int(c_rec.get("extracted_count") or 0)
        main_wiki = _resolve_main_wiki(self.store, str(prefs.get("target_wiki_id") or "yapex_ob"))
        if main_wiki is not None:
            for it in items:
                if it.get("action") == "queued_inbox" and it.get("doc_id"):
                    await self._best_effort_triage(str(it["doc_id"]), main_wiki["id"])

            open_notes = self.store.list_knowledge_card_notes(
                scope_type="wiki",
                wiki_id=main_wiki["id"],
                status="open",
                limit=100,
            )
            seen_targets: list[str] = []
            for n in open_notes:
                tid = str(n["target_id"])
                if tid not in seen_targets:
                    seen_targets.append(tid)
            for rel_path in seen_targets:
                try:
                    promoted = promote_card_notes_to_inbox(
                        self.settings,
                        self.store,
                        self.inbox,
                        self.index_mgr,
                        wiki_id=main_wiki["id"],
                        rel_path=rel_path,
                    )
                except ValueError:
                    continue
                doc = promoted["doc"]
                await self._best_effort_triage(doc["doc_id"], main_wiki["id"])
                created_count += 1
                items.append({"doc_id": doc["doc_id"], "title": doc["title"], "origin_rel_path": rel_path})

        return {
            "summary": f"已扫描 {c_rec.get('scanned_threads', 0)} 段会话，沉淀 {created_count} 项进收件箱",
            "created_count": created_count,
            "items": items,
        }

    async def _run_cluster_mature(self, prefs: dict[str, Any], today_str: str) -> dict[str, Any]:
        from .knowledge_cards import build_wiki_cards

        main_wiki = _resolve_main_wiki(self.store, str(prefs.get("target_wiki_id") or "yapex_ob"))
        if main_wiki is None:
            return {"summary": "未找到可用 Wiki", "created_count": 0, "items": []}
        job_cfg = (prefs.get("jobs") or {}).get("cluster_mature") or {}
        max_items = max(1, min(int(job_cfg.get("max_items") or 1), 5))
        main_snap = self.index_mgr.get_snapshot(main_wiki)

        proj = build_wiki_cards(
            self.settings,
            self.store,
            self.index_mgr,
            main_wiki["id"],
            include_linked=False,
            verdict="active",
            limit=400,
        )
        by_cluster: dict[str, list[dict[str, Any]]] = {}
        for c in proj.get("cards") or []:
            if c["kind"] != "unmined_spark" and c["verdict"] != "useful":
                continue
            cl = str(c.get("topic_cluster") or "")
            if not cl or cl == "待归类灵感":
                continue
            by_cluster.setdefault(cl, []).append(c)

        existing_concepts = {
            rec.title: rec
            for rec in main_snap.pages.values()
            if not rec.is_archived and rec.page_type == "concept"
        }

        items: list[dict[str, Any]] = []
        created_count = 0
        for cluster_name, cards in sorted(by_cluster.items(), key=lambda x: -len(x[1])):
            if len(cards) < 3:
                continue
            existing_rec = existing_concepts.get(cluster_name)
            intent = "update_live" if existing_rec is not None else "new_topic"
            if existing_rec is not None:
                newest_spark = max((c.get("updated") or "" for c in cards), default="")
                if (existing_rec.updated or "") >= newest_spark and newest_spark:
                    continue

            bullets = "\n".join(
                f"- [[{c['rel_path']}|{c['title']}]]：{c['summary']}" for c in cards[:8]
            )
            prompt = (
                f"请将以下围绕主题簇「{cluster_name}」积累的 {len(cards)} 条碎片合成为一张四段式概念活页草案：\n"
                "① 核心命题（一句话断语）\n② 适用边界与反例（它不是什么 / 在哪失效）\n"
                "③ 本库实战判例指针（保留 wikilink）\n④ 实战出口（可用于哪些分析步骤）。\n\n"
                f"素材：\n{bullets}"
            )
            llm_md = await self._invoke_llm(prompt, f"聚类催熟 · {cluster_name}")
            md = llm_md or (
                f"# {cluster_name}\n\n"
                f"> 由 {len(cards)} 条未归档碎片自动催熟合并（{today_str}）\n\n"
                f"## ① 核心命题\n\n"
                f"- 汇总围绕「{cluster_name}」的核心规律与判据，待复核精炼为一句可证伪断语。\n\n"
                f"## ② 适用边界与反例\n\n"
                f"- 适用前提：结合下方碎片中的正向条件与市场环境。\n"
                f"- 失效边界：严防把周期顺风或一次性提价误判为结构性壁垒。\n\n"
                f"## ③ 本库实战判例指针\n\n{bullets}\n\n"
                f"## ④ 实战出口\n\n"
                f"- 供 3R 分析、财报拆解与排雷核查时作为跨公司对照标尺调用。\n"
            )
            source_key = f"mature:{main_wiki['id']}:{cluster_name}:{today_str}"
            doc = self.inbox.submit_document(
                content=md,
                format="markdown",
                title=f"[催熟] {cluster_name} 概念草案",
                source_key=source_key,
                source_hint="聚类催熟",
                ingest_meta={
                    "loop_channel": "mature",
                    "topic_cluster": cluster_name,
                    "target_wiki_id": main_wiki["id"],
                    "intent": intent,
                    "page_type": "concept",
                    "target_name": cluster_name,
                    "source_cards": [c["rel_path"] for c in cards[:8]],
                },
            )
            await self._best_effort_triage(doc["doc_id"], main_wiki["id"])
            created_count += 1
            items.append(
                {
                    "doc_id": doc["doc_id"],
                    "title": doc["title"],
                    "topic_cluster": cluster_name,
                    "card_count": len(cards),
                    "intent": intent,
                }
            )
            if created_count >= max_items:
                break

        return {
            "summary": f"主题簇催熟完成：生成 {created_count} 份概念草案进收件箱",
            "created_count": created_count,
            "items": items,
        }

    async def _run_conflict_scan(self, prefs: dict[str, Any], today_str: str) -> dict[str, Any]:
        from .knowledge_cards import build_wiki_cards

        main_wiki = _resolve_main_wiki(self.store, str(prefs.get("target_wiki_id") or "yapex_ob"))
        if main_wiki is None:
            return {"summary": "未找到可用 Wiki", "created_count": 0, "items": []}
        job_cfg = (prefs.get("jobs") or {}).get("conflict_scan") or {}
        max_items = max(1, min(int(job_cfg.get("max_items") or 2), 5))
        conflict_cues = ("冲突", "证伪", "下降", "下滑", "承压", "转负", "反转", "失效", "恶化", "风险", "推翻")

        proj = build_wiki_cards(
            self.settings,
            self.store,
            self.index_mgr,
            main_wiki["id"],
            include_linked=False,
            verdict="active",
            limit=300,
        )
        cards = proj.get("cards") or []
        anchors = [c for c in cards if c["kind"] in ("entity_verdict", "concept")]
        sparks = [c for c in cards if c["kind"] == "unmined_spark"]
        sparks.sort(key=lambda c: c.get("updated") or "", reverse=True)

        existing_qs = {q["title"].lower()[:50] for q in self.store.list_knowledge_questions(limit=200)}
        items: list[dict[str, Any]] = []
        created_count = 0

        for sp in sparks:
            hay = f"{sp['title']} {sp['summary']}"
            if not any(cue in hay for cue in conflict_cues):
                continue
            matched_anchor = next(
                (a for a in anchors if len(a["title"]) >= 2 and a["title"] in hay),
                None,
            )
            if matched_anchor is None:
                continue

            q_title = f"冲突待裁决：{matched_anchor['title']} vs {sp['title'][:40]}"
            md = (
                f"# 🔴 [冲突裁决] {matched_anchor['title']} vs {sp['title']}\n\n"
                f"> 检测到新近碎片与活页首屏判定存在张力（{today_str}）。\n\n"
                f"## 一、矛盾双方并列（禁止平均）\n\n"
                f"- **现有活页判定**（`{matched_anchor['rel_path']}`）：{matched_anchor['summary']}\n"
                f"- **新近挑战证据**（`{sp['rel_path']}`）：{sp['summary']}\n\n"
                f"## 二、建议修订留痕草稿\n\n"
                f"```markdown\n"
                f"CONFLICT: [{matched_anchor['title']} 活页] {matched_anchor['summary'][:80]} vs [{sp['title']}] {sp['summary'][:80]}\n"
                f"```\n\n"
                f"若新证据实锤，请改写为：`was <旧口径> until {today_str}，per [[{sp['rel_path']}|{sp['title']}]]`。\n"
            )
            doc = self.inbox.submit_document(
                content=md,
                format="markdown",
                title=f"🔴 [冲突裁决] {matched_anchor['title']} vs {sp['title'][:28]}",
                source_key=f"conflict:{main_wiki['id']}:{matched_anchor['rel_path']}:{sp['rel_path']}:{today_str}",
                source_hint="冲突裁决",
                ingest_meta={
                    "loop_channel": "conflict",
                    "origin_rel_path": sp["rel_path"],
                    "target_rel_path": matched_anchor["rel_path"],
                    "target_wiki_id": main_wiki["id"],
                    "intent": "update_live",
                    "page_type": "entity" if matched_anchor["kind"] == "entity_verdict" else "concept",
                    "target_name": matched_anchor["title"],
                },
            )
            await self._best_effort_triage(doc["doc_id"], main_wiki["id"])
            if q_title.lower()[:50] not in existing_qs:
                existing_qs.add(q_title.lower()[:50])
                self.store.create_knowledge_question(
                    title=q_title,
                    detail=f"对比 `{matched_anchor['rel_path']}` 与 `{sp['rel_path']}`",
                    source_type="conflict_scan",
                    source_ref=sp["rel_path"],
                    company=matched_anchor["title"] if matched_anchor["kind"] == "entity_verdict" else "",
                    topic_cluster=matched_anchor["topic_cluster"],
                )
            created_count += 1
            items.append(
                {
                    "doc_id": doc["doc_id"],
                    "title": doc["title"],
                    "anchor": matched_anchor["rel_path"],
                    "spark": sp["rel_path"],
                }
            )
            if created_count >= max_items:
                break

        return {
            "summary": f"冲突巡检完成：检出 {created_count} 组冲突裁决卡",
            "created_count": created_count,
            "items": items,
        }
