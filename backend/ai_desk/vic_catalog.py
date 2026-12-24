"""Read-only full VIC candidate catalog, 3-market filter, and layered priority engine.

Never writes to vic-dig or yapex_ob; user overrides and AI quick-screen results
live exclusively in AI Desk's SQLite (`vic_item_states`).
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import Settings

_RE_NAME = re.compile(r"^#\s*(.+?)\s*$")
_RE_DATE = re.compile(r"idea\s*日期：\*\*(.+?)\*\*")
_RE_AUTHOR = re.compile(r"作者：([^\n]+)")
_RE_SIDE = re.compile(r"方向：([^\n]+)")
_RE_LINK = re.compile(r"链接：(\S+)")
_RE_FETCH = re.compile(r"抓取时间：(\S+)")

_EXCHANGE_SUFFIX_RE = re.compile(r"(HK|US|SM|MI|LN|SI|T)$")
_NON_EQUITY_TITLE_RE = re.compile(
    r"(?:\bETF\b|\bETN\b|\bNotes?\s+due\b|\bSr\.?\s+Unsecured\b|\bSenior\s+Notes\b"
    r"|\bSubordinated\s+Notes\b|\bBond\b|\bDebentures?\b|\bNt\s+\d{2,4}\b"
    r"|\d+(?:\.\d+)?%\s*(?:Sr|Senior|Sub|Notes?|Conv))",
    re.IGNORECASE,
)
_NON_3MKT_SUFFIX_RE = re.compile(
    r"[.\-](?:LN|L|SM|MI|BZ|JT|T|NO|ASX|AX|SS|NA|PS|PA|DE|SW|TO|V|NZ|KS|KQ|TW|TWO"
    r"|KL|SI|JK|BK|NS|BO|SA|MX|TA|OL|HE|CO|ST|AS|MC|VI|LS|IR|WA|IS|AT|PR|BD|RO)$",
    re.IGNORECASE,
)
_NON_3MKT_SPECIAL_RE = re.compile(
    r"^(?:[A-Z0-9]+-$|[A-Z]{4}[3456]$|[A-Z]{4}11$|[A-Z]{4}[FY]$|A\d{6})$",
    re.IGNORECASE,
)
_VALID_US_SYMBOL_RE = re.compile(r"^[A-Z][A-Z0-9.\-]{0,5}$")

_CORP_STOPWORDS = frozenset(
    {
        "inc", "corp", "corporation", "ltd", "limited", "plc", "co", "company",
        "group", "holdings", "holding", "the", "sa", "ag", "nv", "se", "llc", "lp",
        "intl", "international", "adr", "ads", "de", "class", "common", "stock",
        "and", "of", "del", "sp", "spa", "ab", "oyj", "asa",
    }
)
_FOREIGN_MARKET_CAP_RE = re.compile(r"(?:£\s*\d|€\s*\d|\bGBP\b|\bGBp\b|\bGBX\b|\bPLN\b|\bSEK\b|\bILS\b|\bNIS\b)", re.IGNORECASE)
_US_FILING_CUE_RE = re.compile(r"(?:\bNYSE\b|\bNASDAQ\b|\b10-K\b|\b10-Q\b|\b20-F\b|\bSEC\b|\bAMEX\b)", re.IGNORECASE)
_TAIWAN_CUE_RE = re.compile(r"(?:\bTaiwan\b|\bTWSE\b|\bTPEx\b|\bTWD\b|\bNT\$|台湾|新台币)", re.IGNORECASE)
_JAPAN_CUE_RE = re.compile(r"(?:\bJapan\b|\bTokyo\b|\bTSE\b|\bJPY\b|日本|日元)", re.IGNORECASE)
_HK_CUE_RE = re.compile(r"(?:\bHKEX\b|\bHKD\b|\bHK\$|\bHong\s+Kong\b|\bH-share\b|\bRMB\b|\bCNY\b|\bChina\b|香港|港股)", re.IGNORECASE)

_PRIORITY_RANK_MAP = {"pinned": 0, "P1": 10, "P2": 20, "P3": 30}
_AI_PRIORITY_RANK_MAP = {"P1": 14, "P2": 22, "P3": 32}
_VERDICT_ORDER = {"Yes": 0, "": 1, "Too Hard": 2, "No": 3}

# Lightweight mtime-keyed caches
_SEC_CACHE: dict[tuple[str, int, int], dict[str, str]] = {}
_LIB_CACHE: dict[tuple[str, tuple[tuple[str, int, int], ...]], list[dict[str, Any]]] = {}


def _safe_read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def norm_ticker(raw: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(raw or "").upper())


def ticker_variants(raw: str) -> set[str]:
    s = norm_ticker(raw)
    if not s:
        return set()
    variants = {s}
    no_suffix = _EXCHANGE_SUFFIX_RE.sub("", s)
    if no_suffix:
        variants.add(no_suffix)
    if no_suffix.isdigit():
        stripped = no_suffix.lstrip("0") or "0"
        variants.add(stripped)
        if len(no_suffix) <= 5:
            variants.add(no_suffix.zfill(5))
    return {v for v in variants if v}


def _parse_idea_date(text: str) -> str:
    s = str(text or "").strip()
    for fmt in ("%B %d, %Y", "%b %d, %Y"):
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return ""


def _idea_date_int(iso_date: str) -> int:
    digits = re.sub(r"\D", "", str(iso_date or ""))
    return int(digits[:8]) if len(digits) >= 8 else 0


def _extract_effective_ticker(file_ticker: str, title: str, raw_text: str = "") -> str:
    ft = str(file_ticker or "").strip()
    if ft.upper() != "NA":
        return ft
    for candidate in (title,):
        parens = re.findall(r"\(([A-Za-z0-9.\-]{1,12})\)", candidate or "")
        for p in parens:
            up = p.strip().upper()
            if up and up not in ("ADS", "ADR", "NA"):
                return up
    for ln in (raw_text or "")[:1500].splitlines():
        if "APPLY" in ln:
            continue
        parens = re.findall(r"\(([A-Za-z0-9.\-]{1,12})\)", ln)
        for p in parens:
            up = p.strip().upper()
            if up and up not in ("ADS", "ADR", "NA"):
                return up
    return ft


def _parse_side(
    raw_text: str,
    ticker: str,
    *,
    blurb_why: str = "",
    header_side: str = "long",
) -> str:
    words = [w for w in re.split(r"[^0-9A-Za-z]+", str(ticker or "")) if w]
    if words:
        pat = r"(?<![0-9A-Za-z])" + r"[ .-]?".join(re.escape(w) for w in words) + r"(?![0-9A-Za-z])"
        rx = re.compile(pat, re.IGNORECASE)
        found = False
        for line in (raw_text or "")[:4000].splitlines():
            if not rx.search(line):
                continue
            found = True
            if line.rstrip().endswith(" S"):
                return "short"
        if found:
            return "long"
    if str(blurb_why or "").strip().startswith("做空"):
        return "short"
    hs = str(header_side or "long").strip().lower()
    return hs if hs in ("long", "short") else "long"


def _load_sec_tickers(cache_path: Path) -> dict[str, str]:
    p = Path(cache_path)
    if not p.is_file():
        return {}
    try:
        st = p.stat()
    except OSError:
        return {}
    key = (str(p.resolve()), st.st_mtime_ns, st.st_size)
    if key in _SEC_CACHE:
        return _SEC_CACHE[key]
    raw = _safe_read_json(p)
    mapping: dict[str, str] = {}
    if isinstance(raw, dict):
        for v in raw.values():
            if isinstance(v, dict) and v.get("ticker"):
                tk = str(v["ticker"]).strip().upper()
                if tk:
                    mapping[tk] = str(v.get("title") or "").strip()
    if len(_SEC_CACHE) > 8:
        _SEC_CACHE.clear()
    _SEC_CACHE[key] = mapping
    return mapping


def _load_blurbs(vic_root: Path) -> dict[str, dict[str, Any]]:
    data = _safe_read_json(vic_root / "board" / "blurbs.json")
    items = data.get("items") if isinstance(data, dict) else {}
    return items if isinstance(items, dict) else {}


def _load_excerpts(vic_root: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    raw_dir = vic_root / "raw"
    if not raw_dir.is_dir():
        return out
    for fp in sorted(raw_dir.glob("*.json")):
        data = _safe_read_json(fp)
        if not isinstance(data, dict):
            continue
        for it in data.get("items") or []:
            if not isinstance(it, dict):
                continue
            iid = str(it.get("id") or "").strip()
            ex = it.get("descExcerpt")
            if not iid or not isinstance(ex, str):
                continue
            cleaned = re.sub(r"\s+", " ", ex).strip()
            if len(cleaned) > len(out.get(iid, "")):
                out[iid] = cleaned
    return out


def _load_quick_done(vic_root: Path) -> dict[str, dict[str, Any]]:
    path = vic_root / "state" / "quick-done.jsonl"
    out: dict[str, dict[str, Any]] = {}
    if not path.is_file():
        return out
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return out
    for raw_ln in lines:
        ln = raw_ln.strip()
        if not ln:
            continue
        try:
            obj = json.loads(ln)
            if isinstance(obj, dict) and obj.get("id") is not None:
                out[str(obj["id"]).strip()] = obj
            else:
                out[str(obj).strip()] = {"id": str(obj).strip()}
        except json.JSONDecodeError:
            out[ln] = {"id": ln}
    return out


def _load_deep_reports(vic_root: Path) -> dict[str, list[str]]:
    ana_dir = vic_root / "analysis"
    out: dict[str, list[str]] = {}
    if not ana_dir.is_dir():
        return out
    for fp in sorted(ana_dir.glob("*.md")):
        m = re.match(r"^(\d{8,})_([A-Za-z0-9.\-]+?)(?:_3R|_中译)?\.md$", fp.name)
        if not m:
            continue
        out.setdefault(m.group(1), []).append(fp.name)
    return out


def _load_vault_ticker_variants(vic_root: Path, yapex_snapshot: Any | None = None) -> set[str]:
    variants: set[str] = set()
    analyzed_path = vic_root / "state" / "analyzed.jsonl"
    if analyzed_path.is_file():
        try:
            for raw_ln in analyzed_path.read_text(encoding="utf-8", errors="replace").splitlines():
                ln = raw_ln.strip()
                if not ln:
                    continue
                try:
                    rec = json.loads(ln)
                except json.JSONDecodeError:
                    continue
                if isinstance(rec, dict) and "vault-entity" in str(rec.get("source") or ""):
                    variants |= ticker_variants(str(rec.get("ticker") or ""))
        except OSError:
            pass

    if yapex_snapshot is not None and hasattr(yapex_snapshot, "pages"):
        pages = getattr(yapex_snapshot, "pages") or {}
        if isinstance(pages, dict):
            for rel_path, page in pages.items():
                if not str(rel_path).startswith("entities/"):
                    continue
                title = str(getattr(page, "title", "") or Path(str(rel_path)).stem)
                for b in re.findall(r"[（(]([A-Za-z0-9.\-]{1,12})[)）]", title):
                    nb = re.sub(r"[^A-Za-z0-9]", "", b)
                    if re.fullmatch(r"\d{7,8}", nb):
                        continue
                    variants |= ticker_variants(b)
                stem = Path(str(rel_path)).stem
                if re.fullmatch(r"[A-Z][A-Z0-9.\-]{0,5}", stem):
                    variants |= ticker_variants(stem)
    return variants


def _load_gd_screen_entries(archive_root: Path) -> dict[str, dict[str, Any]]:
    """Merge ALL VIC_SCREEN__*/vic_manifest.json entries newest-first by idea id."""
    merged: dict[str, dict[str, Any]] = {}
    if not archive_root.is_dir():
        return merged

    manifests: list[tuple[str, str, dict[str, Any]]] = []
    for child in sorted(archive_root.iterdir(), reverse=True):
        if not child.is_dir() or not child.name.startswith("VIC_SCREEN"):
            continue
        mf = child / "vic_manifest.json"
        if not mf.is_file():
            continue
        data = _safe_read_json(mf)
        if not isinstance(data, dict):
            continue
        rid = str(data.get("run_id") or child.name).strip()
        created = str(data.get("created_at") or data.get("run_date") or child.name)
        manifests.append((created, rid, data))

    manifests.sort(key=lambda x: x[0], reverse=True)
    for _created, rid, data in manifests:
        r_date = str(data.get("run_date") or "")
        for key in ("yes_3market", "non_3market_yes", "no_items", "too_hard_items", "items"):
            rows = data.get(key)
            if not isinstance(rows, list):
                continue
            for row in rows:
                if not isinstance(row, dict):
                    continue
                iid = str(row.get("id") or "").strip()
                if not iid or iid in merged:
                    continue
                item = dict(row)
                item["_run_id"] = rid
                item["_run_date"] = r_date
                merged[iid] = item
    return merged


def _load_vic_library_entries(vic_root: Path) -> list[dict[str, Any]]:
    lib_dir = vic_root / "library"
    if not lib_dir.is_dir():
        return []
    sig_list: list[tuple[str, int, int]] = []
    files: list[Path] = []
    for fp in sorted(lib_dir.glob("*.md")):
        if not re.match(r"^\d+_.+\.md$", fp.name):
            continue
        try:
            st = fp.stat()
        except OSError:
            continue
        sig_list.append((fp.name, st.st_mtime_ns, st.st_size))
        files.append(fp)

    cache_key = (str(lib_dir.resolve()), tuple(sig_list))
    if cache_key in _LIB_CACHE:
        return _LIB_CACHE[cache_key]

    blurbs = _load_blurbs(vic_root)
    entries: list[dict[str, Any]] = []
    for fp in files:
        m = re.match(r"^(\d+)_(.+)\.md$", fp.name)
        if not m:
            continue
        idea_id, file_ticker = m.group(1), m.group(2)
        try:
            raw_text = fp.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        head = raw_text[:1500]
        raw_h1 = ""
        for ln in head.splitlines()[:5]:
            mh = _RE_NAME.match(ln)
            if mh:
                raw_h1 = mh.group(1).strip()
                break
        effective_ticker = _extract_effective_ticker(file_ticker, raw_h1, raw_text)
        display_name = raw_h1
        if display_name:
            display_name = re.sub(r"\s*\([^)]*\)\s*$", "", display_name).strip() or display_name
            if display_name == display_name.upper() and any(c.isalpha() for c in display_name):
                display_name = display_name.title()

        m_date = _RE_DATE.search(head)
        m_auth = _RE_AUTHOR.search(head)
        m_side = _RE_SIDE.search(head)
        m_link = _RE_LINK.search(head)
        m_fetch = _RE_FETCH.search(head)
        header_side = m_side.group(1).strip().lower() if m_side else "long"
        why_fb = str((blurbs.get(idea_id) or {}).get("why") or "")
        side = _parse_side(raw_text, effective_ticker, blurb_why=why_fb, header_side=header_side)
        if side == "long" and file_ticker != effective_ticker:
            side2 = _parse_side(raw_text, file_ticker, blurb_why=why_fb, header_side=header_side)
            if side2 == "short":
                side = side2

        fetch_raw = m_fetch.group(1).strip() if m_fetch else ""
        entries.append(
            {
                "id": idea_id,
                "file_ticker": file_ticker,
                "ticker": effective_ticker,
                "raw_h1": raw_h1 or file_ticker,
                "name": display_name or effective_ticker,
                "idea_date": _parse_idea_date(m_date.group(1)) if m_date else "",
                "author": m_auth.group(1).strip() if m_auth else "",
                "side": side,
                "link": m_link.group(1).strip() if m_link else "",
                "fetched_day": fetch_raw[:10] if fetch_raw else "",
                "chars": len(raw_text),
                "rel_file": f"library/{fp.name}",
                "head_snippet": raw_text[:3500],
            }
        )

    if len(_LIB_CACHE) > 4:
        _LIB_CACHE.clear()
    _LIB_CACHE[cache_key] = entries
    return entries


def _name_tokens(text: str) -> set[str]:
    cleaned = str(text or "").replace("'", "").replace("’", "").lower()
    cleaned = re.sub(r"[^a-z0-9]+", " ", cleaned)
    return {w for w in cleaned.split() if len(w) >= 2 and w not in _CORP_STOPWORDS}


def _sec_name_matches(vic_name: str, sec_title: str, head_snippet: str = "") -> bool:
    t1 = _name_tokens(vic_name)
    t2 = _name_tokens(sec_title)
    if t1 & t2:
        return True
    # Spanish ↔ English ADR cognate (e.g., Grupo Aeroportuario ↔ Airport Group)
    if ("aeroportuario" in t1 and "airport" in t2) or ("airport" in t1 and "aeroportuario" in t2):
        return True
    if ("banamex" in t1 or "banco" in t1) and "bank" in t2:
        return True
    if head_snippet and _US_FILING_CUE_RE.search(head_snippet) and not _FOREIGN_MARKET_CAP_RE.search(head_snippet):
        return True
    return False


def _infer_foreign_reason(head_snippet: str, name: str, blurb: str, ticker: str) -> str:
    hay = f"{name}\n{blurb}\n{head_snippet[:2000]}"
    if re.search(r"(?:£|\bGBP\b|\bGBp\b|\bGBX\b|\bPLC\b|\bAIM\b|\bLSE\b|英镑|英国)", hay, re.IGNORECASE):
        return f"英国 LSE/AIM 市场（{ticker}），非 A/港/美三市场"
    if re.search(r"(?:\bIsrael\b|\bTASE\b|\bILS\b|\bNIS\b|以色列)", hay, re.IGNORECASE):
        return f"以色列市场（{ticker}），非 A/港/美三市场"
    if re.search(r"(?:\bPLN\b|\bWarsaw\b|\bWSE\b|波兰)", hay, re.IGNORECASE):
        return f"波兰市场（{ticker}），非 A/港/美三市场"
    if re.search(r"(?:\bSEK\b|\bSweden\b|瑞典)", hay, re.IGNORECASE):
        return f"瑞典市场（{ticker}），非 A/港/美三市场"
    if re.search(r"(?:\bGermany\b|\bEUR\b|\bXETRA\b|\bFWB\b|德国)", hay, re.IGNORECASE):
        return f"欧洲市场（{ticker}），非 A/港/美三市场"
    if re.search(r"(?:\bOTC\b|粉单|微盘.*OTC)", hay, re.IGNORECASE):
        return f"美股 OTC 粉单/微盘（{ticker}），data-pipeline 不支持"
    return f"未在 SEC 美股名录中（{ticker}），属非三市场或 OTC 标的"


def _normalize_workup_symbols(market: str, ticker: str, explicit_workup: str = "") -> tuple[str, str]:
    tk = str(ticker or "").strip()
    ex = str(explicit_workup or "").strip()
    if market == "US":
        base = re.sub(r"^us", "", ex, flags=re.IGNORECASE) if ex else tk
        base = base.upper().replace(".", "-")
        return f"us{base}", base
    if market == "HK":
        digits = re.sub(r"\D", "", ex or tk)
        if digits:
            z = digits.zfill(5)
            return f"hk{z}", f"{z}.HK"
        return "", ""
    if market == "CN":
        digits = re.sub(r"\D", "", ex or tk)
        if len(digits) == 6:
            prefix = "sh" if digits.startswith("6") else "sz"
            suffix = "SH" if digits.startswith("6") else "SZ"
            return f"{prefix}{digits}", f"{digits}.{suffix}"
        return "", ""
    return "", ""


def classify_vic_market(
    *,
    ticker: str,
    raw_h1: str,
    name: str,
    head_snippet: str = "",
    blurb: str = "",
    sec_tickers: dict[str, str] | None = None,
    explicit_market: str = "",
    explicit_exchange: str = "",
    explicit_workup_symbol: str = "",
    explicit_ineligible_reason: str = "",
) -> dict[str, Any]:
    """Deterministic US/HK/CN 3-market equity eligibility check with SEC collision guard."""
    tk = str(ticker or "").strip()
    tk_up = tk.upper()
    sec_map = sec_tickers or {}
    cues = f"{name}\n{blurb}\n{head_snippet}"

    # Rule 1: Non-equity guard (bonds, notes, ETFs, debentures)
    if _NON_EQUITY_TITLE_RE.search(raw_h1 or "") or _NON_EQUITY_TITLE_RE.search(name or ""):
        return {
            "market": "OTHER",
            "exchange": explicit_exchange or "",
            "workup_symbol": "",
            "canonical_symbol": "",
            "workup_eligible": False,
            "ineligible_reason": "非普通股标的（债券/票据/ETF）",
        }

    # Rule 2: Explicit non-3-market suffix / special OTC / foreign code pattern
    is_non_3mkt_suffix = bool(_NON_3MKT_SUFFIX_RE.search(tk))
    is_class_dash_not_sec = bool(re.search(r"-[AB]$", tk_up)) and (
        bool(sec_map) and tk_up not in sec_map and tk_up.replace("-", ".") not in sec_map
    )
    if is_non_3mkt_suffix or is_class_dash_not_sec or _NON_3MKT_SPECIAL_RE.match(tk_up):
        return {
            "market": "OTHER",
            "exchange": explicit_exchange or "",
            "workup_symbol": "",
            "canonical_symbol": "",
            "workup_eligible": False,
            "ineligible_reason": explicit_ineligible_reason or f"代码 {tk} 为非三市场后缀或海外 OTC 股",
        }

    # Rule 3: Explicit verified market metadata (AI screen > GD manifest > quick-done)
    ex_mkt = str(explicit_market or "").strip().upper()
    if ex_mkt == "OTHER":
        return {
            "market": "OTHER",
            "exchange": explicit_exchange or "",
            "workup_symbol": "",
            "canonical_symbol": "",
            "workup_eligible": False,
            "ineligible_reason": explicit_ineligible_reason or "非 A/港/美三市场标的",
        }
    if ex_mkt in ("US", "HK", "CN"):
        wsym, csym = _normalize_workup_symbols(ex_mkt, tk, explicit_workup_symbol)
        if wsym:
            return {
                "market": ex_mkt,
                "exchange": explicit_exchange or ("NYSE/NASDAQ" if ex_mkt == "US" else "HKEX" if ex_mkt == "HK" else "SSE/SZSE"),
                "workup_symbol": wsym,
                "canonical_symbol": csym,
                "workup_eligible": True,
                "ineligible_reason": "",
            }

    # Rule 4: 6-digit A-share (CN)
    if re.fullmatch(r"\d{6}", tk) and tk[0] in ("0", "3", "6"):
        wsym, csym = _normalize_workup_symbols("CN", tk)
        return {
            "market": "CN",
            "exchange": "SSE" if tk[0] == "6" else "SZSE",
            "workup_symbol": wsym,
            "canonical_symbol": csym,
            "workup_eligible": True,
            "ineligible_reason": "",
        }

    # Rule 5: 1-5 digit numeric codes (distinguish HK vs Taiwan vs Japan)
    if re.fullmatch(r"\d{1,5}", tk):
        if _TAIWAN_CUE_RE.search(cues):
            return {
                "market": "OTHER",
                "exchange": "TWSE",
                "workup_symbol": "",
                "canonical_symbol": "",
                "workup_eligible": False,
                "ineligible_reason": f"台湾市场（{tk}），非 A/港/美三市场",
            }
        if _JAPAN_CUE_RE.search(cues):
            return {
                "market": "OTHER",
                "exchange": "TSE",
                "workup_symbol": "",
                "canonical_symbol": "",
                "workup_eligible": False,
                "ineligible_reason": f"日本市场（{tk}），非 A/港/美三市场",
            }
        if _HK_CUE_RE.search(cues) or (len(tk) == 5 and tk.startswith("0")):
            wsym, csym = _normalize_workup_symbols("HK", tk)
            return {
                "market": "HK",
                "exchange": "HKEX",
                "workup_symbol": wsym,
                "canonical_symbol": csym,
                "workup_eligible": True,
                "ineligible_reason": "",
            }
        return {
            "market": "OTHER",
            "exchange": "",
            "workup_symbol": "",
            "canonical_symbol": "",
            "workup_eligible": False,
            "ineligible_reason": f"数字代码 {tk} 归属市场未确认，暂不入三市场队列",
        }

    # Rule 6: US equity verification via SEC company_tickers.json
    if sec_map:
        sec_title = sec_map.get(tk_up) or sec_map.get(tk_up.replace("-", ".")) or sec_map.get(tk_up.replace(".", "-"))
        if sec_title is not None:
            if _sec_name_matches(name or raw_h1, sec_title, head_snippet):
                wsym, csym = _normalize_workup_symbols("US", tk)
                return {
                    "market": "US",
                    "exchange": explicit_exchange or "SEC/US",
                    "workup_symbol": wsym,
                    "canonical_symbol": csym,
                    "workup_eligible": True,
                    "ineligible_reason": "",
                }
            return {
                "market": "OTHER",
                "exchange": "",
                "workup_symbol": "",
                "canonical_symbol": "",
                "workup_eligible": False,
                "ineligible_reason": f"代码 {tk} 与美股 {sec_title} 撞车，实为非三市场标的",
            }
        return {
            "market": "OTHER",
            "exchange": "",
            "workup_symbol": "",
            "canonical_symbol": "",
            "workup_eligible": False,
            "ineligible_reason": _infer_foreign_reason(head_snippet, name or raw_h1, blurb, tk),
        }

    # Rule 7: Fallback when SEC ticker cache is absent (e.g., isolated unit tests)
    if _VALID_US_SYMBOL_RE.match(tk_up) and not _FOREIGN_MARKET_CAP_RE.search(cues) and not _TAIWAN_CUE_RE.search(cues) and not _JAPAN_CUE_RE.search(cues):
        if not re.search(r"\b(?:AIM|LSE|TWSE|TSE)\b", cues, re.IGNORECASE):
            wsym, csym = _normalize_workup_symbols("US", tk)
            return {
                "market": "US",
                "exchange": explicit_exchange or "US",
                "workup_symbol": wsym,
                "canonical_symbol": csym,
                "workup_eligible": True,
                "ineligible_reason": "",
            }

    return {
        "market": "OTHER",
        "exchange": explicit_exchange or "",
        "workup_symbol": "",
        "canonical_symbol": "",
        "workup_eligible": False,
        "ineligible_reason": explicit_ineligible_reason or _infer_foreign_reason(head_snippet, name or raw_h1, blurb, tk),
    }


def _compute_priority(
    *,
    user_priority: str,
    verdict: str,
    bucket: str,
    ai_verdict: str,
    ai_priority: str,
) -> tuple[str, str, int]:
    if user_priority in _PRIORITY_RANK_MAP:
        return user_priority, "user", _PRIORITY_RANK_MAP[user_priority]
    if verdict == "Yes":
        return "P1", ("ai" if ai_verdict else "auto"), 12
    if verdict in ("No", "Too Hard"):
        return "P3", ("ai" if ai_verdict else "auto"), 35
    if bucket == "actionable":
        eff = ai_priority if ai_priority in _AI_PRIORITY_RANK_MAP else "P2"
        src = "ai" if ai_priority in _AI_PRIORITY_RANK_MAP else "auto"
        return eff, src, _AI_PRIORITY_RANK_MAP[eff]
    return "P3", "auto", 38


def build_vic_catalog(
    settings: Settings,
    store: Any | None = None,
    *,
    yapex_snapshot: Any | None = None,
    tab: str = "all",
    market: str = "",
    verdict: str = "",
    q: str = "",
) -> dict[str, Any]:
    """Merge all read-only VIC sources with AI Desk SQLite states, filter, and sort."""
    vic_root = settings.vic_dig_dir
    archive_root = settings.gemini_dock_archive_dir
    sec_tickers = _load_sec_tickers(settings.sec_tickers_cache_path)
    lib_entries = _load_vic_library_entries(vic_root)
    blurbs = _load_blurbs(vic_root)
    excerpts = _load_excerpts(vic_root)
    quick_done = _load_quick_done(vic_root)
    deep_reports = _load_deep_reports(vic_root)
    gd_entries = _load_gd_screen_entries(archive_root)
    vault_vars = _load_vault_ticker_variants(vic_root, yapex_snapshot=yapex_snapshot)
    user_states: dict[str, dict[str, Any]] = {}
    if store is not None and hasattr(store, "list_vic_item_states"):
        try:
            user_states = store.list_vic_item_states()
        except Exception:
            user_states = {}

    raw_rows: list[dict[str, Any]] = list(lib_entries)
    seen_ids = {r["id"] for r in raw_rows}
    # Preserve manifest-only entries (e.g., unit tests without library/*.md)
    for iid, gd in gd_entries.items():
        if iid in seen_ids:
            continue
        seen_ids.add(iid)
        raw_rows.append(
            {
                "id": iid,
                "file_ticker": str(gd.get("file_ticker") or gd.get("ticker") or ""),
                "ticker": str(gd.get("ticker") or ""),
                "raw_h1": str(gd.get("name") or gd.get("company_cn") or gd.get("ticker") or ""),
                "name": str(gd.get("name") or gd.get("company_cn") or gd.get("ticker") or ""),
                "idea_date": str(gd.get("idea_date") or ""),
                "author": str(gd.get("author") or ""),
                "side": str(gd.get("side") or "long"),
                "link": str(gd.get("link") or ""),
                "fetched_day": "",
                "chars": 0,
                "rel_file": "",
                "head_snippet": "",
            }
        )

    all_items: list[dict[str, Any]] = []
    for row in raw_rows:
        iid = row["id"]
        blurb_obj = blurbs.get(iid) or {}
        blurb_what = str(blurb_obj.get("what") or "").strip()
        blurb_why = str(blurb_obj.get("why") or "").strip()
        excerpt = excerpts.get(iid, "")[:260]
        qd = quick_done.get(iid) or {}
        gd = gd_entries.get(iid) or {}
        st = user_states.get(iid) or {}

        ai_verdict = str(st.get("ai_verdict") or "")
        ai_priority = str(st.get("ai_priority") or "")
        user_priority = str(st.get("user_priority") or "")
        ignored = bool(st.get("ignored", False))

        eff_market_hint = str(st.get("ai_market") or gd.get("market") or qd.get("market") or "")
        eff_exchange_hint = str(st.get("ai_exchange") or gd.get("exchange") or "")
        eff_wsym_hint = str(st.get("ai_workup_symbol") or gd.get("workup_symbol") or qd.get("workup_symbol") or "")
        eff_inelig_hint = str(gd.get("ineligible_reason") or "")

        mkt_info = classify_vic_market(
            ticker=row["ticker"],
            raw_h1=row["raw_h1"],
            name=row["name"],
            head_snippet=row["head_snippet"],
            blurb=f"{blurb_what} {blurb_why}",
            sec_tickers=sec_tickers,
            explicit_market=eff_market_hint,
            explicit_exchange=eff_exchange_hint,
            explicit_workup_symbol=eff_wsym_hint,
            explicit_ineligible_reason=eff_inelig_hint,
        )

        # In-vault detection via ticker variants
        t_vars = ticker_variants(row["ticker"])
        if mkt_info["canonical_symbol"]:
            t_vars |= ticker_variants(mkt_info["canonical_symbol"])
        in_vault = bool(t_vars & vault_vars)

        eff_verdict = ai_verdict or str(gd.get("verdict") or qd.get("verdict") or "")
        verdict_date = (
            str(st.get("ai_screened_at") or "")[:10]
            or str(gd.get("_run_date") or "")
            or str(qd.get("date") or "")
        )

        if ignored:
            bucket = "ignored"
        elif not mkt_info["workup_eligible"]:
            bucket = "filtered"
        elif row["side"] == "short" or in_vault:
            bucket = "short_vault"
        else:
            bucket = "actionable"

        eff_priority, prio_source, prio_rank = _compute_priority(
            user_priority=user_priority,
            verdict=eff_verdict,
            bucket=bucket,
            ai_verdict=ai_verdict,
            ai_priority=ai_priority,
        )

        company_cn = str(st.get("ai_company_cn") or gd.get("company_cn") or qd.get("company_cn") or row["name"] or row["ticker"]).strip()
        one_liner = str(st.get("ai_one_liner") or gd.get("one_liner") or blurb_what or "").strip()
        why_author = str(st.get("ai_why_author") or gd.get("why_author") or blurb_why or "").strip()
        reason = str(st.get("ai_reason") or gd.get("reason") or "").strip()
        top_l1 = str(st.get("ai_top_l1_to_verify") or gd.get("top_l1_to_verify") or "").strip()
        five_q = st.get("ai_five_q") if st.get("ai_five_q") else (gd.get("five_q") if isinstance(gd.get("five_q"), dict) else {})
        deep_files = deep_reports.get(iid) or []

        all_items.append(
            {
                "id": iid,
                "run_id": str(gd.get("_run_id") or ""),
                "ticker": row["ticker"],
                "canonical_symbol": mkt_info["canonical_symbol"],
                "workup_symbol": mkt_info["workup_symbol"],
                "name": row["name"],
                "company_cn": company_cn,
                "idea_date": row["idea_date"],
                "fetched_day": row["fetched_day"],
                "author": row["author"],
                "side": row["side"],
                "link": row["link"],
                "chars": int(row["chars"] or 0),
                "market": mkt_info["market"],
                "exchange": mkt_info["exchange"],
                "workup_eligible": bool(mkt_info["workup_eligible"]),
                "ineligible_reason": mkt_info["ineligible_reason"],
                "in_vault": in_vault,
                "deep_file": deep_files[0] if deep_files else "",
                "verdict": eff_verdict,
                "verdict_date": verdict_date,
                "one_liner": one_liner,
                "why_author": why_author,
                "reason": reason,
                "excerpt": excerpt,
                "top_l1_to_verify": top_l1,
                "five_q": five_q,
                "bucket": bucket,
                "effective_priority": eff_priority,
                "priority_source": prio_source,
                "user_priority": user_priority,
                "ignored": ignored,
                "note": str(st.get("note") or ""),
                "ai_screened_at": str(st.get("ai_screened_at") or ""),
                "ai_model": str(st.get("ai_model") or ""),
                "_priority_rank": prio_rank,
                "_date_int": _idea_date_int(row["idea_date"]),
            }
        )

    all_items.sort(
        key=lambda x: (
            x["_priority_rank"],
            _VERDICT_ORDER.get(x["verdict"], 2),
            -x["_date_int"],
            x["ticker"],
        )
    )
    for item in all_items:
        item.pop("_priority_rank", None)
        item.pop("_date_int", None)

    counts = {
        "total": len(all_items),
        "actionable": sum(1 for x in all_items if x["bucket"] == "actionable"),
        "yes_3market": sum(1 for x in all_items if x["workup_eligible"] and x["verdict"] == "Yes" and not x["ignored"]),
        "pending_actionable": sum(1 for x in all_items if x["bucket"] == "actionable" and not x["verdict"]),
        "filtered": sum(1 for x in all_items if x["bucket"] == "filtered"),
        "short_vault": sum(1 for x in all_items if x["bucket"] == "short_vault"),
        "ignored": sum(1 for x in all_items if x["bucket"] == "ignored"),
    }

    tab_norm = (tab or "all").strip().lower()
    if tab_norm == "actionable":
        filtered_items = [x for x in all_items if x["bucket"] == "actionable"]
    elif tab_norm == "yes":
        filtered_items = [x for x in all_items if x["workup_eligible"] and x["verdict"] == "Yes" and not x["ignored"]]
    elif tab_norm == "filtered":
        filtered_items = [x for x in all_items if x["bucket"] == "filtered"]
    elif tab_norm == "short_vault":
        filtered_items = [x for x in all_items if x["bucket"] == "short_vault"]
    elif tab_norm == "ignored":
        filtered_items = [x for x in all_items if x["bucket"] == "ignored"]
    else:
        filtered_items = all_items

    mkt_norm = (market or "").strip().upper()
    if mkt_norm in ("US", "HK", "CN", "OTHER"):
        filtered_items = [x for x in filtered_items if x["market"] == mkt_norm]

    verdict_norm = (verdict or "").strip()
    if verdict_norm.lower() == "pending":
        filtered_items = [x for x in filtered_items if not x["verdict"]]
    elif verdict_norm in ("Yes", "No", "Too Hard"):
        filtered_items = [x for x in filtered_items if x["verdict"] == verdict_norm]

    q_norm = (q or "").strip().lower()
    if q_norm:
        filtered_items = [
            x
            for x in filtered_items
            if q_norm
            in f"{x['ticker']} {x['name']} {x['company_cn']} {x['author']} {x['one_liner']} {x['reason']} {x['ineligible_reason']}".lower()
        ]

    return {"counts": counts, "items": filtered_items}


def read_vic_item_detail(
    settings: Settings,
    store: Any | None,
    idea_id: str,
    *,
    yapex_snapshot: Any | None = None,
) -> dict[str, Any] | None:
    """Safely load one VIC candidate item + full original/deep markdown (anti path traversal)."""
    iid = str(idea_id or "").strip()
    if not iid or not iid.isdigit():
        return None
    catalog = build_vic_catalog(settings, store, yapex_snapshot=yapex_snapshot, tab="all")
    item = next((x for x in catalog["items"] if x["id"] == iid), None)
    if item is None:
        return None

    original_md = ""
    truncated = False
    lib_dir = (settings.vic_dig_dir / "library").resolve()
    if lib_dir.is_dir():
        matches = sorted(lib_dir.glob(f"{iid}_*.md"))
        for fp in matches:
            resolved = fp.resolve()
            if not resolved.is_relative_to(lib_dir) or not resolved.is_file():
                continue
            try:
                text = resolved.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if len(text) > 80_000:
                original_md = text[:80_000]
                truncated = True
            else:
                original_md = text
            break

    deep_md = ""
    if item.get("deep_file"):
        ana_dir = (settings.vic_dig_dir / "analysis").resolve()
        dp = (ana_dir / str(item["deep_file"])).resolve()
        if dp.is_relative_to(ana_dir) and dp.is_file():
            try:
                deep_md = dp.read_text(encoding="utf-8", errors="replace")[:60_000]
            except OSError:
                deep_md = ""

    return {
        "item": item,
        "original_markdown": original_md,
        "truncated": truncated,
        "deep_markdown": deep_md,
    }
