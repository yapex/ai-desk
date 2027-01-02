"""Native Pi Fast-Path engine, dual-quota ChannelRouter with circuit breaker,
Risk-First Gate evaluator, and quota-pool telemetry aggregator.

Decouples upper-layer invest-skills contracts (`compile_dossier -> hydrate_report
-> Risk-First Gate -> waiting_human -> lint_report`) from underlying LLM/quota
channels (`pi_oauth`, `magpie`, `geminidock_web`, `developer_credits_api`).
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable

from .config import Settings
from .db import DeskStore, utc_now_iso

FASTPATH_NO_TOOLS_SYSTEM_PROMPT = (
    "你是 AI Desk 原生快路径投研分析引擎（无联网、无外部工具单轮判断模式）。严格遵守：\n"
    "1. 仅引用任务书内嵌的一手证据编号 `[1]`..`[n]`，严禁凭空编造或写入 `[W1]`/`[W*]` 外部联网引用编号。\n"
    "2. 直接按任务书末尾的 `<!-- BLOCK: ... -->` 模板一次性输出完整判断内容；"
    "不要输出 `<!-- BLOCK: need_evidence -->` 块（除非核心三表数据完全缺失）。\n"
    "3. 严禁输出 BUY/SELL/买入/卖出/持有 等买卖指令，所有数字必须回源到任务书内嵌的预计算表或原文摘录。"
)

_RATE_LIMIT_RE = re.compile(
    r"(?:http\s*429|\b429\b|rate[_\s-]*limit|too\s+many\s+requests|resource_exhausted|quota\s+exceeded|quota\s+exhausted)",
    re.IGNORECASE,
)
_QUOTA_EXHAUSTED_RE = re.compile(
    r"(?:quota\s+exceeded|quota\s+exhausted|resource_exhausted|insufficient_quota|token\s+expired|credit\s+balance\s+is\s+too\s+low)",
    re.IGNORECASE,
)


def is_rate_limit_error(text: str) -> bool:
    return bool(_RATE_LIMIT_RE.search(text or ""))


def is_quota_exhausted_error(text: str) -> bool:
    return bool(_QUOTA_EXHAUSTED_RE.search(text or ""))


def classify_quota_pool(engine: str, provider: str) -> str:
    eng = (engine or "").strip().lower()
    prov = (provider or "").strip().lower()
    if eng == "geminidock" or prov in ("gemini_dock", "geminidock"):
        return "geminidock_web"
    if prov == "magpie":
        return "magpie"
    if prov in ("google", "gemini", "gemini_api"):
        return "developer_credits_api"
    return "pi_oauth"


@dataclass
class BreakerState:
    consecutive_failures: int = 0
    opened_at: float | None = None
    last_reason: str = ""
    half_open_probing: bool = False

    def status(self, cooldown_sec: float, now: float | None = None) -> tuple[str, int]:
        ts = time.monotonic() if now is None else now
        if self.opened_at is None:
            return "closed", 0
        elapsed = ts - self.opened_at
        if elapsed < cooldown_sec:
            return "open", max(1, int(cooldown_sec - elapsed))
        return "half_open", 0


class ChannelRouter:
    """Dual-quota policy router with ordered fallback_chain, circuit breakers,
    and hard concurrency convergence (`batch_budget=1`) when landing on GeminiDock."""

    def __init__(self) -> None:
        self._breakers: dict[str, BreakerState] = {}
        self._gd_serial_sem = asyncio.Semaphore(1)
        self._llm_sems: dict[tuple[str, int], asyncio.Semaphore] = {}

    @property
    def gd_serial_semaphore(self) -> asyncio.Semaphore:
        return self._gd_serial_sem

    def get_llm_semaphore(self, channel_id: str, limit: int) -> asyncio.Semaphore:
        cap = max(1, int(limit))
        key = (channel_id, cap)
        sem = self._llm_sems.get(key)
        if sem is None:
            sem = asyncio.Semaphore(cap)
            self._llm_sems[key] = sem
        return sem

    def _get_breaker(self, channel_id: str) -> BreakerState:
        st = self._breakers.get(channel_id)
        if st is None:
            st = BreakerState()
            self._breakers[channel_id] = st
        return st

    def record_success(self, channel_id: str) -> None:
        st = self._get_breaker(channel_id)
        st.consecutive_failures = 0
        st.opened_at = None
        st.last_reason = ""
        st.half_open_probing = False

    def record_failure(
        self,
        channel_id: str,
        reason: str,
        *,
        fail_threshold: int = 3,
        force_open: bool = False,
        now: float | None = None,
    ) -> bool:
        st = self._get_breaker(channel_id)
        st.consecutive_failures += 1
        st.last_reason = str(reason or "")[:240]
        st.half_open_probing = False
        ts = time.monotonic() if now is None else now
        if force_open or st.consecutive_failures >= max(1, int(fail_threshold)):
            st.opened_at = ts
            return True
        return False

    def is_channel_available(self, node: dict[str, Any], *, now: float | None = None) -> bool:
        if not node.get("enabled", True):
            return False
        cid = str(node.get("id") or node.get("provider") or "")
        cb = node.get("circuit_breaker") if isinstance(node.get("circuit_breaker"), dict) else {}
        cooldown = float(cb.get("cooldown_sec") or 600)
        st = self._get_breaker(cid)
        state, _ = st.status(cooldown, now=now)
        if state == "open":
            return False
        if state == "half_open" and st.half_open_probing:
            return False
        return True

    def try_acquire_channel(self, node: dict[str, Any], *, now: float | None = None) -> tuple[bool, bool]:
        """Check availability and reserve the single probe slot when half_open.
        Returns (allowed, acquired_half_open_probe)."""
        if not node.get("enabled", True):
            return False, False
        cid = str(node.get("id") or node.get("provider") or "")
        cb = node.get("circuit_breaker") if isinstance(node.get("circuit_breaker"), dict) else {}
        cooldown = float(cb.get("cooldown_sec") or 600)
        st = self._get_breaker(cid)
        state, _ = st.status(cooldown, now=now)
        if state == "open":
            return False, False
        if state == "half_open":
            if st.half_open_probing:
                return False, False
            st.half_open_probing = True
            return True, True
        return True, False

    def release_half_open_probe(self, channel_id: str) -> None:
        st = self._get_breaker(channel_id)
        st.half_open_probing = False

    def resolve_route(
        self,
        cfg: dict[str, Any],
        *,
        task_class: str = "interactive",
        explicit_engine: str | None = None,
        gd_enabled: bool = True,
        now: float | None = None,
    ) -> list[dict[str, Any]]:
        """Return ordered candidate channel nodes respecting quota_policy, task_class, and breakers."""
        policy = str(cfg.get("quota_policy") or "balanced").strip()
        chain = [dict(n) for n in (cfg.get("fallback_chain") or []) if isinstance(n, dict)]
        if not gd_enabled:
            chain = [n for n in chain if n.get("engine") != "geminidock"]

        # Explicit engine override (still respects breaker + reads config timeout/concurrency)
        if explicit_engine == "geminidock":
            gd_nodes = [n for n in chain if n.get("engine") == "geminidock" and n.get("enabled", True)]
            if gd_nodes:
                return [n for n in gd_nodes if self.is_channel_available(n, now=now)]
            if not gd_enabled:
                return []
            floor_timeout = int(((cfg.get("ring_models") or {}).get("risk-scan") or {}).get("timeout_sec") or 300)
            fallback_node = {
                "id": "geminidock-floor",
                "engine": "geminidock",
                "provider": "gemini_dock",
                "quota_pool": "geminidock_web",
                "enabled": True,
                "max_company_concurrency": 1,
                "max_llm_concurrency": 1,
                "timeout_sec": floor_timeout,
                "circuit_breaker": {"fail_threshold": 2, "cooldown_sec": 300},
            }
            return [fallback_node] if self.is_channel_available(fallback_node, now=now) else []

        # Policy-based ordering
        if policy == "quota_save" and explicit_engine != "pi_fastpath":
            return [n for n in chain if n.get("engine") == "geminidock" and self.is_channel_available(n, now=now)]

        if policy == "balanced" and task_class in ("watchlist_routine", "primary_watch") and explicit_engine != "pi_fastpath":
            gd_first = [n for n in chain if n.get("engine") == "geminidock" and self.is_channel_available(n, now=now)]
            others = [n for n in chain if n.get("engine") != "geminidock" and self.is_channel_available(n, now=now)]
            return gd_first + others

        # speed_first OR balanced high-priority (interactive / holdings_batch) OR explicit pi_fastpath
        return [n for n in chain if self.is_channel_available(n, now=now)]

    def effective_batch_concurrency(
        self,
        cfg: dict[str, Any],
        *,
        task_class: str = "holdings_batch",
        requested_concurrency: int | None = None,
        explicit_engine: str | None = None,
        gd_enabled: bool = True,
    ) -> tuple[int, str]:
        """Compute safe company-level batch concurrency. Always converges to 1 on GeminiDock."""
        route = self.resolve_route(
            cfg,
            task_class=task_class,
            explicit_engine=explicit_engine,
            gd_enabled=gd_enabled,
        )
        if not route:
            return 1, "geminidock"
        primary = route[0]
        if primary.get("engine") == "geminidock" or primary.get("quota_pool") == "geminidock_web":
            return 1, "geminidock"
        cfg_cap = int(cfg.get("company_concurrency") or 3)
        chan_cap = int(primary.get("max_company_concurrency") or cfg_cap)
        req_cap = int(requested_concurrency) if requested_concurrency is not None else cfg_cap
        return max(1, min(req_cap, cfg_cap, chan_cap)), str(primary.get("engine") or "pi_fastpath")

    def snapshot_breakers(self, cfg: dict[str, Any], *, now: float | None = None) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for node in cfg.get("fallback_chain") or []:
            if not isinstance(node, dict):
                continue
            cid = str(node.get("id") or node.get("provider") or "")
            cb = node.get("circuit_breaker") if isinstance(node.get("circuit_breaker"), dict) else {}
            cooldown = float(cb.get("cooldown_sec") or 600)
            st = self._get_breaker(cid)
            status, rem_sec = st.status(cooldown, now=now)
            out.append({
                "id": cid,
                "engine": node.get("engine"),
                "provider": node.get("provider"),
                "quota_pool": node.get("quota_pool"),
                "enabled": bool(node.get("enabled", True)),
                "status": status,
                "remaining_cooldown_sec": rem_sec,
                "consecutive_failures": st.consecutive_failures,
                "last_reason": st.last_reason,
            })
        return out


def evaluate_risk_gate(
    risk_gate: dict[str, Any] | None,
    *,
    l0_passed: bool,
    cfg: dict[str, Any],
    report_path: str = "",
) -> dict[str, Any]:
    """Deterministic Fail-Closed evaluator for Wave 1 risk-scan gate."""
    rg = risk_gate if isinstance(risk_gate, dict) else {}
    tier_code = str(rg.get("tier_code") or "unknown").strip().lower()
    if tier_code not in ("low", "medium", "medium_high", "high", "exclude"):
        tier_code = "unknown"
    raw_auto = cfg.get("risk_gate_auto_pass_tiers")
    if isinstance(raw_auto, list):
        auto_pass = [str(t).strip().lower() for t in raw_auto if str(t).strip()]
    else:
        auto_pass = ["low", "medium"]
    req_l0 = bool(cfg.get("require_l0_for_gate_pass", True))
    passed = (tier_code in auto_pass) and (bool(l0_passed) if req_l0 else True)
    return {
        "evaluated_at": utc_now_iso(),
        "passed": passed,
        "tier_code": tier_code,
        "tier_label": str(rg.get("tier_label") or "未知"),
        "headline": str(rg.get("headline") or ""),
        "l0_passed": bool(l0_passed),
        "red_flags": list(rg.get("red_flags") or []),
        "top_doubt": str(rg.get("top_doubt") or ""),
        "report_path": report_path,
        "auto_pass_tiers": auto_pass,
    }


def parse_pi_json_stream(stdout_text: str) -> tuple[str, dict[str, Any], str]:
    """Extract assistant text, usage dict, and stop_reason from `pi --mode json` JSONL output."""
    text_parts: list[str] = []
    usage: dict[str, Any] = {}
    stop_reason = ""
    for raw in (stdout_text or "").splitlines():
        line = raw.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if ev.get("type") == "message_end":
            msg = ev.get("message") or {}
            if msg.get("role") == "assistant":
                usage = msg.get("usage") or usage
                stop_reason = str(msg.get("rawStopReason") or msg.get("stopReason") or stop_reason)
                for blk in msg.get("content") or []:
                    if isinstance(blk, dict) and blk.get("type") == "text":
                        text_parts.append(str(blk.get("text") or ""))
    return "\n".join(text_parts).strip(), usage, stop_reason


_FY_CANONICAL_STEM_RE = re.compile(r"^FY\d{4}(?:Q[1-4]|H[12])?$", re.I)


def _parse_bundle_period_tuple(stem: str) -> tuple[int, int]:
    """Parse canonical/legacy bundle stem (e.g. FY2026Q3, 2025H1, FY2024) into sortable (year, sub_rank)."""
    m = re.match(r"^(?:FY)?(20\d{2})(Q[1-4]|H[12])?$", (stem or "").strip(), flags=re.I)
    if not m:
        return (0, 0)
    year = int(m.group(1))
    sub = (m.group(2) or "").upper()
    rank = {"Q1": 1, "H1": 2, "Q2": 2, "Q3": 3, "H2": 4, "Q4": 4, "": 5}.get(sub, 0)
    return (year, rank)


def dq_has_basis_anomaly(dq: dict[str, Any] | None) -> bool:
    """Return True when Wave 0 data quality report flags S1-S4 corrupt/basis_anomaly issues."""
    if not isinstance(dq, dict):
        return False
    sc = dq.get("summary_counts") if isinstance(dq.get("summary_counts"), dict) else {}
    by_reason = sc.get("by_reason") if isinstance(sc.get("by_reason"), dict) else {}
    if int(by_reason.get("basis_anomaly") or 0) > 0:
        return True
    items = dq.get("items") if isinstance(dq.get("items"), list) else []
    return any(
        isinstance(it, dict)
        and str(it.get("reason_code") or "") == "basis_anomaly"
        and str(it.get("severity") or "") == "blocking"
        for it in items
    )


def find_existing_bundle(
    settings: Settings,
    *,
    canonical_code: str,
    symbol: str,
    period: str = "",
) -> tuple[Path | None, Path | None]:
    """Check invest-db across all candidate company dirs and pick the newest canonical bundle."""
    db_root = settings.invest_db_dir
    if not db_root.is_dir():
        return None, None
    short_code = re.sub(r"^(?:hk|sh|sz|us)", "", canonical_code or "", flags=re.I)
    sym_clean = symbol.split(".")[0].strip() if symbol else ""
    all_candidates: list[Path] = []
    seen_paths: set[Path] = set()
    for dname in dict.fromkeys(x for x in (canonical_code, short_code, sym_clean) if x):
        cdir = db_root / dname
        if not cdir.is_dir():
            continue
        top_bundle = cdir / "bundle.json"
        if top_bundle.is_file() and top_bundle not in seen_paths:
            seen_paths.add(top_bundle)
            all_candidates.append(top_bundle)
        bdir = cdir / "bundles"
        if bdir.is_dir():
            for p in bdir.glob("*.json"):
                if p.name.endswith("_manifest.json") or p in seen_paths:
                    continue
                seen_paths.add(p)
                all_candidates.append(p)
    if not all_candidates:
        return None, None

    pool = all_candidates
    if period:
        p_norm = period.upper().lstrip("FY")
        matched = [p for p in all_candidates if p_norm in p.stem.upper()]
        if not matched:
            return None, None
        pool = matched

    def _sort_key(p: Path) -> tuple[int, tuple[int, int], float]:
        is_fy = 1 if _FY_CANONICAL_STEM_RE.match(p.stem) else 0
        p_tuple = _parse_bundle_period_tuple(p.stem)
        try:
            mt = p.stat().st_mtime
        except OSError:
            mt = 0.0
        return (is_fy, p_tuple, mt)

    pool.sort(key=_sort_key, reverse=True)
    bundle = pool[0]
    manifest = bundle.with_name(f"{bundle.stem}_manifest.json")
    if not manifest.is_file():
        alt = bundle.parent / "manifest.json"
        manifest = alt if alt.is_file() else None
    return bundle, manifest


def find_materials_dir(settings: Settings, *, canonical_code: str, symbol: str) -> Path | None:
    ir_root = settings.ir_materials_dir
    if not ir_root.is_dir():
        return None
    short_code = re.sub(r"^(?:hk|sh|sz|us)", "", canonical_code or "", flags=re.I)
    sym_clean = symbol.split(".")[0].strip() if symbol else ""
    for dname in dict.fromkeys(x for x in (canonical_code, short_code, sym_clean) if x):
        p = ir_root / dname
        if p.is_dir():
            return p
    return None


async def _default_pi_exec(
    *,
    prompt: str,
    provider: str,
    model: str,
    thinking: str,
    timeout_sec: int,
    agent_dir: Path | None = None,
) -> dict[str, Any]:
    """Execute `pi --no-tools --no-session --mode json -p` passing prompt via stdin (zero ARG_MAX)."""
    t0 = time.monotonic()
    cmd = [
        "pi",
        "--no-session",
        "--no-mcp",
        "--no-extensions",
        "--no-context-files",
        "--no-skills",
        "--no-tools",
        "--system-prompt",
        FASTPATH_NO_TOOLS_SYSTEM_PROMPT,
        "--provider",
        provider,
        "--model",
        model,
        "--mode",
        "json",
        "-p",
    ]
    if thinking:
        cmd.extend(["--thinking", thinking])
    if agent_dir:
        cmd.extend(["--agent-dir", str(agent_dir)])

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out_b, err_b = await asyncio.wait_for(
            proc.communicate(input=prompt.encode("utf-8")),
            timeout=max(30, int(timeout_sec)),
        )
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return {
            "ok": False,
            "rc": -1,
            "text": "",
            "error": f"pi fastpath timeout after {timeout_sec}s",
            "wall_ms": int((time.monotonic() - t0) * 1000),
            "usage": {},
        }
    out = out_b.decode("utf-8", errors="replace")
    err = err_b.decode("utf-8", errors="replace")
    text, usage, stop_reason = parse_pi_json_stream(out)
    ok = proc.returncode == 0 and bool(text)
    err_msg = "" if ok else (err.strip() or out[-2000:].strip() or f"pi exit {proc.returncode}")
    return {
        "ok": ok,
        "rc": proc.returncode,
        "text": text,
        "error": err_msg,
        "stop_reason": stop_reason,
        "wall_ms": int((time.monotonic() - t0) * 1000),
        "usage": usage,
    }


async def _run_subprocess_json(cmd: list[str], *, timeout_sec: int = 120) -> tuple[int, dict[str, Any], str, str]:
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=env,
    )
    out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=timeout_sec)
    out = out_b.decode("utf-8", errors="replace")
    err = err_b.decode("utf-8", errors="replace")
    parsed: dict[str, Any] = {}
    if out.strip().startswith("{"):
        try:
            obj = json.loads(out)
            if isinstance(obj, dict):
                parsed = obj
        except ValueError:
            pass
    return proc.returncode or 0, parsed, out, err


PiExecFn = Callable[..., Awaitable[dict[str, Any]]]
GdExecFn = Callable[..., Awaitable[dict[str, Any]]]
CompileFn = Callable[..., Awaitable[dict[str, Any]]]
HydrateFn = Callable[..., Awaitable[dict[str, Any]]]
PrepareFn = Callable[..., Awaitable[tuple[Path, Path | None, Path | None]]]


class PiFastpathRunner:
    """Executes Risk-First Gate fast-path pipelines with dual-quota fallback & telemetry."""

    def __init__(
        self,
        settings: Settings,
        store: DeskStore,
        router: ChannelRouter,
        *,
        pi_exec_fn: PiExecFn | None = None,
        gd_exec_fn: GdExecFn | None = None,
        compile_fn: CompileFn | None = None,
        hydrate_fn: HydrateFn | None = None,
        prepare_fn: PrepareFn | None = None,
    ) -> None:
        self._settings = settings
        self._store = store
        self._router = router
        self._pi_exec_fn = pi_exec_fn or _default_pi_exec
        self._gd_exec_fn = gd_exec_fn
        self._compile_fn = compile_fn or self._default_compile
        self._hydrate_fn = hydrate_fn or self._default_hydrate
        self._prepare_fn = prepare_fn or self._default_prepare

    async def _default_prepare(
        self,
        *,
        symbol: str,
        canonical_code: str,
        period: str,
        work_dir: Path,
        force_refresh: bool = False,
    ) -> tuple[Path, Path | None, Path | None]:
        if not force_refresh:
            bundle, manifest = find_existing_bundle(
                self._settings, canonical_code=canonical_code, symbol=symbol, period=period
            )
            mat_dir = find_materials_dir(self._settings, canonical_code=canonical_code, symbol=symbol)
            if bundle and bundle.is_file():
                return bundle, manifest, mat_dir
        dp_py = self._settings.invest_skills_dir / "data-pipeline" / "scripts" / "data_pipeline.py"
        if not dp_py.is_file():
            raise FileNotFoundError(f"找不到 data_pipeline.py：{dp_py}")
        out_bundle = work_dir / "bundle.json"
        cmd = [
            sys.executable, "-B", str(dp_py), "prepare",
            canonical_code or symbol,
            "--target", "all",
            "--ir-root", str(self._settings.ir_materials_dir),
            "--db-root", str(self._settings.invest_db_dir),
            "--out", str(out_bundle),
        ]
        if period:
            cmd.extend(["--period", period])
        if force_refresh:
            cmd.extend(["--refresh", "--no-reuse"])
        rc, _, out, err = await _run_subprocess_json(cmd, timeout_sec=300)
        if rc != 0 or not out_bundle.is_file():
            raise RuntimeError(f"确定性备料失败 (rc={rc}): {(err or out)[-2000:]}")
        man = out_bundle.with_name("bundle_manifest.json")
        return out_bundle, (man if man.is_file() else None), find_materials_dir(
            self._settings, canonical_code=canonical_code, symbol=symbol
        )

    async def _default_compile(
        self,
        *,
        bundle_path: Path,
        manifest_path: Path | None,
        materials_dir: Path | None,
        period: str,
        out_dir: Path,
        rings: list[str],
        wave1_inputs: list[Path] | None = None,
        human_note: str = "",
    ) -> dict[str, Any]:
        comp_py = self._settings.invest_skills_dir / "invest-shared" / "scripts" / "compile_dossier.py"
        cmd = [
            sys.executable, "-B", str(comp_py),
            "--bundle", str(bundle_path),
            "--out-dir", str(out_dir),
            "--rings", ",".join(rings),
            "--skills-root", str(self._settings.invest_skills_dir),
            "--json",
        ]
        if manifest_path and manifest_path.is_file():
            cmd.extend(["--manifest", str(manifest_path)])
        if materials_dir and materials_dir.is_dir():
            cmd.extend(["--materials-dir", str(materials_dir)])
        if period:
            cmd.extend(["--period", period])
        if wave1_inputs:
            cmd.extend(["--wave1-inputs", ",".join(str(p) for p in wave1_inputs if p.is_file())])
        if human_note:
            cmd.extend(["--human-note", human_note])
        rc, parsed, out, err = await _run_subprocess_json(cmd, timeout_sec=120)
        if not parsed:
            return {"ok": False, "error": (err or out)[-2000:], "returncode": rc}
        return parsed

    async def _default_hydrate(
        self,
        *,
        ring: str,
        dossier_path: Path,
        judgment_path: Path,
        out_path: Path,
        run_lint: bool = True,
    ) -> dict[str, Any]:
        hyd_py = self._settings.invest_skills_dir / "invest-shared" / "scripts" / "hydrate_report.py"
        cmd = [
            sys.executable, "-B", str(hyd_py),
            "--ring", ring,
            "--dossier", str(dossier_path),
            "--judgment", str(judgment_path),
            "--out", str(out_path),
            "--skills-root", str(self._settings.invest_skills_dir),
            "--mode", "local",
            "--json",
        ]
        if run_lint:
            cmd.append("--run-lint")
        rc, parsed, out, err = await _run_subprocess_json(cmd, timeout_sec=120)
        if not parsed:
            return {"ok": False, "error": (err or out)[-2000:], "returncode": rc}
        return parsed

    async def _run_ring_with_fallback(
        self,
        *,
        ring: str,
        brief_text: str,
        symbol: str,
        period: str,
        company_name: str,
        cfg: dict[str, Any],
        route: list[dict[str, Any]],
        fallback_events: list[dict[str, Any]],
        rate_limit_hits_ref: list[int],
    ) -> dict[str, Any]:
        ring_cfg = (cfg.get("ring_models") or {}).get(ring) or {}
        model = str(ring_cfg.get("model") or "gemini-4-neon")
        thinking = str(ring_cfg.get("thinking") or "medium")
        timeout_sec = int(ring_cfg.get("timeout_sec") or 180)
        max_rl_retries = int(cfg.get("rate_limit_max_retries") or 2)

        last_err = "no available channel"
        for idx, node in enumerate(route):
            cid = str(node.get("id") or node.get("provider") or f"chan-{idx}")
            allowed, acquired_probe = self._router.try_acquire_channel(node)
            if not allowed:
                last_err = f"channel {cid} circuit open or probing"
                continue
            eng = str(node.get("engine") or "pi_fastpath")
            prov = str(node.get("provider") or "google-ai-ultra")
            pool = str(node.get("quota_pool") or classify_quota_pool(eng, prov))
            cb = node.get("circuit_breaker") if isinstance(node.get("circuit_breaker"), dict) else {}
            fail_threshold = int(cb.get("fail_threshold") or 3)
            llm_cap = int(node.get("max_llm_concurrency") or cfg.get("llm_concurrency") or 6)

            if eng == "geminidock":
                # Hard concurrency convergence: batch_budget=1 on GeminiDock
                try:
                    async with self._router.gd_serial_semaphore:
                        if self._gd_exec_fn is not None:
                            res = await self._gd_exec_fn(
                                ring=ring,
                                brief_text=brief_text,
                                symbol=symbol,
                                period=period,
                                company_name=company_name,
                                node=node,
                            )
                        else:
                            res = {
                                "ok": False,
                                "error": "geminidock single-ring fallback handler not configured",
                                "wall_ms": 0,
                                "text": "",
                            }
                except BaseException:
                    if acquired_probe:
                        self._router.release_half_open_probe(cid)
                    raise
                if res.get("ok"):
                    self._router.record_success(cid)
                    return {
                        **res,
                        "effective_engine": "geminidock",
                        "effective_provider": prov,
                        "quota_pool": "geminidock_web",
                        "effective_model": str(res.get("effective_model") or "gemini-app-current"),
                    }
                last_err = str(res.get("error") or "geminidock failed")
                opened = self._router.record_failure(cid, last_err, fail_threshold=fail_threshold)
                if idx + 1 < len(route):
                    nxt = route[idx + 1]
                    fallback_events.append({
                        "ts": utc_now_iso(),
                        "from_pool": pool,
                        "to_pool": str(nxt.get("quota_pool") or classify_quota_pool(str(nxt.get("engine") or ""), str(nxt.get("provider") or ""))),
                        "reason": last_err[:160],
                        "ring": ring,
                        "circuit_opened": opened,
                    })
                continue

            # pi_fastpath (google-ai-ultra / magpie / developer_credits_api)
            eff_model = model
            if prov == "magpie" and not eff_model.startswith(("google/", "group/", "auto/", "tokenhub/", "deepseek/", "zhipu/")):
                eff_model = f"google/models/{eff_model}"

            sem = self._router.get_llm_semaphore(cid, llm_cap)
            attempt = 0
            try:
                while True:
                    async with sem:
                        res = await self._pi_exec_fn(
                            prompt=brief_text,
                            provider=prov,
                            model=eff_model,
                            thinking=thinking,
                            timeout_sec=timeout_sec,
                        )
                    if res.get("ok"):
                        self._router.record_success(cid)
                        return {
                            **res,
                            "effective_engine": "pi_fastpath",
                            "effective_provider": prov,
                            "quota_pool": pool,
                            "effective_model": f"{eff_model}:{thinking}" if thinking else eff_model,
                        }
                    err_txt = str(res.get("error") or "pi_fastpath failed")
                    last_err = err_txt
                    rl_hit = is_rate_limit_error(err_txt)
                    exhausted = is_quota_exhausted_error(err_txt)
                    if rl_hit:
                        rate_limit_hits_ref[0] += 1
                    if rl_hit and not exhausted and attempt < max_rl_retries:
                        attempt += 1
                        await asyncio.sleep(min(6.0, 2.0 * (3 ** (attempt - 1))) if max_rl_retries > 0 else 0.0)
                        continue
                    opened = self._router.record_failure(
                        cid,
                        err_txt,
                        fail_threshold=fail_threshold,
                        force_open=exhausted,
                    )
                    if idx + 1 < len(route):
                        nxt = route[idx + 1]
                        fallback_events.append({
                            "ts": utc_now_iso(),
                            "from_pool": pool,
                            "to_pool": str(nxt.get("quota_pool") or classify_quota_pool(str(nxt.get("engine") or ""), str(nxt.get("provider") or ""))),
                            "reason": ("quota_exhausted" if exhausted else ("rate_limit_429" if rl_hit else err_txt[:120])),
                            "ring": ring,
                            "circuit_opened": opened,
                        })
                    break
            except BaseException:
                if acquired_probe:
                    self._router.release_half_open_probe(cid)
                raise

        return {
            "ok": False,
            "error": last_err,
            "text": "",
            "wall_ms": 0,
            "effective_engine": route[-1].get("engine") if route else "pi_fastpath",
            "effective_provider": route[-1].get("provider") if route else "",
            "quota_pool": route[-1].get("quota_pool") if route else "pi_oauth",
            "effective_model": model,
        }

    async def execute_ring(
        self,
        *,
        ring: str,
        compiled_dir: Path,
        work_dir: Path,
        symbol: str,
        period: str,
        company_name: str,
        cfg: dict[str, Any],
        route: list[dict[str, Any]],
        fallback_events: list[dict[str, Any]],
        rate_limit_hits_ref: list[int],
    ) -> dict[str, Any]:
        brief_path = compiled_dir / f"brief_{ring}.md"
        if not brief_path.is_file():
            return {"ok": False, "ring": ring, "error": f"missing brief: {brief_path}"}
        brief_text = brief_path.read_text(encoding="utf-8")
        t0 = time.monotonic()

        llm_res = await self._run_ring_with_fallback(
            ring=ring,
            brief_text=brief_text,
            symbol=symbol,
            period=period,
            company_name=company_name,
            cfg=cfg,
            route=route,
            fallback_events=fallback_events,
            rate_limit_hits_ref=rate_limit_hits_ref,
        )
        if not llm_res.get("ok"):
            return {
                "ok": False,
                "ring": ring,
                "error": str(llm_res.get("error") or "LLM generation failed"),
                "wall_ms": int((time.monotonic() - t0) * 1000),
                **{k: llm_res.get(k) for k in ("effective_engine", "effective_provider", "quota_pool", "effective_model")},
            }

        # End-to-end GeminiDock single-ring completion already ran compile+hydrate+lint;
        # do NOT feed a finished report back into local hydrate_report.
        if llm_res.get("completed_by_gd"):
            gd_rep = str(llm_res.get("report_path") or "")
            l0_ok = bool(llm_res.get("l0_passed", True))
            return {
                "ok": l0_ok,
                "ring": ring,
                "report_path": gd_rep,
                "l0_passed": l0_ok,
                "failed_codes": list(llm_res.get("failed_codes") or []),
                "risk_gate": llm_res.get("risk_gate") if isinstance(llm_res.get("risk_gate"), dict) else None,
                "wall_ms": int((time.monotonic() - t0) * 1000),
                "effective_engine": "geminidock",
                "effective_provider": llm_res.get("effective_provider", "gemini_dock"),
                "quota_pool": "geminidock_web",
                "effective_model": llm_res.get("effective_model", "gemini-app-current"),
            }

        judg_dir = work_dir / "judgments"
        rep_dir = work_dir / "reports"
        judg_dir.mkdir(parents=True, exist_ok=True)
        rep_dir.mkdir(parents=True, exist_ok=True)
        judg_path = judg_dir / f"{ring}_judgment.md"
        judg_path.write_text(str(llm_res.get("text") or ""), encoding="utf-8")

        prefix_map = {"3r": "01_3r", "risk-scan": "02_risk_scan", "teardown": "03_teardown"}
        p_tag = period or "latest"
        out_report = rep_dir / f"{prefix_map[ring]}_{symbol}_{p_tag}.md"
        dossier_path = compiled_dir / "dossier.json"

        hyd = await self._hydrate_fn(
            ring=ring,
            dossier_path=dossier_path,
            judgment_path=judg_path,
            out_path=out_report,
            run_lint=True,
        )

        # Handle need_evidence 1-round bounded retry if model emitted need_evidence
        if hyd.get("status") == "need_evidence" and isinstance(hyd.get("need_evidence"), list):
            req_file = work_dir / f"{ring}_need_evidence.json"
            req_file.write_text(json.dumps(hyd["need_evidence"], ensure_ascii=False, indent=2), encoding="utf-8")
            comp_py = self._settings.invest_skills_dir / "invest-shared" / "scripts" / "compile_dossier.py"
            if comp_py.is_file():
                await _run_subprocess_json(
                    [sys.executable, "-B", str(comp_py), "--out-dir", str(compiled_dir), "--resolve-evidence", str(req_file), "--json"],
                    timeout_sec=60,
                )
            supp_path = compiled_dir / "evidence_supplement.md"
            supp_txt = supp_path.read_text(encoding="utf-8") if supp_path.is_file() else ""
            retry_prompt = brief_text + "\n\n## 补充取证摘录（请直接输出最终完整 `<!-- BLOCK: ... -->` 判断，严禁再输出 `need_evidence`）\n" + supp_txt
            llm_res2 = await self._run_ring_with_fallback(
                ring=ring,
                brief_text=retry_prompt,
                symbol=symbol,
                period=period,
                company_name=company_name,
                cfg=cfg,
                route=route,
                fallback_events=fallback_events,
                rate_limit_hits_ref=rate_limit_hits_ref,
            )
            if llm_res2.get("ok"):
                llm_res = llm_res2
                judg_path.write_text(str(llm_res.get("text") or ""), encoding="utf-8")
                hyd = await self._hydrate_fn(
                    ring=ring,
                    dossier_path=dossier_path,
                    judgment_path=judg_path,
                    out_path=out_report,
                    run_lint=True,
                )

        # Optional 1 autofix retry if L0 lint fails
        max_fix = int(cfg.get("max_autofix_retries") or 1)
        if not hyd.get("ok") and max_fix > 0 and hyd.get("failed_codes"):
            fix_prompt = (
                f"{brief_text}\n\n"
                f"## 上轮门禁失败修复指令（仅修正以下错误并重新输出完整 `<!-- BLOCK: ... -->`）\n"
                f"- 失败门禁代码：{hyd.get('failed_codes')}\n"
                f"- 严禁编造 `[W*]` 外部联网编号，严禁修改预计算财务真值。\n"
            )
            llm_fix = await self._run_ring_with_fallback(
                ring=ring,
                brief_text=fix_prompt,
                symbol=symbol,
                period=period,
                company_name=company_name,
                cfg=cfg,
                route=route,
                fallback_events=fallback_events,
                rate_limit_hits_ref=rate_limit_hits_ref,
            )
            if llm_fix.get("ok"):
                llm_res = llm_fix
                judg_path.write_text(str(llm_res.get("text") or ""), encoding="utf-8")
                hyd = await self._hydrate_fn(
                    ring=ring,
                    dossier_path=dossier_path,
                    judgment_path=judg_path,
                    out_path=out_report,
                    run_lint=True,
                )

        return {
            "ok": bool(hyd.get("ok")),
            "ring": ring,
            "report_path": str(out_report) if out_report.is_file() else str(hyd.get("report_path") or ""),
            "l0_passed": bool(hyd.get("ok")),
            "failed_codes": list(hyd.get("failed_codes") or []),
            "risk_gate": hyd.get("risk_gate") if isinstance(hyd.get("risk_gate"), dict) else None,
            "wall_ms": int((time.monotonic() - t0) * 1000),
            "effective_engine": llm_res.get("effective_engine", "pi_fastpath"),
            "effective_provider": llm_res.get("effective_provider", ""),
            "quota_pool": llm_res.get("quota_pool", "pi_oauth"),
            "effective_model": llm_res.get("effective_model", ""),
        }

    def write_telemetry_artifacts(
        self,
        *,
        work_dir: Path,
        run_id: str,
        symbol: str,
        period: str,
        status: str,
        timing: dict[str, Any],
        reports: dict[str, str],
        risk_gate: dict[str, Any] | None = None,
    ) -> None:
        """Write run_manifest.json and timing_report.json with unified quota_pool telemetry."""
        manifest = {
            "run_id": run_id,
            "symbol": symbol,
            "period": period,
            "status": status,
            "effective_engine": timing.get("effective_engine", ""),
            "effective_provider": timing.get("effective_provider", ""),
            "quota_pool": timing.get("quota_pool", ""),
            "effective_model": timing.get("effective_model", ""),
            "quota_policy": timing.get("quota_policy", ""),
            "fallback_events": timing.get("fallback_events") or [],
            "rate_limit_hits": int(timing.get("rate_limit_hits") or 0),
            "wall_ms": int(timing.get("wall_ms") or 0),
            "reports": reports,
            "risk_gate": risk_gate or {},
            "updated_at": utc_now_iso(),
        }
        (work_dir / "run_manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (work_dir / "timing_report.json").write_text(
            json.dumps(timing, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def _format_compile_error(self, comp: dict[str, Any], compiled_dir: Path, stage: str) -> str:
        """Persist full compile payload to compile_error.log and return a <=2000-char root-cause summary."""
        try:
            compiled_dir.mkdir(parents=True, exist_ok=True)
            (compiled_dir / "compile_error.log").write_text(
                json.dumps(comp, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError:
            pass
        reasons: list[str] = []
        if comp.get("error"):
            reasons.append(str(comp["error"]))
        val = comp.get("validation")
        if isinstance(val, dict) and not val.get("passed", True):
            for rname, rinfo in (val.get("rings") or {}).items():
                if isinstance(rinfo, dict) and not rinfo.get("ok", True):
                    out = str(rinfo.get("output") or "")
                    err_lines = [ln.strip() for ln in out.splitlines() if "[ERROR]" in ln or "ERROR" in ln]
                    snippet = "; ".join(err_lines[:6]) if err_lines else out[-400:]
                    reasons.append(f"validation[{rname}]: {snippet}")
        for rname, rinfo in (comp.get("rings") or {}).items():
            if isinstance(rinfo, dict) and not rinfo.get("ok", True):
                detail = str(rinfo.get("error") or rinfo.get("stderr") or rinfo.get("stdout") or "ring failed")
                reasons.append(f"ring[{rname}]: {detail[-400:]}")
        joined = " | ".join(reasons) if reasons else json.dumps(comp, ensure_ascii=False)
        return f"{stage} 编译失败: {joined}"[:2000]

    @staticmethod
    def _extract_dq_summary(comp: dict[str, Any], compiled_dir: Path) -> dict[str, Any] | None:
        dq = comp.get("data_quality") if isinstance(comp.get("data_quality"), dict) else None
        dq_path = compiled_dir / "data_quality_report.json"
        if dq is None and dq_path.is_file():
            try:
                raw = json.loads(dq_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict) and raw.get("grade"):
                    dq = raw
            except Exception:
                dq = None
        if not isinstance(dq, dict) or not dq.get("grade"):
            return None
        sc = dq.get("summary_counts") if isinstance(dq.get("summary_counts"), dict) else {}
        return {
            "grade": str(dq.get("grade") or ""),
            "badge": str(dq.get("badge") or ""),
            "gate_passed": bool(dq.get("gate_passed", True)),
            "headline": str(dq.get("headline") or ""),
            "summary_counts": sc,
            "report_path": str(comp.get("data_quality_json") or (dq_path if dq_path.is_file() else "")),
        }

    @staticmethod
    def _dq_blocks_gate(dq: dict[str, Any] | None, cfg: dict[str, Any]) -> bool:
        if not isinstance(dq, dict):
            return False
        if dq.get("gate_passed", True):
            return False
        if bool(cfg.get("missed_core_blocks", True)):
            return True
        # When missed_core_blocks=False, only block on basis_anomaly (S1-S4 corrupt data)
        return dq_has_basis_anomaly(dq)

    async def _call_prepare(
        self,
        *,
        symbol: str,
        canonical_code: str,
        period: str,
        work_dir: Path,
        force_refresh: bool = False,
    ) -> tuple[Path, Path | None, Path | None]:
        if force_refresh:
            try:
                return await self._prepare_fn(
                    symbol=symbol,
                    canonical_code=canonical_code,
                    period=period,
                    work_dir=work_dir,
                    force_refresh=True,
                )
            except TypeError:
                return await self._prepare_fn(
                    symbol=symbol,
                    canonical_code=canonical_code,
                    period=period,
                    work_dir=work_dir,
                )
        return await self._prepare_fn(
            symbol=symbol,
            canonical_code=canonical_code,
            period=period,
            work_dir=work_dir,
        )

    async def execute_pipeline(
        self,
        *,
        run_id: str,
        symbol: str,
        canonical_code: str,
        company_name: str,
        period: str,
        steps: list[str],
        work_dir: Path,
        task_class: str = "interactive",
        explicit_engine: str | None = None,
        resume_wave2_only: bool = False,
        human_note: str = "",
        batch_id: str = "",
        skip_dq_gate: bool = False,
        force_reprepare: bool = False,
    ) -> dict[str, Any]:
        """Run Wave 0 DQ Gate -> Wave 1 risk-scan -> Risk-First Gate -> Wave 2 [3r // teardown]."""
        t_all = time.monotonic()
        cfg = self._store.get_research_fastpath_config()
        route = self._router.resolve_route(
            cfg,
            task_class=task_class,
            explicit_engine=explicit_engine,
            gd_enabled=self._settings.gemini_dock_enabled,
        )
        if not route:
            raise RuntimeError("没有可用的投研执行通道（所有通道已禁用或处于熔断状态）。")

        compiled_dir = work_dir / "compiled"
        compiled_dir.mkdir(parents=True, exist_ok=True)
        ring_map = {"risk": "risk-scan", "3r": "3r", "teardown": "teardown"}
        req_rings = [ring_map[s] for s in ("risk", "3r", "teardown") if s in steps]
        if not req_rings:
            req_rings = ["risk-scan", "3r", "teardown"]

        bundle_path, manifest_path, mat_dir = await self._call_prepare(
            symbol=symbol,
            canonical_code=canonical_code,
            period=period,
            work_dir=work_dir,
            force_refresh=force_reprepare,
        )

        # Preserve prior timing & data_quality if resuming from waiting_human
        prev_run = self._store.get_research_run(run_id) or {}
        prev_timing = prev_run.get("timing") if isinstance(prev_run.get("timing"), dict) else {}
        prev_l0 = prev_run.get("l0_summary") if isinstance(prev_run.get("l0_summary"), dict) else {}
        dq_summary: dict[str, Any] | None = (
            dict(prev_l0["data_quality"]) if isinstance(prev_l0.get("data_quality"), dict) else None
        )
        fallback_events: list[dict[str, Any]] = list(prev_timing.get("fallback_events") or [])
        rate_limit_hits_ref = [int(prev_timing.get("rate_limit_hits") or 0)]
        ring_timings: dict[str, Any] = dict(prev_timing.get("rings") or {})
        reports: dict[str, str] = {}
        for st in prev_run.get("step_records") or []:
            if st.get("report_path"):
                reports[str(st["step_key"])] = str(st["report_path"])

        eff_engine = str(route[0].get("engine") or "pi_fastpath")
        eff_provider = str(route[0].get("provider") or "")
        eff_pool = str(route[0].get("quota_pool") or classify_quota_pool(eff_engine, eff_provider))
        eff_model = ""
        risk_gate_snap: dict[str, Any] = dict(prev_run.get("risk_gate") or {})

        # ---- Wave 0 + Wave 1: compile -> Data Quality Gate (0 Token) -> risk-scan ----
        risk_report_path: Path | None = None
        if not resume_wave2_only and "risk-scan" in req_rings:
            self._store.update_research_run(run_id, current_step="risk")
            self._store.upsert_research_step(
                run_id=run_id, step_key="risk", label="财报排雷（v2.0）", status="running", started_at=utc_now_iso()
            )
            comp_w1 = await self._compile_fn(
                bundle_path=bundle_path,
                manifest_path=manifest_path,
                materials_dir=mat_dir,
                period=period,
                out_dir=compiled_dir,
                rings=["risk-scan"],
            )
            dq_summary = self._extract_dq_summary(comp_w1, compiled_dir) or dq_summary
            auto_reprepared = False
            reprepare_error = ""
            if (
                not skip_dq_gate
                and self._dq_blocks_gate(dq_summary, cfg)
                and bool(cfg.get("auto_reprepare_once", True))
                and not force_reprepare
            ):
                auto_reprepared = True
                try:
                    bundle_path, manifest_path, mat_dir = await self._call_prepare(
                        symbol=symbol,
                        canonical_code=canonical_code,
                        period=period,
                        work_dir=work_dir,
                        force_refresh=True,
                    )
                    comp_w1 = await self._compile_fn(
                        bundle_path=bundle_path,
                        manifest_path=manifest_path,
                        materials_dir=mat_dir,
                        period=period,
                        out_dir=compiled_dir,
                        rings=["risk-scan"],
                    )
                    dq_summary = self._extract_dq_summary(comp_w1, compiled_dir) or dq_summary
                except Exception as exc:
                    reprepare_error = str(exc)[:500]

            if not skip_dq_gate and self._dq_blocks_gate(dq_summary, cfg):
                assert dq_summary is not None
                dq_summary["auto_reprepared"] = auto_reprepared
                if reprepare_error:
                    dq_summary["reprepare_error"] = reprepare_error
                for s_key in ("risk", "3r", "teardown"):
                    if s_key in steps:
                        lbl = {"risk": "财报排雷（v2.0）", "3r": "3R 框架与估值", "teardown": "财报拆解（v4.0）"}[s_key]
                        self._store.upsert_research_step(run_id=run_id, step_key=s_key, label=lbl, status="paused")
                timing_dq = {
                    "wall_ms": int((time.monotonic() - t_all) * 1000) + int(prev_timing.get("wall_ms") or 0),
                    "quota_policy": cfg.get("quota_policy", "balanced"),
                    "effective_engine": eff_engine,
                    "effective_provider": eff_provider,
                    "quota_pool": eff_pool,
                    "effective_model": eff_model,
                    "fallback_events": fallback_events,
                    "rate_limit_hits": rate_limit_hits_ref[0],
                    "rings": ring_timings,
                }
                self.write_telemetry_artifacts(
                    work_dir=work_dir,
                    run_id=run_id,
                    symbol=symbol,
                    period=period,
                    status="waiting_human",
                    timing=timing_dq,
                    reports=reports,
                    risk_gate=risk_gate_snap,
                )
                l0_dq = dict(prev_l0)
                l0_dq.update({"engine": eff_engine, "data_quality": dq_summary})
                self._store.update_research_run(
                    run_id,
                    status="waiting_human",
                    current_step="waiting_human:data_quality_gate",
                    engine=eff_engine,
                    timing=timing_dq,
                    l0_summary=l0_dq,
                )
                if batch_id:
                    self._store.refresh_research_batch_counts(batch_id)
                return self._store.get_research_run(run_id) or {}

            if not comp_w1.get("ok"):
                can_bypass_with_gaps = (
                    skip_dq_gate
                    and not dq_has_basis_anomaly(dq_summary)
                    and (compiled_dir / "brief_risk-scan.md").is_file()
                )
                if not can_bypass_with_gaps:
                    raise RuntimeError(self._format_compile_error(comp_w1, compiled_dir, "Wave 1"))

            r_res = await self.execute_ring(
                ring="risk-scan",
                compiled_dir=compiled_dir,
                work_dir=work_dir,
                symbol=symbol,
                period=period,
                company_name=company_name,
                cfg=cfg,
                route=route,
                fallback_events=fallback_events,
                rate_limit_hits_ref=rate_limit_hits_ref,
            )
            eff_engine = str(r_res.get("effective_engine") or eff_engine)
            eff_provider = str(r_res.get("effective_provider") or eff_provider)
            eff_pool = str(r_res.get("quota_pool") or eff_pool)
            eff_model = str(r_res.get("effective_model") or eff_model)
            ring_timings["risk-scan"] = {
                "wall_ms": r_res.get("wall_ms", 0),
                "l0_passed": r_res.get("l0_passed"),
                "quota_pool": eff_pool,
                "effective_model": eff_model,
            }
            if r_res.get("report_path"):
                reports["risk"] = str(r_res["report_path"])
                risk_report_path = Path(str(r_res["report_path"]))

            self._store.upsert_research_step(
                run_id=run_id,
                step_key="risk",
                label="财报排雷（v2.0）",
                status="done" if r_res.get("report_path") or r_res.get("ok") else "error",
                report_path=str(r_res.get("report_path") or ""),
                l0_passed=bool(r_res.get("l0_passed")),
                l0_report={"failed_codes": r_res.get("failed_codes") or []},
                finished_at=utc_now_iso(),
            )

            # Evaluate Risk-First Gate if Wave 2 rings remain
            wave2_rings = [r for r in ("3r", "teardown") if r in req_rings]
            risk_gate_snap = evaluate_risk_gate(
                r_res.get("risk_gate"),
                l0_passed=bool(r_res.get("l0_passed")),
                cfg=cfg,
                report_path=str(r_res.get("report_path") or ""),
            )
            self._store.update_research_run(run_id, risk_gate=risk_gate_snap)

            if wave2_rings and not risk_gate_snap["passed"]:
                for w2 in wave2_rings:
                    sk = "3r" if w2 == "3r" else "teardown"
                    self._store.upsert_research_step(
                        run_id=run_id,
                        step_key=sk,
                        label="3R 框架与估值" if sk == "3r" else "财报拆解（v4.0）",
                        status="paused",
                    )
                timing_snap = {
                    "wall_ms": int((time.monotonic() - t_all) * 1000) + int(prev_timing.get("wall_ms") or 0),
                    "quota_policy": cfg.get("quota_policy", "balanced"),
                    "effective_engine": eff_engine,
                    "effective_provider": eff_provider,
                    "quota_pool": eff_pool,
                    "effective_model": eff_model,
                    "fallback_events": fallback_events,
                    "rate_limit_hits": rate_limit_hits_ref[0],
                    "rings": ring_timings,
                }
                self.write_telemetry_artifacts(
                    work_dir=work_dir,
                    run_id=run_id,
                    symbol=symbol,
                    period=period,
                    status="waiting_human",
                    timing=timing_snap,
                    reports=reports,
                    risk_gate=risk_gate_snap,
                )
                l0_w1 = dict(prev_l0)
                l0_w1.update({"all_passed": bool(r_res.get("l0_passed")), "engine": eff_engine})
                if dq_summary:
                    l0_w1["data_quality"] = dq_summary
                self._store.update_research_run(
                    run_id,
                    status="waiting_human",
                    current_step="waiting_human:risk_gate",
                    engine=eff_engine,
                    timing=timing_snap,
                    l0_summary=l0_w1,
                )
                if batch_id:
                    self._store.refresh_research_batch_counts(batch_id)
                return self._store.get_research_run(run_id) or {}
        elif reports.get("risk"):
            risk_report_path = Path(reports["risk"])

        # ---- Wave 2: [3r // teardown] concurrent ----
        wave2_rings = [r for r in ("3r", "teardown") if r in req_rings]
        if wave2_rings:
            self._store.update_research_run(run_id, current_step=",".join(wave2_rings))
            for w2 in wave2_rings:
                sk = "3r" if w2 == "3r" else "teardown"
                self._store.upsert_research_step(
                    run_id=run_id,
                    step_key=sk,
                    label="3R 框架与估值" if sk == "3r" else "财报拆解（v4.0）",
                    status="running",
                    started_at=utc_now_iso(),
                )
            w1_paths = [risk_report_path] if (risk_report_path and risk_report_path.is_file()) else []
            comp_w2 = await self._compile_fn(
                bundle_path=bundle_path,
                manifest_path=manifest_path,
                materials_dir=mat_dir,
                period=period,
                out_dir=compiled_dir,
                rings=wave2_rings,
                wave1_inputs=w1_paths,
                human_note=human_note,
            )
            if not comp_w2.get("ok"):
                raise RuntimeError(self._format_compile_error(comp_w2, compiled_dir, "Wave 2"))

            w2_tasks = [
                asyncio.create_task(
                    self.execute_ring(
                        ring=w2,
                        compiled_dir=compiled_dir,
                        work_dir=work_dir,
                        symbol=symbol,
                        period=period,
                        company_name=company_name,
                        cfg=cfg,
                        route=route,
                        fallback_events=fallback_events,
                        rate_limit_hits_ref=rate_limit_hits_ref,
                    )
                )
                for w2 in wave2_rings
            ]
            try:
                w2_results = await asyncio.gather(*w2_tasks)
            except BaseException:
                for t in w2_tasks:
                    if not t.done():
                        t.cancel()
                await asyncio.gather(*w2_tasks, return_exceptions=True)
                raise
            hard_w2_errors: list[str] = []
            for res in w2_results:
                rk = str(res["ring"])
                sk = "3r" if rk == "3r" else "teardown"
                eff_engine = str(res.get("effective_engine") or eff_engine)
                eff_provider = str(res.get("effective_provider") or eff_provider)
                eff_pool = str(res.get("quota_pool") or eff_pool)
                eff_model = str(res.get("effective_model") or eff_model)
                ring_timings[rk] = {
                    "wall_ms": res.get("wall_ms", 0),
                    "l0_passed": res.get("l0_passed"),
                    "quota_pool": res.get("quota_pool", eff_pool),
                    "effective_model": res.get("effective_model", eff_model),
                }
                if res.get("report_path"):
                    reports[sk] = str(res["report_path"])
                elif not res.get("ok"):
                    hard_w2_errors.append(f"{sk}: {res.get('error') or 'no report generated'}")
                self._store.upsert_research_step(
                    run_id=run_id,
                    step_key=sk,
                    label="3R 框架与估值" if sk == "3r" else "财报拆解（v4.0）",
                    status="done" if res.get("ok") else "error",
                    report_path=str(res.get("report_path") or ""),
                    l0_passed=bool(res.get("l0_passed")),
                    l0_report={"failed_codes": res.get("failed_codes") or []},
                    finished_at=utc_now_iso(),
                )
            if hard_w2_errors:
                raise RuntimeError("Wave 2 执行失败: " + "; ".join(hard_w2_errors))

        all_l0_ok = all(bool(v.get("l0_passed")) for v in ring_timings.values()) if ring_timings else True
        total_wall_ms = int((time.monotonic() - t_all) * 1000) + int(prev_timing.get("wall_ms") or 0)
        timing_final = {
            "wall_ms": total_wall_ms,
            "quota_policy": cfg.get("quota_policy", "balanced"),
            "effective_engine": eff_engine,
            "effective_provider": eff_provider,
            "quota_pool": eff_pool,
            "effective_model": eff_model,
            "fallback_events": fallback_events,
            "rate_limit_hits": rate_limit_hits_ref[0],
            "rings": ring_timings,
        }
        self.write_telemetry_artifacts(
            work_dir=work_dir,
            run_id=run_id,
            symbol=symbol,
            period=period,
            status="done",
            timing=timing_final,
            reports=reports,
            risk_gate=risk_gate_snap,
        )
        l0_final = dict(prev_l0)
        l0_final.update({"all_passed": all_l0_ok, "engine": eff_engine})
        if dq_summary:
            l0_final["data_quality"] = dq_summary
        self._store.update_research_run(
            run_id,
            status="done",
            current_step="done",
            engine=eff_engine,
            archive_dir=str(work_dir),
            timing=timing_final,
            l0_summary=l0_final,
            finished_at=utc_now_iso(),
        )
        if batch_id:
            self._store.refresh_research_batch_counts(batch_id)
        return self._store.get_research_run(run_id) or {}


def aggregate_quota_stats(
    store: DeskStore,
    router: ChannelRouter,
    *,
    days: int = 14,
    group_by: str = "day",
) -> dict[str, Any]:
    """Aggregate research_runs.timing_json by quota_pool and day."""
    d_clamped = max(1, min(int(days or 14), 365))
    since = (datetime.now(timezone.utc) - timedelta(days=d_clamped)).isoformat(timespec="seconds").replace("+00:00", "Z")
    runs = store.list_research_runs_since(since_iso=since, limit=2000)
    cfg = store.get_research_fastpath_config()

    pools: dict[str, dict[str, Any]] = {}
    daily: dict[str, dict[str, dict[str, Any]]] = {}

    def _safe_int(val: Any) -> int | None:
        if isinstance(val, bool):
            return None
        try:
            return int(val)
        except (TypeError, ValueError):
            return None

    def _blank() -> dict[str, Any]:
        return {
            "run_count": 0,
            "timed_run_count": 0,
            "ring_count": 0,
            "total_wall_ms": 0,
            "avg_wall_ms": 0,
            "rate_limit_hits": 0,
            "fallback_count": 0,
        }

    for r in runs:
        tm = r.get("timing") if isinstance(r.get("timing"), dict) else {}
        pool = str(tm.get("quota_pool") or classify_quota_pool(str(r.get("engine") or ""), str(tm.get("effective_provider") or "")))
        parsed_wall = _safe_int(tm.get("wall_ms")) if ("wall_ms" in tm) else None
        has_timing = parsed_wall is not None
        wall_ms = parsed_wall if parsed_wall is not None else 0
        rings = tm.get("rings") if isinstance(tm.get("rings"), dict) else {}
        ring_cnt = len(rings) if rings else len(r.get("steps") or [])
        rl_hits = _safe_int(tm.get("rate_limit_hits")) or 0
        fb_cnt = len(tm.get("fallback_events") or []) if isinstance(tm.get("fallback_events"), list) else 0
        day_key = str(r.get("created_at") or "")[:10] or "unknown"

        for bucket in (pools.setdefault(pool, _blank()), daily.setdefault(day_key, {}).setdefault(pool, _blank())):
            bucket["run_count"] += 1
            if has_timing:
                bucket["timed_run_count"] += 1
                bucket["total_wall_ms"] += wall_ms
            bucket["ring_count"] += ring_cnt
            bucket["rate_limit_hits"] += rl_hits
            bucket["fallback_count"] += fb_cnt

    for b in pools.values():
        b["avg_wall_ms"] = int(b["total_wall_ms"] / b["timed_run_count"]) if b["timed_run_count"] else 0
    for day_map in daily.values():
        for b in day_map.values():
            b["avg_wall_ms"] = int(b["total_wall_ms"] / b["timed_run_count"]) if b["timed_run_count"] else 0

    eff_group = str(group_by or "day").strip().lower()
    return {
        "days": d_clamped,
        "group_by": eff_group,
        "quota_policy": cfg.get("quota_policy", "balanced"),
        "pools": pools,
        "daily": {} if eff_group == "pool" else daily,
        "circuit_breakers": router.snapshot_breakers(cfg),
    }
