"""Read-only three-source discovery and policy filtering for Primary Info Watch."""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

from .config import Settings
from .db import DeskStore
from .desk_radar import load_recent_research
from .ir_materials_qa import _CURATED_ALIASES, normalize_symbol_to_canonical

logger = logging.getLogger(__name__)

TRIO_FILENAME_RE = re.compile(r"(3R分析|3r|排雷报告|排雷|财报拆解|拆解)", re.IGNORECASE)
_TRIO_RINGS = frozenset({"3r", "risk", "teardown"})
_VALID_RESEARCH_STATUSES = frozenset({"done", "archived", "published"})

# Dual-listing equivalence groups: primary_code -> tuple of secondary alias codes.
DUAL_LISTING_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("hk09961", ("usTCOM",)),  # 携程集团
    ("usYUMC", ("hk09987",)),  # 百胜中国
    ("hk09988", ("usBABA",)),  # 阿里巴巴
)

_CODE_TO_PRIMARY_GROUP: dict[str, tuple[str, tuple[str, ...]]] = {}
for _primary, _aliases in DUAL_LISTING_GROUPS:
    _CODE_TO_PRIMARY_GROUP[_primary] = (_primary, _aliases)
    for _al in _aliases:
        _CODE_TO_PRIMARY_GROUP[_al] = (_primary, _aliases)

_IR_SOURCE_RE = re.compile(r"ir-materials/([A-Za-z0-9.\-]{2,20})")
_PAREN_EXCHANGE_CODE_RE = re.compile(
    r"[（(]\s*(?:NASDAQ|NYSE|AMEX|HKEX|HKG|SSE|SZSE|SH|SZ|US|HK)\s*[:：]\s*([A-Za-z0-9.\-]{1,12})\s*[）)]",
    re.IGNORECASE,
)
_PAREN_BARE_CODE_RE = re.compile(
    r"[（(]\s*(\d{4,6}\.(?:HK|SH|SZ|BJ)|[A-Z]{1,5}(?:\.[A-Z])?)\s*[）)]"
)


def resolve_dual_listing_primary(canonical_code: str) -> tuple[str, list[str]]:
    """Map any canonical code to (primary_code, secondary_alias_codes)."""
    code = (canonical_code or "").strip()
    if code in _CODE_TO_PRIMARY_GROUP:
        primary, aliases = _CODE_TO_PRIMARY_GROUP[code]
        return primary, list(aliases)
    return code, []


def _infer_currency(market: str) -> str:
    m = (market or "").strip().upper()
    if m == "CN":
        return "CNY"
    if m == "HK":
        return "HKD"
    if m == "US":
        return "USD"
    return ""


def _extract_code_from_markdown(text: str) -> tuple[str, str, str] | None:
    """Extract and validate a stock ticker from frontmatter sources or header text."""
    head = (text or "")[:3000]
    m_ir = _IR_SOURCE_RE.search(head)
    if m_ir:
        norm = normalize_symbol_to_canonical(m_ir.group(1))
        if norm:
            return norm

    # Check H1 / top 20 lines for bracketed ticker symbols like (NASDAQ: APP) or (IDXX) or (V)
    top_lines = "\n".join(head.splitlines()[:25])
    for pattern in (_PAREN_EXCHANGE_CODE_RE, _PAREN_BARE_CODE_RE):
        for m in pattern.finditer(top_lines):
            raw_tok = m.group(1).strip()
            norm = normalize_symbol_to_canonical(raw_tok)
            if norm:
                return norm
    return None


def _match_curated_alias(name: str) -> tuple[str, str, str] | None:
    """Match a company directory/display name against _CURATED_ALIASES."""
    clean = (name or "").strip().lower()
    if not clean:
        return None
    # Exact alias match first
    for code, label, aliases in _CURATED_ALIASES:
        if clean == label.lower() or clean in (a.lower() for a in aliases):
            norm = normalize_symbol_to_canonical(code)
            if norm:
                return norm
    # Longest substring match (>=2 chars)
    best: tuple[int, str] | None = None
    for code, _label, aliases in _CURATED_ALIASES:
        for al in aliases:
            al_low = al.lower().strip()
            if len(al_low) >= 2 and al_low in clean:
                if best is None or len(al_low) > best[0]:
                    best = (len(al_low), code)
    if best is not None:
        return normalize_symbol_to_canonical(best[1])
    return None


def _resolve_wiki_roots(
    store: DeskStore,
    wiki_roots: list[Path] | None = None,
) -> list[Path]:
    if wiki_roots is not None:
        return [Path(p).expanduser().resolve() for p in wiki_roots if Path(p).expanduser().is_dir()]

    roots: list[Path] = []
    seen: set[Path] = set()
    wikis = store.list_wikis()
    # Prioritize yapex_ob first
    ordered = sorted(wikis, key=lambda w: (0 if w.get("id") == "yapex_ob" else 1, str(w.get("id") or "")))
    for w in ordered:
        raw_p = str(w.get("root_path") or "").strip()
        if not raw_p:
            continue
        p = Path(raw_p).expanduser().resolve()
        if (p / "raw" / "reports").is_dir() and p not in seen:
            roots.append(p)
            seen.add(p)

    # Read-only fallback when AI_DESK_WIKIS_ROOT points to an empty mount stub
    # (e.g., ~/invest_data/wikis/yapex_ob without bind mount in host smoke test).
    if not roots and not wikis:
        fallback = (Path.home() / "workspace" / "yapex_ob").resolve()
        if (fallback / "raw" / "reports").is_dir():
            roots.append(fallback)
    return roots


def _safe_read_head(path: Path, max_chars: int = 3500) -> str:
    try:
        with path.open("r", encoding="utf-8", errors="ignore") as fh:
            return fh.read(max_chars)
    except OSError:
        return ""


def _symbol_for_canonical(canonical_code: str) -> tuple[str, str]:
    norm = normalize_symbol_to_canonical(canonical_code)
    if norm:
        return norm[1], norm[2].upper()
    return canonical_code, ""


def discover_primary_watch_pool(
    settings: Settings,
    store: DeskStore,
    *,
    wiki_roots: list[Path] | None = None,
) -> dict[str, Any]:
    """Read-only three-source discovery of companies with trio (3R/risk/teardown) analyses."""
    existing_all = store.list_tracked_companies(include_disabled=True)
    by_code: dict[str, dict[str, Any]] = {}
    by_name: dict[str, dict[str, Any]] = {}
    for co in existing_all:
        by_code[co["canonical_code"]] = co
        for al in co.get("alias_codes") or []:
            by_code.setdefault(al, co)
        if co.get("name"):
            by_name[co["name"].strip().lower()] = co

    # Accumulator keyed by primary canonical_code
    discovered_map: dict[str, dict[str, Any]] = {}
    unmapped: list[dict[str, Any]] = []
    research_name_to_code: dict[str, str] = {}

    def _merge_candidate(
        *,
        raw_code: str,
        name: str,
        source_tag: str,
        entity_path: str = "",
        extra_aliases: list[str] | None = None,
    ) -> None:
        primary_code, group_aliases = resolve_dual_listing_primary(raw_code)
        cli_sym, mkt = _symbol_for_canonical(primary_code)
        aliases = list(dict.fromkeys([*group_aliases, *(extra_aliases or [])]))
        if raw_code != primary_code and raw_code not in aliases:
            aliases.append(raw_code)
        aliases = [a for a in aliases if a and a != primary_code]

        rec = discovered_map.get(primary_code)
        if rec is None:
            ex = by_code.get(primary_code)
            eff_name = (name or (ex.get("name") if ex else "") or cli_sym).strip()
            discovered_map[primary_code] = {
                "canonical_code": primary_code,
                "symbol": cli_sym,
                "name": eff_name,
                "market": mkt,
                "currency": _infer_currency(mkt),
                "alias_codes": aliases,
                "sources": [source_tag],
                "entity_path": entity_path,
            }
        else:
            if source_tag not in rec["sources"]:
                rec["sources"].append(source_tag)
            for a in aliases:
                if a not in rec["alias_codes"]:
                    rec["alias_codes"].append(a)
            if entity_path and not rec["entity_path"]:
                rec["entity_path"] = entity_path
            # Prefer Chinese/non-ticker display name if current name looks like a ticker
            if name and (not rec["name"] or rec["name"] == rec["symbol"]):
                rec["name"] = name.strip()

    # Source 2 + 3: research_runs & GeminiDock runs_index.json
    recent = load_recent_research(
        settings,
        store,
        limit=200,
        include_failed=False,
        include_isolated=False,
        dedupe=False,
    )
    for item in recent:
        status = str(item.get("status") or "").strip().lower()
        if status not in _VALID_RESEARCH_STATUSES:
            continue
        rings = {str(r).strip().lower() for r in (item.get("rings") or []) if str(r).strip()}
        if not (rings & _TRIO_RINGS):
            continue
        raw_dir = str(item.get("company_dir") or "").strip()
        raw_sym = str(item.get("symbol") or "").strip()
        co_name = str(item.get("company_name") or "").strip()
        norm = normalize_symbol_to_canonical(raw_dir) if raw_dir else None
        if norm is None and raw_sym:
            norm = normalize_symbol_to_canonical(raw_sym)
        if norm is None and co_name:
            norm = _match_curated_alias(co_name)
        if norm is None:
            unmapped.append(
                {
                    "name": co_name or raw_dir or raw_sym,
                    "source": f"research:{item.get('source', 'local')}",
                    "reason": "无法解析有效股票代码",
                }
            )
            continue
        canon = norm[0]
        if co_name:
            research_name_to_code[co_name.lower()] = canon
        _merge_candidate(
            raw_code=canon,
            name=co_name,
            source_tag=f"research:{item.get('source', 'local')}",
        )

    # Source 1: yapex_ob/raw/reports/<dir>/ (read-only)
    for root in _resolve_wiki_roots(store, wiki_roots=wiki_roots):
        reports_root = root / "raw" / "reports"
        entities_root = root / "entities"
        if not reports_root.is_dir():
            continue
        for entry in sorted(reports_root.iterdir(), key=lambda p: p.name.lower()):
            if not entry.is_dir():
                continue
            dir_name = entry.name
            if dir_name.startswith(".") or dir_name == "_archive":
                continue

            # Must have at least one non-archived .md file matching trio regex
            trio_files = [
                f
                for f in sorted(entry.iterdir(), key=lambda p: p.name.lower())
                if f.is_file() and f.suffix.lower() == ".md" and TRIO_FILENAME_RE.search(f.name)
            ]
            if not trio_files:
                continue

            entity_file = entities_root / f"{dir_name}.md"
            has_entity = entity_file.is_file()

            # Try extracting code from report files for the dual validity gate
            report_code_norm: tuple[str, str, str] | None = None
            for tf in trio_files[:3]:
                report_code_norm = _extract_code_from_markdown(_safe_read_head(tf))
                if report_code_norm:
                    break

            # Dual validity gate: must either have entities/<dir>.md or valid ticker in report
            if not has_entity and report_code_norm is None:
                continue

            # Resolve canonical_code in priority order (Spec §3.1):
            resolved_code: str | None = None

            # 1. Existing tracked_companies by name
            ex_by_name = by_name.get(dir_name.lower())
            if ex_by_name is not None:
                resolved_code = ex_by_name["canonical_code"]

            # 2. research_runs / runs_index.json by name
            if resolved_code is None and dir_name.lower() in research_name_to_code:
                resolved_code = research_name_to_code[dir_name.lower()]

            # 3. entities/<dir>.md frontmatter/H1 or report frontmatter/H1
            if resolved_code is None and has_entity:
                ent_norm = _extract_code_from_markdown(_safe_read_head(entity_file))
                if ent_norm:
                    resolved_code = ent_norm[0]
            if resolved_code is None and report_code_norm is not None:
                resolved_code = report_code_norm[0]

            # 4. _CURATED_ALIASES
            if resolved_code is None:
                alias_norm = _match_curated_alias(dir_name)
                if alias_norm:
                    resolved_code = alias_norm[0]

            # 5. Unmapped -> warn and continue
            if resolved_code is None:
                logger.warning("primary_watch_pool: unmapped company directory %r under %s", dir_name, reports_root)
                unmapped.append(
                    {
                        "name": dir_name,
                        "source": "raw_reports",
                        "reason": "未找到匹配的股票代码",
                    }
                )
                continue

            _merge_candidate(
                raw_code=resolved_code,
                name=dir_name,
                source_tag="raw_reports",
                entity_path=str(entity_file) if has_entity else "",
            )

    discovered = sorted(discovered_map.values(), key=lambda x: (x["name"], x["canonical_code"]))
    return {
        "discovered": discovered,
        "unmapped": unmapped,
    }


def sync_primary_watch_pool(
    settings: Settings,
    store: DeskStore,
    *,
    dry_run: bool = False,
    wiki_roots: list[Path] | None = None,
) -> dict[str, Any]:
    """Discover trio companies and sync them into tracked_companies (respecting watch_policy=muted)."""
    result = discover_primary_watch_pool(settings, store, wiki_roots=wiki_roots)
    discovered = result["discovered"]
    unmapped = result["unmapped"]

    added: list[dict[str, Any]] = []
    updated: list[dict[str, Any]] = []
    skipped_muted: list[dict[str, Any]] = []

    for item in discovered:
        code = item["canonical_code"]
        existing = store.get_tracked_company(code)
        if existing is None:
            # Check if a legacy row exists under any dual-listing alias code (e.g. usBABA / usTCOM)
            for al_code in item.get("alias_codes") or []:
                legacy = store.get_tracked_company(al_code)
                if legacy is not None:
                    existing = legacy
                    break
        if existing is not None:
            if existing.get("watch_policy") == "muted":
                skipped_muted.append(item)
                continue
            target_code = existing["canonical_code"]
            candidate_aliases = [
                *(existing.get("alias_codes") or []),
                *(item.get("alias_codes") or []),
                code,
            ]
            merged_aliases = list(dict.fromkeys(a for a in candidate_aliases if a and a != target_code))
            need_update = (
                merged_aliases != (existing.get("alias_codes") or [])
                or (not existing.get("name") and bool(item.get("name")))
                or (not existing.get("currency") and bool(item.get("currency")))
            )
            if need_update:
                if not dry_run:
                    store.upsert_tracked_company(
                        canonical_code=target_code,
                        symbol=existing["symbol"] or item["symbol"],
                        name=existing["name"] or item["name"],
                        market=existing["market"] or item["market"],
                        currency=existing["currency"] or item["currency"],
                        alias_codes=merged_aliases,
                        source=existing.get("source") or "sync_pool",
                    )
                updated.append({**item, "canonical_code": target_code, "alias_codes": merged_aliases})
        else:
            if not dry_run:
                store.upsert_tracked_company(
                    canonical_code=code,
                    symbol=item["symbol"],
                    name=item["name"],
                    market=item["market"],
                    currency=item["currency"],
                    tier="观察",
                    tracking_enabled=True,
                    watch_policy="auto",
                    alias_codes=item.get("alias_codes") or [],
                    source="sync_pool",
                )
            added.append(item)

    return {
        "dry_run": bool(dry_run),
        "discovered": discovered,
        "added": added,
        "updated": updated,
        "skipped_muted": skipped_muted,
        "unmapped": unmapped,
    }


def select_watch_targets(
    store: DeskStore,
    *,
    scope: str = "holdings",
    max_items: int = 6,
) -> list[dict[str, Any]]:
    """Select active companies for primary_watch respecting tracking_enabled, watch_policy, and scope."""
    eff_scope = (scope or "holdings").strip().lower()
    companies = store.list_tracked_companies(include_disabled=False)
    selected: list[dict[str, Any]] = []
    for co in companies:
        policy = str(co.get("watch_policy") or "auto").strip().lower()
        if policy == "muted":
            continue
        if eff_scope == "holdings":
            if str(co.get("tier") or "").strip() != "持仓" and policy != "pinned":
                continue
        selected.append(co)

    selected.sort(
        key=lambda c: (
            0 if c.get("watch_policy") == "pinned" else 1,
            0 if str(c.get("tier") or "") == "持仓" else 1,
            str(c.get("canonical_code") or ""),
        )
    )
    if max_items and max_items > 0:
        return selected[: int(max_items)]
    return selected
