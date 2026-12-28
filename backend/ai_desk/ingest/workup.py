"""Investment 3-ring workup bundle discovery, archive repair, and ingest planning."""

from __future__ import annotations

import json
import os
import re
import shutil
from datetime import date
from pathlib import Path
from typing import Any

from ..config import Settings
from ..db import DeskStore
from ..inbox_store import InboxStore
from ..wiki_index import WikiIndexManager, WikiIndexSnapshot
from ..writeback import WritebackError, _bump_frontmatter_updated, _sanitize_filename
from .common import (
    ENTITY_OVERSIZED_SOFT_LIMIT,
    PERIOD_RE,
    SYMBOL_PARENS_RE,
    TICKER_NAME_RE,
    append_yapex_ob_log_sync,
    collect_qa_notes_markdown,
    extract_verdict,
    is_within_any,
    market_stock_tag,
)


def _load_workup_manifests(
    settings: Settings,
    backend_meta: dict[str, Any],
    run_id: str,
) -> tuple[dict[str, Any], dict[str, Any], Path | None, Path | None, list[Path]]:
    case_dir: Path | None = None
    raw_case_dir = str(backend_meta.get("case_dir") or "").strip()
    if raw_case_dir:
        cand_case = Path(raw_case_dir).expanduser()
        if cand_case.is_dir():
            case_dir = cand_case.resolve()

    allowed_roots: list[Path] = [settings.gemini_dock_archive_dir]
    manifest_candidates: list[Path] = []
    if run_id:
        manifest_candidates.append(settings.gemini_dock_archive_dir / run_id / "run_manifest.json")
    if case_dir is not None:
        allowed_roots.append(case_dir)
        # Allow sibling sandbox/archive directory relative to case_dir/inbox/companies/<case>
        if len(case_dir.parents) >= 3 and run_id:
            sandbox_archive = case_dir.parents[2] / "archive"
            if sandbox_archive.is_dir():
                allowed_roots.append(sandbox_archive.resolve())
                manifest_candidates.append(sandbox_archive / run_id / "run_manifest.json")
        manifest_candidates.append(case_dir / "run_manifest.json")

    run_manifest: dict[str, Any] = {}
    manifest_dir: Path | None = None
    for mc in manifest_candidates:
        if mc.is_file():
            try:
                loaded = json.loads(mc.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    run_manifest = loaded
                    manifest_dir = mc.parent.resolve()
                    allowed_roots.append(manifest_dir)
                    break
            except (OSError, json.JSONDecodeError):
                continue

    box_manifest: dict[str, Any] = {}
    if case_dir is not None and (case_dir / "box_manifest.json").is_file():
        try:
            loaded_box = json.loads((case_dir / "box_manifest.json").read_text(encoding="utf-8"))
            if isinstance(loaded_box, dict):
                box_manifest = loaded_box
        except (OSError, json.JSONDecodeError):
            pass

    return run_manifest, box_manifest, manifest_dir, case_dir, allowed_roots


def _collect_workup_md_map(
    run_manifest: dict[str, Any],
    manifest_dir: Path | None,
    case_dir: Path | None,
    allowed_roots: list[Path],
) -> dict[str, Path]:
    md_map: dict[str, Path] = {}
    raw_md_paths = run_manifest.get("md_paths")
    if isinstance(raw_md_paths, dict):
        for key in ("3r", "risk-scan", "teardown", "summary"):
            val = raw_md_paths.get(key)
            if isinstance(val, str) and val.strip():
                p = Path(val.strip()).expanduser()
                if p.is_file() and p.suffix.lower() == ".md" and is_within_any(p, allowed_roots):
                    md_map[key] = p.resolve()

    search_report_dirs: list[Path] = []
    if manifest_dir and (manifest_dir / "reports").is_dir():
        search_report_dirs.append(manifest_dir / "reports")
    if case_dir and (case_dir / "reports").is_dir():
        search_report_dirs.append(case_dir / "reports")

    prefixes = {
        "3r": "01_3r_",
        "risk-scan": "02_risk_scan_",
        "teardown": "03_teardown_",
        "summary": "00_summary_",
    }
    for rdir in search_report_dirs:
        for key, pref in prefixes.items():
            if key in md_map:
                continue
            matches = sorted(
                p
                for p in rdir.iterdir()
                if p.is_file() and p.suffix.lower() == ".md" and p.name.startswith(pref)
            )
            if matches and is_within_any(matches[0], allowed_roots):
                md_map[key] = matches[0].resolve()
    return md_map


def _extract_workup_metadata(
    doc: dict[str, Any],
    run_id: str,
    run_manifest: dict[str, Any],
    box_manifest: dict[str, Any],
    md_map: dict[str, Path],
) -> dict[str, str]:
    symbol = str(run_manifest.get("symbol") or box_manifest.get("company") or "").strip()
    if not symbol:
        m_sym = SYMBOL_PARENS_RE.search(str(doc.get("title") or ""))
        if m_sym:
            symbol = m_sym.group(1).strip()

    company_dir = str(run_manifest.get("company_dir") or "").strip()
    period = str(run_manifest.get("period") or box_manifest.get("period") or "").strip()
    if not period:
        m_per = PERIOD_RE.search(f"{doc.get('title') or ''} {run_id}")
        if m_per:
            period = m_per.group(1).strip()

    company_name = str(run_manifest.get("company_name") or box_manifest.get("company_name") or "").strip()
    if not company_name:
        m_cn = TICKER_NAME_RE.match(str(doc.get("title") or "").strip())
        if m_cn:
            company_name = m_cn.group(1).strip()
        if not company_name:
            try:
                first_line = md_map["3r"].read_text(encoding="utf-8", errors="replace").splitlines()[0]
                m_h1 = re.match(r"^#\s*([^\s（(]+)", first_line)
                if m_h1:
                    company_name = m_h1.group(1).strip()
            except OSError:
                pass
    company_name = _sanitize_filename(company_name or symbol or "公司分析")

    return {
        "symbol": symbol,
        "company_dir": company_dir,
        "company_name": company_name,
        "period": period or "最新期",
        "as_of": str(run_manifest.get("as_of") or date.today().isoformat()).strip(),
        "currency": str(run_manifest.get("currency") or "CNY").strip(),
        "l0_passed": run_manifest.get("l0_passed") is True,
    }


def _collect_workup_transcripts(
    run_manifest: dict[str, Any],
    manifest_dir: Path | None,
    case_dir: Path | None,
    allowed_roots: list[Path],
) -> tuple[list[dict[str, Any]], int, int]:
    ref_mats = run_manifest.get("reference_materials")
    filings_cnt = len(ref_mats.get("filings") or []) if isinstance(ref_mats, dict) else 0
    trans_list = (
        ref_mats.get("transcripts")
        if isinstance(ref_mats, dict) and isinstance(ref_mats.get("transcripts"), list)
        else []
    )

    raw_mat_dir = str(run_manifest.get("materials_dir") or "").strip()
    mat_dirs: list[Path] = []
    if raw_mat_dir:
        cand_mat = Path(raw_mat_dir).expanduser()
        if cand_mat.is_dir() and is_within_any(cand_mat, allowed_roots):
            mat_dirs.append(cand_mat.resolve())
    if manifest_dir and (manifest_dir / "materials").is_dir():
        md_res = (manifest_dir / "materials").resolve()
        if md_res not in mat_dirs:
            mat_dirs.append(md_res)
    if case_dir and (case_dir / "materials").is_dir():
        cd_res = (case_dir / "materials").resolve()
        if cd_res not in mat_dirs:
            mat_dirs.append(cd_res)

    transcript_paths: list[dict[str, Any]] = []
    seen_trans_names: set[str] = set()
    for t_entry in trans_list:
        if not isinstance(t_entry, dict):
            continue
        rel_p = str(t_entry.get("rel_path") or "").strip()
        fname = str(t_entry.get("filename") or (Path(rel_p).name if rel_p else "")).strip()
        if not fname or fname in seen_trans_names:
            continue
        resolved_t: Path | None = None
        for mdir in mat_dirs:
            for cand_rel in (rel_p, f"transcripts/{fname}"):
                if not cand_rel:
                    continue
                cand_p = (mdir / cand_rel).expanduser()
                if (
                    cand_p.is_file()
                    and cand_p.suffix.lower() in (".md", ".txt")
                    and is_within_any(cand_p, allowed_roots)
                ):
                    resolved_t = cand_p.resolve()
                    break
            if resolved_t is not None:
                break
        if resolved_t is not None:
            seen_trans_names.add(fname)
            transcript_paths.append(
                {
                    "filename": fname,
                    "title": str(t_entry.get("title") or resolved_t.stem).strip(),
                    "period_label": str(t_entry.get("period_label") or "").strip(),
                    "path": resolved_t,
                }
            )

    for mdir in mat_dirs:
        tdir = mdir / "transcripts"
        if tdir.is_dir():
            for tp in sorted(tdir.iterdir()):
                if (
                    tp.is_file()
                    and tp.suffix.lower() in (".md", ".txt")
                    and tp.name not in seen_trans_names
                    and is_within_any(tp, allowed_roots)
                ):
                    seen_trans_names.add(tp.name)
                    transcript_paths.append(
                        {
                            "filename": tp.name,
                            "title": tp.stem,
                            "period_label": "",
                            "path": tp.resolve(),
                        }
                    )

    trans_cnt = len(transcript_paths) if transcript_paths else len(trans_list)
    if filings_cnt == 0 and case_dir and (case_dir / "materials").is_dir():
        filings_cnt = len(
            [p for p in (case_dir / "materials").iterdir() if p.is_file() and p.suffix.lower() in (".txt", ".pdf")]
        )
    return transcript_paths, trans_cnt, filings_cnt


def locate_workup_sources(
    settings: Settings,
    doc: dict[str, Any],
) -> dict[str, Any] | None:
    backend_meta = doc.get("backend_meta")
    if not isinstance(backend_meta, dict):
        backend_meta = {}
    task_type = str(backend_meta.get("task_type") or "").strip()
    source_key = str(doc.get("source_key") or "").strip()
    backend = str(doc.get("backend") or "").strip().lower()

    is_workup = task_type == "invest.workup" or (
        backend == "geminidock"
        and source_key.startswith("geminidock://run/")
        and bool(backend_meta.get("case_dir") or backend_meta.get("run_id"))
    )
    if not is_workup:
        return None

    run_id = str(backend_meta.get("run_id") or "").strip()
    if not run_id and source_key.startswith("geminidock://run/"):
        run_id = source_key[len("geminidock://run/") :].strip()

    run_manifest, box_manifest, manifest_dir, case_dir, allowed_roots = _load_workup_manifests(
        settings, backend_meta, run_id
    )
    md_map = _collect_workup_md_map(run_manifest, manifest_dir, case_dir, allowed_roots)
    if not all(k in md_map for k in ("3r", "risk-scan", "teardown")):
        return None

    meta = _extract_workup_metadata(doc, run_id, run_manifest, box_manifest, md_map)
    transcript_paths, trans_cnt, filings_cnt = _collect_workup_transcripts(
        run_manifest, manifest_dir, case_dir, allowed_roots
    )

    skipped_items: list[dict[str, str]] = []
    if "summary" in md_map:
        skipped_items.append(
            {
                "label": f"三环总览 ({md_map['summary'].name})",
                "reason": "导览汇总页（仅用于收件箱看盘，核心结论已写入实体页）",
            }
        )
    if filings_cnt > 0 or "财报原文" in str(doc.get("source_hint") or ""):
        lbl = f"财报原文 ({filings_cnt} 份)" if filings_cnt > 0 else "财报原文"
        skipped_items.append(
            {
                "label": lbl,
                "reason": "原始财报统一归档于 ir-materials，按规范不入 raw/reports/",
            }
        )
    if trans_cnt > 0 or "电话会议" in str(doc.get("source_hint") or ""):
        lbl = f"电话会议纪要 ({trans_cnt} 份)" if trans_cnt > 0 else "电话会议纪要"
        skipped_items.append(
            {
                "label": lbl,
                "reason": "整包附带原料留存于工作盒/ir-materials，勾选后可一并归档",
            }
        )

    return {
        "run_id": run_id or doc["doc_id"],
        **meta,
        "md_map": md_map,
        "transcript_paths": transcript_paths,
        "filings_cnt": filings_cnt,
        "skipped_items": skipped_items,
    }


def resolve_wiki_company_name(
    snap: WikiIndexSnapshot,
    raw_company: str,
    symbol: str,
    company_dir: str,
) -> str:
    clean = _sanitize_filename(raw_company)
    root = snap.root_path
    if (root / "entities" / f"{clean}.md").is_file() or (root / "raw" / "reports" / clean).is_dir():
        return clean

    sym_lower = (symbol or "").strip().lower()
    sym_code = sym_lower.split(".", 1)[0] if sym_lower else ""
    dir_lower = (company_dir or "").strip().lower()
    for p in snap.pages.values():
        if not p.is_archived and p.rel_path.startswith("entities/"):
            hay = f"{p.raw_markdown[:1200]}\n{' '.join(p.sources)}".lower()
            if (sym_lower and sym_lower in hay) or (dir_lower and dir_lower in hay):
                return p.stem
            if sym_code and len(sym_code) >= 3 and re.search(rf"\b{re.escape(sym_code)}\b", hay):
                return p.stem
    return clean


def _build_legacy_patterns(company: str, period: str) -> dict[str, list[re.Pattern[str]]]:
    comp_esc = re.escape(company)
    per_esc = re.escape(period) if period else ""
    td_pats: list[re.Pattern[str]] = []
    if per_esc:
        td_pats.extend(
            [
                re.compile(rf"^{comp_esc}-财报拆解-{per_esc}-(\d{{8}})(?:_\d+)?\.md$", re.IGNORECASE),
                re.compile(rf"^{comp_esc}-{per_esc}财报拆解-(\d{{8}})(?:_\d+)?\.md$", re.IGNORECASE),
            ]
        )
    return {
        "3r": [re.compile(rf"^{comp_esc}-3R分析-(\d{{8}})(?:_\d+)?\.md$")],
        "risk-scan": [re.compile(rf"^{comp_esc}-排雷报告-(\d{{8}})(?:_\d+)?\.md$")],
        "teardown": td_pats,
    }


def scan_workup_archives(
    root: Path,
    *,
    company: str,
    period: str,
    today_compact: str,
) -> tuple[list[dict[str, str]], dict[str, str]]:
    """Find prior 3-piece editions that need archiving without touching unrelated topic/period reports."""
    comp_dir = root / "raw" / "reports" / company
    fixed_specs = {
        "3r": f"raw/reports/{company}/{company}-3R分析.md",
        "risk-scan": f"raw/reports/{company}/{company}-排雷报告.md",
        "teardown": f"raw/reports/{company}/{company}-{period}财报拆解.md"
        if period
        else f"raw/reports/{company}/{company}-财报拆解.md",
    }
    if not comp_dir.is_dir():
        return [], fixed_specs

    legacy_pats = _build_legacy_patterns(company, period)
    to_archive: list[dict[str, str]] = []
    used_dests: set[str] = set()

    def _alloc_archive_rel(old_stem: str) -> str:
        arch_dir = comp_dir / "_archive"
        cand = arch_dir / f"{old_stem}_归档_{today_compact}.md"
        idx = 2
        while cand.exists() or cand.relative_to(root).as_posix() in used_dests:
            cand = arch_dir / f"{old_stem}_归档_{today_compact}_{idx}.md"
            idx += 1
        rel = cand.relative_to(root).as_posix()
        used_dests.add(rel)
        return rel

    # 1. Fixed-name current files -> wiki.py report --name handles archiving
    for kind, rel in fixed_specs.items():
        fp = root / rel
        if fp.is_file():
            arch_rel = _alloc_archive_rel(fp.stem)
            to_archive.append(
                {
                    "kind": kind,
                    "source_rel_path": rel,
                    "archive_rel_path": arch_rel,
                    "method": "wiki_py_fixed",
                    "new_rel_path": rel,
                }
            )

    # 2. Historical dated editions -> moved into _archive/ safely with link repair
    direct_files = sorted(
        p for p in comp_dir.iterdir() if p.is_file() and p.suffix.lower() == ".md"
    )
    for fp in direct_files:
        rel = fp.relative_to(root).as_posix()
        if any(a["source_rel_path"] == rel for a in to_archive):
            continue
        for kind, pats in legacy_pats.items():
            if any(pat.match(fp.name) for pat in pats):
                arch_rel = _alloc_archive_rel(fp.stem)
                to_archive.append(
                    {
                        "kind": kind,
                        "source_rel_path": rel,
                        "archive_rel_path": arch_rel,
                        "method": "legacy_move",
                        "new_rel_path": fixed_specs[kind],
                    }
                )
                break

    return to_archive, fixed_specs


def repair_moved_report_references_sync(
    root: Path,
    *,
    moves: list[dict[str, str]],
    today_iso: str,
) -> list[str]:
    """Update live wikilinks pointing to moved old reports -> new fixed path, and frontmatter sources -> archive path."""
    if not moves:
        return []

    touched: list[str] = []
    wl_replacements: list[tuple[re.Pattern[str], str, str]] = []
    src_replacements: list[tuple[str, str]] = []
    for mv in moves:
        old_rel = mv["source_rel_path"]
        arch_rel = mv["archive_rel_path"]
        new_rel = mv["new_rel_path"]
        old_no_ext = old_rel[:-3] if old_rel.endswith(".md") else old_rel
        old_stem = Path(old_no_ext).name
        new_no_ext = new_rel[:-3] if new_rel.endswith(".md") else new_rel
        default_label = Path(new_no_ext).name
        pat = re.compile(
            rf"\[\[(?:{re.escape(old_no_ext)}|{re.escape(old_stem)})(#[^|\]]+)?(?:\|([^\]]+))?\]\]"
        )
        wl_replacements.append((pat, new_no_ext, default_label))
        src_replacements.append((old_rel, arch_rel))

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [
            d
            for d in dirnames
            if d not in (".git", ".zvec-grep", ".obsidian", ".venv", "_archive", "node_modules", "__pycache__")
            and not d.startswith(".sage")
        ]
        for fn in filenames:
            if not fn.endswith(".md"):
                continue
            full = Path(dirpath) / fn
            rel = full.relative_to(root).as_posix()
            if "_archive/" in rel or "归档" in fn or rel in ("index.md", "log.md"):
                continue
            try:
                orig = full.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue

            text = orig
            fm_m = re.match(r"^---\s*\n(.*?)\n---\s*(?:\n|$)", text, flags=re.DOTALL)
            if fm_m:
                fm = fm_m.group(1)
                body = text[fm_m.end() :]
                new_fm = fm
                for old_rel, arch_rel in src_replacements:
                    if old_rel in new_fm:
                        new_fm = new_fm.replace(old_rel, arch_rel)
                text = f"---\n{new_fm}\n---\n{body}"
            else:
                body = text

            def _apply_wl(src_body: str) -> str:
                out = src_body
                for pat, new_no_ext, default_label in wl_replacements:
                    def _repl(match: re.Match[str], _tgt=new_no_ext, _lbl=default_label) -> str:
                        anc = match.group(1) or ""
                        alias = (match.group(2) or "").strip() or _lbl
                        return f"[[{_tgt}{anc}|{alias}]]"
                    out = pat.sub(_repl, out)
                return out

            if fm_m:
                new_body = _apply_wl(body)
                text = f"---\n{new_fm}\n---\n{new_body}"
            else:
                text = _apply_wl(text)

            if text != orig:
                text = _bump_frontmatter_updated(text, today_iso)
                full.write_text(text, encoding="utf-8")
                touched.append(rel)

    return touched


def archive_legacy_files_sync(root: Path, legacy_moves: list[dict[str, str]]) -> list[str]:
    touched: list[str] = []
    log_lines: list[str] = []
    today_iso = date.today().isoformat()
    for mv in legacy_moves:
        src = root / mv["source_rel_path"]
        dst = root / mv["archive_rel_path"]
        if not src.is_file():
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
        touched.append(mv["source_rel_path"])
        touched.append(mv["archive_rel_path"])
        log_lines.append(
            f"## [{today_iso}] archive | report: {mv['source_rel_path']} → {mv['archive_rel_path']}\n"
            f"- {dst}\n"
        )
    if append_yapex_ob_log_sync(root, log_lines):
        touched.append("log.md")
    return touched


def _resolve_workup_entity_stale_after(
    store: DeskStore,
    *,
    symbol: str,
    company_dir: str,
    company: str,
    period: str,
    today: date | None = None,
) -> str:
    """Resolve next review date from tracked_companies or market earnings window."""
    from ..desk_radar import estimate_next_earnings_window
    from ..ir_materials_qa import normalize_symbol_to_canonical

    ref = today or date.today()
    norm = normalize_symbol_to_canonical(symbol or company_dir or "")
    target_code = norm[0].lower() if norm else ""
    market_hint = ""

    if hasattr(store, "list_tracked_companies"):
        try:
            rows = store.list_tracked_companies(include_disabled=False)
        except Exception:
            rows = []
        for row in rows:
            rc = str(row.get("canonical_code") or "").strip().lower()
            rn = str(row.get("name") or "").strip()
            if (target_code and rc == target_code) or (company and rn == company):
                market_hint = str(row.get("market") or "").strip()
                raw_date = str(row.get("next_report_date") or "").strip()[:10]
                if raw_date:
                    try:
                        if date.fromisoformat(raw_date) > ref:
                            return raw_date
                    except ValueError:
                        pass
                break

    if not market_hint:
        low = f"{symbol} {company_dir}".lower()
        if ".hk" in low or re.search(r"\bhk\d", low):
            market_hint = "HK"
        elif any(tok in low for tok in (".sh", ".sz", ".bj")) or re.search(r"\b(?:sh|sz|bj)\d", low):
            market_hint = "CN"
        else:
            market_hint = "US"

    _, est_date = estimate_next_earnings_window(market_hint, last_period=period, today=ref)
    return est_date


def _build_workup_okf_description(company: str, period: str, v_3r: str, v_td: str, v_risk: str) -> str:
    parts: list[str] = []
    for txt in (v_3r, v_td, v_risk):
        clean = re.sub(r"\s+", " ", str(txt or "")).strip()
        if not clean or clean.startswith("已完成"):
            continue
        if clean not in parts:
            parts.append(clean)
        if len("；".join(parts)) >= 90:
            break
    if not parts:
        return f"{company}（{period} 三环定稿）" if period else f"{company} 三环定稿"
    joined = "；".join(parts)
    if len(joined) > 110:
        return joined[:109].rstrip("；，, ") + "…"
    return joined


def build_workup_plan_sync(
    settings: Settings,
    store: DeskStore,
    _inbox: InboxStore,
    index_mgr: WikiIndexManager,
    *,
    doc: dict[str, Any],
    wiki: dict[str, Any],
    adapter: str,
    include_qa_notes: bool = False,
) -> dict[str, Any]:
    workup = locate_workup_sources(settings, doc)
    if workup is None:
        raise WritebackError("未在整包目录中找到完整的 3R / 排雷 / 拆解三件套 Markdown 原件")

    snap = index_mgr.get_snapshot(wiki)
    root = snap.root_path
    today_compact = date.today().strftime("%Y%m%d")
    today_iso = date.today().isoformat()

    company = resolve_wiki_company_name(
        snap,
        workup["company_name"],
        workup["symbol"],
        workup["company_dir"],
    )
    period = workup["period"]
    md_map: dict[str, Path] = workup["md_map"]

    md_3r = md_map["3r"].read_text(encoding="utf-8", errors="replace").strip()
    md_risk = md_map["risk-scan"].read_text(encoding="utf-8", errors="replace").strip()
    md_td = md_map["teardown"].read_text(encoding="utf-8", errors="replace").strip()

    qa_suffix = collect_qa_notes_markdown(store, doc["doc_id"]) if include_qa_notes else ""
    if qa_suffix:
        md_td = f"{md_td}{qa_suffix}"

    v_3r = extract_verdict(md_3r, "3R分析")
    v_risk = extract_verdict(md_risk, "排雷报告")
    v_td = extract_verdict(md_td, "财报拆解")
    entity_okf_desc = _build_workup_okf_description(company, period, v_3r, v_td, v_risk)
    entity_stale_after = _resolve_workup_entity_stale_after(
        store,
        symbol=workup["symbol"],
        company_dir=workup["company_dir"],
        company=company,
        period=period,
        today=date.today(),
    )

    if adapter in ("yapex_ob", "native_wiki"):
        to_archive, fixed_specs = scan_workup_archives(
            root,
            company=company,
            period=period,
            today_compact=today_compact,
        )
        entity_rel = f"entities/{company}.md"
    else:
        to_archive = []
        folder = "wiki/companies" if adapter == "warren_buffett" else "companies"
        entity_rel = f"{folder}/{company}.md"
        raw_pref = "raw/other" if adapter == "warren_buffett" else "raw"
        fixed_specs = {
            "3r": f"{raw_pref}/{company}-3R分析-{today_compact}.md",
            "risk-scan": f"{raw_pref}/{company}-排雷报告-{today_compact}.md",
            "teardown": f"{raw_pref}/{company}-{period}财报拆解-{today_compact}.md",
        }

    entity_exists = (root / entity_rel).is_file()
    existing_lines = (
        len((root / entity_rel).read_text(encoding="utf-8", errors="replace").splitlines())
        if entity_exists
        else 0
    )
    will_append_entity = (not entity_exists) or (existing_lines + 14 <= ENTITY_OVERSIZED_SOFT_LIMIT)
    is_update = entity_exists or len(to_archive) > 0

    entity_desc = (
        "新建公司实体页并登记 index.md（含 3 份报告有效双链）"
        if not entity_exists
        else (
            "更新公司实体页判定并指向新版报告"
            if will_append_entity
            else "实体页接近 200 行上限，自动同步双链并刷新 updated 日期"
        )
    )

    rel_3r = fixed_specs["3r"]
    rel_risk = fixed_specs["risk-scan"]
    rel_td = fixed_specs["teardown"]

    def _archive_pair_for(kind: str) -> tuple[str, str]:
        matches = [a for a in to_archive if a["kind"] == kind]
        if not matches:
            return "", ""
        return matches[0]["source_rel_path"], matches[0]["archive_rel_path"]

    def _build_entity_md(selected_report_links: list[tuple[str, str, str]]) -> str:
        if not entity_exists:
            verdict_lines = [f"- **{lbl}**：{vd}" for lbl, _, vd in selected_report_links] or ["- **状态**：已建档，待补充报告"]
            nav_lines = [
                f"- [[{rp[:-3]}|{company} {lbl}]] · {period}（{workup['as_of']}）"
                for lbl, rp, _ in selected_report_links
            ] or ["- （当前仅建档实体页，暂未勾选报告正文）"]
            return (
                f"# {company}（{workup['symbol'] or company}）\n\n"
                f"> 活状态页：由三环投研整包入库建档（{period} · {workup['as_of']} · 币种 {workup['currency']}）。\n\n"
                f"## ① 当前判定（{today_iso}）\n\n"
                + "\n".join(verdict_lines)
                + "\n\n## ② 产出物导航\n\n"
                + "\n".join(nav_lines)
                + f"\n\n## ③ 更新日志\n\n- {today_iso}：从 AI Desk 收件箱导入三环投研整包（`{workup['run_id']}`）首次建档。\n"
            )
        verdict_lines = [f"- **{lbl}**：{vd}" for lbl, _, vd in selected_report_links]
        nav_parts = [f"[[{rp[:-3]}|{lbl}]]" for lbl, rp, _ in selected_report_links]
        out = [f"### 三环投研整包更新（{period} · {workup['as_of']}）\n"]
        if verdict_lines:
            out.extend(verdict_lines)
        if nav_parts:
            out.append(f"- 新版产出：{' · '.join(nav_parts)}")
        return "\n".join(out) + "\n"

    default_links = [
        ("3R 分析", rel_3r, v_3r),
        ("排雷报告", rel_risk, v_risk),
        (f"{period} 财报拆解", rel_td, v_td),
    ]
    entity_md = _build_entity_md(default_links)

    to_write = [
        {
            "id": "3r",
            "action": "write_report",
            "kind": "3r",
            "title": f"{company} 3R分析",
            "fixed_name": "3R分析",
            "company": company,
            "target_rel_path": rel_3r,
            "description": "写入 3R 分析定稿（覆盖现行固定名版）",
            "tags": ["company"],
            "markdown": md_3r,
        },
        {
            "id": "risk-scan",
            "action": "write_report",
            "kind": "risk-scan",
            "title": f"{company} 排雷报告",
            "fixed_name": "排雷报告",
            "company": company,
            "target_rel_path": rel_risk,
            "description": "写入财报排雷报告定稿",
            "tags": ["company", "risk-scan"],
            "markdown": md_risk,
        },
        {
            "id": "teardown",
            "action": "write_report",
            "kind": "teardown",
            "title": f"{company} {period} 财报拆解",
            "fixed_name": f"{period}财报拆解" if period else "财报拆解",
            "company": company,
            "target_rel_path": rel_td,
            "description": f"写入 {period} 财报拆解定稿",
            "tags": ["company", "earnings"],
            "markdown": md_td,
        },
        {
            "id": "entity",
            "action": "create_entity" if not entity_exists else "update_entity",
            "kind": "entity",
            "title": company,
            "target_name": company,
            "company": company,
            "target_rel_path": entity_rel,
            "description": entity_desc,
            "tags": ["company", market_stock_tag(workup["symbol"], workup["company_dir"])],
            "summary": f"活状态页（{workup['symbol'] or company} · {period} 三环定稿）",
            "okf_description": entity_okf_desc,
            "stale_after": entity_stale_after,
            "verified_by": "process:invest-workup-l0" if workup.get("l0_passed") else "",
            "markdown": entity_md,
            "append_allowed": will_append_entity,
            "entity_exists": entity_exists,
        },
    ]

    optional_writes: list[dict[str, Any]] = []
    arch_3r = _archive_pair_for("3r")
    arch_risk = _archive_pair_for("risk-scan")
    arch_td = _archive_pair_for("teardown")

    items_out: list[dict[str, Any]] = [
        {
            "id": "3r",
            "label": "3R 分析",
            "title": f"{company} 3R分析",
            "kind": "3r",
            "default_selected": True,
            "selectable": True,
            "target_rel_path": rel_3r,
            "archive_from_path": arch_3r[0],
            "archive_to_path": arch_3r[1],
            "reason": "三件套核心报告（推荐入库）",
            "char_count": len(md_3r),
        },
        {
            "id": "risk-scan",
            "label": "财报排雷",
            "title": f"{company} 排雷报告",
            "kind": "risk-scan",
            "default_selected": True,
            "selectable": True,
            "target_rel_path": rel_risk,
            "archive_from_path": arch_risk[0],
            "archive_to_path": arch_risk[1],
            "reason": "三件套核心报告（推荐入库）",
            "char_count": len(md_risk),
        },
        {
            "id": "teardown",
            "label": f"财报拆解（{period}）",
            "title": f"{company} {period} 财报拆解",
            "kind": "teardown",
            "default_selected": True,
            "selectable": True,
            "target_rel_path": rel_td,
            "archive_from_path": arch_td[0],
            "archive_to_path": arch_td[1],
            "reason": "三件套核心报告（推荐入库）",
            "char_count": len(md_td),
        },
        {
            "id": "entity",
            "label": "公司实体页",
            "title": company,
            "kind": "entity",
            "default_selected": True,
            "selectable": True,
            "target_rel_path": entity_rel,
            "archive_from_path": "",
            "archive_to_path": "",
            "reason": entity_desc,
            "char_count": len(entity_md),
        },
    ]

    if "summary" in md_map:
        md_sum = md_map["summary"].read_text(encoding="utf-8", errors="replace").strip()
        sum_rel = (
            f"raw/reports/{company}/{company}-三环总览-{today_compact}.md"
            if adapter in ("yapex_ob", "native_wiki")
            else f"raw/{company}-三环总览-{today_compact}.md"
        )
        sum_reason = "导览汇总页，默认不入库；勾选后按一次性报告保存"
        optional_writes.append(
            {
                "id": "summary",
                "action": "write_report",
                "kind": "summary",
                "title": "三环总览",
                "fixed_name": "",
                "company": company,
                "target_rel_path": sum_rel,
                "description": sum_reason,
                "tags": ["company"],
                "markdown": md_sum,
            }
        )
        items_out.append(
            {
                "id": "summary",
                "label": "三环总览",
                "title": f"{company} 三环总览",
                "kind": "summary",
                "default_selected": False,
                "selectable": True,
                "target_rel_path": sum_rel,
                "archive_from_path": "",
                "archive_to_path": "",
                "reason": sum_reason,
                "char_count": len(md_sum),
            }
        )

    for tr in workup.get("transcript_paths") or []:
        tpath: Path = tr["path"]
        fname: str = tr["filename"]
        stem = _sanitize_filename(tpath.stem)
        t_md = tpath.read_text(encoding="utf-8", errors="replace").strip()
        t_id = f"transcript:{fname}"
        t_title = f"电话会议纪要-{stem}"
        t_rel = (
            f"raw/reports/{company}/{company}-{t_title}-{today_compact}.md"
            if adapter in ("yapex_ob", "native_wiki")
            else f"raw/{company}-{t_title}-{today_compact}.md"
        )
        t_reason = "原始电话会议纪要（通常留存工作盒），勾选后可一并归档"
        optional_writes.append(
            {
                "id": t_id,
                "action": "write_report",
                "kind": "transcript",
                "title": t_title,
                "fixed_name": "",
                "company": company,
                "target_rel_path": t_rel,
                "description": t_reason,
                "tags": ["company"],
                "markdown": t_md,
            }
        )
        items_out.append(
            {
                "id": t_id,
                "label": tr["title"] or fname,
                "title": f"{company}-{t_title}",
                "kind": "transcript",
                "default_selected": False,
                "selectable": True,
                "target_rel_path": t_rel,
                "archive_from_path": "",
                "archive_to_path": "",
                "reason": t_reason,
                "char_count": len(t_md),
            }
        )

    filings_cnt = int(workup.get("filings_cnt") or 0)
    if filings_cnt > 0 or "财报原文" in str(doc.get("source_hint") or ""):
        f_lbl = f"财报原文 ({filings_cnt} 份)" if filings_cnt > 0 else "财报原文"
        items_out.append(
            {
                "id": "filings",
                "label": f_lbl,
                "title": f_lbl,
                "kind": "filings",
                "default_selected": False,
                "selectable": False,
                "target_rel_path": "",
                "archive_from_path": "",
                "archive_to_path": "",
                "reason": "原始财报统一归档于 ir-materials，按规范不入 raw/reports/",
                "char_count": 0,
            }
        )
    if doc.get("format") == "html":
        items_out.append(
            {
                "id": "index_shell",
                "label": "审阅总台（网页外壳）",
                "title": "审阅总台",
                "kind": "shell",
                "default_selected": False,
                "selectable": False,
                "target_rel_path": "",
                "archive_from_path": "",
                "archive_to_path": "",
                "reason": "交互导航外壳，仅用于收件箱阅读",
                "char_count": 0,
            }
        )

    optional_cnt = sum(1 for it in items_out if not it["default_selected"])
    summary_text = (
        f"检测到「{company}」已有历史分析，默认勾选 4 项（先归档 {len(to_archive)} 份旧版再写新版三件套）"
        + (f"，其余 {optional_cnt} 项供你确认是否加入" if optional_cnt else "")
        if is_update
        else f"检测到「{company}」为全新公司，默认勾选 4 项建档三件套"
        + (f"，其余 {optional_cnt} 项供你确认是否加入" if optional_cnt else "")
    )

    return {
        "doc_id": doc["doc_id"],
        "wiki_id": wiki["id"],
        "wiki_name": wiki["name"],
        "adapter": adapter,
        "strategy": "invest_workup_bundle",
        "strategy_label": "三环投研整包入库（全部页面已列出，默认选中三件套）",
        "mode": "update_existing" if is_update else "new_company",
        "company": company,
        "symbol": workup["symbol"],
        "company_dir": workup["company_dir"],
        "period": period,
        "as_of": workup["as_of"],
        "summary_text": summary_text,
        "can_customize_single": False,
        "items": items_out,
        "to_archive": to_archive,
        "to_write": to_write,
        "all_writes": to_write + optional_writes,
        "skipped_items": workup["skipped_items"],
        "_verdicts": {"3r": v_3r, "risk-scan": v_risk, "teardown": v_td},
    }
