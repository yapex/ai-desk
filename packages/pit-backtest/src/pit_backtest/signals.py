"""Strategy-agnostic precomputed filing signal table."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping

import numpy as np

from pit_backtest.dates import iso_to_i32, iso_to_ord
from pit_backtest.panel import PanelDataset

CheckpointEvaluator = Callable[[dict[str, Any], float], Mapping[str, Any]]

_TIER_CODES = {
    "REJECT": 0,
    "STANDARD": 1,
    "FORTRESS": 2,
}


@dataclass(frozen=True)
class SignalTable:
    """Flat CSR signal arrays aligned with PanelDataset.checkpoints."""

    cp_offsets: np.ndarray        # int32 [n_stocks + 1]
    decision_bar_idx: np.ndarray  # int32 [n_cps] local bar index within stock (or -1 if beyond bars)
    filed_ord: np.ndarray         # int32 [n_cps] disclosure ordinal date
    period_end_i32: np.ndarray    # int32 [n_cps] report period_end YYYYMMDD
    qualified: np.ndarray         # bool [n_cps]
    moat_broken: np.ndarray       # bool [n_cps]
    moat_intact: np.ndarray       # bool [n_cps]
    fragile_debt: np.ndarray      # bool [n_cps]
    quality_tier: np.ndarray      # int8 [n_cps] (0=REJECT, 1=STANDARD, 2=FORTRESS)
    heavy_px: np.ndarray          # float64 [n_cps] (nan if None)
    fair_px: np.ndarray           # float64 [n_cps] (nan if None)
    sell_px: np.ndarray           # float64 [n_cps] (nan if None)
    core_frac: np.ndarray         # float64 [n_cps]


def _scale_cp_shares(cp: dict[str, Any], split_mult: float) -> dict[str, Any]:
    if abs(split_mult - 1.0) <= 1e-6:
        return cp
    fin = dict(cp.get("financials") or {})
    sh = float(fin.get("total_shares") or 0.0)
    if sh > 0.0:
        fin["total_shares"] = sh * split_mult
    out = dict(cp)
    out["financials"] = fin
    return out


def build_signal_table(panel: PanelDataset, evaluator: CheckpointEvaluator) -> SignalTable:
    """Evaluate every stock's checkpoints once and store contiguous NumPy arrays."""
    n_stocks = panel.n_stocks
    cp_offsets = np.zeros(n_stocks + 1, dtype=np.int32)
    total_cps = sum(len(panel.checkpoints[s]) for s in range(n_stocks))

    decision_bar_idx = np.full(total_cps, -1, dtype=np.int32)
    filed_ord = np.zeros(total_cps, dtype=np.int32)
    period_end_i32 = np.zeros(total_cps, dtype=np.int32)
    qualified = np.zeros(total_cps, dtype=np.bool_)
    moat_broken = np.zeros(total_cps, dtype=np.bool_)
    moat_intact = np.zeros(total_cps, dtype=np.bool_)
    fragile_debt = np.zeros(total_cps, dtype=np.bool_)
    quality_tier = np.zeros(total_cps, dtype=np.int8)
    heavy_px = np.full(total_cps, np.nan, dtype=np.float64)
    fair_px = np.full(total_cps, np.nan, dtype=np.float64)
    sell_px = np.full(total_cps, np.nan, dtype=np.float64)
    core_frac = np.zeros(total_cps, dtype=np.float64)

    cursor = 0
    for s in range(n_stocks):
        b0 = int(panel.bar_offsets[s])
        b1 = int(panel.bar_offsets[s + 1])
        d_arr = panel.date_i32[b0:b1]
        sp_pref = panel.cum_split[b0:b1]
        rf_arr = panel.rf_10y[b0:b1]
        cps = panel.checkpoints[s]
        n_c = len(cps)
        cp_offsets[s] = cursor

        # Deduplicate same decision bar keeping latest period_end (matches val_backtest)
        for k in range(n_c):
            cp = cps[k]
            filed_i32 = int(cp["_filed_i32"])
            local_idx = int(np.searchsorted(d_arr, filed_i32, side="right"))
            slot = cursor + k
            filed_ord[slot] = int(cp.get("_filed_ord") or iso_to_ord(str(cp["filed_date"])))
            pe_s = str(cp.get("period_end") or "")[:10]
            period_end_i32[slot] = iso_to_i32(pe_s) if len(pe_s) == 10 else 0
            if local_idx >= len(d_arr):
                decision_bar_idx[slot] = -1
                continue
            decision_bar_idx[slot] = local_idx

            # Split multiplier strictly after filed_date through decision bar
            idx_after = local_idx - 1
            if idx_after >= 0 and sp_pref.size > 0:
                denom = float(sp_pref[idx_after])
                num = float(sp_pref[local_idx])
                split_mult = (num / denom) if denom > 0.0 else 1.0
            else:
                split_mult = 1.0
            cp_eval = _scale_cp_shares(cp, split_mult)
            rf_today = float(rf_arr[local_idx])
            ev = evaluator(cp_eval, rf_today)

            qualified[slot] = bool(ev.get("qualified", False))
            m_status = str(ev.get("moat_status") or "INTACT")
            moat_broken[slot] = m_status == "BROKEN"
            moat_intact[slot] = m_status == "INTACT"
            r_flags = ev.get("red_flags") or ()
            fragile_debt[slot] = bool(ev.get("fragile_debt", False)) or ("RED_FRAGILE_DEBT" in r_flags)
            tier_raw = str(ev.get("quality_tier") or "STANDARD")
            quality_tier[slot] = _TIER_CODES.get(tier_raw, 1)

            hl = ev.get("heavy_buy_line")
            fl = ev.get("fair_buy_line")
            sl = ev.get("sell_line")
            if hl is not None:
                heavy_px[slot] = float(hl)
            if fl is not None:
                fair_px[slot] = float(fl)
            if sl is not None:
                sell_px[slot] = float(sl)
            cf = ev.get("core_frac")
            if cf is not None:
                core_frac[slot] = float(cf)
            else:
                core_frac[slot] = 0.50 if tier_raw == "FORTRESS" else 0.0

        cursor += n_c
    cp_offsets[n_stocks] = cursor

    return SignalTable(
        cp_offsets=cp_offsets,
        decision_bar_idx=decision_bar_idx,
        filed_ord=filed_ord,
        period_end_i32=period_end_i32,
        qualified=qualified,
        moat_broken=moat_broken,
        moat_intact=moat_intact,
        fragile_debt=fragile_debt,
        quality_tier=quality_tier,
        heavy_px=heavy_px,
        fair_px=fair_px,
        sell_px=sell_px,
        core_frac=core_frac,
    )
