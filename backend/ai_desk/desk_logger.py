"""Pure-stdlib structured JSONL observability logger for AI Desk (aligned with invest-shared run_logger)."""

from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Mapping

try:
    import fcntl  # type: ignore[attr-defined]
except ImportError:  # pragma: no cover - non-POSIX fallback
    fcntl = None  # type: ignore[assignment]

ENV_RUN_ID = "INVEST_RUN_ID"
ENV_LOG_FILE = "INVEST_LOG_FILE"
ENV_RUNS_INDEX = "INVEST_RUNS_INDEX"

DEFAULT_RETENTION_DAYS = 30
_STEP_KEY_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_REL_SINCE_RE = re.compile(r"^(\d+)([dhm])$", re.IGNORECASE)
_ROTATED_NAME_RE = re.compile(r"^ai_desk\.(\d{4}-\d{2}-\d{2})\.jsonl$")
_LEVEL_RANK = {"DEBUG": 10, "INFO": 20, "WARN": 30, "WARNING": 30, "ERROR": 40}

_SERVICE_LOG_LOCK = threading.Lock()


def _ts_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def _normalize_level(level: str) -> str:
    eff = str(level or "INFO").upper()
    if eff == "WARNING":
        return "WARN"
    return eff if eff in _LEVEL_RANK else "INFO"


def safe_step_key(step_key: str) -> str:
    clean = str(step_key or "").strip()
    if not clean or clean in (".", "..") or not _STEP_KEY_RE.fullmatch(clean):
        raise ValueError(f"非法 step_key：{step_key!r}")
    return clean


def run_events_path(work_dir: Path) -> Path:
    return Path(work_dir) / "events.jsonl"


def step_log_path(work_dir: Path, step_key: str) -> Path:
    return Path(work_dir) / "steps" / f"{safe_step_key(step_key)}.log"


def service_log_path(data_dir: Path) -> Path:
    return Path(data_dir) / "logs" / "ai_desk.jsonl"


def runs_index_path(data_dir: Path) -> Path:
    return Path(data_dir) / "logs" / "runs_index.jsonl"


def child_trace_env(
    run_id: str,
    events_path: Path,
    index_path: Path,
    base_env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    env = dict(base_env if base_env is not None else os.environ)
    if run_id:
        env[ENV_RUN_ID] = str(run_id)
    env[ENV_LOG_FILE] = str(Path(events_path).expanduser().resolve())
    env[ENV_RUNS_INDEX] = str(Path(index_path).expanduser().resolve())
    return env


def _append_jsonl_locked(path: Path, record: dict[str, Any]) -> bool:
    line = json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
    data = line.encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "ab") as fh:
        if fcntl is not None:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            except OSError:
                pass
        try:
            fh.write(data)
            fh.flush()
        finally:
            if fcntl is not None:
                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
    return True


def _prune_old_service_logs(logs_dir: Path, retention_days: int = DEFAULT_RETENTION_DAYS) -> None:
    if retention_days <= 0 or not logs_dir.is_dir():
        return
    cutoff_date = (datetime.now().astimezone() - timedelta(days=retention_days)).date()
    for fp in logs_dir.iterdir():
        if not fp.is_file():
            continue
        m = _ROTATED_NAME_RE.match(fp.name)
        if not m:
            continue
        try:
            fdate = datetime.strptime(m.group(1), "%Y-%m-%d").date()
        except ValueError:
            continue
        if fdate < cutoff_date:
            try:
                fp.unlink()
            except OSError:
                pass


def _rotate_service_log_if_needed(path: Path, retention_days: int = DEFAULT_RETENTION_DAYS) -> None:
    if not path.is_file():
        return
    try:
        st = path.stat()
    except OSError:
        return
    if st.st_size <= 0:
        return
    file_date = datetime.fromtimestamp(st.st_mtime).astimezone().date()
    today = datetime.now().astimezone().date()
    if file_date >= today:
        return
    rotated = path.parent / f"ai_desk.{file_date.isoformat()}.jsonl"
    try:
        if rotated.exists():
            # Avoid overwriting existing rotated archive for the same day
            with open(path, "rb") as src, open(rotated, "ab") as dst:
                dst.write(src.read())
                dst.flush()
            path.unlink()
        else:
            os.replace(path, rotated)
    except OSError:
        return
    _prune_old_service_logs(path.parent, retention_days=retention_days)


def _append_rotating_service_jsonl(
    data_dir: Path,
    record: dict[str, Any],
    *,
    retention_days: int = DEFAULT_RETENTION_DAYS,
) -> bool:
    path = service_log_path(data_dir)
    try:
        with _SERVICE_LOG_LOCK:
            path.parent.mkdir(parents=True, exist_ok=True)
            _rotate_service_log_if_needed(path, retention_days=retention_days)
            return _append_jsonl_locked(path, record)
    except OSError:
        return False


def _build_record(
    *,
    run_id: str,
    layer: str,
    component: str,
    event: str,
    level: str = "INFO",
    status: str = "ok",
    reason_code: str = "",
    duration_ms: float | None = None,
    span_id: str = "",
    parent_span: str = "",
    symbol: str = "",
    period: str = "",
    metrics: Mapping[str, Any] | None = None,
    detail: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "ts": _ts_iso(),
        "run_id": str(run_id or ""),
        "span_id": str(span_id or ""),
        "parent_span": str(parent_span or ""),
        "layer": str(layer or ""),
        "component": str(component or ""),
        "event": str(event or ""),
        "level": _normalize_level(level),
        "symbol": str(symbol or ""),
        "period": str(period or ""),
        "status": str(status or "ok"),
        "reason_code": str(reason_code or ""),
        "duration_ms": round(float(duration_ms), 2) if duration_ms is not None else None,
        "metrics": dict(metrics) if metrics else {},
        "detail": dict(detail) if detail else {},
    }


def emit_service_event(
    data_dir: Path,
    *,
    component: str,
    event: str,
    level: str = "INFO",
    status: str = "ok",
    reason_code: str = "",
    duration_ms: float | None = None,
    request_id: str = "",
    metrics: Mapping[str, Any] | None = None,
    detail: Mapping[str, Any] | None = None,
    retention_days: int = DEFAULT_RETENTION_DAYS,
) -> dict[str, Any]:
    det = dict(detail) if detail else {}
    if request_id:
        det.setdefault("request_id", str(request_id))
    rec = _build_record(
        run_id=str(request_id or ""),
        layer="service",
        component=component,
        event=event,
        level=level,
        status=status,
        reason_code=reason_code,
        duration_ms=duration_ms,
        metrics=metrics,
        detail=det,
    )
    _append_rotating_service_jsonl(data_dir, rec, retention_days=retention_days)
    return rec


def emit_run_event(
    events_path: Path,
    *,
    run_id: str,
    layer: str,
    component: str,
    event: str,
    level: str = "INFO",
    status: str = "ok",
    reason_code: str = "",
    duration_ms: float | None = None,
    span_id: str = "",
    parent_span: str = "",
    symbol: str = "",
    period: str = "",
    metrics: Mapping[str, Any] | None = None,
    detail: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    rec = _build_record(
        run_id=run_id,
        layer=layer,
        component=component,
        event=event,
        level=level,
        status=status,
        reason_code=reason_code,
        duration_ms=duration_ms,
        span_id=span_id,
        parent_span=parent_span,
        symbol=symbol,
        period=period,
        metrics=metrics,
        detail=detail,
    )
    try:
        _append_jsonl_locked(Path(events_path), rec)
    except OSError:
        pass
    return rec


def append_step_log(work_dir: Path, step_key: str, text: str) -> None:
    if not text:
        return
    try:
        fp = step_log_path(work_dir, step_key)
        fp.parent.mkdir(parents=True, exist_ok=True)
        payload = text if text.endswith("\n") else (text + "\n")
        data = payload.encode("utf-8", errors="replace")
        with open(fp, "ab") as fh:
            if fcntl is not None:
                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
                except OSError:
                    pass
            try:
                fh.write(data)
                fh.flush()
            finally:
                if fcntl is not None:
                    try:
                        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                    except OSError:
                        pass
    except (OSError, ValueError):
        pass


def list_step_logs(work_dir: Path) -> list[dict[str, Any]]:
    steps_dir = Path(work_dir) / "steps"
    if not steps_dir.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for fp in sorted(steps_dir.glob("*.log")):
        if not fp.is_file():
            continue
        try:
            items.append({"step_key": fp.stem, "size_bytes": fp.stat().st_size})
        except OSError:
            continue
    return items


def read_step_log(
    work_dir: Path,
    step_key: str,
    *,
    tail_lines: int = 400,
    max_bytes: int = 131072,
) -> dict[str, Any]:
    key = safe_step_key(step_key)
    fp = step_log_path(work_dir, key)
    if not fp.is_file():
        return {
            "exists": False,
            "step_key": key,
            "path": str(fp),
            "size_bytes": 0,
            "truncated": False,
            "line_count": 0,
            "content": "",
        }
    size_bytes = fp.stat().st_size
    byte_cap = max(1024, int(max_bytes))
    line_cap = max(1, int(tail_lines))
    truncated = False
    with open(fp, "rb") as fh:
        if size_bytes > byte_cap:
            truncated = True
            fh.seek(size_bytes - byte_cap)
            raw = fh.read()
            # Drop potentially partial first UTF-8 line
            nl = raw.find(b"\n")
            if nl >= 0:
                raw = raw[nl + 1 :]
        else:
            raw = fh.read()
    text = raw.decode("utf-8", errors="replace")
    lines = text.splitlines()
    if len(lines) > line_cap:
        truncated = True
        lines = lines[-line_cap:]
    return {
        "exists": True,
        "step_key": key,
        "path": str(fp),
        "size_bytes": size_bytes,
        "truncated": truncated,
        "line_count": len(lines),
        "content": "\n".join(lines),
    }


def _iter_jsonl_records(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    records: list[dict[str, Any]] = []
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                raw = line.strip()
                if not raw:
                    continue
                try:
                    obj = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if isinstance(obj, dict):
                    records.append(obj)
    except OSError:
        return []
    return records


def summarize_events_file(events_path: Path) -> dict[str, Any]:
    records = _iter_jsonl_records(Path(events_path))
    warn_count = 0
    error_count = 0
    reason_codes: set[str] = set()
    by_layer: dict[str, int] = {}
    by_level: dict[str, int] = {}
    for rec in records:
        lvl = _normalize_level(str(rec.get("level") or "INFO"))
        by_level[lvl] = by_level.get(lvl, 0) + 1
        if lvl == "WARN":
            warn_count += 1
        elif lvl == "ERROR":
            error_count += 1
        lyr = str(rec.get("layer") or "unknown")
        by_layer[lyr] = by_layer.get(lyr, 0) + 1
        rc = str(rec.get("reason_code") or "").strip()
        if rc:
            reason_codes.add(rc)
    return {
        "total_events": len(records),
        "warn_count": warn_count,
        "error_count": error_count,
        "reason_codes": sorted(reason_codes),
        "by_layer": by_layer,
        "by_level": by_level,
    }


def append_runs_index(
    data_dir: Path,
    *,
    run_id: str,
    symbol: str,
    period: str,
    engine: str,
    status: str,
    duration_ms: float | None,
    events_path: Path,
    archive_dir: str = "",
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    summary = summarize_events_file(Path(events_path))
    rec: dict[str, Any] = {
        "ts": _ts_iso(),
        "run_id": str(run_id),
        "symbol": str(symbol or ""),
        "period": str(period or ""),
        "engine": str(engine or ""),
        "status": str(status or ""),
        "duration_ms": round(float(duration_ms), 2) if duration_ms is not None else None,
        "warn_count": int(summary["warn_count"]),
        "error_count": int(summary["error_count"]),
        "reason_codes": list(summary["reason_codes"]),
        "log_file": str(Path(events_path)),
        "archive_dir": str(archive_dir or ""),
    }
    if extra:
        rec["extra"] = dict(extra)
    try:
        _append_jsonl_locked(runs_index_path(data_dir), rec)
    except OSError:
        pass
    return rec


def _level_matches(rec_level: str, min_level: str) -> bool:
    if not min_level:
        return True
    want = _normalize_level(min_level)
    got = _normalize_level(rec_level)
    return _LEVEL_RANK.get(got, 20) >= _LEVEL_RANK.get(want, 20)


def read_run_events(
    events_path: Path,
    *,
    level: str = "",
    layer: str = "",
    limit: int = 500,
) -> dict[str, Any]:
    ep = Path(events_path)
    if not ep.is_file():
        return {
            "exists": False,
            "path": str(ep),
            "total_events": 0,
            "filtered_count": 0,
            "summary": {
                "total_events": 0,
                "warn_count": 0,
                "error_count": 0,
                "reason_codes": [],
                "by_layer": {},
                "by_level": {},
            },
            "events": [],
        }
    all_recs = _iter_jsonl_records(ep)
    warn_count = 0
    error_count = 0
    reason_codes: set[str] = set()
    by_layer: dict[str, int] = {}
    by_level: dict[str, int] = {}
    for rec in all_recs:
        lvl = _normalize_level(str(rec.get("level") or "INFO"))
        by_level[lvl] = by_level.get(lvl, 0) + 1
        if lvl == "WARN":
            warn_count += 1
        elif lvl == "ERROR":
            error_count += 1
        lyr = str(rec.get("layer") or "unknown")
        by_layer[lyr] = by_layer.get(lyr, 0) + 1
        rc = str(rec.get("reason_code") or "").strip()
        if rc:
            reason_codes.add(rc)

    clean_layer = str(layer or "").strip().lower()
    clean_level = str(level or "").strip()
    filtered = [
        rec
        for rec in all_recs
        if _level_matches(str(rec.get("level") or "INFO"), clean_level)
        and (not clean_layer or str(rec.get("layer") or "").strip().lower() == clean_layer)
    ]
    cap = max(1, int(limit))
    if len(filtered) > cap:
        filtered = filtered[-cap:]
    return {
        "exists": True,
        "path": str(ep),
        "total_events": len(all_recs),
        "filtered_count": len(filtered),
        "summary": {
            "total_events": len(all_recs),
            "warn_count": warn_count,
            "error_count": error_count,
            "reason_codes": sorted(reason_codes),
            "by_layer": by_layer,
            "by_level": by_level,
        },
        "events": filtered,
    }


def parse_since_cutoff(since: str) -> datetime | None:
    raw = str(since or "").strip()
    if not raw:
        return None
    m = _REL_SINCE_RE.fullmatch(raw)
    now = datetime.now().astimezone()
    if m:
        val = int(m.group(1))
        unit = m.group(2).lower()
        if unit == "d":
            return now - timedelta(days=val)
        if unit == "h":
            return now - timedelta(hours=val)
        if unit == "m":
            return now - timedelta(minutes=val)
    try:
        iso_txt = raw.replace("Z", "+00:00")
        dt = datetime.fromisoformat(iso_txt)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=now.tzinfo)
        return dt
    except ValueError:
        return None


def _parse_ts(raw_ts: str) -> datetime | None:
    txt = str(raw_ts or "").strip()
    if not txt:
        return None
    try:
        dt = datetime.fromisoformat(txt.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.now().astimezone().tzinfo)
        return dt
    except ValueError:
        return None


def query_recent_logs(
    data_dir: Path,
    *,
    source: str = "service",
    level: str = "",
    reason_code: str = "",
    since: str = "",
    limit: int = 100,
) -> dict[str, Any]:
    src = "runs" if str(source or "").strip().lower() == "runs" else "service"
    cutoff = parse_since_cutoff(since)
    clean_level = str(level or "").strip()
    clean_rc = str(reason_code or "").strip().upper()
    cap = max(1, int(limit))
    logs_dir = Path(data_dir) / "logs"

    if src == "runs":
        idx_path = runs_index_path(data_dir)
        records = _iter_jsonl_records(idx_path)
        matched: list[dict[str, Any]] = []
        for rec in records:
            if cutoff is not None:
                dt = _parse_ts(str(rec.get("ts") or ""))
                if dt is not None and dt < cutoff:
                    continue
            rcs = [str(x).upper() for x in (rec.get("reason_codes") or [])]
            if clean_rc and clean_rc not in rcs:
                continue
            if clean_level:
                want = _normalize_level(clean_level)
                err_n = int(rec.get("error_count") or 0)
                warn_n = int(rec.get("warn_count") or 0)
                st = str(rec.get("status") or "").lower()
                if want == "ERROR":
                    if not (err_n > 0 or st in ("error", "interrupted")):
                        continue
                elif want == "WARN":
                    if not (err_n > 0 or warn_n > 0 or st in ("error", "interrupted", "cancelled")):
                        continue
            matched.append(rec)
        if len(matched) > cap:
            matched = matched[-cap:]
        return {
            "source": "runs",
            "count": len(matched),
            "since": since,
            "level": clean_level,
            "reason_code": clean_rc,
            "items": matched,
        }

    # source == "service"
    candidate_files: list[Path] = []
    if logs_dir.is_dir():
        rotated: list[tuple[str, Path]] = []
        for fp in logs_dir.iterdir():
            if not fp.is_file():
                continue
            m = _ROTATED_NAME_RE.match(fp.name)
            if not m:
                continue
            day_str = m.group(1)
            if cutoff is not None:
                try:
                    fdate = datetime.strptime(day_str, "%Y-%m-%d").date()
                    if fdate < cutoff.date():
                        continue
                except ValueError:
                    continue
            rotated.append((day_str, fp))
        rotated.sort(key=lambda item: item[0])
        candidate_files.extend(fp for _, fp in rotated)
    active = service_log_path(data_dir)
    if active.is_file():
        candidate_files.append(active)

    matched_srv: list[dict[str, Any]] = []
    for fp in candidate_files:
        for rec in _iter_jsonl_records(fp):
            if cutoff is not None:
                dt = _parse_ts(str(rec.get("ts") or ""))
                if dt is not None and dt < cutoff:
                    continue
            if clean_rc and str(rec.get("reason_code") or "").strip().upper() != clean_rc:
                continue
            if not _level_matches(str(rec.get("level") or "INFO"), clean_level):
                continue
            matched_srv.append(rec)
    if len(matched_srv) > cap:
        matched_srv = matched_srv[-cap:]
    return {
        "source": "service",
        "count": len(matched_srv),
        "since": since,
        "level": clean_level,
        "reason_code": clean_rc,
        "items": matched_srv,
    }


def make_request_id() -> str:
    return f"req_{uuid.uuid4().hex[:10]}"


def new_span_id() -> str:
    return f"s_{uuid.uuid4().hex[:8]}"


class MonotonicTimer:
    def __init__(self) -> None:
        self._t0 = time.monotonic()

    def elapsed_ms(self) -> float:
        return (time.monotonic() - self._t0) * 1000.0
