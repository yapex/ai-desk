"""Automatic report naming and lossless Markdown formatting for Inbox submissions."""

from __future__ import annotations

import re
from typing import Any, Awaitable, Callable

import httpx

from .config import Settings
from .db import DeskStore
from .inbox_renderer import (
    fix_table_blank_lines,
    infer_title_heuristic,
    is_placeholder_title,
    sanitize_generated_title,
)
from .llm import complete_llm_prompt

_FRONTMATTER_BLOCK_RE = re.compile(r"^---\n.*?\n---(?:\n|$)", re.S)
_FENCE_LINE_RE = re.compile(r"^[ \t]*(`{3,}|~{3,})")
_UNICODE_BULLET_RE = re.compile(r"^([ \t]*)([⚬•●▪▸▹►◆◇○◦‣⁃∙·])[ \t]+(.+?)[ \t]*$")
_HR_LINE_RE = re.compile(r"^[ \t]*(-{3,}|_{3,}|\*{3,}|[—─━═]{3,})[ \t]*$")
_CN_SECTION_RE = re.compile(r"^([一二三四五六七八九十百]+[、.．])\s*(.+?)\s*$")
_NUM_SECTION_RE = re.compile(r"^(\d{1,2}[.、．])\s+(.+?)\s*$")
_ATX_HEADING_RE = re.compile(r"^[ \t]*#{1,6}[ \t]+\S")
_LEADING_H1_RE = re.compile(r"^[ \t]*#[ \t]+(.+?)[ \t]*#*[ \t]*(?:\n|$)")
_LIST_PREFIX_RE = re.compile(r"^[ \t]*(?:[-*+]|\d+[.、．)])[ \t]+")
_END_PUNCT_RE = re.compile(r"[。？！!?”」』）】….,;:：]$")
_BAD_SECTION_END_RE = re.compile(r"[。，,;；]$")
_NUMERIC_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9_])(-?\d+(?:\.\d+)?%?)")
_CONTENT_SEP_RE = re.compile(r"^[ \t]*---CONTENT---[ \t]*$", re.M)
_TITLE_LINE_RE = re.compile(r"^[ \t]*(?:TITLE|标题)[ \t]*[:：][ \t]*(.+?)[ \t]*$", re.M | re.I)

_MAX_LLM_FULL_FORMAT_CHARS = 14000
_TITLE_SAMPLE_HEAD = 2500
_TITLE_SAMPLE_TAIL = 800
_LOSSLESS_MIN_RATIO = 0.80
_LOSSLESS_MIN_NUM_RECALL = 0.90


def _split_frontmatter_raw(raw_text: str) -> tuple[str, str]:
    normalized = (raw_text or "").lstrip("\ufeff").replace("\r\n", "\n")
    m = _FRONTMATTER_BLOCK_RE.match(normalized)
    if not m:
        return "", normalized
    end = m.end()
    fm = normalized[:end].rstrip("\n")
    body = normalized[end:].lstrip("\n")
    return fm, body


def _is_tsv_candidate(line: str) -> bool:
    stripped = line.strip()
    if not stripped or "\t" not in stripped:
        return False
    if _ATX_HEADING_RE.match(line) or stripped.startswith((">", "|", "- ", "* ", "+ ")):
        return False
    cols = [c.strip() for c in stripped.split("\t")]
    return len(cols) >= 2 and sum(1 for c in cols if c) >= 2


def _escape_table_cell(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().replace("|", r"\|")


def _convert_tsv_block(lines: list[str]) -> list[str] | None:
    if len(lines) < 2:
        return None
    parsed = [[_escape_table_cell(c) for c in ln.strip().split("\t")] for ln in lines]
    col_count = len(parsed[0])
    if col_count < 2:
        return None
    for row in parsed[1:]:
        if len(row) < 2 or abs(len(row) - col_count) > 1:
            return None

    normalized_rows: list[list[str]] = []
    for row in parsed:
        if len(row) < col_count:
            normalized_rows.append(row + [""] * (col_count - len(row)))
        elif len(row) > col_count:
            merged = row[: col_count - 1] + [" ".join(x for x in row[col_count - 1 :] if x)]
            normalized_rows.append(merged)
        else:
            normalized_rows.append(row)

    out = [
        "| " + " | ".join(normalized_rows[0]) + " |",
        "| " + " | ".join(["---"] * col_count) + " |",
    ]
    for row in normalized_rows[1:]:
        out.append("| " + " | ".join(row) + " |")
    return out


def _is_setext_trap_hr(raw_hr: str, prev_line: str | None) -> bool:
    hr_core = raw_hr.strip()
    if not prev_line or not prev_line.strip():
        return False
    prev = prev_line.strip()
    if not hr_core:
        return False
    # Non-triple dashes or other divider chars are always treated as divider rules
    if hr_core != "---":
        return True
    if (
        len(prev) > 35
        or bool(_END_PUNCT_RE.search(prev))
        or prev.startswith(("#", ">", "|", "-", "*", "+"))
        or bool(_UNICODE_BULLET_RE.match(prev_line))
    ):
        return True
    return False


def _calc_bullet_indent(raw_indent: str) -> int:
    expanded = raw_indent.replace("\t", "  ")
    spaces = len(expanded)
    if spaces <= 0:
        return 0
    return max(1, (spaces + 1) // 2)


def _is_section_candidate(line: str, pattern: re.Pattern[str]) -> re.Match[str] | None:
    if len(line) > 65:
        return None
    stripped = line.strip()
    if not stripped or _BAD_SECTION_END_RE.search(stripped):
        return None
    return pattern.match(stripped)


def normalize_pasted_markdown(raw_text: str) -> tuple[str, dict[str, Any]]:
    """Deterministically clean pasted rich-text artifacts while keeping fenced code intact."""
    fm, body = _split_frontmatter_raw(raw_text)
    lines = body.split("\n")

    stats = {
        "bullets_converted": 0,
        "tables_converted": 0,
        "hrs_fixed": 0,
        "headings_promoted": 0,
    }

    # First pass: track fenced code blocks and transform bullets, TSV tables, and Setext H2 traps
    out_lines: list[str] = []
    fenced_flags: list[bool] = []
    in_fence = False
    fence_char = ""
    i = 0
    n = len(lines)

    while i < n:
        line = lines[i]
        fm_match = _FENCE_LINE_RE.match(line)
        if fm_match:
            marker = fm_match.group(1)[0]
            if not in_fence:
                in_fence = True
                fence_char = marker
            elif marker == fence_char:
                in_fence = False
                fence_char = ""
            out_lines.append(line)
            fenced_flags.append(True)
            i += 1
            continue

        if in_fence:
            out_lines.append(line)
            fenced_flags.append(True)
            i += 1
            continue

        # 1. TSV table block
        if _is_tsv_candidate(line):
            j = i + 1
            while j < n and not _FENCE_LINE_RE.match(lines[j]) and _is_tsv_candidate(lines[j]):
                j += 1
            table_lines = _convert_tsv_block(lines[i:j])
            if table_lines is not None:
                if out_lines and out_lines[-1].strip():
                    out_lines.append("")
                    fenced_flags.append(False)
                for tl in table_lines:
                    out_lines.append(tl)
                    fenced_flags.append(False)
                if j < n and lines[j].strip():
                    out_lines.append("")
                    fenced_flags.append(False)
                stats["tables_converted"] += 1
                i = j
                continue

        # 2. Setext H2 divider trap
        if _HR_LINE_RE.match(line):
            prev_raw = out_lines[-1] if out_lines else None
            if _is_setext_trap_hr(line, prev_raw):
                out_lines.append("")
                fenced_flags.append(False)
                out_lines.append("---")
                fenced_flags.append(False)
                if i + 1 < n and lines[i + 1].strip():
                    out_lines.append("")
                    fenced_flags.append(False)
                stats["hrs_fixed"] += 1
                i += 1
                continue

        # 3. Unicode bullet symbols
        bm = _UNICODE_BULLET_RE.match(line)
        if bm:
            raw_indent, _sym, item_text = bm.groups()
            level = _calc_bullet_indent(raw_indent)
            prev_non_empty = out_lines[-1] if out_lines else ""
            if (
                prev_non_empty.strip()
                and not _LIST_PREFIX_RE.match(prev_non_empty)
                and not prev_non_empty.lstrip().startswith(">")
            ):
                out_lines.append("")
                fenced_flags.append(False)
            out_lines.append(f"{'  ' * level}- {item_text}")
            fenced_flags.append(False)
            stats["bullets_converted"] += 1
            i += 1
            continue

        out_lines.append(line)
        fenced_flags.append(False)
        i += 1

    # Second pass: promote bare section headings ONLY if body has no ATX headings outside code fences
    has_atx = any(
        (not fenced_flags[idx]) and bool(_ATX_HEADING_RE.match(ln))
        for idx, ln in enumerate(out_lines)
    )
    if not has_atx:
        has_cn_sections = any(
            (not fenced_flags[idx]) and bool(_is_section_candidate(ln, _CN_SECTION_RE))
            for idx, ln in enumerate(out_lines)
        )

        def _prev_is_blank(idx: int) -> bool:
            return idx == 0 or not out_lines[idx - 1].strip()

        def _next_is_blank(idx: int) -> bool:
            return idx + 1 >= len(out_lines) or not out_lines[idx + 1].strip()

        def _next_non_empty_after(idx: int) -> str:
            k = idx + 1
            while k < len(out_lines) and not out_lines[k].strip():
                k += 1
            return out_lines[k] if k < len(out_lines) else ""

        def _prev_non_empty_before(idx: int) -> str:
            k = idx - 1
            while k >= 0 and not out_lines[k].strip():
                k -= 1
            return out_lines[k] if k >= 0 else ""

        for idx, ln in enumerate(out_lines):
            if fenced_flags[idx]:
                continue
            if not (_prev_is_blank(idx) and _next_is_blank(idx)):
                continue

            cn_m = _is_section_candidate(ln, _CN_SECTION_RE)
            if cn_m:
                out_lines[idx] = f"## {cn_m.group(1)} {cn_m.group(2)}"
                stats["headings_promoted"] += 1
                continue

            num_m = _is_section_candidate(ln, _NUM_SECTION_RE)
            if num_m:
                nxt_line = _next_non_empty_after(idx)
                prv_line = _prev_non_empty_before(idx)
                # Avoid promoting loose ordered list items (1. A \n\n 2. B)
                if nxt_line and _NUM_SECTION_RE.match(nxt_line.strip()):
                    continue
                if prv_line and _NUM_SECTION_RE.match(prv_line.strip()):
                    continue
                level_prefix = "###" if has_cn_sections else "##"
                out_lines[idx] = f"{level_prefix} {num_m.group(1)} {num_m.group(2)}"
                stats["headings_promoted"] += 1

    # Collapse 3+ consecutive blank lines outside fences
    collapsed: list[str] = []
    blank_run = 0
    for idx, ln in enumerate(out_lines):
        if fenced_flags[idx]:
            blank_run = 0
            collapsed.append(ln)
            continue
        if not ln.strip():
            blank_run += 1
            if blank_run <= 1:
                collapsed.append("")
        else:
            blank_run = 0
            collapsed.append(ln)

    cleaned_body = fix_table_blank_lines("\n".join(collapsed)).strip()
    if fm:
        result = f"{fm}\n\n{cleaned_body}\n" if cleaned_body else f"{fm}\n"
    else:
        result = f"{cleaned_body}\n" if cleaned_body else ""
    return result, stats


def needs_format_polish(raw_text: str) -> bool:
    """Return True if pasted text has clear formatting defects or lacks basic Markdown structure."""
    _fm, body = _split_frontmatter_raw(raw_text)
    if not body.strip():
        return False

    lines = body.split("\n")
    in_fence = False
    fence_char = ""
    has_atx = False
    tsv_run = 0
    non_ws_chars = 0
    has_bare_section = False

    for idx, line in enumerate(lines):
        fm_match = _FENCE_LINE_RE.match(line)
        if fm_match:
            marker = fm_match.group(1)[0]
            if not in_fence:
                in_fence = True
                fence_char = marker
            elif marker == fence_char:
                in_fence = False
                fence_char = ""
            tsv_run = 0
            continue
        if in_fence:
            continue

        non_ws_chars += len(re.sub(r"\s+", "", line))
        if _ATX_HEADING_RE.match(line):
            has_atx = True
        if _UNICODE_BULLET_RE.match(line):
            return True
        if _HR_LINE_RE.match(line) and _is_setext_trap_hr(line, lines[idx - 1] if idx > 0 else None):
            return True
        if _is_tsv_candidate(line):
            tsv_run += 1
            if tsv_run >= 2:
                return True
        else:
            tsv_run = 0
        if _is_section_candidate(line, _CN_SECTION_RE) or _is_section_candidate(line, _NUM_SECTION_RE):
            has_bare_section = True

    if not has_atx and non_ws_chars >= 180:
        return True
    if not has_atx and has_bare_section:
        return True
    return False


def _strip_md_syntax_for_length(text: str) -> str:
    _fm, body = _split_frontmatter_raw(text)
    s = re.sub(r"```.*?```", lambda m: m.group(0).replace("`", ""), body, flags=re.S)
    s = re.sub(r"^#{1,6}\s+", "", s, flags=re.M)
    s = re.sub(r"^\|?\s*:?-{3,}:?(?:\s*\|\s*:?-{3,}:?)*\s*\|?$", "", s, flags=re.M)
    s = re.sub(r"^[ \t]*(?:[-*+•●▪▸▹►◆◇○◦‣⁃∙·⚬]|>)\s*", "", s, flags=re.M)
    s = re.sub(r"[`*_~|#]", "", s)
    return re.sub(r"\s+", "", s)


def _extract_numeric_tokens(text: str) -> set[str]:
    tokens: set[str] = set()
    for m in _NUMERIC_TOKEN_RE.finditer(text or ""):
        tok = m.group(1)
        plain = tok.lstrip("-").rstrip("%")
        # Skip single-digit integers (likely list/section indices)
        if "." not in plain and "%" not in tok and len(plain) < 2:
            continue
        tokens.add(tok)
    return tokens


def verify_lossless_format(source_md: str, candidate_md: str) -> tuple[bool, str]:
    """Ensure LLM formatting did not truncate text or drop key numeric values."""
    src_plain = _strip_md_syntax_for_length(source_md)
    cand_plain = _strip_md_syntax_for_length(candidate_md)
    src_len = len(src_plain)
    if src_len == 0:
        return (len(cand_plain) > 0, "empty_source")
    ratio = len(cand_plain) / src_len
    max_ratio = 1.8 if src_len < 300 else 1.4
    if ratio < _LOSSLESS_MIN_RATIO:
        return False, f"length_ratio_too_low:{ratio:.2f}"
    if ratio > max_ratio:
        return False, f"length_ratio_too_high:{ratio:.2f}"

    src_nums = _extract_numeric_tokens(source_md)
    if src_nums:
        kept = sum(1 for tok in src_nums if tok in candidate_md)
        recall = kept / len(src_nums)
        if recall < _LOSSLESS_MIN_NUM_RECALL:
            return False, f"numeric_recall_too_low:{recall:.2f}"
    return True, "ok"


def _profile_has_usable_key(profile: dict[str, Any]) -> bool:
    proto = str(profile.get("protocol") or "").strip()
    if proto not in ("openai_compatible", "gemini", "anthropic"):
        return False
    req_key = bool(profile.get("requires_api_key", proto != "openai_compatible"))
    if req_key and not str(profile.get("api_key") or "").strip():
        return False
    if proto == "openai_compatible" and not str(profile.get("base_url") or "").strip():
        return False
    return bool(str(profile.get("model") or "").strip())


def resolve_inbox_format_profile(
    store: DeskStore,
    profile_id_override: str | None = None,
) -> dict[str, Any]:
    """Pick a fast LLM profile for Inbox titling/formatting without blocking on slow deep-thinking routes."""
    override_id = (profile_id_override or "").strip()
    if override_id:
        explicit = store.get_profile_by_id(override_id)
        if explicit is not None:
            prof = dict(explicit)
            if prof.get("protocol") == "pi" and str(prof.get("reasoning_effort") or "").lower() in {"high", "xhigh", "max"}:
                prof["reasoning_effort"] = "low"
            return prof

    ai_cfg = store.get_runtime_ai_config()
    routes = ai_cfg.get("task_routes") or {}
    profiles = ai_cfg.get("llm_profiles") or []
    by_id = {p["id"]: p for p in profiles if isinstance(p, dict) and p.get("id")}

    prof: dict[str, Any] | None = None
    for slot in ("overview", "annotate"):
        pid = routes.get(slot)
        if pid and pid in by_id:
            prof = dict(by_id[pid])
            break

    if prof is None:
        for cand in profiles:
            if isinstance(cand, dict) and _profile_has_usable_key(cand):
                prof = dict(cand)
                break

    if prof is None:
        prof = dict(store.resolve_llm_profile("writeback"))

    if prof.get("protocol") == "pi" and str(prof.get("reasoning_effort") or "").lower() in {"high", "xhigh", "max"}:
        prof["reasoning_effort"] = "low"
    return prof


def _parse_llm_title_and_body(raw_reply: str, *, expect_body: bool) -> tuple[str, str]:
    text = (raw_reply or "").strip()
    if not text:
        return "", ""
    # Unwrap outer markdown fence if model wrapped entire response
    if text.startswith("```") and text.endswith("```"):
        lines = text.splitlines()
        if len(lines) >= 3:
            text = "\n".join(lines[1:-1]).strip()

    if not expect_body:
        m = _TITLE_LINE_RE.search(text)
        cand = m.group(1) if m else text.splitlines()[0]
        return sanitize_generated_title(cand), ""

    sep_match = _CONTENT_SEP_RE.search(text)
    if sep_match:
        header = text[: sep_match.start()].strip()
        body = text[sep_match.end() :].strip()
        tm = _TITLE_LINE_RE.search(header)
        title_raw = tm.group(1) if tm else (header.splitlines()[0] if header else "")
        return sanitize_generated_title(title_raw), body

    # Fallback: if model started with TITLE: without separator
    lines = text.splitlines()
    tm = _TITLE_LINE_RE.match(lines[0]) if lines else None
    if tm:
        return sanitize_generated_title(tm.group(1)), "\n".join(lines[1:]).strip()
    return "", text


def _ensure_leading_h1(markdown_text: str, final_title: str) -> str:
    fm, body = _split_frontmatter_raw(markdown_text)
    if fm or not final_title or is_placeholder_title(final_title):
        return markdown_text
    if _LEADING_H1_RE.match(body.lstrip("\n")):
        return markdown_text
    return f"# {final_title}\n\n{body.lstrip()}"


async def polish_inbox_markdown(
    cfg: Settings,
    store: DeskStore,
    *,
    content: str,
    title: str | None = None,
    force_format: bool = False,
    force_title: bool = False,
    profile_id: str | None = None,
    llm_transport: httpx.AsyncBaseTransport | None = None,
    t3_ask_fn: Callable[..., Awaitable[dict[str, Any]]] | None = None,
    pi_ask_fn: Callable[..., Awaitable[dict[str, Any]]] | None = None,
    gemini_dock_ask_fn: Callable[..., Awaitable[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Generate a concise report title and losslessly format pasted Markdown into clean structure."""
    normalized_md, norm_stats = normalize_pasted_markdown(content)
    explicit_title = (title or "").strip()
    has_explicit_title = bool(explicit_title) and not is_placeholder_title(explicit_title)

    fm_title = ""
    h1_title = ""
    fm_block, body_after_fm = _split_frontmatter_raw(normalized_md)
    if fm_block:
        tm = re.search(r"^title:\s*(.+)$", fm_block, flags=re.M)
        if tm:
            fm_title = sanitize_generated_title(tm.group(1).strip().strip("\"'"))
    h1_match = _LEADING_H1_RE.match(body_after_fm.lstrip("\n"))
    if h1_match:
        h1_title = sanitize_generated_title(h1_match.group(1))

    existing_title = explicit_title if has_explicit_title else (fm_title or h1_title)
    need_title = force_title or not existing_title
    need_format = force_format or needs_format_polish(content)

    # Already clean and has a valid title (and not forced)
    if not need_title and not need_format:
        return {
            "title": existing_title,
            "markdown": normalized_md,
            "meta": {
                "mode": "unchanged",
                "norm_stats": norm_stats,
                "reason": "already_clean",
            },
        }

    is_too_long = len(normalized_md) > _MAX_LLM_FULL_FORMAT_CHARS
    want_llm_full = need_format and not is_too_long
    want_llm_title = need_title or (want_llm_full and force_title)

    profile = resolve_inbox_format_profile(store, profile_id_override=profile_id)
    model_label = f"{profile.get('protocol')}:{profile.get('model')}"
    llm_title = ""
    final_md = normalized_md
    mode = "deterministic_fallback"
    reason = "llm_skipped"

    try:
        if want_llm_full:
            sys_ins = (
                "你是投研知识库编辑，负责把粘贴的零散文稿无损整理为结构清晰的 Markdown 报告。\n"
                "必须严格遵守以下输出协议（不要用代码块包裹整个输出）：\n"
                "TITLE: <10–36字（最长不超过50字）的正式报告名>\n"
                "---CONTENT---\n"
                "<完整整理后的 Markdown 正文>\n\n"
                "命名硬规则：提炼「核心主体 + 事件/视角」，禁止口语化开场白，禁止「未命名报告/分析报告」等空泛名，适合直接用作文件名。\n"
                "排版硬规则：\n"
                "1. 100% 保留原文所有事实、数字、日期、观点、专有名词与链接，严禁删减、缩写或改写结论。\n"
                "2. 补全合理的 # / ## / ### 标题层级；列表转为标准 `- ` / `  - `；表格转为标准 GFM 管道表格；关键问答小标题可加粗；核心结语或金句可用 `> ` 引用块。\n"
                "3. 代码块原样保留，不要破坏内容。"
            )
            user_prompt = f"请按协议整理以下文稿：\n\n{normalized_md}"
            max_toks = max(4096, min(16384, int(len(normalized_md) * 1.6) + 600))
            raw_reply = await complete_llm_prompt(
                cfg,
                profile,
                system_instruction=sys_ins,
                prompt=user_prompt,
                title="AI Desk 投稿命名与排版整理",
                temperature=0.1,
                max_tokens=max_toks,
                timeout=45.0,
                transport=llm_transport,
                t3_ask_fn=t3_ask_fn,
                pi_ask_fn=pi_ask_fn,
                gemini_dock_ask_fn=gemini_dock_ask_fn,
                store=store,
            )
            parsed_title, parsed_body = _parse_llm_title_and_body(raw_reply, expect_body=True)
            if parsed_title:
                llm_title = parsed_title
            if parsed_body:
                ok, check_reason = verify_lossless_format(normalized_md, parsed_body)
                if ok:
                    final_md = parsed_body.strip() + "\n"
                    mode = "llm_full"
                    reason = "ok"
                else:
                    final_md = normalized_md
                    mode = "deterministic_fallback"
                    reason = f"lossless_gate_failed:{check_reason}"
            else:
                final_md = normalized_md
                mode = "deterministic_fallback"
                reason = "llm_empty_body"
        elif want_llm_title:
            head = normalized_md[:_TITLE_SAMPLE_HEAD]
            tail = normalized_md[-_TITLE_SAMPLE_TAIL:] if len(normalized_md) > _TITLE_SAMPLE_HEAD else ""
            sample = f"{head}\n\n……（中略）……\n\n{tail}" if tail else head
            sys_ins = (
                "你是投研知识库编辑。请根据文稿内容拟定一个合适的正式报告名称。\n"
                "只输出一行：TITLE: <标题>\n"
                "要求：10–36 字（最长不超过 50 字），提炼「核心主体 + 事件/视角」，禁止口语化开场白，禁止「未命名报告/分析报告」等空泛名，适合作为文件名。"
            )
            raw_reply = await complete_llm_prompt(
                cfg,
                profile,
                system_instruction=sys_ins,
                prompt=sample,
                title="AI Desk 投稿自动命名",
                temperature=0.1,
                max_tokens=128,
                timeout=20.0,
                transport=llm_transport,
                t3_ask_fn=t3_ask_fn,
                pi_ask_fn=pi_ask_fn,
                gemini_dock_ask_fn=gemini_dock_ask_fn,
                store=store,
            )
            parsed_title, _ = _parse_llm_title_and_body(raw_reply, expect_body=False)
            if parsed_title:
                llm_title = parsed_title
            mode = "title_only"
            reason = "too_long_for_full_llm" if is_too_long else "already_structured"
    except Exception as exc:
        final_md = normalized_md
        mode = "deterministic_fallback"
        reason = f"llm_error:{type(exc).__name__}"

    if has_explicit_title and not force_title:
        resolved_title = explicit_title
    elif llm_title:
        resolved_title = llm_title
    elif existing_title and not force_title:
        resolved_title = existing_title
    else:
        resolved_title = infer_title_heuristic(final_md)

    if not resolved_title:
        resolved_title = "未命名报告"

    final_md = _ensure_leading_h1(final_md, resolved_title)
    return {
        "title": resolved_title,
        "markdown": final_md,
        "meta": {
            "mode": mode,
            "reason": reason,
            "model": model_label,
            "norm_stats": norm_stats,
        },
    }
