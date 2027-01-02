"""Primary Info Watch engine: Layer A (deterministic L1 filings) + Layer B (gated web IR)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import subprocess
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import urlsplit

from .config import Settings, WEB_RESEARCH_PROTOCOLS
from .db import DeskStore, utc_now_iso
from .desk_logger import emit_service_event
from .gemini_dock_bridge import GeminiDockError, check_gemini_dock_health
from .inbox_store import InboxStore
from .inbox_url import assert_safe_public_host, validate_and_normalize_url
from .llm import complete_llm_prompt, extract_json_from_llm
from .primary_watch_pool import select_watch_targets
from .research_fastpath import ChannelRouter

logger = logging.getLogger(__name__)


class WebResearchUnavailableError(RuntimeError):
    """Raised when Layer B web-enabled research backend is unconfigured or unreachable."""


NOISE_COMMUNITY_DOMAINS: tuple[str, ...] = (
    "xueqiu.com",
    "guba.eastmoney.com",
    "weibo.com",
    "zhihu.com",
    "toutiao.com",
    "tieba.baidu.com",
    "baijiahao.baidu.com",
)

_HK_NEXT_DAY_RE = re.compile(r"翌日披露报表|Next Day Disclosure Return", re.IGNORECASE)

_NOISE_PATTERNS_HK: tuple[re.Pattern[str], ...] = (
    re.compile(r"证券变动月报表|月报表|Monthly Return", re.IGNORECASE),
    re.compile(r"委任代表表格|代表委任表格|Proxy Form", re.IGNORECASE),
    re.compile(r"股东周年大会通告|股东周年大会通函|Notice of Annual General Meeting", re.IGNORECASE),
    re.compile(r"展示文件|Display Document", re.IGNORECASE),
)

_NOISE_PATTERNS_CN: tuple[re.Pattern[str], ...] = (
    re.compile(r"理财产品|委托理财|现金管理", re.IGNORECASE),
    re.compile(r"担保进展|对外担保的进展", re.IGNORECASE),
    re.compile(r"独立董事候选人|独立董事提名人", re.IGNORECASE),
    re.compile(r"法律意见书|股东大会会议通知|召开.*股东大会", re.IGNORECASE),
    re.compile(r"英文版|取消公告", re.IGNORECASE),
)

_EARNINGS_RE = re.compile(
    r"年报|年度报告|中报|中期报告|半年度报告|季报|季度报告|业绩公告|业绩预告|业绩快报|盈喜|盈警|"
    r"季度业绩|中期业绩|年度业绩|季度业务|运营数据|10-K|10-Q|20-F|6-K|Earnings|Quarterly Results|Annual Results",
    re.IGNORECASE,
)
_CAPITAL_RE = re.compile(
    r"回购|购回|注销|分红|派息|股息|利润分配|权益分派|翌日披露|增发|可转债|发债|配售|供股|资本配置|Repurchase|Dividend|Buyback",
    re.IGNORECASE,
)
_GOVERNANCE_RE = re.compile(
    r"高管|董事|主席|总裁|首席执行官|CEO|CFO|增持|减持|关联交易|股权激励|购股权|受限制股份|"
    r"DEF\s*14A|监管函|问询函|关注函|诉讼|仲裁|处罚|调查|辞任|委任|变更",
    re.IGNORECASE,
)
_MATERIAL_RE = re.compile(
    r"重大合同|并购|收购|出售|资产剥离|战略合作|重大投资|对外投资|重组|分拆|8-K|Acquisition|Merger|Divestiture",
    re.IGNORECASE,
)
_DATE_RE = re.compile(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})")


def _normalize_date_str(raw: str) -> str:
    s = (raw or "").strip()
    m = _DATE_RE.search(s)
    if not m:
        return ""
    try:
        d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        return d.isoformat()
    except ValueError:
        return ""


def _parse_date_safe(raw: str) -> date | None:
    norm = _normalize_date_str(raw)
    if not norm:
        return None
    try:
        return date.fromisoformat(norm)
    except ValueError:
        return None


def _normalize_title_for_hash(title: str) -> str:
    s = re.sub(r"\s+", "", (title or "").strip().lower())
    s = re.sub(r"[^\w\u4e00-\u9fff]", "", s)
    return s


def compute_event_fingerprints(
    canonical_code: str,
    *,
    url: str = "",
    title: str = "",
    published_at: str = "",
) -> tuple[str, str]:
    """Compute (url_hash, title_hash) dual fingerprints for deduplication."""
    code = (canonical_code or "").strip()
    url_hash = ""
    raw_url = (url or "").strip()
    if raw_url:
        try:
            _, canon_url = validate_and_normalize_url(raw_url)
        except Exception:
            canon_url = raw_url
        url_hash = hashlib.sha256(f"{code}|{canon_url}".encode("utf-8")).hexdigest()

    norm_title = _normalize_title_for_hash(title)
    pub = _normalize_date_str(published_at) or (published_at or "").strip()[:10]
    title_hash = ""
    if norm_title:
        title_hash = hashlib.sha256(f"{code}|{norm_title}|{pub}".encode("utf-8")).hexdigest()
    return url_hash, title_hash


def classify_and_filter_l1_notice(
    notice: dict[str, Any],
    market: str,
) -> tuple[bool, str, bool]:
    """Deterministic L1 notice classifier & noise filter.

    Returns (keep, event_type, is_hk_next_day_disclosure).
    """
    title = str(notice.get("title") or notice.get("TITLE") or "").strip()
    form = str(notice.get("form") or "").strip().upper()
    items = str(notice.get("items") or "").strip()
    mkt = (market or "").strip().upper()
    if not title and not form:
        return False, "", False

    # HK next-day disclosure return -> keep and mark for daily aggregation
    if _HK_NEXT_DAY_RE.search(title):
        return True, "capital", True

    # Noise blacklists by market
    if mkt == "HK":
        for pat in _NOISE_PATTERNS_HK:
            if pat.search(title):
                return False, "", False
        if "海外监管公告" in title and not (
            _EARNINGS_RE.search(title) or _CAPITAL_RE.search(title) or _MATERIAL_RE.search(title)
        ):
            return False, "", False
    elif mkt == "CN":
        for pat in _NOISE_PATTERNS_CN:
            if pat.search(title):
                return False, "", False
        if "摘要" in title and not _EARNINGS_RE.search(title):
            return False, "", False
    elif mkt == "US":
        if form in ("S-8", "S-8 POS"):
            return False, "", False
        if form in ("4", "4/A", "144", "FORM 4", "FORM 144"):
            if not re.search(r"major|block|significant|concentrated|重大|集中", title, re.IGNORECASE):
                return False, "", False
        if form == "8-K" and items and items.strip() == "9.01" and not (
            _EARNINGS_RE.search(title) or _MATERIAL_RE.search(title) or _GOVERNANCE_RE.search(title)
        ):
            return False, "", False

    # High-value whitelist classification
    hay = f"{form} {title}"
    if form in ("10-K", "10-Q", "20-F", "6-K") or _EARNINGS_RE.search(hay):
        return True, "earnings", False
    if _CAPITAL_RE.search(hay):
        return True, "capital", False
    if form in ("DEF 14A", "DEFA14A") or _GOVERNANCE_RE.search(hay):
        return True, "governance", False
    if form == "8-K" or _MATERIAL_RE.search(hay):
        return True, "material", False

    return False, "", False


def _is_noise_community_url(url: str) -> bool:
    try:
        host = (urlsplit(url).hostname or "").strip().lower()
    except Exception:
        return True
    if not host:
        return True
    return any(host == dom or host.endswith(f".{dom}") for dom in NOISE_COMMUNITY_DOMAINS)


def _fetch_l1_notices_sync(
    settings: Settings,
    symbol: str,
    *,
    timeout_sec: float = 60.0,
) -> list[dict[str, Any]]:
    pipe = settings.data_pipeline_dir / "scripts" / "data_pipeline.py"
    if not pipe.is_file():
        raise RuntimeError(f"data_pipeline.py 未找到：{pipe}")
    uv_bin = settings.uv_bin or "uv"
    cmd = [uv_bin, "run", "python", str(pipe), "fetch", "--domain", "events", symbol]
    proc = subprocess.run(
        cmd,
        cwd=str(settings.data_pipeline_dir),
        capture_output=True,
        text=True,
        timeout=timeout_sec,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()[:300]
        raise RuntimeError(f"data-pipeline events 失败 (rc={proc.returncode}): {err}")
    idx = proc.stdout.find("{")
    if idx < 0:
        raise RuntimeError("data-pipeline events 输出缺少 JSON")
    payload = json.loads(proc.stdout[idx:])
    data = payload.get("data") if isinstance(payload, dict) else {}
    notices = (data.get("notices") if isinstance(data, dict) else None) or []
    source_name = str((data.get("source") if isinstance(data, dict) else "") or payload.get("source") or "")
    out: list[dict[str, Any]] = []
    for n in notices:
        if isinstance(n, dict):
            item = dict(n)
            if source_name and not item.get("source_name"):
                item["source_name"] = source_name
            out.append(item)
    return out


async def _fetch_l1_with_retry(
    settings: Settings,
    symbol: str,
    *,
    events_fetcher: Callable[[str], list[dict[str, Any]]] | None = None,
    timeout_sec: float = 60.0,
    retry_delay_sec: float = 3.0,
) -> list[dict[str, Any]]:
    last_exc: Exception | None = None
    for attempt in range(2):
        try:
            if events_fetcher is not None:
                res = events_fetcher(symbol)
                if asyncio.iscoroutine(res):
                    res = await res
                return list(res or [])
            return await asyncio.to_thread(_fetch_l1_notices_sync, settings, symbol, timeout_sec=timeout_sec)
        except Exception as exc:
            last_exc = exc
            if attempt == 0 and retry_delay_sec > 0:
                await asyncio.sleep(retry_delay_sec)
    raise RuntimeError(f"Layer A L1 公告抓取失败 ({symbol}): {last_exc}") from last_exc


async def assert_web_research_profile(
    settings: Settings,
    store: DeskStore,
    *,
    health_checker: Callable[..., Awaitable[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Fail-fast gate for Layer B: verify research route genuinely supports web search, never degrade."""
    profile = store.resolve_llm_profile("research")
    if not isinstance(profile, dict):
        raise WebResearchUnavailableError("未配置 research 路由模型，禁止降级执行")
    protocol = str(profile.get("protocol") or "").strip()
    if protocol == "pi":
        raise WebResearchUnavailableError(
            "当前 research 路由使用 Pi 协议（complete_llm_prompt 下禁用工具），不支持 Layer B 联网搜索，禁止降级执行"
        )
    if protocol not in WEB_RESEARCH_PROTOCOLS:
        raise WebResearchUnavailableError(
            f"当前 research 路由后端 ({protocol or 'unknown'}) 不支持联网搜索，禁止降级执行"
        )
    if protocol == "gemini" and not str(profile.get("api_key") or "").strip():
        raise WebResearchUnavailableError("research 路由使用 Gemini 原生协议但未配置 API Key")
    if protocol == "gemini_dock":
        dock_url = str(profile.get("base_url") or "").strip() or None
        checker = health_checker or check_gemini_dock_health
        try:
            health = await checker(settings, base_url=dock_url)
        except (GeminiDockError, Exception) as exc:
            raise WebResearchUnavailableError(f"GeminiDock 服务不可达：{exc}") from exc
        is_healthy = False
        if isinstance(health, dict):
            if "ok" in health:
                is_healthy = health.get("ok") is True
            elif "reachable" in health:
                is_healthy = health.get("reachable") is True
        if not is_healthy:
            detail = (
                str((health or {}).get("detail") or (health or {}).get("error") or "服务不可达")
                if isinstance(health, dict)
                else "服务不可达"
            )
            raise WebResearchUnavailableError(f"GeminiDock 服务不可达：{detail}")
    return profile


def _validate_and_filter_ir_web_items(
    raw_items: Any,
    *,
    since_date: str,
    today_date: date | None = None,
) -> list[dict[str, Any]]:
    if not isinstance(raw_items, list):
        return []
    since_d = _parse_date_safe(since_date)
    max_allowed_d = (today_date or date.today()) + timedelta(days=1)
    valid: list[dict[str, Any]] = []
    for entry in raw_items:
        if not isinstance(entry, dict):
            continue
        title = str(entry.get("title") or "").strip()
        raw_url = str(entry.get("url") or "").strip()
        pub_date = _normalize_date_str(str(entry.get("published_at") or ""))
        if not title or not raw_url or not pub_date:
            continue
        try:
            _, canon_url = validate_and_normalize_url(raw_url)
            host = (urlsplit(canon_url).hostname or "").strip()
            assert_safe_public_host(host, skip_dns=True)
        except Exception:
            continue
        if _is_noise_community_url(canon_url):
            continue
        pub_d = _parse_date_safe(pub_date)
        if pub_d is None or (since_d is not None and pub_d < since_d) or pub_d > max_allowed_d:
            continue
        facts_raw = entry.get("facts")
        facts = [str(x).strip() for x in facts_raw if str(x).strip()] if isinstance(facts_raw, list) else []
        valid.append(
            {
                "title": title,
                "published_at": pub_date,
                "event_type": str(entry.get("event_type") or "ir_press").strip() or "ir_press",
                "source_tier": str(entry.get("source_tier") or "L1-IR").strip() or "L1-IR",
                "source_name": str(entry.get("source_name") or "官方 IR").strip() or "官方 IR",
                "url": canon_url,
                "facts": facts[:5],
                "source_layer": "ir_web",
            }
        )
    return valid


async def fetch_ir_web_events(
    settings: Settings,
    store: DeskStore,
    company: dict[str, Any],
    *,
    since_date: str,
    today_date: date | None = None,
    timeout_sec: float = 90.0,
    ir_web_fetcher: Callable[..., Awaitable[Any]] | None = None,
    health_checker: Callable[..., Awaitable[dict[str, Any]]] | None = None,
) -> list[dict[str, Any]]:
    """Fetch official IR/press/transcript leads via gated web-enabled research backend."""
    profile = await assert_web_research_profile(settings, store, health_checker=health_checker)

    prompt = (
        f"请联网检索上市公司「{company['name']}」（代码：{company['symbol']}，市场：{company.get('market', '')}）"
        f"自 {since_date} 至今的**官方一手信息**：\n"
        "1. 公司官方 IR 新闻稿（Press Release / Investor Day / CEO 公开信）；\n"
        "2. 官方业绩电话会/路演纪要线索；\n"
        "3. 官方监管/反垄断/产品重大发布声明。\n"
        "严格约束：\n"
        "- 严禁返回财经自媒体、雪球/股吧/微博/知乎等社区二手讨论或无 URL 传闻；\n"
        "- 无新增官方一手信息时直接返回空数组 []；\n"
        "- 仅输出严格 JSON 数组，每项包含字段："
        'title, published_at (YYYY-MM-DD), event_type (ir_press|transcript|regulatory|product_strategy|other), '
        "source_tier (L1-IR|L1.5-Transcript|L1-Regulatory), source_name, url (https://...), facts (字符串数组，仅引用原文明确数字与时间)。"
    )
    sys_inst = "你是严谨的证券研究一手信源采集助手。只输出合法 JSON 数组，严禁编造任何新闻、日期、数字或 URL。"

    if ir_web_fetcher is not None:
        raw_out = await ir_web_fetcher(
            company=company,
            since_date=since_date,
            profile=profile,
            prompt=prompt,
        )
        if isinstance(raw_out, str):
            parsed = extract_json_from_llm(raw_out)
        else:
            parsed = raw_out
    else:
        raw_reply = await complete_llm_prompt(
            settings,
            profile,
            system_instruction=sys_inst,
            prompt=prompt,
            title=f"一手追踪 IR · {company['name']}",
            temperature=0.1,
            max_tokens=2048,
            timeout=timeout_sec,
            enable_web_search=True,
            store=store,
        )
        parsed = extract_json_from_llm(raw_reply)

    return _validate_and_filter_ir_web_items(parsed, since_date=since_date, today_date=today_date)


def _load_entity_excerpt(wiki_root: Path | None, company_name: str, max_lines: int = 80) -> str:
    if wiki_root is None or not company_name:
        return ""
    ent = wiki_root / "entities" / f"{company_name}.md"
    if not ent.is_file():
        return ""
    try:
        lines = ent.read_text(encoding="utf-8", errors="ignore").splitlines()
        return "\n".join(lines[:max_lines]).strip()
    except OSError:
        return ""


def _resolve_main_wiki_for_watch(store: DeskStore, target_wiki_id: str) -> dict[str, Any] | None:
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


def _heuristic_relation_level(events: list[dict[str, Any]]) -> tuple[str, str]:
    types = {str(e.get("event_type") or "") for e in events}
    titles = " ".join(str(e.get("title") or "") for e in events)
    if "earnings" in types or re.search(r"盈警|诉讼|调查|监管函|问询函|处罚|证伪", titles):
        return "trigger", "🔴 潜在触发"
    if types & {"capital", "governance", "material", "regulatory"}:
        return "watch", "🟡 需关注"
    return "routine", "⚪ 常规更新"


async def _generate_relation_assessment(
    settings: Settings,
    store: DeskStore,
    *,
    company: dict[str, Any],
    events: list[dict[str, Any]],
    entity_excerpt: str,
    assumptions: list[dict[str, Any]],
    summary_llm_fn: Callable[[str], Awaitable[str]] | None = None,
) -> tuple[str, str, str]:
    """Return (relation_level, relation_badge, comparison_markdown)."""
    heur_level, heur_badge = _heuristic_relation_level(events)

    assump_lines = [
        f"- [{a.get('status', 'healthy')}] {a.get('hypothesis', '')}（证伪条件：{a.get('falsifier') or '无'}）"
        for a in assumptions[:6]
    ]
    events_brief = "\n".join(
        f"- [{e.get('event_type')}] {e.get('title')} ({e.get('published_at')}) {e.get('url')}"
        for e in events[:12]
    )
    fallback_md = (
        f"- **关联历史判定 / 证伪条件**："
        + (f"已对照 `entities/{company['name']}.md` 及 {len(assumptions)} 条活跃假设。" if entity_excerpt or assumptions else "当前库内暂无历史实体页或活跃假设记录。")
        + ("\n" + "\n".join(assump_lines) if assump_lines else "")
        + "\n- **关系评估**：以上一手信息按规则初筛为"
        + f"「{heur_badge}」，建议人工审阅原文链接并确认是否更新实体页或跟踪项（未自动触发重跑）。"
    )

    prompt = (
        f"请对照以下「{company['name']}（{company['symbol']}）」的历史三件套判定与活跃假设，评估今日新增一手信息的影响：\n\n"
        f"【新增一手信息】\n{events_brief}\n\n"
        f"【历史实体页摘录】\n{entity_excerpt[:2200] or '无'}\n\n"
        f"【活跃投资假设】\n{chr(10).join(assump_lines) or '无'}\n\n"
        "请严格输出 JSON 对象，不得编造原文未给出的数字：\n"
        '{"relation_level": "routine|watch|trigger", "assessment_md": "两到三行 Markdown 要点，含关联历史判定与关系评估"}'
    )

    raw_reply = ""
    try:
        if summary_llm_fn is not None:
            raw_reply = (await summary_llm_fn(prompt)).strip()
        else:
            profile = store.resolve_llm_profile("overview")
            if profile and profile.get("protocol") in ("openai_compatible", "gemini", "anthropic"):
                if profile.get("api_key") or not profile.get("requires_api_key", True):
                    raw_reply = (
                        await complete_llm_prompt(
                            settings,
                            profile,
                            system_instruction="你是严谨的价值投资研究助理。仅依据输入事实评估，严禁编造任何财务数字。",
                            prompt=prompt,
                            title=f"一手追踪对照 · {company['name']}",
                            temperature=0.2,
                            max_tokens=800,
                            timeout=45.0,
                        )
                    ).strip()
    except Exception as exc:
        logger.debug("primary_watch overview LLM fallback for %s: %s", company["canonical_code"], exc)
        raw_reply = ""

    if raw_reply:
        try:
            parsed = extract_json_from_llm(raw_reply)
            if isinstance(parsed, dict):
                lvl = str(parsed.get("relation_level") or heur_level).strip().lower()
                if lvl not in ("routine", "watch", "trigger"):
                    lvl = heur_level
                badge_map = {"routine": "⚪ 常规更新", "watch": "🟡 需关注", "trigger": "🔴 潜在触发"}
                assess = str(parsed.get("assessment_md") or "").strip() or fallback_md
                return lvl, badge_map[lvl], assess
        except Exception:
            pass

    return heur_level, heur_badge, fallback_md


def _render_company_brief_markdown(
    *,
    company: dict[str, Any],
    events: list[dict[str, Any]],
    today_str: str,
    scan_time_str: str,
    covered_layers: list[str],
    relation_badge: str,
    comparison_md: str,
    ir_web_warning: str = "",
) -> tuple[str, str]:
    co_name = company["name"] or company["symbol"]
    symbol = company["symbol"]
    code = company["canonical_code"]
    title = f"[一手追踪] {co_name}（{symbol}）· {today_str}（{len(events)}条新动态）"

    layer_labels = []
    if "l1_events" in covered_layers:
        layer_labels.append("L1 官方公告")
    if "ir_web" in covered_layers:
        layer_labels.append("官方 IR 联网")
    coverage_text = " + ".join(layer_labels) or "无"

    lines = [
        f"# [一手追踪] {co_name}（{symbol}）· {today_str}",
        "",
        "| 字段 | 值 |",
        "|---|---|",
        f"| 公司 / 代码 | {co_name} / `{symbol}`（`{code}`） |",
        f"| 扫描时间 | {scan_time_str}（覆盖层：{coverage_text}） |",
        f"| 与历史三件套关系 | {relation_badge}（对照 [[entities/{co_name}]]） |",
        "| 建议动作 | 人工审阅后决定归档入库或核销对应跟踪项（未自动触发重跑） |",
        "",
    ]
    if ir_web_warning:
        lines.extend(
            [
                f"> ⚠️ **Layer B 联网搜索告警**：{ir_web_warning}（已阻断该层，未做无联网降级；以下为 Layer A 确定性官方公告）",
                "",
            ]
        )

    lines.extend(["## 一、新增一手信息明细", ""])
    for idx, ev in enumerate(events, start=1):
        ev_type = ev.get("event_type") or "other"
        ev_title = ev.get("title") or "(无标题)"
        ev_date = ev.get("published_at") or today_str
        src_tier = ev.get("source_tier") or "L1"
        src_name = ev.get("source_name") or ""
        src_label = f"{src_tier}（{src_name}）" if src_name else src_tier
        ev_url = ev.get("url") or ""
        facts = ev.get("facts") or []
        lines.append(f"### {idx}. [{ev_type}] {ev_title}（{ev_date}）")
        lines.append(f"- **来源层级**：`{src_label}`")
        if ev_url:
            low_u = ev_url.strip().lower()
            if low_u.startswith(("http://", "https://")):
                safe_url = ev_url.strip().replace("(", "%28").replace(")", "%29")
                lines.append(f"- **原始出处**：[原文链接]({safe_url})")
        if facts:
            lines.append("- **核心事实**：")
            for ft in facts:
                lines.append(f"  - {ft}")
        lines.append("")

    lines.extend(["## 二、与历史三件套结论对照提示", "", comparison_md, ""])
    return title, "\n".join(lines)


def _format_exc_detail(exc: BaseException, *, timeout_sec: float | None = None) -> str:
    """Format exception with class name so empty-message TimeoutError never produces blank logs."""
    cls_name = type(exc).__name__
    msg = str(exc).strip()
    if isinstance(exc, (TimeoutError, asyncio.TimeoutError)) and not msg:
        if timeout_sec is not None:
            return f"{cls_name}: exceeded {float(timeout_sec):.0f}s"
        return cls_name
    if msg:
        return f"{cls_name}: {msg}"
    return cls_name


async def run_primary_watch(
    settings: Settings,
    store: DeskStore,
    inbox: InboxStore,
    index_mgr: Any | None = None,
    *,
    job_cfg: dict[str, Any] | None = None,
    target_wiki_id: str = "yapex_ob",
    dry_run: bool = False,
    today: str | None = None,
    events_fetcher: Callable[[str], Any] | None = None,
    ir_web_fetcher: Callable[..., Awaitable[Any]] | None = None,
    health_checker: Callable[..., Awaitable[dict[str, Any]]] | None = None,
    summary_llm_fn: Callable[[str], Awaitable[str]] | None = None,
    triage_fn: Callable[[str, str], Awaitable[None]] | None = None,
    ir_web_company_timeout_sec: float = 150.0,
    total_timeout_sec: float = 780.0,
    retry_delay_sec: float = 3.0,
    l1_concurrency: int = 6,
    channel_router: ChannelRouter | None = None,
) -> dict[str, Any]:
    """Execute one serial Primary Info Watch scan across selected companies."""
    t_start = time.monotonic()
    cfg = job_cfg or {}
    scope = str(cfg.get("scope") or "holdings").strip().lower()
    max_items = max(1, min(int(cfg.get("max_items") or 6), 50))
    enable_ir_web = bool(cfg.get("enable_ir_web", True))
    lookback_days = max(1, min(int(cfg.get("lookback_days") or 7), 30))

    today_str = (today or date.today().isoformat())[:10]
    today_d = _parse_date_safe(today_str) or date.today()
    scan_time_str = f"{today_str} {datetime.now().strftime('%H:%M')}"

    targets = select_watch_targets(store, scope=scope, max_items=max_items)
    if not targets:
        return {
            "status": "done",
            "summary": f"当前范围（scope={scope}）无启用追踪公司",
            "created_count": 0,
            "items": [],
            "errors": [],
            "companies_scanned": 0,
            "filtered_noise_count": 0,
            "advance_run_date": True,
            "dry_run": dry_run,
        }

    main_wiki = _resolve_main_wiki_for_watch(store, target_wiki_id)
    wiki_root = Path(main_wiki["root_path"]) if (main_wiki and main_wiki.get("root_path")) else None
    eff_wiki_id = main_wiki["id"] if main_wiki else target_wiki_id

    created_items: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    l1_success_count = 0
    l1_failure_count = 0
    ir_web_failure_count = 0
    filtered_noise_total = 0
    timed_out = False

    # Consult ChannelRouter for dual-quota Layer B routing (balanced/quota_save -> geminidock_web)
    fp_cfg = store.get_research_fastpath_config() if hasattr(store, "get_research_fastpath_config") else {}
    router = channel_router or ChannelRouter()
    pw_route = (
        router.resolve_route(fp_cfg, task_class="primary_watch", gd_enabled=settings.gemini_dock_enabled)
        if fp_cfg
        else []
    )
    layer_b_pool = str(pw_route[0].get("quota_pool") or "geminidock_web") if pw_route else "geminidock_web"

    # ---------- Layer A Prefetch: Concurrent L1 Official Filings ----------
    l1_sem = asyncio.Semaphore(max(1, int(l1_concurrency or 6)))
    l1_prefetched: dict[str, tuple[list[dict[str, Any]] | None, Exception | None]] = {}

    async def _prefetch_l1_one(co_item: dict[str, Any]) -> None:
        sym = co_item["symbol"]
        cc = co_item["canonical_code"]
        async with l1_sem:
            try:
                rows = await _fetch_l1_with_retry(
                    settings,
                    sym,
                    events_fetcher=events_fetcher,
                    timeout_sec=60.0,
                    retry_delay_sec=retry_delay_sec,
                )
                l1_prefetched[cc] = (rows, None)
            except Exception as exc:
                l1_prefetched[cc] = (None, exc)

    if targets:
        await asyncio.gather(*(_prefetch_l1_one(co_item) for co_item in targets))

    for co in targets:
        if (time.monotonic() - t_start) >= total_timeout_sec:
            timed_out = True
            errors.append(
                {
                    "canonical_code": co["canonical_code"],
                    "layer": "scheduler",
                    "code": "TIMEOUT",
                    "message": f"单轮总耗时超过 {int(total_timeout_sec)}s，提前终止",
                }
            )
            break

        code = co["canonical_code"]
        symbol = co["symbol"]
        market = str(co.get("market") or "").upper()
        new_events: list[dict[str, Any]] = []
        batch_url_hashes: set[str] = set()
        batch_title_hashes: set[str] = set()
        covered_layers: list[str] = []

        # ---------- Layer A: Deterministic L1 Official Filings ----------
        l1_wm = store.get_primary_watch_watermark(code, "l1_events")
        if l1_wm and l1_wm.get("last_event_date"):
            wm_d = _parse_date_safe(l1_wm["last_event_date"])
            l1_since_d = (wm_d - timedelta(days=1)) if wm_d else (today_d - timedelta(days=lookback_days))
        else:
            l1_since_d = today_d - timedelta(days=lookback_days)

        l1_ok = False
        l1_latest_date = ""
        try:
            pf_rows, pf_err = l1_prefetched.get(code, (None, None))
            if pf_err is not None:
                raise pf_err
            if pf_rows is not None:
                raw_notices = pf_rows
            else:
                raw_notices = await _fetch_l1_with_retry(
                    settings,
                    symbol,
                    events_fetcher=events_fetcher,
                    timeout_sec=60.0,
                    retry_delay_sec=retry_delay_sec,
                )
            l1_ok = True
            l1_success_count += 1
            covered_layers.append("l1_events")

            hk_next_day_items: list[dict[str, Any]] = []
            for notice in raw_notices:
                pub_str = _normalize_date_str(
                    str(notice.get("time") or notice.get("published_at") or notice.get("date") or "")
                )
                pub_d = _parse_date_safe(pub_str)
                if pub_d is not None and pub_d < l1_since_d:
                    continue
                keep, ev_type, is_hk_nd = classify_and_filter_l1_notice(notice, market)
                if not keep:
                    filtered_noise_total += 1
                    continue

                ev_title = str(notice.get("title") or notice.get("TITLE") or "").strip()
                ev_url = str(notice.get("url") or "").strip()
                eff_pub = pub_str or today_str
                if eff_pub > l1_latest_date:
                    l1_latest_date = eff_pub

                uh, th = compute_event_fingerprints(code, url=ev_url, title=ev_title, published_at=eff_pub)
                if store.is_primary_watch_seen(code, url_hash=uh, title_hash=th):
                    continue
                if (uh and uh in batch_url_hashes) or (th and th in batch_title_hashes):
                    continue

                if is_hk_nd:
                    if uh:
                        batch_url_hashes.add(uh)
                    if th:
                        batch_title_hashes.add(th)
                    hk_next_day_items.append(
                        {
                            "title": ev_title,
                            "published_at": eff_pub,
                            "url": ev_url,
                            "url_hash": uh,
                            "title_hash": th,
                            "source_name": str(notice.get("source_name") or "hkex"),
                        }
                    )
                    continue

                if uh:
                    batch_url_hashes.add(uh)
                if th:
                    batch_title_hashes.add(th)
                new_events.append(
                    {
                        "title": ev_title,
                        "published_at": eff_pub,
                        "event_type": ev_type,
                        "source_tier": "L1 官方公告",
                        "source_name": str(notice.get("source_name") or (market.lower() or "L1")),
                        "url": ev_url,
                        "facts": [ev_title],
                        "source_layer": "l1_events",
                        "url_hash": uh,
                        "title_hash": th,
                    }
                )

            # Aggregate HK next-day disclosures into a single capital summary item per scan
            if hk_next_day_items:
                hk_next_day_items.sort(key=lambda x: x["published_at"], reverse=True)
                latest_nd = hk_next_day_items[0]
                if len(hk_next_day_items) == 1:
                    agg_title = latest_nd["title"]
                    agg_facts = [latest_nd["title"]]
                else:
                    dates = sorted({x["published_at"] for x in hk_next_day_items})
                    agg_title = f"翌日披露报表聚合（{len(hk_next_day_items)} 条，{dates[0]} 至 {dates[-1]}）"
                    agg_facts = [f"{x['published_at']}：{x['title']}" for x in hk_next_day_items[:5]]
                agg_uh, agg_th = compute_event_fingerprints(
                    code,
                    url=latest_nd["url"],
                    title=agg_title,
                    published_at=latest_nd["published_at"],
                )
                if agg_uh:
                    batch_url_hashes.add(agg_uh)
                if agg_th:
                    batch_title_hashes.add(agg_th)
                new_events.append(
                    {
                        "title": agg_title,
                        "published_at": latest_nd["published_at"],
                        "event_type": "capital",
                        "source_tier": "L1 官方公告",
                        "source_name": latest_nd["source_name"],
                        "url": latest_nd["url"],
                        "facts": agg_facts,
                        "source_layer": "l1_events",
                        "url_hash": agg_uh,
                        "title_hash": agg_th,
                        "_raw_seen_records": hk_next_day_items,
                    }
                )
        except Exception as exc:
            l1_failure_count += 1
            l1_err_detail = _format_exc_detail(exc)
            errors.append(
                {
                    "canonical_code": code,
                    "layer": "l1_events",
                    "code": "L1_FETCH_ERROR",
                    "message": l1_err_detail[:300],
                }
            )
            if not dry_run:
                # Never advance last_event_date on failure
                store.upsert_primary_watch_watermark(
                    code,
                    "l1_events",
                    last_status="error",
                    last_error=l1_err_detail[:300],
                    increment_failures=True,
                )

        # ---------- Layer B: Gated Web Research Official IR ----------
        ir_ok = False
        ir_web_warning = ""
        ir_latest_date = ""
        if enable_ir_web:
            ir_wm = store.get_primary_watch_watermark(code, "ir_web")
            if ir_wm and ir_wm.get("last_event_date"):
                ir_wm_d = _parse_date_safe(ir_wm["last_event_date"])
                ir_since_str = (
                    (ir_wm_d - timedelta(days=1)).isoformat()
                    if ir_wm_d
                    else (today_d - timedelta(days=lookback_days)).isoformat()
                )
            else:
                ir_since_str = (today_d - timedelta(days=lookback_days)).isoformat()

            per_company_timeout = float(ir_web_company_timeout_sec)
            try:
                remaining_sec = max(1.0, float(total_timeout_sec) - (time.monotonic() - t_start))
                per_company_timeout = min(float(ir_web_company_timeout_sec), remaining_sec)
                ir_events = await asyncio.wait_for(
                    fetch_ir_web_events(
                        settings,
                        store,
                        co,
                        since_date=ir_since_str,
                        today_date=today_d,
                        timeout_sec=per_company_timeout,
                        ir_web_fetcher=ir_web_fetcher,
                        health_checker=health_checker,
                    ),
                    timeout=per_company_timeout,
                )
                ir_ok = True
                covered_layers.append("ir_web")
                for ev in ir_events:
                    eff_pub = ev["published_at"]
                    if eff_pub > ir_latest_date:
                        ir_latest_date = eff_pub
                    uh, th = compute_event_fingerprints(
                        code, url=ev["url"], title=ev["title"], published_at=eff_pub
                    )
                    if store.is_primary_watch_seen(code, url_hash=uh, title_hash=th):
                        continue
                    if (uh and uh in batch_url_hashes) or (th and th in batch_title_hashes):
                        continue
                    if uh:
                        batch_url_hashes.add(uh)
                    if th:
                        batch_title_hashes.add(th)
                    ev["url_hash"] = uh
                    ev["title_hash"] = th
                    new_events.append(ev)
            except WebResearchUnavailableError as exc:
                ir_web_failure_count += 1
                ir_web_warning = f"WEB_RESEARCH_UNAVAILABLE: {exc}"
                errors.append(
                    {
                        "canonical_code": code,
                        "layer": "ir_web",
                        "code": "WEB_RESEARCH_UNAVAILABLE",
                        "message": str(exc)[:300],
                    }
                )
                if not dry_run:
                    store.upsert_primary_watch_watermark(
                        code,
                        "ir_web",
                        last_status="error",
                        last_error=ir_web_warning[:300],
                        increment_failures=True,
                    )
            except Exception as exc:
                ir_web_failure_count += 1
                ir_err_detail = _format_exc_detail(exc, timeout_sec=per_company_timeout)
                ir_web_warning = f"IR_WEB_ERROR: {ir_err_detail}"
                errors.append(
                    {
                        "canonical_code": code,
                        "layer": "ir_web",
                        "code": "IR_WEB_ERROR",
                        "message": ir_err_detail[:300],
                    }
                )
                if not dry_run:
                    store.upsert_primary_watch_watermark(
                        code,
                        "ir_web",
                        last_status="error",
                        last_error=ir_web_warning[:300],
                        increment_failures=True,
                    )

        # ---------- Context Comparison & Single-Company Inbox Submission ----------
        doc_id = ""
        if new_events:
            new_events.sort(key=lambda x: (x.get("published_at") or "", x.get("title") or ""), reverse=True)
            entity_excerpt = _load_entity_excerpt(wiki_root, co.get("name") or "")
            assumptions = store.list_tracking_assumptions(canonical_code=code)
            rel_level, rel_badge, comp_md = await _generate_relation_assessment(
                settings,
                store,
                company=co,
                events=new_events,
                entity_excerpt=entity_excerpt,
                assumptions=assumptions,
                summary_llm_fn=summary_llm_fn,
            )
            doc_title, doc_md = _render_company_brief_markdown(
                company=co,
                events=new_events,
                today_str=today_str,
                scan_time_str=scan_time_str,
                covered_layers=covered_layers,
                relation_badge=rel_badge,
                comparison_md=comp_md,
                ir_web_warning=ir_web_warning,
            )
            digest_seed = "|".join(
                sorted(f"{e.get('url_hash') or ''}:{e.get('title_hash') or ''}" for e in new_events)
            )
            batch_digest = hashlib.sha256(digest_seed.encode("utf-8")).hexdigest()[:12]
            source_key = f"primary-watch:{code}:{today_str}:{batch_digest}"

            meta_events = [
                {
                    "title": e["title"],
                    "published_at": e["published_at"],
                    "event_type": e["event_type"],
                    "source_tier": e["source_tier"],
                    "url": e["url"],
                }
                for e in new_events
            ]
            if not dry_run:
                doc = inbox.submit_document(
                    content=doc_md,
                    format="markdown",
                    title=doc_title,
                    source_key=source_key,
                    source_hint="一手信息追踪",
                    ingest_meta={
                        "loop_channel": "primary_watch",
                        "canonical_code": code,
                        "symbol": symbol,
                        "company": co.get("name") or symbol,
                        "target_wiki_id": eff_wiki_id,
                        "intent": "raw",
                        "relation_level": rel_level,
                        "event_count": len(new_events),
                        "source_layers": covered_layers,
                        "events": meta_events,
                    },
                )
                doc_id = str(doc["doc_id"])
                for e in new_events:
                    raw_sub = e.get("_raw_seen_records")
                    if isinstance(raw_sub, list) and raw_sub:
                        for sub in raw_sub:
                            store.record_primary_watch_seen(
                                canonical_code=code,
                                source_layer="l1_events",
                                url_hash=sub["url_hash"],
                                title_hash=sub["title_hash"],
                                published_at=sub["published_at"],
                                title=sub["title"],
                                url=sub["url"],
                                event_type="capital",
                                inbox_doc_id=doc_id,
                            )
                    else:
                        store.record_primary_watch_seen(
                            canonical_code=code,
                            source_layer=e["source_layer"],
                            url_hash=e.get("url_hash") or "",
                            title_hash=e.get("title_hash") or "",
                            published_at=e["published_at"],
                            title=e["title"],
                            url=e["url"],
                            event_type=e["event_type"],
                            inbox_doc_id=doc_id,
                        )
                if triage_fn is not None:
                    try:
                        await triage_fn(doc_id, eff_wiki_id)
                    except Exception as exc:
                        logger.debug("primary_watch triage skipped for %s: %s", doc_id, exc)

            created_items.append(
                {
                    "doc_id": doc_id,
                    "title": doc_title,
                    "canonical_code": code,
                    "company": co.get("name") or symbol,
                    "event_count": len(new_events),
                    "relation_level": rel_level,
                    "dry_run": dry_run,
                }
            )

        # Advance watermarks ONLY for layers that succeeded and when not dry_run
        # Clamp latest_event_date to <= today_str to prevent future-date poisoning
        if not dry_run:
            if l1_ok:
                clamped_l1 = min(l1_latest_date, today_str) if l1_latest_date else today_str
                store.upsert_primary_watch_watermark(
                    code,
                    "l1_events",
                    last_event_date=clamped_l1,
                    last_status="ok",
                    last_error="",
                    reset_failures=True,
                )
            if enable_ir_web and ir_ok:
                clamped_ir = min(ir_latest_date, today_str) if ir_latest_date else today_str
                store.upsert_primary_watch_watermark(
                    code,
                    "ir_web",
                    last_event_date=clamped_ir,
                    last_status="ok",
                    last_error="",
                    reset_failures=True,
                )

    all_l1_failed = len(targets) > 0 and l1_failure_count == len(targets)
    if all_l1_failed:
        status = "error"
        advance_run_date = False
    elif errors or timed_out:
        status = "partial_error"
        advance_run_date = True
    else:
        status = "done"
        advance_run_date = True

    err_hint = ""
    if ir_web_failure_count > 0:
        err_hint = f"，Layer B 联网搜索阻断/失败 {ir_web_failure_count} 次（未做无联网降级）"
    elif l1_failure_count > 0:
        err_hint = f"，Layer A 失败 {l1_failure_count} 家"

    summary = (
        f"一手追踪完成（scope={scope}，扫描 {len(targets)} 家，过滤杂讯 {filtered_noise_total} 条，"
        f"生成 {len(created_items)} 篇待审快报{err_hint}）"
    )

    try:
        emit_service_event(
            settings,
            layer="primary_watch",
            event="primary_watch_run",
            status=status,
            level="ERROR" if status == "error" else ("WARN" if status == "partial_error" else "INFO"),
            reason_code="WEB_RESEARCH_UNAVAILABLE" if any(e.get("code") == "WEB_RESEARCH_UNAVAILABLE" for e in errors) else "",
            duration_ms=(time.monotonic() - t_start) * 1000.0,
            payload={
                "scope": scope,
                "companies_scanned": len(targets),
                "created_count": len(created_items),
                "filtered_noise_count": filtered_noise_total,
                "error_count": len(errors),
                "dry_run": dry_run,
            },
        )
    except Exception:
        pass

    return {
        "status": status,
        "summary": summary,
        "created_count": len(created_items),
        "items": created_items,
        "errors": errors,
        "companies_scanned": len(targets),
        "filtered_noise_count": filtered_noise_total,
        "advance_run_date": advance_run_date,
        "dry_run": dry_run,
    }
