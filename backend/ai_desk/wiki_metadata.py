"""Progressive OKF v0.3 metadata semantics (description, generated/verified, stale_after).

Single source of truth for parsing, trust-tier calculation, freshness checks, and
surgical YAML frontmatter patching that never re-serializes unrelated keys such as
single-line `sources: [...]` arrays.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timezone
from typing import Any

import yaml

_FRONTMATTER_BLOCK_RE = re.compile(r"^---\s*\n(.*?)\n---(\s*(?:\n|$))", re.DOTALL)
_DATE_ONLY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATETIME_WITH_TZ_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}[Tt ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:[Zz]|[+-]\d{2}:\d{2})$"
)


def utc_now_rfc3339() -> str:
    """Return current UTC timestamp formatted as RFC 3339 (`YYYY-MM-DDTHH:MM:SSZ`)."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def is_human_actor(actor: Any) -> bool:
    """Return True only for OKF §7 `human:<non-empty-id>` actors."""
    s = str(actor or "").strip()
    return s.startswith("human:") and len(s) > len("human:")


def parse_okf_timestamp(raw: Any) -> datetime | None:
    """Parse RFC 3339 date-time (with explicit tz) or date-only (UTC midnight).

    Naive timestamps without timezone offset return None per OKF v0.3 §5.
    """
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, datetime):
        if raw.tzinfo is None:
            return None
        return raw.astimezone(timezone.utc)
    if isinstance(raw, date):
        return datetime(raw.year, raw.month, raw.day, tzinfo=timezone.utc)
    if not isinstance(raw, str):
        return None

    s = raw.strip()
    if len(s) >= 2 and ((s[0] == '"' and s[-1] == '"') or (s[0] == "'" and s[-1] == "'")):
        s = s[1:-1].strip()
    if not s:
        return None

    if _DATE_ONLY_RE.match(s):
        try:
            d = date.fromisoformat(s)
        except ValueError:
            return None
        return datetime(d.year, d.month, d.day, tzinfo=timezone.utc)

    if _DATETIME_WITH_TZ_RE.match(s):
        norm = s[:-1] + "+00:00" if s.endswith(("Z", "z")) else s
        try:
            dt = datetime.fromisoformat(norm)
        except ValueError:
            return None
        if dt.tzinfo is None:
            return None
        return dt.astimezone(timezone.utc)

    return None


def _normalize_timestamp_str(raw: Any) -> str:
    if raw is None or isinstance(raw, bool):
        return ""
    if isinstance(raw, datetime):
        if raw.tzinfo is None:
            return raw.isoformat()
        return raw.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if isinstance(raw, date):
        return raw.isoformat()
    return str(raw).strip().strip("\"'")


def _normalize_generated(raw: Any) -> dict[str, str] | None:
    if not isinstance(raw, dict):
        return None
    by = str(raw.get("by") or "").strip()
    if not by:
        return None
    at_raw = _normalize_timestamp_str(raw.get("at"))
    out: dict[str, str] = {"by": by}
    if at_raw:
        out["at"] = at_raw
    return out


def _normalize_verified_raw_list(raw: Any) -> list[dict[str, str]]:
    if raw is None or raw == "":
        return []
    if isinstance(raw, dict):
        items: list[Any] = [raw]
    elif isinstance(raw, list):
        items = raw
    else:
        return []

    out: list[dict[str, str]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        by = str(item.get("by") or "").strip()
        at_raw = _normalize_timestamp_str(item.get("at"))
        if not by or not at_raw:
            continue
        if parse_okf_timestamp(at_raw) is None:
            continue
        out.append({"by": by, "at": at_raw})
    return out


def compute_trust_tier(
    generated: dict[str, str] | None,
    verified: list[dict[str, Any]] | dict[str, Any] | None,
) -> dict[str, Any]:
    """Compute OKF v0.3 §5.3 trust tier strictly from current verification events."""
    gen_norm = _normalize_generated(generated)
    gen_dt = parse_okf_timestamp(gen_norm.get("at")) if gen_norm and gen_norm.get("at") else None
    ver_items = _normalize_verified_raw_list(verified)

    enriched: list[dict[str, Any]] = []
    latest_dt: datetime | None = None
    latest_by = ""
    latest_at = ""
    has_current_human = False
    has_current_any = False

    for ev in ver_items:
        ev_dt = parse_okf_timestamp(ev["at"])
        if ev_dt is None:
            continue
        is_human = is_human_actor(ev["by"])
        is_current = (gen_dt is None) or (ev_dt >= gen_dt)
        if is_current:
            has_current_any = True
            if is_human:
                has_current_human = True
        if latest_dt is None or ev_dt >= latest_dt:
            latest_dt = ev_dt
            latest_by = ev["by"]
            latest_at = ev["at"]
        enriched.append(
            {
                "by": ev["by"],
                "at": ev["at"],
                "is_human": is_human,
                "is_current": is_current,
            }
        )

    if has_current_human:
        trust_tier = "human-reviewed"
    elif has_current_any:
        trust_tier = "machine-confirmed"
    else:
        trust_tier = "unverified"

    has_trust_metadata = bool(gen_norm or enriched)
    verified_stale_after_edit = bool(enriched) and trust_tier == "unverified"
    return {
        "trust_tier": trust_tier,
        "has_trust_metadata": has_trust_metadata,
        "verified_stale_after_edit": verified_stale_after_edit,
        "latest_verified_by": latest_by,
        "latest_verified_at": latest_at,
        "verified": enriched,
    }


def compute_freshness(
    stale_after_raw: Any,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Evaluate OKF v0.3 §5.5 freshness dynamically against `now`.

    Unparseable non-empty values return `stale_state="malformed"` and `is_stale=True`.
    """
    if stale_after_raw is None or stale_after_raw == "" or stale_after_raw == []:
        return {
            "stale_after": "",
            "stale_state": "unset",
            "is_stale": False,
            "days_until_stale": None,
        }
    raw_str = _normalize_timestamp_str(stale_after_raw)
    if not raw_str:
        return {
            "stale_after": "",
            "stale_state": "unset",
            "is_stale": False,
            "days_until_stale": None,
        }

    stale_dt = parse_okf_timestamp(stale_after_raw)
    if stale_dt is None:
        return {
            "stale_after": raw_str,
            "stale_state": "malformed",
            "is_stale": True,
            "days_until_stale": None,
        }

    now_dt = now or datetime.now(timezone.utc)
    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=timezone.utc)
    else:
        now_dt = now_dt.astimezone(timezone.utc)

    is_stale = now_dt >= stale_dt
    days_until_stale = int((stale_dt - now_dt).total_seconds() // 86400)
    return {
        "stale_after": raw_str,
        "stale_state": "stale" if is_stale else "fresh",
        "is_stale": is_stale,
        "days_until_stale": days_until_stale,
    }


def extract_okf_metadata(
    frontmatter: dict[str, Any] | None,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Extract normalized OKF progressive metadata fields from parsed frontmatter."""
    fm = frontmatter if isinstance(frontmatter, dict) else {}
    raw_desc = fm.get("description")
    description = str(raw_desc).strip() if isinstance(raw_desc, str) else ""
    generated = _normalize_generated(fm.get("generated"))
    trust = compute_trust_tier(generated, fm.get("verified"))
    fresh = compute_freshness(fm.get("stale_after"), now=now)
    return {
        "description": description,
        "generated": generated,
        **trust,
        **fresh,
    }


def _yaml_quote_always(val: str) -> str:
    return json.dumps(str(val or "").replace("\n", " ").strip(), ensure_ascii=False)


def _yaml_scalar(val: str) -> str:
    s = str(val or "").replace("\n", " ").strip()
    if not s:
        return '""'
    if any(ch in s for ch in (":", "#", "[", "]", "{", "}", ",", "'", '"', "|", ">", "&", "*", "!", "%", "@", "`")):
        return json.dumps(s, ensure_ascii=False)
    if s.lower() in ("true", "false", "null", "yes", "no", "on", "off") or re.match(r"^-?\d+(\.\d+)?$", s):
        return json.dumps(s, ensure_ascii=False)
    return s


def _render_generated_line(generated: dict[str, str]) -> str:
    by = str(generated.get("by") or "").strip()
    at = str(generated.get("at") or "").strip() or utc_now_rfc3339()
    if parse_okf_timestamp(at) is None:
        raise ValueError(f"非法的 generated.at 时间戳：{at}")
    if ":" in by or " " in by or '"' in by:
        by_str = _yaml_quote_always(by)
    else:
        by_str = _yaml_scalar(by)
    return f"generated: {{ by: {by_str}, at: {_yaml_quote_always(at)} }}"


def _render_verified_lines(events: list[dict[str, str]]) -> list[str]:
    if not events:
        return []
    lines = ["verified:"]
    for ev in events:
        lines.append(
            f"  - {{ by: {_yaml_quote_always(ev['by'])}, at: {_yaml_quote_always(ev['at'])} }}"
        )
    return lines


def _replace_or_append_yaml_key(
    fm_lines: list[str],
    key: str,
    new_lines: list[str] | None,
) -> list[str]:
    """Replace `key:` (plus any indented continuation lines) in place, or append if absent.

    Passing `new_lines=None` deletes the key block if present.
    """
    key_re = re.compile(rf"^{re.escape(key)}:(?:\s.*|$)")
    out: list[str] = []
    i = 0
    replaced = False
    while i < len(fm_lines):
        line = fm_lines[i]
        if key_re.match(line):
            j = i + 1
            while j < len(fm_lines) and (fm_lines[j].startswith((" ", "\t")) or not fm_lines[j].strip()):
                # Stop skipping blank lines if the next non-blank line is unindented
                if not fm_lines[j].strip():
                    k = j
                    while k < len(fm_lines) and not fm_lines[k].strip():
                        k += 1
                    if k >= len(fm_lines) or not fm_lines[k].startswith((" ", "\t")):
                        break
                    j = k
                    continue
                j += 1
            if not replaced and new_lines:
                out.extend(new_lines)
            replaced = True
            i = j
            continue
        out.append(line)
        i += 1
    if not replaced and new_lines:
        out.extend(new_lines)
    return out


def _read_existing_verified(fm_text: str) -> list[dict[str, str]]:
    try:
        parsed = yaml.safe_load(fm_text)
    except yaml.YAMLError:
        return []
    if not isinstance(parsed, dict):
        return []
    return _normalize_verified_raw_list(parsed.get("verified"))


def patch_frontmatter_metadata(
    raw_text: str,
    *,
    description: str | None = None,
    generated: dict[str, str] | None = None,
    add_verified: dict[str, str] | None = None,
    stale_after: str | None = None,
    clear_stale_after: bool = False,
    default_title: str = "",
    default_type: str = "note",
) -> str:
    """Surgically update OKF metadata keys without re-serializing unrelated YAML lines."""
    if stale_after is not None:
        cleaned_stale = stale_after.strip()
        if cleaned_stale and parse_okf_timestamp(cleaned_stale) is None:
            raise ValueError(
                f"非法的 stale_after 时间戳：{cleaned_stale}（仅接受 YYYY-MM-DD 或带时区的 RFC 3339）"
            )
    else:
        cleaned_stale = None

    if add_verified is not None:
        v_by = str(add_verified.get("by") or "").strip()
        v_at = str(add_verified.get("at") or "").strip() or utc_now_rfc3339()
        if not v_by:
            raise ValueError("verified.by 不能为空")
        if parse_okf_timestamp(v_at) is None:
            raise ValueError(f"非法的 verified.at 时间戳：{v_at}")
        eff_add_verified: dict[str, str] | None = {"by": v_by, "at": v_at}
    else:
        eff_add_verified = None

    gen_line: str | None = _render_generated_line(generated) if generated is not None else None

    has_bom = (raw_text or "").startswith("\ufeff")
    text = (raw_text or "").lstrip("\ufeff")
    m = _FRONTMATTER_BLOCK_RE.match(text)
    if m:
        fm_text = m.group(1)
        closing_sep = m.group(2)
        body = text[m.end() :]
        fm_lines = fm_text.split("\n")
    else:
        today_iso = date.today().isoformat()
        fm_lines = [
            f"title: {_yaml_scalar(default_title or 'Untitled')}",
            f"type: {_yaml_scalar(default_type or 'note')}",
            f"updated: {today_iso}",
        ]
        fm_text = "\n".join(fm_lines)
        closing_sep = "\n"
        body = text

    if description is not None:
        desc_clean = description.replace("\n", " ").strip()
        fm_lines = _replace_or_append_yaml_key(
            fm_lines,
            "description",
            [f"description: {_yaml_scalar(desc_clean)}"] if desc_clean else None,
        )

    if gen_line is not None:
        fm_lines = _replace_or_append_yaml_key(fm_lines, "generated", [gen_line])

    if eff_add_verified is not None:
        existing = _read_existing_verified(fm_text)
        seen = {(ev["by"], ev["at"]) for ev in existing}
        if (eff_add_verified["by"], eff_add_verified["at"]) not in seen:
            existing.append(eff_add_verified)
        fm_lines = _replace_or_append_yaml_key(
            fm_lines,
            "verified",
            _render_verified_lines(existing),
        )

    if clear_stale_after or cleaned_stale == "":
        fm_lines = _replace_or_append_yaml_key(fm_lines, "stale_after", None)
    elif cleaned_stale is not None:
        fm_lines = _replace_or_append_yaml_key(
            fm_lines,
            "stale_after",
            [f"stale_after: {_yaml_quote_always(cleaned_stale)}"],
        )

    new_fm = "\n".join(fm_lines)
    prefix = "\ufeff" if has_bom else ""
    return f"{prefix}---\n{new_fm}\n---{closing_sep}{body}"


def format_okf_prompt_annotation(meta: dict[str, Any] | None) -> str:
    """Format objective freshness and machine-attestation signals for LLM RAG prompts."""
    if not isinstance(meta, dict):
        return ""
    parts: list[str] = []
    stale_state = str(meta.get("stale_state") or "unset")
    stale_after = str(meta.get("stale_after") or "").strip()
    if stale_state == "malformed":
        parts.append(f"⏰ 到期日期异常（{stale_after}），时效未确认")
    elif stale_state == "stale":
        date_part = stale_after[:10] if stale_after else "未知日期"
        parts.append(f"⏰ 已于 {date_part} 到期（结论可能过时）")

    if meta.get("trust_tier") == "machine-confirmed":
        parts.append("⚙ 经程序门禁自动核验")
    elif meta.get("trust_tier") == "human-reviewed":
        v_at = str(meta.get("latest_verified_at") or "").strip()[:10]
        parts.append(f"✓ 已核（{v_at}）" if v_at else "✓ 已核")

    if not parts:
        return ""
    return "[" + "；".join(parts) + "]"

