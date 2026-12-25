"""Configurable cohort sampling specs (rolling, fixed-date, and stratified seeded random)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Literal

import numpy as np

from pit_backtest.dates import add_calendar_months, iso_to_i32
from pit_backtest.panel import PanelDataset

SamplingMode = Literal["stratified_random", "rolling_step", "fixed_dates"]
StratumUnit = Literal["trading_days", "calendar_months", "calendar_days"]


@dataclass(frozen=True)
class CohortSamplingSpec:
    """Caller-configurable entry-date cohort specification (no hardcoded half-year)."""

    mode: SamplingMode = "stratified_random"
    stratum_unit: StratumUnit = "trading_days"
    stratum_size: int = 126
    samples_per_stratum: int = 1
    seed: int = 42
    min_horizon_trading_days: int = 126
    attach_latest_filing_as_of_entry: bool = True
    max_filing_staleness_days: int = 220
    fixed_dates: tuple[str, ...] = ()
    end_date: str | None = None
    active_window_days: int = 366


@dataclass(frozen=True)
class CohortEntry:
    stock_idx: int
    cohort_id: str
    entry_bar_idx: int  # local bar index within the stock


def _build_strata_slices(
    date_i32: np.ndarray,
    date_ord: np.ndarray,
    max_entry_idx: int,
    unit: StratumUnit,
    size: int,
) -> list[tuple[str, int, int]]:
    """Return list of (cohort_label, lo_idx, hi_idx_exclusive) within [0, max_entry_idx]."""
    if size <= 0:
        raise ValueError(f"stratum_size must be positive, got {size}")
    if max_entry_idx < 0 or date_i32.size == 0:
        return []
    limit = max_entry_idx + 1
    strata: list[tuple[str, int, int]] = []

    if unit == "trading_days":
        lo = 0
        idx = 0
        while lo < limit:
            hi = min(limit, lo + size)
            strata.append((f"td{size}_{idx:03d}_{int(date_i32[lo])}", lo, hi))
            lo = hi
            idx += 1
        return strata

    if unit == "calendar_days":
        cur_ord = int(date_ord[0])
        end_ord = int(date_ord[max_entry_idx])
        idx = 0
        while cur_ord <= end_ord:
            nxt_ord = cur_ord + size
            lo = int(np.searchsorted(date_ord[:limit], cur_ord, side="left"))
            hi = int(np.searchsorted(date_ord[:limit], nxt_ord, side="left"))
            if hi > lo:
                strata.append((f"cd{size}_{idx:03d}_{int(date_i32[lo])}", lo, hi))
            cur_ord = nxt_ord
            idx += 1
        return strata

    if unit == "calendar_months":
        d0_i32 = int(date_i32[0])
        yr = d0_i32 // 10000
        mo = (d0_i32 // 100) % 100
        end_i32 = int(date_i32[max_entry_idx])
        idx = 0
        while True:
            cur_i32 = yr * 10000 + mo * 100 + 1
            if cur_i32 > end_i32:
                break
            ny, nm = add_calendar_months(yr, mo, size)
            nxt_i32 = ny * 10000 + nm * 100 + 1
            lo = int(np.searchsorted(date_i32[:limit], cur_i32, side="left"))
            hi = int(np.searchsorted(date_i32[:limit], nxt_i32, side="left"))
            if hi > lo:
                strata.append((f"cm{size}_{idx:03d}_{yr:04d}{mo:02d}", lo, hi))
            yr, mo = ny, nm
            idx += 1
        return strata

    raise ValueError(f"Unsupported stratum_unit: {unit!r}")


def generate_cohort_entries(
    panel: PanelDataset,
    spec: CohortSamplingSpec,
    *,
    stock_indices: list[int] | None = None,
) -> list[CohortEntry]:
    """Generate deterministic cohort entries for requested stocks using CohortSamplingSpec."""
    indices = stock_indices if stock_indices is not None else list(range(panel.n_stocks))
    end_i32 = iso_to_i32(spec.end_date) if spec.end_date else None
    rng = np.random.default_rng(int(spec.seed))
    entries: list[CohortEntry] = []

    for s in indices:
        b0 = int(panel.bar_offsets[s])
        b1 = int(panel.bar_offsets[s + 1])
        if b1 <= b0:
            continue
        d_i32 = panel.date_i32[b0:b1]
        d_ord = panel.date_ord[b0:b1]
        n_bars = len(d_i32)
        eff_len = int(np.searchsorted(d_i32, end_i32, side="right")) if end_i32 is not None else n_bars
        if eff_len <= 0:
            continue

        if spec.mode == "fixed_dates":
            cps = panel.checkpoints[s]
            first_cp_d = date.fromisoformat(str(cps[0]["filed_date"])[:10]) if cps else None
            for fd in spec.fixed_dates:
                fd_i32 = iso_to_i32(fd)
                lo = int(np.searchsorted(d_i32[:eff_len], fd_i32, side="left"))
                if lo >= eff_len:
                    continue
                if spec.active_window_days > 0 and first_cp_d is not None:
                    fd_dt = date.fromisoformat(fd[:10])
                    if (first_cp_d - fd_dt).days > spec.active_window_days:
                        continue
                entries.append(CohortEntry(stock_idx=s, cohort_id=fd[:10], entry_bar_idx=lo))
            continue

        max_entry_idx = eff_len - 1 - max(0, int(spec.min_horizon_trading_days))
        if max_entry_idx < 0:
            continue
        strata = _build_strata_slices(d_i32, d_ord, max_entry_idx, spec.stratum_unit, int(spec.stratum_size))

        if spec.mode == "rolling_step":
            for lbl, lo, _hi in strata:
                entries.append(CohortEntry(stock_idx=s, cohort_id=lbl, entry_bar_idx=lo))
        elif spec.mode == "stratified_random":
            k_req = max(1, int(spec.samples_per_stratum))
            for lbl, lo, hi in strata:
                span = hi - lo
                if span <= k_req:
                    picks = list(range(lo, hi))
                else:
                    picks = sorted(int(x) for x in rng.choice(np.arange(lo, hi), size=k_req, replace=False))
                for j, p in enumerate(picks):
                    cid = lbl if k_req == 1 else f"{lbl}_s{j}"
                    entries.append(CohortEntry(stock_idx=s, cohort_id=cid, entry_bar_idx=p))
        else:
            raise ValueError(f"Unsupported sampling mode: {spec.mode!r}")

    return entries
