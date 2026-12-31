"""Read-only discovery, proactive suggestion, and context retrieval across ir-materials & invest-db."""

from __future__ import annotations

import asyncio
import json
import os
import re
from pathlib import Path
from typing import Any

from .config import Settings
from .wiki_index import WikiPageRecord

_CANONICAL_RE = re.compile(r"^(sh|sz|bj)(\d{6})$|^(hk)(\d{5})$|^(us)([A-Z][A-Z0-9.\-]{0,9})$")
_SAFE_RAW_RE = re.compile(r"^[A-Za-z0-9.\-]{1,20}$")
_YEAR_RE = re.compile(r"\b(20\d{2})\b|(20\d{2})年")
_QUARTER_RE = re.compile(r"(20\d{2})\s*[-_/]?\s*(Q[1-4]|H1|FY)|Q([1-4])", re.IGNORECASE)
_ZG_HIT_HEADER_RE = re.compile(r"^#\d+\s+(.+?):(\d+)(?:-(\d+))?\s*$")

_CURATED_ALIASES: list[tuple[str, str, tuple[str, ...]]] = [
    ("usAAPL", "苹果 (AAPL)", ("苹果", "apple", "aapl")),
    ("hk00700", "腾讯控股 (00700.HK)", ("腾讯控股", "腾讯", "tencent", "00700")),
    ("sh600519", "贵州茅台 (600519.SH)", ("贵州茅台", "茅台", "moutai", "600519")),
    ("usBRK.B", "伯克希尔·哈撒韦 (BRK.B)", ("伯克希尔", "berkshire", "brk.b", "brk-b", "brkb")),
    ("usMSFT", "微软 (MSFT)", ("微软", "microsoft", "msft")),
    ("usNVDA", "英伟达 (NVDA)", ("英伟达", "nvidia", "nvda")),
    ("usGOOGL", "谷歌 (GOOGL)", ("谷歌", "alphabet", "google", "googl", "goog")),
    ("usAMZN", "亚马逊 (AMZN)", ("亚马逊", "amazon", "amzn")),
    ("usMETA", "Meta (META)", ("meta platforms", "facebook", "meta")),
    ("usKO", "可口可乐 (KO)", ("可口可乐", "coca-cola", "coca cola")),
    ("usTSLA", "特斯拉 (TSLA)", ("特斯拉", "tesla", "tsla")),
    ("usMCO", "穆迪 (MCO)", ("穆迪", "moody's", "moodys", "mco")),
    ("usSPGI", "标普全球 (SPGI)", ("标普全球", "s&p global", "spgi")),
    ("usTSM", "台积电 (TSM)", ("台积电", "tsmc", "tsm")),
    ("usPDD", "拼多多 (PDD)", ("拼多多", "pdd")),
    ("usNKE", "耐克 (NKE)", ("耐克", "nike", "nke")),
    ("usTCOM", "携程 (TCOM)", ("tcom",)),
    ("usATAT", "亚朵 (ATAT)", ("亚朵", "atour", "atat")),
    ("usNTDOY", "任天堂 (NTDOY)", ("任天堂", "nintendo", "ntdoy")),
    ("usTJX", "TJX (TJX)", ("tjx",)),
    ("usVIPS", "唯品会 (VIPS)", ("唯品会", "vips")),
    ("usAPP", "AppLovin (APP)", ("applovin", "app")),
    ("hk09988", "阿里巴巴 (09988.HK)", ("阿里巴巴", "阿里", "alibaba", "09988")),
    ("hk03690", "美团 (03690.HK)", ("美团", "meituan", "03690")),
    ("hk09618", "京东 (09618.HK)", ("京东", "jd.com", "09618")),
    ("hk09999", "网易 (09999.HK)", ("网易", "netease", "09999")),
    ("hk09992", "泡泡玛特 (09992.HK)", ("泡泡玛特", "pop mart", "09992")),
    ("hk00388", "香港交易所 (00388.HK)", ("香港交易所", "港交所", "hkex", "00388")),
    ("hk09961", "携程集团 (09961.HK)", ("携程", "trip.com", "09961")),
    ("hk09987", "百胜中国 (09987.HK)", ("百胜中国", "百胜", "yum china", "09987")),
    ("hk09633", "农夫山泉 (09633.HK)", ("农夫山泉", "09633")),
    ("hk02020", "安踏体育 (02020.HK)", ("安踏", "anta", "02020")),
    ("hk01211", "比亚迪股份 (01211.HK)", ("比亚迪", "byd", "01211")),
    ("hk01179", "华住集团 (01179.HK)", ("华住", "01179")),
    ("hk00780", "同程旅行 (00780.HK)", ("同程", "00780")),
    ("sz300750", "宁德时代 (300750.SZ)", ("宁德时代", "catl", "300750")),
    ("sz000333", "美的集团 (000333.SZ)", ("美的集团", "美的", "000333")),
    ("sz000858", "五粮液 (000858.SZ)", ("五粮液", "000858")),
    ("sz000568", "泸州老窖 (000568.SZ)", ("泸州老窖", "老窖", "000568")),
    ("sz002415", "海康威视 (002415.SZ)", ("海康威视", "海康", "002415")),
    ("sz002027", "分众传媒 (002027.SZ)", ("分众传媒", "分众", "002027")),
    ("sz300274", "阳光电源 (300274.SZ)", ("阳光电源", "300274")),
    ("sh600900", "长江电力 (600900.SH)", ("长江电力", "600900")),
    ("sh603288", "海天味业 (603288.SH)", ("海天味业", "海天", "603288")),
    ("sh600660", "福耀玻璃 (600660.SH)", ("福耀玻璃", "福耀", "600660")),
    ("sh600887", "伊利股份 (600887.SH)", ("伊利", "600887")),
    ("sh600298", "安琪酵母 (600298.SH)", ("安琪酵母", "安琪", "600298")),
    ("sh600036", "招商银行 (600036.SH)", ("招商银行", "招行", "600036")),
    ("sh601318", "中国平安 (601318.SH)", ("中国平安", "601318")),
]

_KEY_BUNDLE_FIELDS: tuple[tuple[str, str], ...] = (
    ("operating_revenue", "营业收入"),
    ("gross_profit", "毛利润"),
    ("operating_profit", "营业利润"),
    ("net_profit", "净利润"),
    ("parent_net_profit", "归母净利润"),
    ("operating_cash_flow", "经营现金流"),
    ("capex", "资本开支"),
    ("free_cash_flow", "自由现金流"),
    ("cash_and_equivalents", "货币资金/现金"),
    ("dividends_paid", "现金分红"),
    ("share_repurchase", "股票回购"),
)

_TRANSCRIPT_KEYWORDS = ("电话会", "业绩会", "业绩交流会", "transcript", "earnings call", "管理层怎么说", "法说会", "说明会")
_ANNUAL_KEYWORDS = ("年报", "年度报告", "10-k", "10k", "20-f", "20f", "annual")


def normalize_symbol_to_canonical(raw: str) -> tuple[str, str, str] | None:
    """Return (canonical_dir_code, cli_symbol, market) or None if invalid/unsafe."""
    text = (raw or "").strip()
    if not text or ".." in text or "/" in text or "\\" in text:
        return None
    if not _SAFE_RAW_RE.match(text):
        return None

    low = text.lower()
    m_pref_cn = re.match(r"^(sh|sz|bj)(\d{6})$", low)
    if m_pref_cn:
        mkt, num = m_pref_cn.group(1), m_pref_cn.group(2)
        return f"{mkt}{num}", f"{num}.{mkt.upper()}", "cn"

    m_pref_hk = re.match(r"^hk(\d{4,5})$", low)
    if m_pref_hk:
        num = m_pref_hk.group(1).zfill(5)
        return f"hk{num}", f"{num}.HK", "hk"

    m_pref_us = re.match(r"^us([a-z][a-z0-9.\-]{0,9})$", low)
    if m_pref_us:
        sym = m_pref_us.group(1).upper().replace("-", ".")
        return f"us{sym}", sym, "us"

    m_suf_cn = re.match(r"^(\d{6})\.(sh|sz|bj)$", low)
    if m_suf_cn:
        num, mkt = m_suf_cn.group(1), m_suf_cn.group(2)
        return f"{mkt}{num}", f"{num}.{mkt.upper()}", "cn"

    m_suf_hk = re.match(r"^(\d{4,5})\.hk$", low)
    if m_suf_hk:
        num = m_suf_hk.group(1).zfill(5)
        return f"hk{num}", f"{num}.HK", "hk"

    m_suf_us = re.match(r"^([a-z][a-z0-9.\-]{0,9})\.(us|n|o|oq)$", low)
    if m_suf_us:
        sym = m_suf_us.group(1).upper().replace("-", ".")
        return f"us{sym}", sym, "us"

    m_bare_hk = re.match(r"^(\d{5})$", low)
    if m_bare_hk:
        num = m_bare_hk.group(1)
        return f"hk{num}", f"{num}.HK", "hk"

    m_bare_cn = re.match(r"^(\d{6})$", low)
    if m_bare_cn:
        num = m_bare_cn.group(1)
        mkt = "sh" if num.startswith(("6", "9")) else ("bj" if num.startswith(("4", "8")) else "sz")
        return f"{mkt}{num}", f"{num}.{mkt.upper()}", "cn"

    m_bare_us = re.match(r"^([A-Za-z][A-Za-z0-9.\-]{0,9})$", text)
    if m_bare_us:
        sym = m_bare_us.group(1).upper().replace("-", ".")
        if sym in {"THE", "AND", "FOR", "WITH", "ALL", "NEW", "TOP", "AI", "PE", "PB", "ROE", "FCF", "OCF", "Q1", "Q2", "Q3", "Q4", "H1", "FY", "MD", "PDF", "TXT", "USD", "HKD", "CNY", "SEC", "ETF", "IPO"}:
            return None
        return f"us{sym}", sym, "us"

    return None


def _bare_code_candidates(canonical_code: str) -> list[str]:
    out = [canonical_code]
    m_num = re.match(r"^(?:sh|sz|bj|hk)(\d+)$", canonical_code)
    if m_num:
        out.append(m_num.group(1))
    m_us = re.match(r"^us(.+)$", canonical_code)
    if m_us:
        sym = m_us.group(1)
        out.append(sym)
        out.append(sym.replace(".", "-"))
    return out


def _find_invest_db_dir(settings: Settings, canonical_code: str) -> Path | None:
    root = settings.invest_db_dir
    if not root.is_dir():
        return None
    for cand in _bare_code_candidates(canonical_code):
        p = root / cand
        if p.is_dir():
            return p
    return None


def _display_name_for_code(canonical_code: str) -> str:
    for code, label, _aliases in _CURATED_ALIASES:
        if code == canonical_code:
            return label
    norm = normalize_symbol_to_canonical(canonical_code)
    if norm:
        return norm[1]
    return canonical_code


def _is_transcript_file(rel_posix: str) -> bool:
    low = rel_posix.lower()
    return "/transcripts/" in low or "transcript" in low or "电话会" in low or "纪要" in low


def _extract_years_from_name(name: str) -> set[int]:
    years: set[int] = set()
    for m in re.finditer(r"(20\d{2})", name):
        y = int(m.group(1))
        if 1995 <= y <= 2035:
            years.add(y)
    return years


def detect_requested_periods(query: str) -> dict[str, Any]:
    q = (query or "").strip()
    low = q.lower()
    years: list[int] = []
    for m in _YEAR_RE.finditer(q):
        y = int(m.group(1) or m.group(2))
        if y not in years:
            years.append(y)
    years.sort()

    quarter: str | None = None
    period_tag: str | None = None
    qm = _QUARTER_RE.search(q)
    if qm:
        if qm.group(1) and qm.group(2):
            quarter = qm.group(2).upper()
            period_tag = f"{qm.group(1)}{quarter}"
        elif qm.group(3):
            quarter = f"Q{qm.group(3)}"
            if years:
                period_tag = f"{years[-1]}{quarter}"
    elif years and any(k in low for k in _ANNUAL_KEYWORDS):
        period_tag = f"{years[-1]}FY"

    wants_transcript = any(k in low for k in _TRANSCRIPT_KEYWORDS)
    wants_annual = any(k in low for k in _ANNUAL_KEYWORDS)
    return {
        "years": years,
        "quarter": quarter,
        "period_tag": period_tag,
        "wants_transcript": wants_transcript,
        "wants_annual": wants_annual,
    }


_TRACKED_SUFFIX_RE = re.compile(
    r"(?:传媒|集团|股份|控股|科技|实验室|银行|味业|玻璃|酵母|体育|旅行|动力|时代|电力|中国|有限公司)$"
)
_GENERIC_ALIAS_STOPWORDS = frozenset(
    {"中国", "香港", "美国", "科技", "银行", "集团", "传媒", "能源", "医药", "国际", "金融", "投资", "资本"}
)


def _match_alias_score(alias: str, low_text: str) -> int | None:
    al_low = (alias or "").strip().lower()
    if not al_low:
        return None
    if al_low.isascii() and len(al_low) <= 4:
        if not re.search(rf"(?<![a-z0-9]){re.escape(al_low)}(?![a-z0-9])", low_text):
            return None
    elif al_low not in low_text:
        return None
    return len(al_low)


def _tracked_company_aliases(row: dict[str, Any]) -> tuple[str, str, tuple[str, ...]] | None:
    raw_canon = str(row.get("canonical_code") or "").strip()
    raw_sym = str(row.get("symbol") or "").strip()
    raw_name = str(row.get("name") or "").strip()
    norm = normalize_symbol_to_canonical(raw_canon) or normalize_symbol_to_canonical(raw_sym)
    if not norm:
        return None
    canon, cli_sym, _mkt = norm
    disp = f"{raw_name} ({cli_sym})" if raw_name else _display_name_for_code(canon)
    aliases: list[str] = []
    for cand in (raw_name, cli_sym, raw_sym, canon):
        if cand and cand not in aliases:
            aliases.append(cand)
    if raw_name:
        short = _TRACKED_SUFFIX_RE.sub("", raw_name).strip()
        if (
            short
            and short != raw_name
            and short not in _GENERIC_ALIAS_STOPWORDS
            and len(re.findall(r"[\u4e00-\u9fff]", short)) >= 2
            and short not in aliases
        ):
            aliases.append(short)
    return canon, disp, tuple(aliases)


def _match_code_in_text(
    settings: Settings,
    text: str,
    *,
    store: Any | None = None,
) -> tuple[str, str] | None:
    if not (text or "").strip():
        return None
    low = text.lower()

    # 1) Explicit ticker with suffix or prefix (highest precision)
    for pat in (
        re.compile(r"\b(\d{4,5}\.HK)\b", re.IGNORECASE),
        re.compile(r"\b((?:6\d{5}|9\d{5})\.SH)\b", re.IGNORECASE),
        re.compile(r"\b([03]\d{5}\.SZ)\b", re.IGNORECASE),
        re.compile(r"\b(BRK[\.\-]B)\b", re.IGNORECASE),
        re.compile(r"\b([A-Z]{2,5}\.(?:US|N|O|OQ))\b"),
        re.compile(r"\b((?:sh|sz|bj)\d{6}|hk\d{5}|us[A-Z][A-Z0-9.\-]{1,6})\b"),
    ):
        m = pat.search(text)
        if m:
            norm = normalize_symbol_to_canonical(m.group(1))
            if norm:
                return norm[0], _display_name_for_code(norm[0])

    # 2) Curated CN/HK/US aliases + tracked companies from store (prefer longer matches)
    best: tuple[int, str, str] | None = None
    candidates: list[tuple[str, str, tuple[str, ...]]] = list(_CURATED_ALIASES)
    if store is not None and hasattr(store, "list_tracked_companies"):
        try:
            for row in store.list_tracked_companies(include_disabled=True) or []:
                if not isinstance(row, dict):
                    continue
                entry = _tracked_company_aliases(row)
                if entry is not None:
                    candidates.append(entry)
        except Exception:
            pass
    for code, label, aliases in candidates:
        for al in aliases:
            score = _match_alias_score(al, low)
            if score is None:
                continue
            if best is None or score > best[0]:
                best = (score, code, label)
    if best:
        return best[1], best[2]

    # 3) Dynamic scan of local ir-materials directory names & Chinese tokens in filenames
    ir_root = settings.ir_materials_dir
    if ir_root.is_dir():
        for child in sorted(ir_root.iterdir()):
            if not child.is_dir() or child.name.startswith("."):
                continue
            norm = normalize_symbol_to_canonical(child.name)
            if not norm:
                continue
            if norm[1].lower() in low and len(norm[1]) >= 4:
                return norm[0], norm[1]
            for f in child.iterdir():
                if not f.is_file():
                    continue
                for tok in re.findall(r"[\u4e00-\u9fff]{2,8}", f.stem):
                    if tok in ("年报", "中报", "季报", "财报", "拆解", "报告", "电话会", "纪要", "苹果"):
                        continue
                    if tok in text:
                        return norm[0], f"{tok} ({norm[1]})"

    return None


def _inspect_invest_db(settings: Settings, canonical_code: str) -> dict[str, Any]:
    db_dir = _find_invest_db_dir(settings, canonical_code)
    if not db_dir:
        return {
            "exists": False,
            "dir_name": "",
            "has_bundle": False,
            "bundle_periods": [],
            "disclosure_periods": [],
            "quote_periods": [],
            "has_db_md": False,
        }

    bundle_periods: list[str] = []
    b_dir = db_dir / "bundles"
    if b_dir.is_dir():
        for p in sorted(b_dir.glob("*.json")):
            if p.name.endswith("_manifest.json"):
                continue
            bundle_periods.append(p.stem)

    disclosure_periods: list[str] = []
    d_dir = db_dir / "disclosures"
    if d_dir.is_dir():
        for p in sorted(d_dir.glob("*.json")):
            disclosure_periods.append(p.stem)

    quote_periods: list[str] = []
    q_dir = db_dir / "quotes"
    if q_dir.is_dir():
        for p in sorted(q_dir.glob("*.md")):
            quote_periods.append(p.stem)

    return {
        "exists": True,
        "dir_name": db_dir.name,
        "has_bundle": bool(bundle_periods),
        "bundle_periods": bundle_periods,
        "disclosure_periods": disclosure_periods,
        "quote_periods": quote_periods,
        "has_db_md": (db_dir / "DB.md").is_file(),
    }


def inspect_company_inventory(
    settings: Settings,
    canonical_code: str,
    *,
    display_name: str = "",
    query: str = "",
) -> dict[str, Any]:
    norm = normalize_symbol_to_canonical(canonical_code)
    if not norm:
        return {"detected": False}
    code, symbol, market = norm
    disp = display_name or _display_name_for_code(code)

    ir_dir = settings.ir_materials_dir / code
    filings: list[str] = []
    transcripts: list[str] = []
    years_covered: set[int] = set()
    has_zg = (ir_dir / ".zvec-grep").is_dir() if ir_dir.is_dir() else False

    if ir_dir.is_dir():
        seen_stems: set[tuple[Path, str]] = set()
        for sub in (ir_dir, ir_dir / "transcripts"):
            if not sub.is_dir():
                continue
            for entry in sorted(sub.iterdir()):
                if not entry.is_file() or entry.name.startswith(".") or entry.name.startswith("_"):
                    continue
                if entry.suffix.lower() not in {".pdf", ".md", ".txt", ".html", ".htm"}:
                    continue
                rel = entry.relative_to(settings.ir_materials_dir).as_posix()
                years_covered.update(_extract_years_from_name(entry.name))
                if _is_transcript_file(rel):
                    transcripts.append(rel)
                else:
                    key = (entry.parent, entry.stem)
                    if key not in seen_stems:
                        seen_stems.add(key)
                        filings.append(rel)

    db_info = _inspect_invest_db(settings, code)
    has_local = bool(filings or transcripts)
    has_invest_db = bool(db_info["exists"] and (db_info["has_bundle"] or db_info["disclosure_periods"] or db_info["quote_periods"] or db_info["has_db_md"]))
    years_sorted = sorted(years_covered)

    req_periods = detect_requested_periods(query)
    missing_years: list[int] = []
    if has_local and req_periods["years"]:
        for y in req_periods["years"]:
            if y not in years_covered:
                missing_years.append(y)

    missing_transcript = False
    if has_local and req_periods["wants_transcript"]:
        if req_periods["period_tag"]:
            tag_low = req_periods["period_tag"].lower()
            if not any(tag_low in t.lower() for t in transcripts):
                missing_transcript = True
        elif not transcripts:
            missing_transcript = True

    suggested_download: dict[str, Any] | None = None
    if not has_local:
        suggested_download = {
            "mode": "prepare",
            "symbol": symbol,
            "code": code,
            "year": req_periods["years"][-1] if req_periods["years"] else None,
            "filing_kind": "annual",
            "period": req_periods["period_tag"] or "",
            "include_bundle": False,
            "label": f"本机一手库暂无 {disp}，可一键按需拉取最新财报与电话会",
        }
    elif missing_transcript and req_periods["period_tag"]:
        suggested_download = {
            "mode": "transcript",
            "symbol": symbol,
            "code": code,
            "year": req_periods["years"][-1] if req_periods["years"] else None,
            "filing_kind": "annual",
            "period": req_periods["period_tag"],
            "include_bundle": False,
            "label": f"{disp} 缺少 {req_periods['period_tag']} 电话会逐字稿，可一键补拉",
        }
    elif missing_years:
        target_y = missing_years[0]
        suggested_download = {
            "mode": "filings",
            "symbol": symbol,
            "code": code,
            "year": target_y,
            "filing_kind": "annual",
            "period": f"{target_y}FY",
            "include_bundle": False,
            "label": f"{disp} 缺少 {target_y} 年财报原件，可一键补拉",
        }

    parts: list[str] = []
    if has_local:
        y_span = f"{years_sorted[0]}–{years_sorted[-1]}" if len(years_sorted) >= 2 else (str(years_sorted[0]) if years_sorted else "")
        span_txt = f"（{y_span}）" if y_span else ""
        parts.append(f"{len(filings)} 份财报{span_txt}")
        if transcripts:
            parts.append(f"{len(transcripts)} 份电话会")
    if has_invest_db:
        db_parts: list[str] = []
        if db_info["has_bundle"]:
            db_parts.append(f"标准包 {db_info['bundle_periods'][-1]}")
        if db_info["disclosure_periods"]:
            db_parts.append(f"补充披露 {len(db_info['disclosure_periods'])} 期")
        if db_parts:
            parts.append("invest-db: " + " + ".join(db_parts))
    summary_text = " · ".join(parts) if parts else "本机暂未缓存该公司一手材料"

    return {
        "detected": True,
        "code": code,
        "symbol": symbol,
        "market": market,
        "display_name": disp,
        "has_local_materials": has_local,
        "has_invest_db": has_invest_db,
        "has_zg_index": has_zg,
        "filing_count": len(filings),
        "transcript_count": len(transcripts),
        "years_covered": years_sorted,
        "missing_years": missing_years,
        "missing_transcript": missing_transcript,
        "sample_filings": filings[:6],
        "sample_transcripts": transcripts[:4],
        "invest_db_summary": db_info,
        "summary_text": summary_text,
        "suggested_download": suggested_download,
    }


def detect_ir_suggestion(
    settings: Settings,
    query: str,
    *,
    page: WikiPageRecord | None = None,
    store: Any | None = None,
) -> dict[str, Any]:
    hit = _match_code_in_text(settings, query, store=store)
    if not hit and page is not None:
        probe = f"{page.title}\n{page.stem}\n{' '.join(page.sources[:4])}\n{page.raw_markdown[:800]}"
        hit = _match_code_in_text(settings, probe, store=store)
    if not hit:
        return {"detected": False}
    code, disp = hit
    return inspect_company_inventory(settings, code, display_name=disp, query=query)


def _parse_ir_zg_output(raw_stdout: str, ir_root: Path, company_dir: Path) -> list[dict[str, Any]]:
    if not (raw_stdout or "").strip():
        return []
    hits: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    lines_buf: list[str] = []

    def _flush() -> None:
        nonlocal cur, lines_buf
        if not cur:
            return
        rel_in_co = cur["rel"].replace("\\", "/")
        if rel_in_co.startswith("./"):
            rel_in_co = rel_in_co[2:]
        abs_p = (company_dir / rel_in_co).resolve()
        if abs_p.is_file() and abs_p.suffix.lower() in {".md", ".txt"} and abs_p.is_relative_to(ir_root.resolve()):
            rel_posix = abs_p.relative_to(ir_root.resolve()).as_posix()
            snippet = "\n".join(lines_buf).strip()
            hits.append(
                {
                    "rel_path": rel_posix,
                    "title": abs_p.stem,
                    "heading": cur["heading"],
                    "line_start": cur["line_start"],
                    "snippet": snippet[:850],
                    "tier": "L1.5" if _is_transcript_file(rel_posix) else "L1",
                    "engine": "zg",
                }
            )
        cur = None
        lines_buf = []

    for ln in raw_stdout.splitlines():
        hm = _ZG_HIT_HEADER_RE.match(ln.strip())
        if hm:
            _flush()
            cur = {"rel": hm.group(1).strip(), "line_start": int(hm.group(2)), "heading": ""}
            continue
        if cur is None:
            continue
        st = ln.strip()
        if st.startswith(("heading:", "scope:")):
            if not cur["heading"]:
                cur["heading"] = st.split(":", 1)[1].strip()
        elif st.startswith(("heading_level:", "tags:", "score:")):
            continue
        else:
            cleaned = re.sub(r"^\s*\d+:\s?", "", ln)
            if cleaned.strip() and cleaned.strip() != "…":
                lines_buf.append(cleaned.rstrip())
    _flush()
    return hits


def _lexical_search_ir_dir(
    ir_root: Path,
    company_dir: Path,
    query: str,
    *,
    limit: int = 4,
) -> list[dict[str, Any]]:
    req = detect_requested_periods(query)
    raw_tokens = [
        t.lower()
        for t in re.findall(r"[A-Za-z0-9]{2,}|[\u4e00-\u9fff]{2,}", query or "")
        if t.lower() not in {"我们", "这个", "什么", "如何", "怎么", "一下", "巴菲特", "当时", "情况", "数据", "查询", "关联"}
    ]
    candidates: list[tuple[float, dict[str, Any]]] = []
    files: list[Path] = []
    for sub in (company_dir, company_dir / "transcripts"):
        if sub.is_dir():
            files.extend(
                p for p in sorted(sub.iterdir()) if p.is_file() and p.suffix.lower() in {".md", ".txt"} and not p.name.startswith(".")
            )

    for fp in files:
        try:
            text = fp.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if not text.strip():
            continue
        rel_posix = fp.relative_to(ir_root).as_posix()
        is_tx = _is_transcript_file(rel_posix)
        low = text.lower()
        fname_low = fp.name.lower()

        score = 0.0
        for y in req["years"]:
            if str(y) in fname_low:
                score += 25.0
        if req["wants_transcript"] and is_tx:
            score += 20.0
        if req["wants_annual"] and ("_an." in fname_low or "10k" in fname_low or "20-f" in fname_low):
            score += 10.0

        best_pos = -1
        for tok in raw_tokens:
            cnt = low.count(tok)
            if cnt > 0:
                score += min(cnt, 5) * 2.5
                if best_pos < 0:
                    best_pos = low.find(tok)
            if tok in fname_low:
                score += 8.0

        # Even if query is pure Chinese against an English 10-K matching year, still surface the file excerpt!
        if score <= 0:
            continue

        if best_pos >= 0:
            start = max(0, best_pos - 160)
            snippet = text[start : start + 760].strip()
            line_start = text[:best_pos].count("\n") + 1
        else:
            snippet = text[:760].strip()
            line_start = 1

        candidates.append(
            (
                score,
                {
                    "rel_path": rel_posix,
                    "title": fp.stem,
                    "heading": "电话会纪要" if is_tx else "财报原文",
                    "line_start": line_start,
                    "snippet": snippet,
                    "tier": "L1.5" if is_tx else "L1",
                    "engine": "lexical",
                },
            )
        )

    candidates.sort(key=lambda x: x[0], reverse=True)
    return [item for _, item in candidates[:limit]]


def _format_invest_db_summary(settings: Settings, canonical_code: str, query: str) -> str:
    db_dir = _find_invest_db_dir(settings, canonical_code)
    if not db_dir:
        return ""
    req = detect_requested_periods(query)
    sections: list[str] = []

    # 1) Latest bundle.json summary table
    b_dir = db_dir / "bundles"
    if b_dir.is_dir():
        bundles = [p for p in sorted(b_dir.glob("*.json")) if not p.name.endswith("_manifest.json")]
        if bundles:
            latest_b = bundles[-1]
            try:
                data = json.loads(latest_b.read_text(encoding="utf-8"))
                meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
                fields = data.get("fields") if isinstance(data.get("fields"), dict) else {}
                curr = str(meta.get("currency") or "")
                through = str(meta.get("data_through") or latest_b.stem)
                rows: list[str] = []
                for fkey, label in _KEY_BUNDLE_FIELDS:
                    fobj = fields.get(fkey)
                    if not isinstance(fobj, dict):
                        continue
                    vals = fobj.get("values") if isinstance(fobj.get("values"), dict) else {}
                    if not vals:
                        continue
                    unit = str(fobj.get("unit") or curr)
                    p_keys = sorted(vals.keys())
                    # Prefer requested year + latest 3 periods
                    chosen = [k for k in p_keys if any(str(y) in k for y in req["years"])]
                    for k in p_keys[-3:]:
                        if k not in chosen:
                            chosen.append(k)
                    chosen = sorted(chosen)[-4:]
                    parts = []
                    for pk in chosen:
                        entry = vals.get(pk)
                        if isinstance(entry, dict) and entry.get("value") is not None:
                            src_file = ""
                            if isinstance(entry.get("source"), dict):
                                src_file = str(entry["source"].get("file") or "")
                            tag = f" ({src_file})" if src_file and pk == chosen[-1] else ""
                            parts.append(f"{pk}={entry['value']}{tag}")
                    if parts:
                        rows.append(f"- {label} [{unit}]: " + "; ".join(parts))
                if rows:
                    sections.append(
                        f"### invest-db 标准包 `{db_dir.name}/bundles/{latest_b.name}`（截至 {through}，报告币种 {curr or '原币'}，L1 溯源）\n"
                        + "\n".join(rows)
                    )
            except (OSError, json.JSONDecodeError):
                pass

    # 2) Matching or latest disclosures/*.json
    d_dir = db_dir / "disclosures"
    if d_dir.is_dir():
        d_files = sorted(d_dir.glob("*.json"))
        chosen_d: list[Path] = []
        for y in req["years"]:
            chosen_d.extend([p for p in d_files if str(y) in p.name and p not in chosen_d])
        if not chosen_d and d_files:
            chosen_d = d_files[-1:]
        for df in chosen_d[:1]:
            try:
                raw_txt = df.read_text(encoding="utf-8", errors="replace")
                if len(raw_txt) > 2200:
                    raw_txt = raw_txt[:2200] + "\n...（已截断）"
                sections.append(f"### invest-db 补充披露 `{db_dir.name}/disclosures/{df.name}`\n```json\n{raw_txt}\n```")
            except OSError:
                pass

    # 3) DB.md pitfalls excerpt (kept short)
    db_md = db_dir / "DB.md"
    if db_md.is_file():
        try:
            md_txt = db_md.read_text(encoding="utf-8", errors="replace").strip()
            if len(md_txt) > 900:
                md_txt = md_txt[:900] + "\n...（已截断）"
            sections.append(f"### invest-db 口径说明 `{db_dir.name}/DB.md`\n{md_txt}")
        except OSError:
            pass

    return "\n\n".join(sections)


async def _run_ir_zg(zg_bin: str, company_dir: Path, query: str, limit: int = 8) -> list[dict[str, Any]]:
    env = dict(os.environ)
    env["NO_COLOR"] = "1"
    proc = await asyncio.create_subprocess_exec(
        zg_bin,
        query,
        "--color",
        "never",
        "--limit",
        str(limit),
        cwd=str(company_dir),
        env=env,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out_b, _ = await asyncio.wait_for(proc.communicate(), timeout=5.0)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return []
    if proc.returncode != 0:
        return []
    return _parse_ir_zg_output(out_b.decode("utf-8", errors="replace"), company_dir.parent, company_dir)


async def collect_firsthand_context(
    settings: Settings,
    canonical_code: str,
    query: str,
    *,
    limit: int = 4,
) -> dict[str, Any]:
    norm = normalize_symbol_to_canonical(canonical_code)
    if not norm:
        return {"code": canonical_code, "snippets": [], "structured_text": "", "citations": []}
    code = norm[0]
    company_dir = settings.ir_materials_dir / code
    snippets: list[dict[str, Any]] = []

    if company_dir.is_dir():
        # Always include lexical hits matching explicit years/transcripts first so historical year queries hit the exact 10-K
        lex_hits = _lexical_search_ir_dir(settings.ir_materials_dir, company_dir, query, limit=limit)
        zg_hits: list[dict[str, Any]] = []
        if (company_dir / ".zvec-grep").is_dir() and settings.zg_bin and Path(settings.zg_bin).is_file():
            try:
                zg_hits = await _run_ir_zg(settings.zg_bin, company_dir, query, limit=limit * 2)
            except Exception:
                zg_hits = []

        seen_paths: set[str] = set()
        merged: list[dict[str, Any]] = []
        req = detect_requested_periods(query)
        primary = lex_hits if req["years"] else zg_hits
        secondary = zg_hits if req["years"] else lex_hits
        for h in [*primary, *secondary]:
            key = f"{h['rel_path']}:{h['line_start']}"
            if key in seen_paths:
                continue
            seen_paths.add(key)
            merged.append(h)
            if len(merged) >= limit:
                break
        snippets = merged

    structured_text = _format_invest_db_summary(settings, code, query)
    citations = [
        {
            "rel_path": s["rel_path"],
            "title": s["title"],
            "page_type": "transcript" if s["tier"] == "L1.5" else "filing",
            "heading": s["heading"],
            "snippet": s["snippet"][:260],
            "kind": "filing",
            "tier": s["tier"],
        }
        for s in snippets
    ]
    return {
        "code": code,
        "snippets": snippets,
        "structured_text": structured_text,
        "citations": citations,
    }
