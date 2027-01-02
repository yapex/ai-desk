"""Internalized portfolio-tracker engine & CLI backed by AI Desk SQLite (`ai_desk.sqlite`)."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote as url_quote

import httpx

from .config import Settings
from .db import DeskStore
from .ir_materials_qa import normalize_symbol_to_canonical

ABBREV: dict[str, str] = {
    "泡泡玛特": "PM",
    "腾讯控股": "TX",
    "贵州茅台": "MT",
    "分众传媒": "FZ",
    "港交所": "HKEX",
    "香港交易所": "HKEX",
    "携程集团": "CT",
    "苹果": "AAPL",
    "阿里巴巴": "BABA",
    "美团": "MTU",
    "长江电力": "CJ",
}

VALID_TIERS: tuple[str, ...] = ("持仓", "观察")
VALID_TRIGGERS: tuple[str, ...] = ("到期", "条件", "事件")
VALID_RESOLVE: tuple[str, ...] = ("done", "expired", "escalated")
VALID_ASSUMPTION_TYPES: tuple[str, ...] = ("比率型", "绝对点位型", "分位型", "事件型")
VALID_ASSUMPTION_STATUSES: tuple[str, ...] = ("healthy", "leading", "triggered", "invalid", "confirmed")
VALID_PRICE_LINE_STATUSES: tuple[str, ...] = ("healthy", "leading", "triggered")

PRICE_WATCH_BAND = 0.02
PRICE_RANK: dict[str, int] = {"healthy": 0, "leading": 1, "triggered": 2}

EARNINGS_KEYWORDS: tuple[str, ...] = (
    "財報", "财报", "業績", "业绩", "年報", "年报", "季報", "季报",
    "中期報告", "中期报告", "年度報告", "年度报告", "10-K", "10-Q",
    "Annual Report", "Interim Report", "Results Announcement", "盈利預告", "盈利预告",
)

_MARKET_ALIASES: dict[str, str] = {
    "A股": "CN",
    "沪深": "CN",
    "CN": "CN",
    "SH": "CN",
    "SZ": "CN",
    "港股": "HK",
    "HK": "HK",
    "HKG": "HK",
    "美股": "US",
    "US": "US",
    "NYSE": "US",
    "NASDAQ": "US",
}

DEFAULT_SERVER_URL = "http://127.0.0.1:8785"


def _normalize_market_code(raw: str) -> str:
    s = (raw or "").strip()
    return _MARKET_ALIASES.get(s, _MARKET_ALIASES.get(s.upper(), s.upper()))


def _canonicalize_symbol(raw: str, market_hint: str = "") -> tuple[str, str, str]:
    """Return (canonical_code, display_symbol, market_code)."""
    sym = (raw or "").strip()
    norm = normalize_symbol_to_canonical(sym)
    if norm:
        canon, cli_sym, mkt = norm
        return canon, cli_sym, (_normalize_market_code(market_hint) or mkt)
    # Handle bare 5-digit HK tickers like "00700" when market_hint indicates HK
    m_hint = _normalize_market_code(market_hint)
    if sym.isdigit() and len(sym) == 5 and (m_hint == "HK" or sym.startswith("0")):
        return f"hk{sym}", f"{sym}.HK", "HK"
    if sym.isdigit() and len(sym) == 6:
        prefix = "sh" if sym.startswith(("5", "6", "9")) else "sz"
        return f"{prefix}{sym}", f"{sym}.{'SH' if prefix == 'sh' else 'SZ'}", "CN"
    clean = sym.lower()
    return clean, sym, m_hint


def _fmt_price(value: float) -> str:
    return f"{float(value):g}"


def normalize_assumption_status(raw: str | None) -> str:
    """Normalize assumption status to the 5-state machine; legacy 'watch' maps to 'leading'."""
    st = (raw or "healthy").strip().lower()
    if st == "watch":
        return "leading"
    if st not in VALID_ASSUMPTION_STATUSES:
        raise ValueError(f"status 必须是 {VALID_ASSUMPTION_STATUSES}（旧值 watch 会自动归一为 leading）")
    return st


def resolve_tracked_company(store: DeskStore, query: str) -> dict[str, Any] | None:
    """Resolve a tracked company by canonical_code, symbol, normalized ticker, or exact name."""
    key = (query or "").strip()
    if not key:
        return None
    direct = store.get_tracked_company(key)
    if direct is not None:
        return direct
    canon, _, _ = _canonicalize_symbol(key)
    if canon and canon != key:
        hit = store.get_tracked_company(canon)
        if hit is not None:
            return hit
    key_up = key.upper()
    canon_up = (canon or "").upper()
    key_digits = "".join(ch for ch in key if ch.isdigit())
    for row in store.list_tracked_companies(include_disabled=True):
        if row["name"] == key:
            return row
        if row["symbol"].upper() == key_up:
            return row
        if row["canonical_code"].upper() == key_up:
            return row
        aliases = [str(a).strip().upper() for a in (row.get("alias_codes") or []) if str(a).strip()]
        if key_up in aliases or (canon_up and canon_up in aliases):
            return row
        if key_digits and row["symbol"].split(".")[0] == key_digits and len(key_digits) >= 5:
            return row
    return None


def _require_company(store: DeskStore, query: str) -> dict[str, Any]:
    co = resolve_tracked_company(store, query)
    if co is None:
        raise LookupError(f"未找到跟踪公司: {query}")
    return co


def _require_not_frozen(company: dict[str, Any]) -> None:
    if not company.get("tracking_enabled", True):
        raise ValueError(f"{company['name'] or company['canonical_code']} 已 track off（frozen）——先 track on 再操作")


def _allocate_item_id(store: DeskStore, company: dict[str, Any]) -> str:
    name = company.get("name") or ""
    symbol = (company.get("symbol") or "").upper()
    abbrev = ABBREV.get(name)
    if not abbrev:
        digits = "".join(ch for ch in (symbol or name) if ch.isdigit())
        alpha = "".join(ch for ch in symbol.split(".")[0] if ch.isalpha())
        if digits:
            abbrev = digits[:4]
        elif alpha:
            abbrev = alpha[:4]
        else:
            abbrev = "XX"
    existing_ids = {it["id"] for it in store.list_tracking_items()}
    n = 1
    while f"{abbrev}-{n:03d}" in existing_ids:
        n += 1
    return f"{abbrev}-{n:03d}"


def _allocate_assumption_id(store: DeskStore, company: dict[str, Any]) -> str:
    name = company.get("name") or ""
    symbol = (company.get("symbol") or "").upper()
    abbrev = ABBREV.get(name) or "".join(ch for ch in symbol.split(".")[0] if ch.isalnum())[:4] or "XX"
    existing_ids = {a["id"] for a in store.list_tracking_assumptions()}
    n = 1
    while f"{abbrev}-{n:02d}" in existing_ids:
        n += 1
    return f"{abbrev}-{n:02d}"


def _normalize_price_line_rule(raw: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("price line 项必须是对象")
    action = str(raw.get("action") or "").strip()
    if not action:
        raise ValueError("price line action 不能为空")
    try:
        threshold = float(raw["threshold"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"price line '{action}' threshold 必须是数字") from exc
    if threshold <= 0:
        raise ValueError(f"price line '{action}' threshold 必须大于 0")
    status = str(raw.get("status") or "healthy").strip().lower()
    if status not in VALID_PRICE_LINE_STATUSES:
        raise ValueError(f"price line status 必须是 {VALID_PRICE_LINE_STATUSES}")
    triggered_at = raw.get("triggered_at")
    return {
        "action": action,
        "threshold": threshold,
        "status": status,
        "triggered_at": str(triggered_at).strip()[:10] if triggered_at else None,
        "note": str(raw.get("note") or ""),
    }


# ---------- Companies & Calendar ----------

def add_or_update_company(
    store: DeskStore,
    *,
    ticker: str,
    name: str = "",
    market: str = "",
    currency: str = "",
    tier: str = "观察",
    tracking_enabled: bool = True,
    next_report_date: str = "",
    next_period: str = "",
    notes: str = "",
) -> dict[str, Any]:
    eff_tier = (tier or "观察").strip()
    if eff_tier not in VALID_TIERS:
        raise ValueError(f"tier 必须是 {VALID_TIERS}")
    canon, cli_sym, mkt = _canonicalize_symbol(ticker, market)
    if not canon:
        raise ValueError("ticker 不能为空")
    return store.upsert_tracked_company(
        canonical_code=canon,
        symbol=cli_sym,
        name=(name or cli_sym).strip(),
        market=mkt,
        currency=currency.strip().upper(),
        tier=eff_tier,
        tracking_enabled=tracking_enabled,
        next_report_date=next_report_date,
        next_period=next_period,
        notes=notes,
        source="manual",
    )


def set_company_calendar(
    store: DeskStore,
    company: str,
    *,
    next_report: str,
    period: str,
    source: str = "",
) -> dict[str, Any]:
    co = _require_company(store, company)
    _require_not_frozen(co)
    note_val = f"calendar:{source.strip()}" if source.strip() else co.get("notes", "")
    return store.upsert_tracked_company(
        canonical_code=co["canonical_code"],
        symbol=co["symbol"],
        name=co["name"],
        market=co["market"],
        next_report_date=(next_report or "").strip()[:10],
        next_period=(period or "").strip(),
        notes=note_val,
        source="manual",
    )


# ---------- Tracking Items Ledger ----------

def add_tracking_item(
    store: DeskStore,
    *,
    company: str,
    content: str,
    trigger_type: str,
    source: str,
    due: str | None = None,
    falsifier: str | None = None,
    item_id: str | None = None,
    status: str = "open",
    resolved_note: str | None = None,
    resolved_at: str | None = None,
    created_at: str | None = None,
    allow_frozen: bool = False,
) -> dict[str, Any]:
    trig = (trigger_type or "").strip()
    if trig not in VALID_TRIGGERS:
        raise ValueError(f"trigger_type 必须是 {VALID_TRIGGERS}")
    if trig == "到期" and not (due and str(due).strip()):
        raise ValueError("到期型必须填写 due (YYYY-MM-DD)")
    if trig == "条件" and not (falsifier and str(falsifier).strip()):
        raise ValueError("条件型必须填写 falsifier（含具体数字/事件的可证伪阈值）")
    if not (content or "").strip():
        raise ValueError("content 不能为空")
    co = _require_company(store, company)
    if not allow_frozen:
        _require_not_frozen(co)
    eff_id = (item_id or "").strip() or _allocate_item_id(store, co)
    return store.upsert_tracking_item(
        item_id=eff_id,
        canonical_code=co["canonical_code"],
        company=co["name"] or co["symbol"],
        source=(source or "").strip(),
        content=content.strip(),
        trigger_type=trig,
        due=str(due).strip() if due else None,
        falsifier=str(falsifier).strip() if falsifier else None,
        status=(status or "open").strip() or "open",
        resolved_note=resolved_note,
        resolved_at=resolved_at,
        created_at=created_at,
    )


def resolve_tracking_item(
    store: DeskStore,
    item_id: str,
    *,
    status: str = "done",
    note: str,
    resolved_at: str | None = None,
) -> dict[str, Any]:
    eff_status = (status or "").strip()
    if eff_status not in VALID_RESOLVE:
        raise ValueError(f"status 必须是 {VALID_RESOLVE}")
    if not (note or "").strip():
        raise ValueError("必须填写 note（验证✓/反转✗ + 一句话证据）")
    existing = store.get_tracking_item(item_id)
    if existing is None:
        raise LookupError(f"未找到跟踪项: {item_id}")
    if existing["status"] != "open":
        raise ValueError(f"{item_id} 已是 {existing['status']}，不可重复核销")
    return store.upsert_tracking_item(
        item_id=existing["id"],
        canonical_code=existing["canonical_code"],
        company=existing["company"],
        source=existing["source"],
        content=existing["content"],
        trigger_type=existing["trigger_type"],
        due=existing["due"],
        falsifier=existing["falsifier"],
        status=eff_status,
        resolved_note=note.strip(),
        resolved_at=(resolved_at or date.today().isoformat())[:10],
        created_at=existing["created_at"],
    )


def list_tracking_items(
    store: DeskStore,
    *,
    company: str | None = None,
    status: str | None = None,
    due_within: str | None = None,
    include_frozen: bool = False,
    today: date | None = None,
) -> list[dict[str, Any]]:
    canonical_code: str | None = None
    if company:
        co = resolve_tracked_company(store, company)
        if co is None:
            return []
        canonical_code = co["canonical_code"]
    eff_status = (status or "open").strip()
    items = store.list_tracking_items(
        canonical_code=canonical_code,
        status=None if eff_status == "all" else eff_status,
    )
    if not include_frozen:
        frozen_codes = {
            c["canonical_code"]
            for c in store.list_tracked_companies(include_disabled=True)
            if not c.get("tracking_enabled", True)
        }
        items = [it for it in items if it["canonical_code"] not in frozen_codes]
    if due_within:
        raw_dw = str(due_within).strip().rstrip("dD")
        try:
            days = int(raw_dw)
        except ValueError as exc:
            raise ValueError("due_within 格式应为 Nd（例如 30d）") from exc
        horizon = (today or date.today()) + timedelta(days=days)
        filtered: list[dict[str, Any]] = []
        for it in items:
            due = it.get("due")
            if not due:
                continue
            try:
                if date.fromisoformat(str(due)[:10]) <= horizon:
                    filtered.append(it)
            except ValueError:
                continue
        filtered.sort(key=lambda x: str(x.get("due") or ""))
        items = filtered
    return items


# ---------- Assumptions (5-state machine) ----------

def upsert_assumption(
    store: DeskStore,
    *,
    company: str,
    hypothesis: str,
    verify: str = "",
    falsifier: str = "",
    assumption_id: str | None = None,
    assumption_type: str = "事件型",
    status: str = "healthy",
    next_check: str = "",
    note: str = "",
    allow_frozen: bool = False,
) -> dict[str, Any]:
    co = _require_company(store, company)
    if not allow_frozen:
        _require_not_frozen(co)
    if not (hypothesis or "").strip():
        raise ValueError("hypothesis 不能为空")
    eff_type = (assumption_type or "事件型").strip()
    if eff_type not in VALID_ASSUMPTION_TYPES:
        raise ValueError(f"type 必须是 {VALID_ASSUMPTION_TYPES}")
    eff_status = normalize_assumption_status(status)
    eff_id = (assumption_id or "").strip() or _allocate_assumption_id(store, co)
    return store.upsert_tracking_assumption(
        assumption_id=eff_id,
        canonical_code=co["canonical_code"],
        company=co["name"] or co["symbol"],
        hypothesis=hypothesis.strip(),
        verify=(verify or "").strip(),
        falsifier=(falsifier or "").strip(),
        assumption_type=eff_type,
        status=eff_status,
        next_check=(next_check or "").strip(),
        note=(note or "").strip(),
    )


def patch_assumption(
    store: DeskStore,
    assumption_id: str,
    *,
    hypothesis: str | None = None,
    verify: str | None = None,
    falsifier: str | None = None,
    assumption_type: str | None = None,
    status: str | None = None,
    next_check: str | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    existing = store.get_tracking_assumption(assumption_id)
    if existing is None:
        raise LookupError(f"未找到投资假设: {assumption_id}")
    eff_type = existing["type"] if assumption_type is None else assumption_type.strip()
    if eff_type not in VALID_ASSUMPTION_TYPES:
        raise ValueError(f"type 必须是 {VALID_ASSUMPTION_TYPES}")
    eff_status = existing["status"] if status is None else normalize_assumption_status(status)
    return store.upsert_tracking_assumption(
        assumption_id=existing["id"],
        canonical_code=existing["canonical_code"],
        company=existing["company"],
        hypothesis=existing["hypothesis"] if hypothesis is None else hypothesis.strip(),
        verify=existing["verify"] if verify is None else verify.strip(),
        falsifier=existing["falsifier"] if falsifier is None else falsifier.strip(),
        assumption_type=eff_type,
        status=eff_status,
        next_check=existing["next_check"] if next_check is None else next_check.strip(),
        note=existing["note"] if note is None else note.strip(),
    )


def list_assumptions(
    store: DeskStore,
    *,
    company: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    canonical_code: str | None = None
    if company:
        co = resolve_tracked_company(store, company)
        if co is None:
            return []
        canonical_code = co["canonical_code"]
    eff_status = normalize_assumption_status(status) if (status and status != "all") else status
    return store.list_tracking_assumptions(canonical_code=canonical_code, status=eff_status)


def delete_assumption(store: DeskStore, assumption_id: str) -> bool:
    return store.delete_tracking_assumption(assumption_id)


# ---------- Price Lines & Sentinel ----------

def upsert_price_lines(
    store: DeskStore,
    *,
    company: str,
    lines: list[dict[str, Any]],
    source_report: str = "",
    enabled: bool = True,
    ticker: str = "",
    last_checked: str = "",
    last_price: float | None = None,
    preserve_existing_status: bool = False,
) -> dict[str, Any]:
    co = _require_company(store, company)
    norm_lines = [_normalize_price_line_rule(ln) for ln in lines]
    existing = store.get_tracking_price_line(co["canonical_code"])
    if preserve_existing_status and existing is not None:
        old_by_action = {str(x.get("action") or ""): x for x in existing.get("lines") or []}
        for ln in norm_lines:
            old = old_by_action.get(ln["action"])
            if old and PRICE_RANK.get(str(old.get("status") or "healthy"), 0) > PRICE_RANK.get(ln["status"], 0):
                ln["status"] = str(old["status"])
                ln["triggered_at"] = old.get("triggered_at")
                if not ln["note"] and old.get("note"):
                    ln["note"] = str(old["note"])
    eff_ticker = (ticker or (existing["ticker"] if existing else "") or co["symbol"]).strip()
    eff_checked = last_checked or (existing["last_checked"] if existing else "")
    eff_price = last_price if last_price is not None else (existing["last_price"] if existing else None)
    return store.upsert_tracking_price_line(
        canonical_code=co["canonical_code"],
        company=co["name"] or co["symbol"],
        ticker=eff_ticker,
        source_report=source_report or (existing["source_report"] if existing else ""),
        enabled=enabled,
        lines=norm_lines,
        last_checked=eff_checked,
        last_price=eff_price,
    )


def list_price_lines(
    store: DeskStore,
    *,
    company: str | None = None,
    enabled_only: bool = False,
) -> list[dict[str, Any]]:
    canonical_code: str | None = None
    if company:
        co = resolve_tracked_company(store, company)
        if co is None:
            return []
        canonical_code = co["canonical_code"]
    return store.list_tracking_price_lines(canonical_code=canonical_code, enabled_only=enabled_only)


def delete_price_lines(store: DeskStore, company_or_code: str) -> bool:
    if store.delete_tracking_price_line(company_or_code):
        return True
    co = resolve_tracked_company(store, company_or_code)
    if co is not None:
        return store.delete_tracking_price_line(co["canonical_code"])
    return False


def judge_price_line(line: dict[str, Any], close: float) -> str:
    """Close price -> target status (monotonic: never auto-downgrades outside band)."""
    threshold = float(line["threshold"])
    if close < threshold:
        return "triggered"
    if close < threshold * (1.0 + PRICE_WATCH_BAND):
        return "leading"
    return str(line.get("status") or "healthy")


def apply_price_to_entry(entry: dict[str, Any], close: float, today_str: str) -> list[dict[str, Any]]:
    """Upgrade lines in-place and record last_checked/last_price; returns upgraded lines."""
    changed: list[dict[str, Any]] = []
    for line in entry.get("lines") or []:
        cur_status = str(line.get("status") or "healthy")
        target = judge_price_line(line, close)
        if PRICE_RANK.get(target, 0) <= PRICE_RANK.get(cur_status, 0):
            continue
        line["status"] = target
        line["triggered_at"] = today_str
        if not line.get("note"):
            line["note"] = (
                f"收盘 {_fmt_price(close)} 破线"
                if target == "triggered"
                else f"收盘 {_fmt_price(close)} 进入 2% 警戒带"
            )
        changed.append(dict(line))
    entry["last_checked"] = today_str
    entry["last_price"] = float(close)
    return changed


def get_price_with_retry(ticker: str, fetch: Callable[[str], float | None]) -> float | None:
    """Retry quote once on exception or empty result."""
    for _ in range(2):
        try:
            price = fetch(ticker)
            if price is not None and float(price) > 0:
                return float(price)
        except Exception:
            continue
    return None


def fetch_quote_from_pipeline(settings: Settings, ticker: str) -> float | None:
    """Fetch quote close price from AI Desk's configured data-pipeline."""
    pipe = settings.data_pipeline_dir / "scripts" / "data_pipeline.py"
    if not pipe.is_file():
        raise RuntimeError(f"data_pipeline.py 未找到：{pipe}")
    uv_bin = settings.uv_bin or "uv"
    cmd = [uv_bin, "run", "python", str(pipe), "fetch", "--domain", "quote", ticker]
    proc = subprocess.run(
        cmd,
        cwd=str(settings.data_pipeline_dir),
        capture_output=True,
        text=True,
        timeout=120,
    )
    if proc.returncode != 0:
        return None
    idx = proc.stdout.find("{")
    if idx < 0:
        return None
    payload = json.loads(proc.stdout[idx:])
    price = (payload.get("data") or {}).get("price")
    return float(price) if isinstance(price, (int, float)) else None


def format_price_watch_alert(alerts: list[tuple[dict[str, Any], list[dict[str, Any]]]], today_str: str) -> str:
    """Format human-readable watchdog alert; returns empty string when no line upgraded."""
    if not alerts:
        return ""
    out = [f"📉 价格线触发 · {today_str}"]
    for entry, changed in alerts:
        close = float(entry["last_price"])
        out.append(f"{entry['company']} {entry['ticker']} 现价 {_fmt_price(close)}（quote 收盘口径）")
        for line in changed:
            if line["status"] == "triggered":
                out.append(
                    f"  ✅→ 已在下方：{line['action']} {_fmt_price(line['threshold'])}"
                    f"（{line['triggered_at']} 触发）"
                )
        for line in entry.get("lines") or []:
            if line.get("status") != "leading":
                continue
            threshold = float(line["threshold"])
            dist = abs(close - threshold) / threshold * 100.0
            note = f"；{line['note']}" if line.get("note") else ""
            out.append(
                f"  ⚠️ leading：{line['action']} {_fmt_price(threshold)}"
                f"（现价距 {dist:.1f}%{note}）"
            )
        out.append(f"  判定权在老板，本提醒不带建议。来源：{entry.get('source_report', '')}")
    return "\n".join(out)


def run_price_watch(
    settings: Settings,
    store: DeskStore,
    *,
    company: str | None = None,
    dry_run: bool = False,
    today: str | None = None,
    price_fetcher: Callable[[str], float | None] | None = None,
) -> dict[str, Any]:
    """Run price-line sentinel across enabled entries in SQLite."""
    today_str = (today or date.today().isoformat())[:10]
    entries = list_price_lines(store, company=company, enabled_only=True)
    if company and not entries:
        # Also allow matching by raw ticker string stored on price_lines
        entries = [
            e for e in list_price_lines(store, enabled_only=True)
            if company in (e["company"], e["ticker"], e["canonical_code"])
        ]
        if not entries:
            raise LookupError(f"price_lines 中未找到: {company}")

    fetcher = price_fetcher or (lambda t: fetch_quote_from_pipeline(settings, t))
    alerts: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
    failed: list[dict[str, Any]] = []
    checked: list[dict[str, Any]] = []

    fetched_prices: dict[int, float | None] = {}
    if len(entries) > 1:
        from concurrent.futures import ThreadPoolExecutor

        def _fetch_idx(idx_entry: tuple[int, dict[str, Any]]) -> tuple[int, float | None]:
            idx, ent = idx_entry
            return idx, get_price_with_retry(ent["ticker"], fetcher)

        with ThreadPoolExecutor(max_workers=min(6, len(entries))) as pool:
            for idx, px in pool.map(_fetch_idx, enumerate(entries)):
                fetched_prices[idx] = px

    for idx, entry in enumerate(entries):
        work = json.loads(json.dumps(entry, ensure_ascii=False))
        close = fetched_prices[idx] if idx in fetched_prices else get_price_with_retry(work["ticker"], fetcher)
        if close is None:
            failed.append({"canonical_code": work["canonical_code"], "company": work["company"], "ticker": work["ticker"]})
            continue
        changed = apply_price_to_entry(work, close, today_str)
        if not dry_run:
            store.upsert_tracking_price_line(
                canonical_code=work["canonical_code"],
                company=work["company"],
                ticker=work["ticker"],
                source_report=work["source_report"],
                enabled=work["enabled"],
                lines=work["lines"],
                last_checked=work["last_checked"],
                last_price=work["last_price"],
            )
        checked.append(
            {
                "canonical_code": work["canonical_code"],
                "company": work["company"],
                "ticker": work["ticker"],
                "close": close,
                "upgraded_count": len(changed),
            }
        )
        if changed:
            alerts.append((work, changed))

    all_failed = bool(entries) and len(failed) == len(entries)
    alert_text = format_price_watch_alert(alerts, today_str)
    return {
        "today": today_str,
        "dry_run": dry_run,
        "checked_count": len(checked),
        "checked": checked,
        "failed": failed,
        "all_failed": all_failed,
        "alert_count": len(alerts),
        "alert_text": alert_text,
        "alerts": [
            {"company": e["company"], "ticker": e["ticker"], "close": e["last_price"], "changed": ch}
            for e, ch in alerts
        ],
    }


# ---------- Earnings Notice Sentinel ----------

def _fetch_notices_from_pipeline(settings: Settings, ticker: str) -> list[dict[str, Any]]:
    pipe = settings.data_pipeline_dir / "scripts" / "data_pipeline.py"
    if not pipe.is_file():
        return []
    uv_bin = settings.uv_bin or "uv"
    cmd = [uv_bin, "run", "python", str(pipe), "fetch", "--domain", "events", ticker]
    proc = subprocess.run(
        cmd,
        cwd=str(settings.data_pipeline_dir),
        capture_output=True,
        text=True,
        timeout=120,
    )
    if proc.returncode != 0:
        return []
    idx = proc.stdout.find("{")
    if idx < 0:
        return []
    env = json.loads(proc.stdout[idx:])
    notices = (env.get("data") or {}).get("notices") or []
    return [n for n in notices if isinstance(n, dict)]


def run_earnings_sentinel(
    settings: Settings,
    store: DeskStore,
    *,
    company: str | None = None,
    notices_fetcher: Callable[[str], list[dict[str, Any]]] | None = None,
) -> dict[str, dict[str, Any]]:
    """Scan enabled companies' latest notices for earnings keywords (deterministic output)."""
    companies = store.list_tracked_companies(include_disabled=False)
    if company:
        co = resolve_tracked_company(store, company)
        companies = [co] if co and co.get("tracking_enabled", True) else []
    fetcher = notices_fetcher or (lambda t: _fetch_notices_from_pipeline(settings, t))
    hits: dict[str, list[str]] = {}
    fetched_notices: dict[int, list[dict[str, Any]]] = {}
    if len(companies) > 1:
        from concurrent.futures import ThreadPoolExecutor

        def _fetch_co(idx_co: tuple[int, dict[str, Any]]) -> tuple[int, list[dict[str, Any]]]:
            idx, co_item = idx_co
            try:
                return idx, fetcher(co_item["symbol"])
            except Exception:
                return idx, []

        with ThreadPoolExecutor(max_workers=min(6, len(companies))) as pool:
            for idx, nlist in pool.map(_fetch_co, enumerate(companies)):
                fetched_notices[idx] = nlist

    for idx, co in enumerate(companies):
        try:
            notices = fetched_notices[idx] if idx in fetched_notices else fetcher(co["symbol"])
        except Exception:
            continue
        titles: list[str] = []
        for n in notices[:10]:
            title = str(n.get("title") or n.get("TITLE") or "").strip()
            if title and any(kw in title for kw in EARNINGS_KEYWORDS):
                titles.append(title)
        if titles:
            key = co["name"] or co["symbol"]
            hits[key] = sorted(set(titles))
    return {k: hits[k] for k in sorted(hits)}


# ---------- Import / Export tracking.json v2.1 ----------

def import_tracking_json(
    store: DeskStore,
    source: str | Path | dict[str, Any],
    *,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Non-destructively import a legacy tracking.json (file path or dict) into AI Desk SQLite."""
    if isinstance(source, dict):
        data = source
    else:
        src_path = Path(source).expanduser()
        if not src_path.is_file():
            raise LookupError(f"tracking.json 不存在: {src_path}")
        data = json.loads(src_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("tracking.json 顶层必须是 JSON 对象")

    counts = {"companies": 0, "assumptions": 0, "items": 0, "price_lines": 0, "skipped_items": 0}
    name_to_code: dict[str, str] = {}

    for co in data.get("companies") or []:
        if not isinstance(co, dict):
            continue
        raw_ticker = str(co.get("ticker") or "").strip()
        raw_name = str(co.get("name") or raw_ticker).strip()
        if not raw_ticker and not raw_name:
            continue
        market_code = _normalize_market_code(str(co.get("market") or ""))
        canon, cli_sym, eff_mkt = _canonicalize_symbol(raw_ticker or raw_name, market_code)
        ec = co.get("earnings_calendar") if isinstance(co.get("earnings_calendar"), dict) else {}
        existing_co = store.get_tracked_company(canon)
        if existing_co is None or overwrite:
            store.upsert_tracked_company(
                canonical_code=canon,
                symbol=cli_sym,
                name=raw_name,
                market=eff_mkt,
                currency=str(co.get("currency") or "").strip().upper(),
                tier=str(co.get("tier") or "观察").strip() or "观察",
                tracking_enabled=bool(co.get("tracking_enabled", True)),
                added_at=str(co.get("added_at") or "").strip()[:10] or None,
                frozen_since=str(co.get("frozen_since") or "").strip()[:10] if co.get("frozen_since") else None,
                next_report_date=str(ec.get("next_report") or "").strip()[:10],
                next_period=str(ec.get("period") or "").strip(),
                notes=str(ec.get("source") or "").strip(),
                source="imported_tracking_json",
            )
            counts["companies"] += 1
        name_to_code[raw_name] = canon
        if raw_ticker:
            name_to_code[raw_ticker] = canon

        for raw_a in co.get("assumptions") or []:
            if not isinstance(raw_a, dict):
                continue
            aid = str(raw_a.get("id") or "").strip()
            hyp = str(raw_a.get("hypothesis") or "").strip()
            if not aid or not hyp:
                continue
            existing_a = store.get_tracking_assumption(aid)
            if existing_a is not None and not overwrite:
                continue
            raw_type = str(raw_a.get("type") or "事件型").strip()
            eff_type = raw_type if raw_type in VALID_ASSUMPTION_TYPES else "事件型"
            try:
                eff_status = normalize_assumption_status(str(raw_a.get("status") or "healthy"))
            except ValueError:
                eff_status = "leading"
            store.upsert_tracking_assumption(
                assumption_id=aid,
                canonical_code=canon,
                company=raw_name,
                hypothesis=hyp,
                verify=str(raw_a.get("verify") or ""),
                falsifier=str(raw_a.get("falsifier") or ""),
                assumption_type=eff_type,
                status=eff_status,
                next_check=str(raw_a.get("next_check") or ""),
                note=str(raw_a.get("note") or ""),
            )
            counts["assumptions"] += 1

    for raw_it in data.get("items") or []:
        if not isinstance(raw_it, dict):
            continue
        iid = str(raw_it.get("id") or "").strip()
        co_name = str(raw_it.get("company") or "").strip()
        content = str(raw_it.get("content") or "").strip()
        if not iid or not content:
            counts["skipped_items"] += 1
            continue
        existing_it = store.get_tracking_item(iid)
        if existing_it is not None and not overwrite:
            continue
        canon = name_to_code.get(co_name, "")
        if not canon:
            found = resolve_tracked_company(store, co_name)
            canon = found["canonical_code"] if found else f"legacy:{co_name}"
        trig = str(raw_it.get("trigger_type") or "事件").strip()
        if trig not in VALID_TRIGGERS:
            trig = "事件"
        store.upsert_tracking_item(
            item_id=iid,
            canonical_code=canon,
            company=co_name,
            source=str(raw_it.get("source") or ""),
            content=content,
            trigger_type=trig,
            due=str(raw_it["due"]).strip() if raw_it.get("due") else None,
            falsifier=str(raw_it["falsifier"]).strip() if raw_it.get("falsifier") else None,
            status=str(raw_it.get("status") or "open").strip() or "open",
            resolved_note=raw_it.get("resolved_note"),
            resolved_at=str(raw_it["resolved_at"]).strip()[:10] if raw_it.get("resolved_at") else None,
            created_at=str(raw_it.get("created_at") or "").strip()[:10] or None,
        )
        counts["items"] += 1

    for raw_pl in data.get("price_lines") or []:
        if not isinstance(raw_pl, dict):
            continue
        pl_company = str(raw_pl.get("company") or "").strip()
        pl_ticker = str(raw_pl.get("ticker") or "").strip()
        canon = name_to_code.get(pl_company) or name_to_code.get(pl_ticker) or ""
        if not canon:
            found = resolve_tracked_company(store, pl_company) or resolve_tracked_company(store, pl_ticker)
            if found:
                canon = found["canonical_code"]
            else:
                canon, cli_sym, eff_mkt = _canonicalize_symbol(pl_ticker or pl_company, "")
                store.upsert_tracked_company(
                    canonical_code=canon,
                    symbol=cli_sym,
                    name=pl_company or cli_sym,
                    market=eff_mkt,
                    source="imported_tracking_json",
                )
        existing_pl = store.get_tracking_price_line(canon)
        if existing_pl is not None and not overwrite:
            continue
        raw_lines = raw_pl.get("lines") if isinstance(raw_pl.get("lines"), list) else []
        norm_lines = [_normalize_price_line_rule(ln) for ln in raw_lines if isinstance(ln, dict)]
        lp = raw_pl.get("last_price")
        store.upsert_tracking_price_line(
            canonical_code=canon,
            company=pl_company or pl_ticker,
            ticker=pl_ticker or canon,
            source_report=str(raw_pl.get("source_report") or ""),
            enabled=bool(raw_pl.get("enabled", True)),
            lines=norm_lines,
            last_checked=str(raw_pl.get("last_checked") or "")[:10],
            last_price=float(lp) if isinstance(lp, (int, float)) else None,
        )
        counts["price_lines"] += 1

    return {"ok": True, "stats": counts}


def export_tracking_json(store: DeskStore) -> dict[str, Any]:
    """Export SQLite ledger back to tracking.json v2.1 schema."""
    companies_rows = store.list_tracked_companies(include_disabled=True)
    assump_by_code: dict[str, list[dict[str, Any]]] = {}
    for a in store.list_tracking_assumptions():
        assump_by_code.setdefault(a["canonical_code"], []).append(
            {
                "id": a["id"],
                "hypothesis": a["hypothesis"],
                "verify": a["verify"],
                "falsifier": a["falsifier"],
                "type": a["type"],
                "status": a["status"],
                "next_check": a["next_check"],
                **({"note": a["note"]} if a["note"] else {}),
            }
        )
    companies_out = []
    for c in companies_rows:
        ec: dict[str, str] = {}
        if c["next_report_date"] or c["next_period"]:
            ec = {
                "next_report": c["next_report_date"],
                "period": c["next_period"],
                "source": c["notes"],
            }
        entry: dict[str, Any] = {
            "ticker": c["symbol"],
            "name": c["name"],
            "market": c["market"],
            "currency": c["currency"],
            "tier": c["tier"],
            "tracking_enabled": c["tracking_enabled"],
            "added_at": c["added_at"] or c["created_at"][:10],
            "earnings_calendar": ec,
            "assumptions": assump_by_code.get(c["canonical_code"], []),
        }
        if c["frozen_since"]:
            entry["frozen_since"] = c["frozen_since"]
        companies_out.append(entry)

    items_out = [
        {
            "id": it["id"],
            "company": it["company"],
            "source": it["source"],
            "content": it["content"],
            "trigger_type": it["trigger_type"],
            "due": it["due"],
            "falsifier": it["falsifier"],
            "status": it["status"],
            "resolved_note": it["resolved_note"],
            **({"resolved_at": it["resolved_at"]} if it["resolved_at"] else {}),
            "created_at": it["created_at"],
        }
        for it in store.list_tracking_items()
    ]
    price_lines_out = [
        {
            "company": pl["company"],
            "ticker": pl["ticker"],
            "source_report": pl["source_report"],
            "enabled": pl["enabled"],
            "lines": pl["lines"],
            "last_checked": pl["last_checked"] or None,
            "last_price": pl["last_price"],
        }
        for pl in store.list_tracking_price_lines()
    ]
    return {
        "updated_at": date.today().isoformat(),
        "companies": companies_out,
        "items": items_out,
        "price_lines": price_lines_out,
    }


def build_tracking_radar_summary(store: DeskStore, *, today: date | None = None) -> dict[str, Any]:
    """Build compact tracking summary for AI Desk `/api/desk/radar` and UI badges."""
    today_dt = today or date.today()
    horizon_14 = today_dt + timedelta(days=14)
    open_items = list_tracking_items(store, status="open", include_frozen=False, today=today_dt)
    due_14 = 0
    overdue = 0
    for it in open_items:
        due = it.get("due")
        if not due:
            continue
        try:
            due_dt = date.fromisoformat(str(due)[:10])
        except ValueError:
            continue
        if due_dt < today_dt:
            overdue += 1
        if due_dt <= horizon_14:
            due_14 += 1
    assumptions = store.list_tracking_assumptions()
    triggered_a = [a for a in assumptions if a["status"] == "triggered"]
    leading_a = [a for a in assumptions if a["status"] == "leading"]

    price_entries = store.list_tracking_price_lines(enabled_only=True)
    triggered_pl: list[dict[str, Any]] = []
    leading_pl: list[dict[str, Any]] = []
    for pl in price_entries:
        for ln in pl.get("lines") or []:
            st = str(ln.get("status") or "healthy")
            item = {
                "canonical_code": pl["canonical_code"],
                "company": pl["company"],
                "ticker": pl["ticker"],
                "action": ln.get("action"),
                "threshold": ln.get("threshold"),
                "status": st,
                "triggered_at": ln.get("triggered_at"),
                "last_price": pl.get("last_price"),
            }
            if st == "triggered":
                triggered_pl.append(item)
            elif st == "leading":
                leading_pl.append(item)

    return {
        "companies_count": len(store.list_tracked_companies(include_disabled=False)),
        "open_items_count": len(open_items),
        "overdue_items_count": overdue,
        "due_within_14d_count": due_14,
        "assumptions_count": len(assumptions),
        "triggered_assumptions": triggered_a,
        "leading_assumptions": leading_a,
        "price_lines_count": len(price_entries),
        "triggered_price_lines": triggered_pl,
        "leading_price_lines": leading_pl,
    }


# ---------- Unified CLI (`ai-desk track ...`) ----------

def _parse_line_specs(raw_specs: list[str]) -> list[dict[str, Any]]:
    lines: list[dict[str, Any]] = []
    for spec in raw_specs:
        if ":" not in spec:
            raise ValueError(f"--line 格式应为 动作:阈值（例如 击球线:375），收到: {spec}")
        action, thr_s = spec.split(":", 1)
        lines.append({"action": action.strip(), "threshold": float(thr_s.strip()), "status": "healthy", "triggered_at": None, "note": ""})
    if not lines:
        raise ValueError("至少需要一条 --line 动作:阈值")
    return lines


def _emit_cli(payload: Any, *, as_json: bool, summary: str = "") -> None:
    if as_json or not summary:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(summary)


def _check_http(resp: Any) -> dict[str, Any]:
    try:
        data = resp.json()
    except Exception:
        data = {"detail": getattr(resp, "text", "")}
    if resp.status_code >= 400:
        raise RuntimeError(f"HTTP {resp.status_code}: {data.get('detail') or data}")
    return data if isinstance(data, dict) else {"data": data}


def run_track_cli(argv: list[str], *, http_client: Any | None = None) -> int:
    """Entry point for `ai-desk track ...` (supports HTTP thin-client and `--local` SQLite modes)."""
    p = argparse.ArgumentParser(prog="ai-desk track", description="AI Desk internalized portfolio-tracker CLI")
    p.add_argument("--local", action="store_true", help="Operate directly on local SQLite DeskStore")
    p.add_argument("--data-dir", default="", help="State dir override for --local mode")
    p.add_argument("--server", default=None, help="AI Desk server URL for HTTP mode")
    sub = p.add_subparsers(dest="subcmd", required=True)

    sp = sub.add_parser("add-company", help="Add or update a tracked company")
    sp.add_argument("--ticker", required=True)
    sp.add_argument("--company", required=True)
    sp.add_argument("--market", default="")
    sp.add_argument("--currency", default="")
    sp.add_argument("--tier", default="观察", choices=VALID_TIERS)
    sp.add_argument("--json", action="store_true", dest="as_json")

    for act in ("on", "off"):
        sp = sub.add_parser(act, help=f"Turn company tracking {act}")
        sp.add_argument("company")
        sp.add_argument("--json", action="store_true", dest="as_json")

    sp = sub.add_parser("tier", help="Switch company tier (持仓/观察)")
    sp.add_argument("company")
    sp.add_argument("tier", choices=VALID_TIERS)
    sp.add_argument("--json", action="store_true", dest="as_json")

    sp = sub.add_parser("calendar", help="Update company earnings calendar")
    sp.add_argument("company")
    sp.add_argument("--next", required=True)
    sp.add_argument("--period", required=True)
    sp.add_argument("--source", default="")
    sp.add_argument("--json", action="store_true", dest="as_json")

    sp = sub.add_parser("add", help="Add a tracking item")
    sp.add_argument("--company", required=True)
    sp.add_argument("--content", required=True)
    sp.add_argument("--trigger", required=True, choices=VALID_TRIGGERS)
    sp.add_argument("--due", default=None)
    sp.add_argument("--falsifier", default=None)
    sp.add_argument("--source", required=True)
    sp.add_argument("--json", action="store_true", dest="as_json")

    sp = sub.add_parser("resolve", help="Resolve an open tracking item")
    sp.add_argument("--id", required=True)
    sp.add_argument("--status", default="done", choices=VALID_RESOLVE)
    sp.add_argument("--note", required=True)
    sp.add_argument("--json", action="store_true", dest="as_json")

    sp = sub.add_parser("list", help="List tracking items")
    sp.add_argument("--company", default=None)
    sp.add_argument("--status", default="open")
    sp.add_argument("--due-within", default=None)
    sp.add_argument("--all", action="store_true", dest="include_frozen")
    sp.add_argument("--json", action="store_true", dest="as_json")

    sp = sub.add_parser("assumption-add", help="Add or update a falsifiable investment assumption")
    sp.add_argument("--company", required=True)
    sp.add_argument("--id", default=None)
    sp.add_argument("--hypothesis", required=True)
    sp.add_argument("--verify", default="")
    sp.add_argument("--falsifier", default="")
    sp.add_argument("--type", default="事件型", choices=VALID_ASSUMPTION_TYPES)
    sp.add_argument("--status", default="healthy")
    sp.add_argument("--next-check", default="")
    sp.add_argument("--json", action="store_true", dest="as_json")

    sp = sub.add_parser("assumption-list", help="List assumptions")
    sp.add_argument("--company", default=None)
    sp.add_argument("--status", default="all")
    sp.add_argument("--json", action="store_true", dest="as_json")

    sp = sub.add_parser("price-line-set", help="Set price lines for a company")
    sp.add_argument("--company", required=True)
    sp.add_argument("--source", default="")
    sp.add_argument("--line", action="append", default=[], help="ACTION:THRESHOLD (repeatable)")
    sp.add_argument("--preserve-status", action="store_true")
    sp.add_argument("--json", action="store_true", dest="as_json")

    sp = sub.add_parser("price-watch", help="Run price-line sentinel")
    sp.add_argument("--company", default=None)
    sp.add_argument("--dry-run", action="store_true")
    sp.add_argument("--watchdog", action="store_true", help="Print only alert text; silent when unchanged")
    sp.add_argument("--price-map", default="", help="Optional JSON map {ticker: price} for testing/overrides")
    sp.add_argument("--json", action="store_true", dest="as_json")

    sp = sub.add_parser("import-json", help="Non-destructively import legacy tracking.json into AI Desk")
    sp.add_argument("--file", required=True)
    sp.add_argument("--overwrite", action="store_true")
    sp.add_argument("--json", action="store_true", dest="as_json")

    sp = sub.add_parser("export-json", help="Export AI Desk tracking ledger as tracking.json v2.1")
    sp.add_argument("--out", default="")

    sp = sub.add_parser("earnings-sentinel", help="Scan enabled companies for earnings notice keywords")
    sp.add_argument("--company", default=None)

    sp = sub.add_parser("sync-pool", help="Discover trio companies from 3 sources and sync to tracked_companies")
    sp.add_argument("--dry-run", action="store_true", help="Preview discovered pool without writing SQLite")
    sp.add_argument("--json", action="store_true", dest="as_json")

    sp = sub.add_parser("policy", help="Set primary_watch policy (auto|pinned|muted) for a tracked company")
    sp.add_argument("company")
    sp.add_argument("policy", choices=["auto", "pinned", "muted"])
    sp.add_argument("--json", action="store_true", dest="as_json")

    args = p.parse_args(argv)
    cmd = args.subcmd

    try:
        if args.local:
            cfg = Settings(data_dir=Path(args.data_dir).expanduser()) if args.data_dir else Settings()
            store = DeskStore(cfg)
            if cmd == "add-company":
                item = add_or_update_company(store, ticker=args.ticker, name=args.company, market=args.market, currency=args.currency, tier=args.tier)
                _emit_cli({"item": item}, as_json=args.as_json, summary=f"✅ 已添加 {item['name']}（{item['tier']}, {item['canonical_code']}）")
                return 0
            if cmd in ("on", "off"):
                co = _require_company(store, args.company)
                item = store.upsert_tracked_company(canonical_code=co["canonical_code"], symbol=co["symbol"], tracking_enabled=(cmd == "on"), source="manual")
                _emit_cli({"item": item}, as_json=args.as_json, summary=f"✅ {item['name']} 跟踪已{'开启' if cmd == 'on' else '关闭（frozen）'}")
                return 0
            if cmd == "tier":
                co = _require_company(store, args.company)
                item = store.upsert_tracked_company(canonical_code=co["canonical_code"], symbol=co["symbol"], tier=args.tier, source="manual")
                _emit_cli({"item": item}, as_json=args.as_json, summary=f"✅ {item['name']} tier → {args.tier}")
                return 0
            if cmd == "calendar":
                item = set_company_calendar(store, args.company, next_report=args.next, period=args.period, source=args.source)
                _emit_cli({"item": item}, as_json=args.as_json, summary=f"✅ {item['name']} 财报日历 → {args.period} @ {args.next}")
                return 0
            if cmd == "add":
                item = add_tracking_item(store, company=args.company, content=args.content, trigger_type=args.trigger, due=args.due, falsifier=args.falsifier, source=args.source)
                _emit_cli({"item": item}, as_json=args.as_json, summary=f"✅ 已入账 {item['id']}: {item['content'][:40]}")
                return 0
            if cmd == "resolve":
                item = resolve_tracking_item(store, args.id, status=args.status, note=args.note)
                _emit_cli({"item": item}, as_json=args.as_json, summary=f"✅ {item['id']} → {item['status']}: {args.note[:50]}")
                return 0
            if cmd == "list":
                items = list_tracking_items(store, company=args.company, status=args.status, due_within=args.due_within, include_frozen=args.include_frozen)
                _emit_cli({"items": items}, as_json=args.as_json, summary=_format_items_table(items))
                return 0
            if cmd == "assumption-add":
                item = upsert_assumption(store, company=args.company, assumption_id=args.id, hypothesis=args.hypothesis, verify=args.verify, falsifier=args.falsifier, assumption_type=args.type, status=args.status, next_check=args.next_check)
                _emit_cli({"item": item}, as_json=args.as_json, summary=f"✅ 假设 {item['id']} ({item['status']})")
                return 0
            if cmd == "assumption-list":
                items = list_assumptions(store, company=args.company, status=args.status)
                _emit_cli({"items": items}, as_json=args.as_json)
                return 0
            if cmd == "price-line-set":
                lines = _parse_line_specs(args.line)
                item = upsert_price_lines(store, company=args.company, source_report=args.source, lines=lines, preserve_existing_status=args.preserve_status)
                _emit_cli({"item": item}, as_json=args.as_json, summary=f"✅ 已设置 {item['company']} {len(item['lines'])} 条价格线")
                return 0
            if cmd == "price-watch":
                price_map = json.loads(args.price_map) if args.price_map else None
                fetcher = (lambda t: price_map.get(t)) if isinstance(price_map, dict) else None
                res = run_price_watch(cfg, store, company=args.company, dry_run=args.dry_run, price_fetcher=fetcher)
                for f in res["failed"]:
                    print(f"⚠️ no_data: {f['company']} {f['ticker']}（quote 两次失败，跳过）", file=sys.stderr)
                if args.as_json:
                    print(json.dumps(res, ensure_ascii=False, indent=2))
                elif args.watchdog or res["alert_text"]:
                    if res["alert_text"]:
                        print(res["alert_text"])
                return 1 if res["all_failed"] else 0
            if cmd == "import-json":
                res = import_tracking_json(store, args.file, overwrite=args.overwrite)
                _emit_cli(res, as_json=args.as_json, summary=f"✅ 导入完成: {res['stats']}")
                return 0
            if cmd == "export-json":
                data = export_tracking_json(store)
                text = json.dumps(data, ensure_ascii=False, indent=2)
                if args.out:
                    Path(args.out).expanduser().write_text(text + "\n", encoding="utf-8")
                    print(f"✅ 已导出到 {args.out}")
                else:
                    print(text)
                return 0
            if cmd == "earnings-sentinel":
                hits = run_earnings_sentinel(cfg, store, company=args.company)
                print(json.dumps(hits, ensure_ascii=False))
                return 0
            if cmd == "sync-pool":
                from .primary_watch_pool import sync_primary_watch_pool

                res = sync_primary_watch_pool(cfg, store, dry_run=bool(args.dry_run))
                _emit_cli(
                    res,
                    as_json=args.as_json,
                    summary=(
                        f"✅ 公司池同步{'（dry-run）' if args.dry_run else ''}：发现 {len(res['discovered'])} 家，"
                        f"新增 {len(res['added'])}，更新 {len(res['updated'])}，忽略 muted {len(res['skipped_muted'])}，"
                        f"未映射 {len(res['unmapped'])}"
                    ),
                )
                return 0
            if cmd == "policy":
                co = _require_company(store, args.company)
                item = store.upsert_tracked_company(
                    canonical_code=co["canonical_code"],
                    symbol=co["symbol"],
                    watch_policy=args.policy,
                    source="manual",
                )
                _emit_cli({"item": item}, as_json=args.as_json, summary=f"✅ {item['name']} watch_policy → {args.policy}")
                return 0

        # HTTP thin-client mode
        server = (args.server or os.environ.get("AI_DESK_URL") or DEFAULT_SERVER_URL).strip().rstrip("/")
        owns = http_client is None
        client = http_client if http_client is not None else httpx.Client(base_url=server, trust_env=False, timeout=120.0)
        try:
            if cmd == "add-company":
                data = _check_http(client.post("/api/desk/tracked", json={"symbol": args.ticker, "name": args.company, "market": args.market, "currency": args.currency, "tier": args.tier}))
                item = data["item"]
                _emit_cli(data, as_json=args.as_json, summary=f"✅ 已添加 {item['name']}（{item['tier']}, {item['canonical_code']}）")
                return 0
            if cmd in ("on", "off"):
                data = _check_http(client.patch(f"/api/desk/tracked/{url_quote(args.company, safe='')}", json={"tracking_enabled": cmd == "on"}))
                _emit_cli(data, as_json=args.as_json, summary=f"✅ {data['item']['name']} 跟踪已{'开启' if cmd == 'on' else '关闭（frozen）'}")
                return 0
            if cmd == "tier":
                data = _check_http(client.patch(f"/api/desk/tracked/{url_quote(args.company, safe='')}", json={"tier": args.tier}))
                _emit_cli(data, as_json=args.as_json, summary=f"✅ {data['item']['name']} tier → {args.tier}")
                return 0
            if cmd == "calendar":
                data = _check_http(client.patch(f"/api/desk/tracked/{url_quote(args.company, safe='')}", json={"next_report_date": args.next, "next_period": args.period, "notes": args.source}))
                _emit_cli(data, as_json=args.as_json, summary=f"✅ {data['item']['name']} 财报日历 → {args.period} @ {args.next}")
                return 0
            if cmd == "add":
                data = _check_http(client.post("/api/desk/tracking/items", json={"company": args.company, "content": args.content, "trigger_type": args.trigger, "due": args.due, "falsifier": args.falsifier, "source": args.source}))
                it = data["item"]
                _emit_cli(data, as_json=args.as_json, summary=f"✅ 已入账 {it['id']}: {it['content'][:40]}")
                return 0
            if cmd == "resolve":
                data = _check_http(client.post(f"/api/desk/tracking/items/{args.id}/resolve", json={"status": args.status, "note": args.note}))
                _emit_cli(data, as_json=args.as_json, summary=f"✅ {data['item']['id']} → {data['item']['status']}")
                return 0
            if cmd == "list":
                params: dict[str, Any] = {"status": args.status, "include_frozen": str(bool(args.include_frozen)).lower()}
                if args.company:
                    params["company"] = args.company
                if args.due_within:
                    params["due_within"] = args.due_within
                data = _check_http(client.get("/api/desk/tracking/items", params=params))
                _emit_cli(data, as_json=args.as_json, summary=_format_items_table(data.get("items") or []))
                return 0
            if cmd == "assumption-add":
                data = _check_http(client.post("/api/desk/tracking/assumptions", json={"company": args.company, "id": args.id, "hypothesis": args.hypothesis, "verify": args.verify, "falsifier": args.falsifier, "type": args.type, "status": args.status, "next_check": args.next_check}))
                _emit_cli(data, as_json=args.as_json, summary=f"✅ 假设 {data['item']['id']} ({data['item']['status']})")
                return 0
            if cmd == "assumption-list":
                params = {"status": args.status}
                if args.company:
                    params["company"] = args.company
                data = _check_http(client.get("/api/desk/tracking/assumptions", params=params))
                _emit_cli(data, as_json=args.as_json)
                return 0
            if cmd == "price-line-set":
                lines = _parse_line_specs(args.line)
                data = _check_http(client.post("/api/desk/tracking/price-lines", json={"company": args.company, "source_report": args.source, "lines": lines, "preserve_existing_status": args.preserve_status}))
                _emit_cli(data, as_json=args.as_json, summary=f"✅ 已设置 {data['item']['company']} {len(data['item']['lines'])} 条价格线")
                return 0
            if cmd == "price-watch":
                body: dict[str, Any] = {"dry_run": bool(args.dry_run)}
                if args.company:
                    body["company"] = args.company
                if args.price_map:
                    body["price_map"] = json.loads(args.price_map)
                res = _check_http(client.post("/api/desk/tracking/price-watch", json=body))
                for f in res.get("failed") or []:
                    print(f"⚠️ no_data: {f['company']} {f['ticker']}（quote 两次失败，跳过）", file=sys.stderr)
                if args.as_json:
                    print(json.dumps(res, ensure_ascii=False, indent=2))
                elif args.watchdog or res.get("alert_text"):
                    if res.get("alert_text"):
                        print(res["alert_text"])
                return 1 if res.get("all_failed") else 0
            if cmd == "import-json":
                data = _check_http(client.post("/api/desk/tracking/import", json={"path": args.file, "overwrite": bool(args.overwrite)}))
                _emit_cli(data, as_json=args.as_json, summary=f"✅ 导入完成: {data.get('stats')}")
                return 0
            if cmd == "export-json":
                data = _check_http(client.get("/api/desk/tracking/export"))
                text = json.dumps(data, ensure_ascii=False, indent=2)
                if args.out:
                    Path(args.out).expanduser().write_text(text + "\n", encoding="utf-8")
                    print(f"✅ 已导出到 {args.out}")
                else:
                    print(text)
                return 0
            if cmd == "earnings-sentinel":
                body = {"company": args.company} if args.company else {}
                data = _check_http(client.post("/api/desk/tracking/earnings-sentinel", json=body))
                print(json.dumps(data.get("hits") or {}, ensure_ascii=False))
                return 0
            if cmd == "sync-pool":
                data = _check_http(client.post("/api/desk/tracked/sync-pool", json={"dry_run": bool(args.dry_run)}))
                _emit_cli(
                    data,
                    as_json=args.as_json,
                    summary=(
                        f"✅ 公司池同步{'（dry-run）' if args.dry_run else ''}：发现 {len(data.get('discovered') or [])} 家，"
                        f"新增 {len(data.get('added') or [])}，更新 {len(data.get('updated') or [])}，"
                        f"忽略 muted {len(data.get('skipped_muted') or [])}，未映射 {len(data.get('unmapped') or [])}"
                    ),
                )
                return 0
            if cmd == "policy":
                data = _check_http(client.patch(f"/api/desk/tracked/{url_quote(args.company, safe='')}", json={"watch_policy": args.policy}))
                _emit_cli(data, as_json=args.as_json, summary=f"✅ {data['item']['name']} watch_policy → {args.policy}")
                return 0
        finally:
            if owns:
                client.close()
        raise RuntimeError(f"未知 track 子命令: {cmd}")
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


def _format_items_table(items: list[dict[str, Any]]) -> str:
    if not items:
        return "（无匹配跟踪项）"
    lines = [f"{'ID':<9} {'公司':<6} {'状态':<10} {'触发':<4} {'到期/阈值':<16} 内容"]
    for it in items:
        key = str(it.get("due") or (it.get("falsifier") or "")[:14])
        lines.append(f"{it['id']:<9} {it['company']:<6} {it['status']:<10} {it['trigger_type']:<4} {key:<16} {it['content'][:46]}")
    return "\n".join(lines)
