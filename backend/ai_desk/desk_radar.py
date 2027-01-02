"""Read-only radar aggregator for AI Desk home (recent research, earnings calendar, VIC dig)."""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from .config import Settings, resolve_geminidock_archive_dir
from .ir_materials_qa import normalize_symbol_to_canonical
from .vic_catalog import build_vic_catalog

_SAFE_RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_FRONTMATTER_VERSION_RE = re.compile(r"^version:\s*[\"']?([^\"'\s]+)[\"']?\s*$", re.MULTILINE)
_SKILL_DIR_BY_STEP: dict[str, str] = {
    "prep": "data-pipeline",
    "3r": "3r-framework",
    "risk": "risk-scan",
    "teardown": "earnings-teardown",
}
_REPORT_KIND_PATTERNS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("summary", "核心摘要", ("00_summary", "summary", "摘要")),
    ("3r", "3R 分析", ("01_3r", "3r分析", "3r")),
    ("risk", "排雷报告", ("02_risk", "risk_scan", "排雷")),
    ("teardown", "财报拆解", ("03_teardown", "teardown", "拆解")),
    ("l2_blind", "L2 盲审", ("l2_blind", "盲审")),
)


def _today_iso() -> str:
    return date.today().isoformat()


def _safe_read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _safe_symbol_key(raw: str) -> str:
    norm = normalize_symbol_to_canonical(raw)
    if norm:
        return norm[0]
    return re.sub(r"[^A-Za-z0-9]", "", (raw or "").upper())


def _is_valid_run_id(run_id: str) -> bool:
    s = (run_id or "").strip()
    return bool(s and ".." not in s and "/" not in s and "\\" not in s and _SAFE_RUN_ID_RE.match(s))


def read_current_skill_versions(settings: Settings) -> dict[str, str]:
    """Read YAML frontmatter `version:` from local invest-skills SKILL.md files."""
    versions: dict[str, str] = {}
    root = settings.invest_skills_dir
    if not root.is_dir():
        return versions
    for step_key, folder in _SKILL_DIR_BY_STEP.items():
        skill_md = root / folder / "SKILL.md"
        if not skill_md.is_file():
            continue
        try:
            head = skill_md.read_text(encoding="utf-8", errors="ignore")[:1200]
        except OSError:
            continue
        if head.startswith("---"):
            parts = head.split("---", 2)
            fm = parts[1] if len(parts) >= 3 else head
            m = _FRONTMATTER_VERSION_RE.search(fm)
            if m:
                versions[step_key] = m.group(1).strip()
    return versions


def _normalize_step_key(raw: str) -> str:
    k = (raw or "").strip().lower()
    if k in ("risk-scan", "risk"):
        return "risk"
    if k in ("earnings-teardown", "teardown"):
        return "teardown"
    if k in ("3r-framework", "3r"):
        return "3r"
    return k


def _is_isolated_research_run(record: dict[str, Any], l0_summary: dict[str, Any], *, check_as_of: bool = True) -> bool:
    """Return True for time-locked rehearsal runs or dry-runs that should stay off the homepage radar."""
    if l0_summary.get("isolated") or l0_summary.get("dry_run"):
        return True
    if record.get("isolated") or record.get("dry_run"):
        return True
    if check_as_of and str(l0_summary.get("as_of") or "").strip():
        return True
    if str(l0_summary.get("audit_meta_path") or "").strip():
        return True
    arch = str(record.get("archive_dir") or "").replace("\\", "/").rstrip("/")
    if arch.endswith("/rehearsal") or "/rehearsal/" in arch:
        return True
    return False


def load_recent_research(
    settings: Settings,
    store: Any | None = None,
    *,
    limit: int = 24,
    include_failed: bool = False,
    include_isolated: bool = False,
    dedupe: bool = True,
) -> list[dict[str, Any]]:
    """Merge local research_runs (if table exists) and GeminiDock runs_index.json (read-only)."""
    items: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    if store is not None and hasattr(store, "list_research_runs"):
        try:
            for r in store.list_research_runs(limit=max(limit * 3, 60)):
                rid = str(r.get("id") or "")
                if not rid or rid in seen_ids:
                    continue
                if not include_failed and str(r.get("status") or "") in ("error", "cancelled"):
                    continue
                l0_summary = r.get("l0_summary") if isinstance(r.get("l0_summary"), dict) else {}
                if not include_isolated and _is_isolated_research_run(r, l0_summary):
                    continue
                seen_ids.add(rid)
                raw_steps = r.get("steps") if isinstance(r.get("steps"), list) else []
                done_steps = [
                    _normalize_step_key(str(s.get("step_key") or ""))
                    for s in (r.get("step_records") or [])
                    if isinstance(s, dict) and s.get("status") == "done"
                ]
                eff_rings = [
                    _normalize_step_key(k)
                    for k in (done_steps or [str(x) for x in raw_steps])
                    if _normalize_step_key(k) in ("3r", "risk", "teardown")
                ]
                items.append(
                    {
                        "id": rid,
                        "source": "local",
                        "run_id": rid,
                        "symbol": str(r.get("symbol") or ""),
                        "company_dir": str(r.get("canonical_code") or ""),
                        "company_name": str(r.get("company_name") or r.get("symbol") or ""),
                        "period": str(r.get("period") or ""),
                        "as_of": str((r.get("updated_at") or "")[:10]),
                        "engine": str(r.get("engine") or "pi"),
                        "model": str(r.get("model") or r.get("engine") or ""),
                        "status": str(r.get("status") or "done"),
                        "current_step": str(r.get("current_step") or ""),
                        "l0_passed": r.get("l0_passed"),
                        "data_quality": l0_summary.get("data_quality") if isinstance(l0_summary.get("data_quality"), dict) else None,
                        "risk_gate": r.get("risk_gate") if isinstance(r.get("risk_gate"), dict) and r.get("risk_gate") else None,
                        "rings": list(dict.fromkeys(eff_rings)),
                        "skill_versions": dict(l0_summary.get("skill_versions") or {}),
                        "created_at": str(r.get("created_at") or ""),
                        "updated_at": str(r.get("updated_at") or r.get("created_at") or ""),
                        "archive_dir": str(r.get("archive_dir") or ""),
                        "companion_doc_id": "",
                        "wiki_publish": None,
                    }
                )
        except Exception:
            pass

    runs_idx = settings.gemini_dock_archive_dir / "runs_index.json"
    if runs_idx.is_file():
        data = _safe_read_json(runs_idx)
        raw_runs = data.get("runs") if isinstance(data, dict) else []
        if isinstance(raw_runs, list):
            for entry in raw_runs:
                if not isinstance(entry, dict):
                    continue
                rid = str(entry.get("run_id") or "").strip()
                if not rid or rid in seen_ids:
                    continue
                if rid.startswith("VIC_SCREEN"):
                    continue
                if not include_isolated and _is_isolated_research_run(
                    entry,
                    entry.get("l0_summary") if isinstance(entry.get("l0_summary"), dict) else {},
                    check_as_of=False,
                ):
                    continue
                seen_ids.add(rid)
                raw_rings = entry.get("rings") if isinstance(entry.get("rings"), list) else ["3r", "risk-scan", "teardown"]
                norm_rings = [
                    _normalize_step_key(str(x))
                    for x in raw_rings
                    if _normalize_step_key(str(x)) in ("3r", "risk", "teardown")
                ]
                items.append(
                    {
                        "id": rid,
                        "source": "geminidock",
                        "run_id": rid,
                        "symbol": str(entry.get("symbol") or ""),
                        "company_dir": str(entry.get("company_dir") or ""),
                        "company_name": str(entry.get("company_name") or entry.get("symbol") or ""),
                        "period": str(entry.get("period") or ""),
                        "as_of": str(entry.get("as_of") or ""),
                        "engine": "geminidock",
                        "model": str(entry.get("model") or ""),
                        "status": str(entry.get("status") or "archived"),
                        "current_step": "",
                        "l0_passed": entry.get("l0_passed"),
                        "rings": list(dict.fromkeys(norm_rings)),
                        "skill_versions": dict(entry.get("skill_versions") or {}),
                        "created_at": str(entry.get("created_at") or ""),
                        "updated_at": str(entry.get("created_at") or ""),
                        "archive_dir": str(entry.get("archive_dir") or ""),
                        "companion_doc_id": str(entry.get("companion_doc_id") or ""),
                        "wiki_publish": entry.get("wiki_publish"),
                    }
                )

    items.sort(
        key=lambda x: _parse_iso_epoch(str(x.get("updated_at") or x.get("created_at") or "")),
        reverse=True,
    )
    if dedupe:
        deduped: list[dict[str, Any]] = []
        seen_keys: set[tuple[str, str]] = set()
        seen_archives: set[str] = set()
        for item in items:
            if item.get("status") in ("running", "waiting_human"):
                deduped.append(item)
                continue
            arch_raw = resolve_geminidock_archive_dir(settings, str(item.get("archive_dir") or "").strip())
            arch_key = ""
            if arch_raw:
                try:
                    arch_key = str(Path(arch_raw).resolve())
                except OSError:
                    arch_key = arch_raw
                if arch_key in seen_archives:
                    continue
            sym_key = _safe_symbol_key(item.get("company_dir") or item.get("symbol") or "") or str(
                item.get("company_name") or ""
            ).strip().lower()
            norm_period = _normalize_period_for_dedupe(str(item.get("period") or ""))
            pair = (sym_key, norm_period) if (sym_key and norm_period) else None
            if pair is not None and pair in seen_keys:
                continue
            if arch_key:
                seen_archives.add(arch_key)
            if pair is not None:
                seen_keys.add(pair)
            deduped.append(item)
        items = deduped
    return items[:limit]


def _parse_iso_epoch(raw: str) -> float:
    s = str(raw or "").strip()
    if not s:
        return 0.0
    try:
        norm = s[:-1] + "+00:00" if s.endswith("Z") else s
        dt = datetime.fromisoformat(norm)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        return 0.0


def load_waiting_human_runs(store: Any | None, *, limit: int = 20) -> list[dict[str, Any]]:
    """Return all research_runs currently paused at Risk-First Gate (`waiting_human`), newest first."""
    if store is None or not hasattr(store, "list_research_runs"):
        return []
    out: list[dict[str, Any]] = []
    try:
        for r in store.list_research_runs(limit=100):
            if str(r.get("status") or "") == "waiting_human":
                out.append(r)
    except Exception:
        return []
    out.sort(
        key=lambda x: _parse_iso_epoch(str(x.get("updated_at") or x.get("created_at") or "")),
        reverse=True,
    )
    return out[: max(1, int(limit))]


def _normalize_period_for_dedupe(raw: str) -> str:
    cleaned = re.sub(r"[\s_\-]", "", str(raw or "").upper())
    return re.sub(r"^FY(?=20\d{2})", "", cleaned)


def find_recent_matching_analysis(
    settings: Settings,
    store: Any | None = None,
    *,
    canonical_code: str,
    company_name: str,
    period: str,
    steps: list[str],
    recent_days: int = 14,
    today: date | None = None,
) -> dict[str, Any] | None:
    """Detect whether a matching recent completed analysis already exists and compare skill versions."""
    req_analysis = [
        _normalize_step_key(s)
        for s in steps
        if _normalize_step_key(s) in ("3r", "risk", "teardown")
    ]
    if not req_analysis:
        return None
    req_set = set(req_analysis)
    sym_key = _safe_symbol_key(canonical_code)
    clean_name = (company_name or "").strip()
    clean_period = (period or "").strip()
    is_latest_period = clean_period in ("", "最新一期", "latest")
    today_dt = today or date.today()
    curr_versions = read_current_skill_versions(settings)

    for run in load_recent_research(settings, store, limit=50, dedupe=False):
        if str(run.get("status") or "") not in ("done", "archived", "published"):
            continue
        run_sym_key = _safe_symbol_key(run.get("company_dir") or run.get("symbol") or "")
        run_name = str(run.get("company_name") or "").strip()
        sym_match = bool(sym_key and run_sym_key == sym_key)
        name_match = bool(clean_name and run_name and clean_name == run_name)
        if not (sym_match or name_match):
            continue

        run_period = str(run.get("period") or "").strip()
        run_date_str = str(run.get("as_of") or run.get("updated_at") or run.get("created_at") or "")[:10]
        within_recent = False
        days_ago: int | None = None
        if run_date_str:
            try:
                days_ago = max(0, (today_dt - date.fromisoformat(run_date_str)).days)
                within_recent = days_ago <= recent_days
            except ValueError:
                pass

        exact_period = (not is_latest_period) and _period_matches(run_period, clean_period)
        if not exact_period and not (is_latest_period and within_recent):
            continue

        covered_set = {_normalize_step_key(str(x)) for x in (run.get("rings") or [])}
        if not req_set.issubset(covered_set):
            continue

        prev_versions = run.get("skill_versions") if isinstance(run.get("skill_versions"), dict) else {}
        changed_skills = [
            k
            for k in req_analysis
            if prev_versions.get(k) and curr_versions.get(k) and prev_versions[k] != curr_versions[k]
        ]
        version_known = all(bool(prev_versions.get(k)) and bool(curr_versions.get(k)) for k in req_analysis)
        skill_changed = bool(changed_skills)
        recommend_skip = (not skill_changed) and (exact_period or within_recent)

        age_note = f"{days_ago} 天前" if (days_ago is not None and days_ago > 0) else (run_date_str or "近期")
        if skill_changed:
            ver_desc = "、".join(
                f"{k} {prev_versions[k]}→{curr_versions[k]}" for k in changed_skills
            )
            msg = f"已有 {run_period or '近期'} 分析（{age_note}），但 Skill 已升级（{ver_desc}），建议重跑。"
        elif version_known:
            ver_desc = "、".join(f"{k} v{curr_versions[k]}" for k in req_analysis)
            msg = f"近期已完成 {run_period or clean_period} 分析（{age_note}），且 Skill 版本未变（{ver_desc}），可直接复用。"
        else:
            msg = f"近期已完成 {run_period or clean_period} 分析（{age_note}），且当前 Skill 未记录版本变更，可跳过重跑。"

        return {
            "run_id": str(run["run_id"]),
            "source": str(run.get("source") or "local"),
            "period": run_period,
            "as_of": run_date_str,
            "days_ago": days_ago,
            "engine": str(run.get("engine") or ""),
            "l0_passed": run.get("l0_passed"),
            "covered_steps": sorted(covered_set),
            "prev_skill_versions": {k: str(prev_versions[k]) for k in req_analysis if prev_versions.get(k)},
            "current_skill_versions": {k: str(curr_versions[k]) for k in req_analysis if curr_versions.get(k)},
            "version_known": version_known,
            "skill_changed": skill_changed,
            "changed_skills": changed_skills,
            "recommend_skip": recommend_skip,
            "message": msg,
        }
    return None


def _period_matches(run_period: str, target_period: str) -> bool:
    rp = re.sub(r"[\s_\-]", "", (run_period or "").upper())
    tp = re.sub(r"[\s_\-]", "", (target_period or "").upper())
    if not rp or not tp:
        return False
    if rp == tp or tp in rp or rp in tp:
        return True
    # Map Q1-Q3 / 9M against Q3
    if "Q1Q3" in tp and "Q3" in rp:
        return True
    if "Q1Q3" in rp and "Q3" in tp:
        return True
    return False


def _has_yapex_report(yapex_snapshot: Any | None, name: str, period: str) -> bool:
    if yapex_snapshot is None or not hasattr(yapex_snapshot, "pages"):
        return False
    nm = (name or "").strip()
    tp = re.sub(r"[\s_\-]", "", (period or "").upper())
    if not nm or not tp:
        return False
    for rel_path in yapex_snapshot.pages.keys():
        if nm in rel_path and ("拆解" in rel_path or "report" in rel_path.lower()):
            norm_path = re.sub(r"[\s_\-]", "", rel_path.upper())
            if tp in norm_path or ("Q1Q3" in tp and "Q3" in norm_path):
                return True
    return False


def estimate_next_earnings_window(
    market: str,
    *,
    last_period: str = "",
    today: date | None = None,
) -> tuple[str, str]:
    """Deterministically estimate next earnings report period and filing deadline date (CN/HK/US)."""
    ref = today or date.today()
    mkt = (market or "").strip().upper()
    if mkt in ("HK", "港股"):
        windows = (
            (3, 31, f"{ref.year - 1}FY"),
            (8, 31, f"{ref.year}H1"),
            (15, 31, f"{ref.year}FY"),  # next year 03-31
        )
    elif mkt in ("CN", "A股", "SH", "SZ", "BJ"):
        windows = (
            (4, 30, f"{ref.year - 1}FY/Q1"),
            (8, 31, f"{ref.year}H1"),
            (10, 31, f"{ref.year}Q3"),
            (16, 30, f"{ref.year}FY/Q1"),  # next year 04-30
        )
    else:
        # US default (quarterly 10-Q/10-K approximate windows)
        windows = (
            (2, 28, f"{ref.year - 1}FY"),
            (5, 15, f"{ref.year}Q1"),
            (8, 15, f"{ref.year}Q2"),
            (11, 15, f"{ref.year}Q3"),
            (14, 28, f"{ref.year}FY"),  # next year 02-28
        )

    lp_norm = re.sub(r"[\s_\-]", "", (last_period or "").upper())
    for month, day, period_lbl in windows:
        yr = ref.year + (month - 1) // 12
        mo = ((month - 1) % 12) + 1
        est_dt = date(yr, mo, day)
        if est_dt >= ref:
            p_norm = re.sub(r"[\s_\-]", "", period_lbl.upper())
            if lp_norm and p_norm == lp_norm:
                continue
            return period_lbl, est_dt.isoformat()
    next_yr = ref.year + 1
    if mkt in ("HK", "港股"):
        return f"{ref.year}FY", date(next_yr, 3, 31).isoformat()
    if mkt in ("CN", "A股", "SH", "SZ", "BJ"):
        return f"{ref.year}FY/Q1", date(next_yr, 4, 30).isoformat()
    return f"{ref.year}FY", date(next_yr, 2, 28).isoformat()


def load_earnings_reminders(
    settings: Settings,
    recent_runs: list[dict[str, Any]],
    *,
    store: Any | None = None,
    yapex_snapshot: Any | None = None,
    today: date | None = None,
) -> dict[str, Any]:
    """Build earnings calendar from AI Desk tracked_companies (primary) + optional tracking.json."""
    today_dt = today or date.today()
    calendar_items: list[dict[str, Any]] = []
    explicit_alerts: list[dict[str, Any]] = []
    seen_sym_keys: set[str] = set()

    def _evaluate_entry(
        *,
        ticker: str,
        canonical_code: str,
        name: str,
        tier: str,
        period: str,
        next_report_str: str,
        source: str,
    ) -> dict[str, Any] | None:
        try:
            rep_dt = date.fromisoformat(next_report_str[:10])
        except ValueError:
            return None
        sym_key = _safe_symbol_key(canonical_code or ticker)
        days_delta = (rep_dt - today_dt).days

        matched_run_id = ""
        has_report = False
        for run in recent_runs:
            run_key = _safe_symbol_key(run.get("company_dir") or run.get("symbol") or "")
            if (sym_key and run_key == sym_key) or (name and name == run.get("company_name")):
                if _period_matches(str(run.get("period") or ""), period):
                    if str(run.get("status") or "") in ("archived", "done", "published"):
                        has_report = True
                        matched_run_id = str(run.get("run_id") or "")
                        break
        if not has_report and _has_yapex_report(yapex_snapshot, name, period):
            has_report = True

        if has_report:
            status = "done"
        elif days_delta <= 0:
            status = "due_pending"
        elif days_delta <= 14:
            status = "upcoming"
        else:
            status = "scheduled"

        return {
            "ticker": ticker,
            "canonical_code": canonical_code,
            "name": name,
            "tier": tier,
            "period": period,
            "next_report": rep_dt.isoformat(),
            "days_delta": days_delta,
            "source": source,
            "status": status,
            "matched_run_id": matched_run_id,
        }

    # 1) Primary source: self-maintained SQLite tracked_companies
    if store is not None and hasattr(store, "list_tracked_companies"):
        try:
            tracked_rows = store.list_tracked_companies(include_disabled=False)
        except Exception:
            tracked_rows = []
        for row in tracked_rows:
            code = str(row.get("canonical_code") or "").strip()
            ticker = str(row.get("symbol") or code).strip()
            name = str(row.get("name") or ticker).strip()
            tier = str(row.get("tier") or "观察").strip()
            market = str(row.get("market") or "").strip()
            period = str(row.get("next_period") or "").strip()
            next_report_str = str(row.get("next_report_date") or "").strip()[:10]
            source = str(row.get("source") or "manual").strip()
            if not next_report_str:
                est_period, est_date = estimate_next_earnings_window(
                    market,
                    last_period=str(row.get("last_analyzed_period") or ""),
                    today=today_dt,
                )
                period = period or est_period
                next_report_str = est_date
                source = "auto_estimated"
            item = _evaluate_entry(
                ticker=ticker,
                canonical_code=code,
                name=name,
                tier=tier,
                period=period,
                next_report_str=next_report_str,
                source=source,
            )
            if item is not None:
                sym_key = _safe_symbol_key(code or ticker)
                if sym_key:
                    seen_sym_keys.add(sym_key)
                calendar_items.append(item)
                if tier == "持仓" and item["status"] == "due_pending":
                    explicit_alerts.append(item)

    # 2) Optional legacy/external portfolio-tracker tracking.json (merged without overriding tracked_companies)
    tracking_file = settings.portfolio_tracking_path
    has_tracking_file = False
    if tracking_file.is_file():
        raw = _safe_read_json(tracking_file)
        companies = raw.get("companies") if isinstance(raw, dict) else []
        if isinstance(companies, list):
            has_tracking_file = True
            for co in companies:
                if not isinstance(co, dict) or not co.get("tracking_enabled", False):
                    continue
                ec = co.get("earnings_calendar")
                if not isinstance(ec, dict):
                    continue
                next_report_str = str(ec.get("next_report") or "").strip()[:10]
                if not next_report_str:
                    continue
                ticker = str(co.get("ticker") or "").strip()
                norm = normalize_symbol_to_canonical(ticker)
                canonical_code = norm[0] if norm else ""
                sym_key = _safe_symbol_key(canonical_code or ticker)
                if sym_key and sym_key in seen_sym_keys:
                    continue
                item = _evaluate_entry(
                    ticker=ticker,
                    canonical_code=canonical_code,
                    name=str(co.get("name") or ticker).strip(),
                    tier=str(co.get("tier") or "观察").strip(),
                    period=str(ec.get("period") or "").strip(),
                    next_report_str=next_report_str,
                    source=str(ec.get("source") or "").strip(),
                )
                if item is not None:
                    if sym_key:
                        seen_sym_keys.add(sym_key)
                    calendar_items.append(item)
                    if item["tier"] == "持仓" and item["status"] == "due_pending":
                        explicit_alerts.append(item)

    if not calendar_items and not has_tracking_file:
        return {"explicit_alerts": [], "calendar_items": [], "tracking_available": False}

    status_rank = {"due_pending": 0, "upcoming": 1, "scheduled": 2, "done": 3}
    tier_rank = {"持仓": 0, "观察": 1}
    calendar_items.sort(
        key=lambda x: (
            status_rank.get(x["status"], 9),
            tier_rank.get(x["tier"], 2),
            abs(x["days_delta"]),
        )
    )
    explicit_alerts.sort(key=lambda x: x["next_report"], reverse=True)
    return {
        "explicit_alerts": explicit_alerts,
        "calendar_items": calendar_items,
        "tracking_available": True,
        "as_of": _today_iso(),
    }


def _normalize_vic_entry(entry: dict[str, Any], *, run_id: str, run_date: str) -> dict[str, Any]:
    return {
        "id": str(entry.get("id") or ""),
        "run_id": run_id,
        "run_date": run_date,
        "ticker": str(entry.get("ticker") or ""),
        "canonical_symbol": str(entry.get("canonical_symbol") or entry.get("ticker") or ""),
        "workup_symbol": str(entry.get("workup_symbol") or ""),
        "name": str(entry.get("name") or ""),
        "company_cn": str(entry.get("company_cn") or entry.get("name") or ""),
        "idea_date": str(entry.get("idea_date") or ""),
        "author": str(entry.get("author") or ""),
        "side": str(entry.get("side") or "long"),
        "link": str(entry.get("link") or ""),
        "one_liner": str(entry.get("one_liner") or ""),
        "verdict": str(entry.get("verdict") or ""),
        "reason": str(entry.get("reason") or ""),
        "why_author": str(entry.get("why_author") or ""),
        "market": str(entry.get("market") or ""),
        "exchange": str(entry.get("exchange") or ""),
        "workup_eligible": bool(entry.get("workup_eligible", False)),
        "ineligible_reason": str(entry.get("ineligible_reason") or ""),
        "top_l1_to_verify": str(entry.get("top_l1_to_verify") or ""),
        "vault_match": str(entry.get("vault_match") or ""),
        "five_q": entry.get("five_q") if isinstance(entry.get("five_q"), dict) else {},
    }


def load_vic_opportunities(
    settings: Settings,
    store: Any | None = None,
    yapex_snapshot: Any | None = None,
) -> dict[str, Any]:
    """Read latest VIC_SCREEN__*/vic_manifest.json, quick notes, and full catalog summary (read-only)."""
    archive_root = settings.gemini_dock_archive_dir
    manifests: list[tuple[str, str, dict[str, Any], Path]] = []

    if archive_root.is_dir():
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
            manifests.append((created, rid, data, child))

    manifests.sort(key=lambda x: x[0], reverse=True)
    yes_items: list[dict[str, Any]] = []
    non_3market_yes: list[dict[str, Any]] = []
    latest_run_id = ""
    latest_run_date = ""
    verdict_counts: dict[str, int] = {"Yes": 0, "No": 0, "Too Hard": 0}
    digest_available = False
    batches: list[dict[str, Any]] = []

    for idx, (_created, rid, data, child) in enumerate(manifests[:10]):
        r_date = str(data.get("run_date") or "")
        vc = data.get("verdict_counts") if isinstance(data.get("verdict_counts"), dict) else {}
        has_dig = (child / "vic_digest.md").is_file()
        batches.append(
            {
                "run_id": rid,
                "run_date": r_date,
                "verdict_counts": vc,
                "digest_available": has_dig,
            }
        )
        if idx == 0:
            latest_run_id = rid
            latest_run_date = r_date
            verdict_counts = {
                "Yes": int(vc.get("Yes") or 0),
                "No": int(vc.get("No") or 0),
                "Too Hard": int(vc.get("Too Hard") or 0),
            }
            digest_available = has_dig
            for row in data.get("yes_3market") or []:
                if isinstance(row, dict):
                    yes_items.append(_normalize_vic_entry(row, run_id=rid, run_date=r_date))
            for row in data.get("non_3market_yes") or []:
                if isinstance(row, dict):
                    non_3market_yes.append(_normalize_vic_entry(row, run_id=rid, run_date=r_date))

    quick_files: list[dict[str, Any]] = []
    quick_dir = settings.vic_dig_dir / "analysis" / "quick"
    if quick_dir.is_dir():
        for qf in sorted(quick_dir.glob("*.md"), reverse=True):
            if qf.name.upper() == "FRAMEWORK.MD":
                continue
            quick_files.append({"name": qf.name, "date": qf.stem})
            if len(quick_files) >= 5:
                break

    catalog = build_vic_catalog(settings, store, yapex_snapshot=yapex_snapshot, tab="all")
    counts = catalog["counts"]
    top_items = [x for x in catalog["items"] if x["bucket"] == "actionable"][:6]

    return {
        "latest_run_id": latest_run_id,
        "latest_run_date": latest_run_date,
        "verdict_counts": verdict_counts,
        "digest_available": digest_available,
        "yes_items": yes_items,
        "non_3market_yes": non_3market_yes,
        "batches": batches,
        "quick_files": quick_files,
        "counts": counts,
        "top_items": top_items,
        "library_total": int(counts.get("total") or 0),
        "catalog_available": int(counts.get("total") or 0) > 0,
    }


def read_vic_digest(settings: Settings, run_id: str) -> dict[str, Any] | None:
    """Safely load a VIC_SCREEN run manifest and vic_digest.md (anti path traversal)."""
    if not _is_valid_run_id(run_id) or not run_id.startswith("VIC_SCREEN"):
        return None
    archive_root = settings.gemini_dock_archive_dir.resolve()
    target_dir = (archive_root / run_id).resolve()
    if not target_dir.is_relative_to(archive_root) or not target_dir.is_dir():
        return None
    mf = target_dir / "vic_manifest.json"
    dg = target_dir / "vic_digest.md"
    manifest = _safe_read_json(mf) if mf.is_file() else {}
    digest_md = ""
    if dg.is_file():
        try:
            digest_md = dg.read_text(encoding="utf-8", errors="replace")
        except OSError:
            digest_md = ""
    if not manifest and not digest_md:
        return None
    r_date = str((manifest or {}).get("run_date") or "")
    yes_3m = [
        _normalize_vic_entry(r, run_id=run_id, run_date=r_date)
        for r in ((manifest or {}).get("yes_3market") or [])
        if isinstance(r, dict)
    ]
    non_3m = [
        _normalize_vic_entry(r, run_id=run_id, run_date=r_date)
        for r in ((manifest or {}).get("non_3market_yes") or [])
        if isinstance(r, dict)
    ]
    return {
        "run_id": run_id,
        "run_date": r_date,
        "verdict_counts": (manifest or {}).get("verdict_counts") or {},
        "yes_items": yes_3m,
        "non_3market_yes": non_3m,
        "digest_markdown": digest_md,
    }


def _classify_report_file(filename: str) -> tuple[str, str]:
    low = filename.lower()
    for key, label, needles in _REPORT_KIND_PATTERNS:
        if any(n in low for n in needles):
            return key, label
    return "other", Path(filename).stem


def read_archive_reports(settings: Settings, run_id: str) -> dict[str, Any] | None:
    """Safely read Markdown reports inside a GeminiDock archive run directory."""
    if not _is_valid_run_id(run_id):
        return None
    archive_root = settings.gemini_dock_archive_dir.resolve()
    target_dir = (archive_root / run_id).resolve()
    if not target_dir.is_relative_to(archive_root) or not target_dir.is_dir():
        return None

    manifest = _safe_read_json(target_dir / "run_manifest.json")
    if not isinstance(manifest, dict):
        manifest = {}

    reports_dir = target_dir / "reports"
    scan_dir = reports_dir if reports_dir.is_dir() else target_dir
    reports: list[dict[str, Any]] = []
    internal_log: dict[str, Any] | None = None
    order_map = {"3r": 1, "risk": 2, "teardown": 3, "l2_blind": 4, "other": 9}

    logs_dir = target_dir / "logs"
    if logs_dir.is_dir():
        for lp in sorted(logs_dir.glob("run_summary_*.md")):
            if not lp.is_file() or lp.name.startswith("."):
                continue
            try:
                log_text = lp.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            internal_log = {
                "filename": lp.name,
                "rel_path": lp.relative_to(target_dir).as_posix(),
                "char_count": len(log_text),
            }
            break

    for fp in sorted(scan_dir.glob("*.md")):
        if not fp.is_file() or fp.name.startswith("."):
            continue
        kind, label = _classify_report_file(fp.name)
        try:
            content = fp.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if kind == "summary" or fp.name.lower().startswith("run_summary_"):
            if internal_log is None:
                internal_log = {
                    "filename": fp.name,
                    "rel_path": fp.relative_to(target_dir).as_posix(),
                    "char_count": len(content),
                }
            continue
        reports.append(
            {
                "key": kind,
                "label": label,
                "filename": fp.name,
                "rel_path": fp.relative_to(target_dir).as_posix(),
                "content": content,
                "char_count": len(content),
            }
        )
    reports.sort(key=lambda r: (order_map.get(r["key"], 9), r["filename"]))

    return {
        "run_id": run_id,
        "symbol": str(manifest.get("symbol") or ""),
        "company_dir": str(manifest.get("company_dir") or ""),
        "company_name": str(manifest.get("company_name") or run_id.split("_")[0]),
        "period": str(manifest.get("period") or ""),
        "as_of": str(manifest.get("as_of") or ""),
        "model": str(manifest.get("model") or ""),
        "l0_passed": manifest.get("l0_passed"),
        "archive_dir": str(target_dir),
        "reports": reports,
        "internal_log": internal_log,
    }
