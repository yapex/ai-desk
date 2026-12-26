"""Unified single-account multi-stock PIT portfolio simulator (<= 10 stocks, <= 45% buy cap, 0-100% cash).

Pure standard library + NumPy, zero external project imports, zero hardcoded tickers.
Supports:
  - Endogenous moat-depth priority scoring + optional Circle-of-Competence bonus
  - Single-account NAV compounding with short-term T-bill yield on idle cash
  - Post-buy single-stock weight cap (<= 45%); rallies above cap exit only via valuation sell ladder / red lights
  - "All money is equal" opportunity swaps when cash or position slots are full
  - Staggered IPOs & cross-market exchange holidays without phantom fills
  - Multi-start half-yearly cohort evaluation against an equal-weight SP500/CSI300 benchmark
"""
from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Any, Callable, Mapping, Sequence

import numpy as np

from pit_backtest.dates import i32_to_iso, iso_to_i32, iso_to_ord
from pit_backtest.panel import DEFAULT_FEE_BPS_BY_MARKET, PanelDataset
from pit_backtest.signals import _scale_cp_shares


@dataclass
class PortfolioSignals:
    cp_offsets: np.ndarray            # int32 [n_stocks + 1]
    decision_bar_idx: np.ndarray      # int32 [total_cps]
    filed_ord: np.ndarray             # int32 [total_cps]
    period_end_i32: np.ndarray        # int32 [total_cps]
    qualified: np.ndarray             # bool  [total_cps]
    moat_broken: np.ndarray           # bool  [total_cps]
    moat_intact: np.ndarray           # bool  [total_cps]
    fragile_debt: np.ndarray          # bool  [total_cps]
    quality_tier: np.ndarray          # int8  [total_cps] (0=REJECT, 1=STANDARD, 2=FORTRESS)
    heavy_px: np.ndarray              # float64 [total_cps]
    fair_px: np.ndarray               # float64 [total_cps]
    sell_px: np.ndarray               # float64 [total_cps]
    core_frac: np.ndarray             # float64 [total_cps]
    fcf_roic: np.ndarray              # float64 [total_cps]
    fcf_to_ni: np.ndarray             # float64 [total_cps]
    neg_fcf_years: np.ndarray         # int16   [total_cps]
    net_debt_to_fcf: np.ndarray       # float64 [total_cps]
    win_years: np.ndarray             # int16   [total_cps]
    forward_certainty: np.ndarray | None = None  # float64 [total_cps]
    hard_red_trap: np.ndarray | None = None      # bool    [total_cps]


def compute_checkpoint_forward_certainty(cp: Mapping[str, Any]) -> float:
    """PIT-safe operating momentum ratio around 1.0 (revenue / op-profit / FCF vs recent 2-3 FY)."""
    fin = cp.get("financials") or {}
    fys = cp.get("fy_history") or []
    if len(fys) < 2:
        return 1.0
    rec2 = fys[-2:]
    rec3 = fys[-3:] if len(fys) >= 3 else fys[-2:]

    ttm_rev = float(fin.get("ttm_revenue") or 0.0)
    prev_revs = [float(x.get("revenue") or 0.0) for x in rec2 if float(x.get("revenue") or 0.0) > 0.0]
    rev_r = (ttm_rev / max(prev_revs)) if (ttm_rev > 0.0 and prev_revs) else 1.0

    ttm_op = float(fin.get("ttm_operating_profit") or 0.0)
    prev_ops = [float(x.get("operating_profit") or 0.0) for x in rec2 if float(x.get("operating_profit") or 0.0) > 0.0]
    if ttm_op <= 0.0 or not prev_ops:
        ttm_op = float(fin.get("ttm_net_income") or 0.0)
        prev_ops = [float(x.get("net_income") or 0.0) for x in rec2 if float(x.get("net_income") or 0.0) > 0.0]
    if ttm_op > 0.0 and prev_ops:
        op_r = ttm_op / max(prev_ops)
    elif prev_ops and ttm_op <= 0.0:
        op_r = 0.40
    else:
        op_r = 1.0

    raw_fcf = fin.get("ttm_fcf")
    pos_fcfs = sorted(float(x.get("fcf") or 0.0) for x in rec3 if float(x.get("fcf") or 0.0) > 0.0)
    med_fcf = pos_fcfs[len(pos_fcfs) // 2] if pos_fcfs else 0.0
    if raw_fcf is None:
        fcf_r = 1.0
    else:
        ttm_fcf = float(raw_fcf)
        if med_fcf > 0.0 and ttm_fcf > 0.0:
            fcf_r = ttm_fcf / med_fcf
        elif med_fcf > 0.0 and ttm_fcf <= 0.0:
            fcf_r = 0.40
        else:
            fcf_r = 1.0

    rev_c = min(1.35, max(0.50, rev_r))
    op_c = min(1.40, max(0.40, op_r))
    fcf_c = min(1.40, max(0.40, fcf_r))
    return 0.30 * rev_c + 0.40 * op_c + 0.30 * fcf_c


@dataclass
class PortfolioAlignedMatrix:
    symbols: list[str]
    markets: list[str]
    splits: list[str]
    dates_i32: np.ndarray             # int32 [T]
    dates_ord: np.ndarray             # int32 [T]
    cash_ret_mult: np.ndarray         # float64 [T] (day t-1 -> t cash T-bill compounding factor)
    bench_ret_mult: np.ndarray        # float64 [T] (50/50 US/CNH benchmark compounding factor)
    tradable: np.ndarray              # bool [T, N]
    unadj_close: np.ndarray           # float64 [T, N]
    stock_ret_mult: np.ndarray        # float64 [T, N] (1.0 when closed or before IPO)
    fee_rates: np.ndarray             # float64 [N]
    # Sparse filing activation table: global_t -> list of (stock_idx, slot, split_adj)
    filing_events: list[list[tuple[int, int, float]]]
    # Underlying signals for fast lookup
    signals: PortfolioSignals
    # First tradable bar index per stock (or T if none)
    first_bar_t: np.ndarray           # int32 [N]
    filing_ts_by_stock: list[list[tuple[int, int, float]]]
    split_ratio: np.ndarray | None = None    # float64 [T, N] (1.0 default)
    last_bar_t: np.ndarray | None = None     # int32 [N]
    delisted: np.ndarray | None = None       # bool [N]
    delisted_residual_ratio: np.ndarray | None = None  # float64 [N]


@dataclass(frozen=True)
class PortfolioConfig:
    max_positions: int = 10
    max_single_weight: float = 0.45
    fair_step_weight: float = 0.12
    heavy_step_weight: float = 0.25
    deep_heavy_ratio: float = 0.85
    deep_step_weight: float = 0.35
    standard_heavy_only: bool = False
    buy_check_stride_days: int = 0
    min_inter_trade_days: int = 5
    sell_ladder_mults: tuple[float, ...] = (1.00, 1.15, 1.30, 1.45)
    fragile_debt_exit: bool = True
    # Endogenous moat-depth decomposition weights (non-negative)
    w_fortress: float = 1.0
    w_roic: float = 1.5
    w_fcf_conv: float = 0.8
    w_stability: float = 0.8
    w_debt_safety: float = 0.8
    w_streak: float = 0.3
    # Valuation discount exponent for forward utility U = M * (fair/px)^gamma
    valuation_gamma: float = 1.2
    # Circle-of-competence gentle tie-break bonus (0.0 .. 0.15)
    familiar_symbols: tuple[str, ...] = ()
    familiar_bonus: float = 0.0
    # "All money is equal" opportunity swap controls
    enable_opportunity_swap: bool = False
    swap_hurdle_ratio: float = 1.35
    swap_min_hold_days: int = 21
    swap_only_when_full: bool = False
    # Optional buy cooldown on same stock (trading days)
    min_buy_cooldown_days: int = 0
    # Phase-2: Forward-certainty ranking/entry/swap controls (backward-compatible 0.0 / False defaults)
    certainty_exp: float = 0.0
    min_buy_certainty: float = 0.0
    deep_require_certainty: float = 0.0
    swap_in_min_certainty: float = 0.0
    swap_in_require_intact: bool = False
    swap_protect_intact_mult: float = 0.0
    swap_out_decay_certainty: float = 0.93
    # Phase-2: Passive single-stock drift ceiling (0.0 disables mechanical trimming)
    drift_trim_threshold: float = 0.0
    drift_trim_target: float = 0.40
    drift_trim_cooldown_days: int = 63
    # Phase-3 (Gate 2): Strictly causal workup_as_of <= bar_date confidence tiering & rejection
    workup_as_of_by_symbol: tuple[tuple[str, str], ...] = ()
    workup_reject_as_of_by_symbol: tuple[tuple[str, str], ...] = ()
    workup_moat_bonus: float = 0.0
    unverified_max_single_weight: float = 0.0
    # Phase-4: Hard-trap exit parity & Tier-2 broad-index parking for idle base capital
    hard_trap_exit: bool = False
    idle_tier2_weight: float = 0.0
    tier2_etf_fee_bps: float = 5.0

    def __post_init__(self) -> None:
        if not (1 <= int(self.max_positions) <= 10):
            raise ValueError(f"max_positions must be in [1, 10], got {self.max_positions}")
        if not (0.0 < float(self.max_single_weight) <= 0.45 + 1e-12):
            raise ValueError(f"max_single_weight must be in (0, 0.45], got {self.max_single_weight}")
        if not (0.0 <= float(self.familiar_bonus) <= 0.15 + 1e-12):
            raise ValueError(f"familiar_bonus must be in [0.0, 0.15], got {self.familiar_bonus}")
        for fld in ("certainty_exp", "min_buy_certainty", "deep_require_certainty", "swap_in_min_certainty", "swap_protect_intact_mult"):
            if float(getattr(self, fld)) < 0.0:
                raise ValueError(f"{fld} must be >= 0.0, got {getattr(self, fld)}")
        if float(self.drift_trim_threshold) > 0.0:
            if not (0.0 < float(self.drift_trim_target) < float(self.drift_trim_threshold) <= 1.0 + 1e-12):
                raise ValueError(
                    f"drift_trim_target ({self.drift_trim_target}) must satisfy 0 < target < threshold ({self.drift_trim_threshold}) <= 1"
                )
        if not (0.0 <= float(self.workup_moat_bonus) <= 0.25 + 1e-12):
            raise ValueError(f"workup_moat_bonus must be in [0.0, 0.25], got {self.workup_moat_bonus}")
        if float(self.unverified_max_single_weight) > 0.0:
            if not (0.0 < float(self.unverified_max_single_weight) <= float(self.max_single_weight) + 1e-12):
                raise ValueError(
                    f"unverified_max_single_weight ({self.unverified_max_single_weight}) must be in (0, max_single_weight ({self.max_single_weight})]"
                )
        for sym, d_str in self.workup_as_of_by_symbol:
            if not sym or len(str(d_str)[:10]) != 10:
                raise ValueError(f"Invalid workup_as_of entry: {(sym, d_str)!r}")
            iso_to_i32(str(d_str)[:10])
        for sym, d_str in self.workup_reject_as_of_by_symbol:
            if not sym or len(str(d_str)[:10]) != 10:
                raise ValueError(f"Invalid workup_reject_as_of entry: {(sym, d_str)!r}")
            iso_to_i32(str(d_str)[:10])
        if not (0.0 <= float(self.idle_tier2_weight) <= 1.0 + 1e-12):
            raise ValueError(f"idle_tier2_weight must be in [0.0, 1.0], got {self.idle_tier2_weight}")
        if float(self.tier2_etf_fee_bps) < 0.0:
            raise ValueError(f"tier2_etf_fee_bps must be >= 0.0, got {self.tier2_etf_fee_bps}")


def build_portfolio_signals(
    panel: PanelDataset,
    eval_fn: Callable[[dict[str, Any], float], Mapping[str, Any]],
) -> PortfolioSignals:
    """Evaluate all PIT checkpoints across panel into flat NumPy arrays with endogenous moat metrics."""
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
    fcf_roic = np.zeros(total_cps, dtype=np.float64)
    fcf_to_ni = np.zeros(total_cps, dtype=np.float64)
    neg_fcf_years = np.zeros(total_cps, dtype=np.int16)
    net_debt_to_fcf = np.full(total_cps, 99.0, dtype=np.float64)
    win_years = np.zeros(total_cps, dtype=np.int16)
    forward_certainty = np.ones(total_cps, dtype=np.float64)
    hard_red_trap = np.zeros(total_cps, dtype=np.bool_)

    cursor = 0
    for s in range(n_stocks):
        b0 = int(panel.bar_offsets[s])
        b1 = int(panel.bar_offsets[s + 1])
        d_arr = panel.date_i32[b0:b1]
        sp_pref = panel.cum_split[b0:b1]
        rf_arr = panel.rf_10y[b0:b1]
        cps = panel.checkpoints[s]
        cp_offsets[s] = cursor

        for k, cp in enumerate(cps):
            slot = cursor + k
            filed_i32 = int(cp["_filed_i32"])
            local_idx = int(np.searchsorted(d_arr, filed_i32, side="right"))
            filed_ord[slot] = int(cp.get("_filed_ord") or iso_to_ord(str(cp["filed_date"])))
            pe_s = str(cp.get("period_end") or "")[:10]
            period_end_i32[slot] = iso_to_i32(pe_s) if len(pe_s) == 10 else 0
            if local_idx >= len(d_arr):
                decision_bar_idx[slot] = -1
                continue
            decision_bar_idx[slot] = local_idx

            idx_after = local_idx - 1
            if idx_after >= 0 and sp_pref.size > 0:
                denom = float(sp_pref[idx_after])
                num = float(sp_pref[local_idx])
                split_mult = (num / denom) if denom > 0.0 else 1.0
            else:
                split_mult = 1.0
            cp_eval = _scale_cp_shares(cp, split_mult)
            ev = eval_fn(cp_eval, float(rf_arr[local_idx]))

            q_ok = bool(ev.get("qualified", False))
            m_stat = str(ev.get("moat_status") or "").upper()
            q_tier_s = str(ev.get("quality_tier") or "").upper()
            rflags = ev.get("red_flags") or ()
            qualified[slot] = q_ok
            moat_broken[slot] = m_stat == "BROKEN"
            moat_intact[slot] = m_stat == "INTACT"
            fragile_debt[slot] = "RED_FRAGILE_DEBT" in rflags
            quality_tier[slot] = 2 if q_tier_s == "FORTRESS" else (1 if q_tier_s == "STANDARD" else 0)
            cf_raw = ev.get("core_frac")
            core_frac[slot] = float(cf_raw) if cf_raw is not None else (0.50 if q_tier_s == "FORTRESS" else 0.0)

            hp = ev.get("heavy_buy_line")
            fp = ev.get("fair_buy_line")
            sp = ev.get("sell_line")
            if isinstance(hp, (int, float)) and math.isfinite(hp) and hp > 0.0:
                heavy_px[slot] = float(hp)
            if isinstance(fp, (int, float)) and math.isfinite(fp) and fp > 0.0:
                fair_px[slot] = float(fp)
            if isinstance(sp, (int, float)) and math.isfinite(sp) and sp > 0.0:
                sell_px[slot] = float(sp)

            m = ev.get("metrics") or {}
            fcf_roic[slot] = float(m.get("median_fcf_roic") or 0.0)
            raw_f2n = m.get("fcf_to_ni")
            if raw_f2n is None:
                raw_f2n = m.get("sum_fcf_to_ni")
            fcf_to_ni[slot] = float(raw_f2n) if raw_f2n is not None else 0.0
            neg_fcf_years[slot] = int(m.get("neg_fcf_years") or 0)
            nd_f = m.get("net_debt_to_fcf")
            net_debt_to_fcf[slot] = float(nd_f) if nd_f is not None else 99.0
            hard_red_trap[slot] = (
                ("RED_CASH_DEBT_MISMATCH" in rflags)
                or ("RED_WORKING_CAPITAL_TRAP" in rflags)
                or (("RED_GOODWILL_BLOAT" in rflags) and float(net_debt_to_fcf[slot]) > 1.5)
            )
            wy = m.get("win_years")
            if wy is None:
                wy = min(8, int(m["fy_count"])) if m.get("fy_count") is not None else min(8, len(cp.get("fy_history") or ()))
            win_years[slot] = int(wy)
            forward_certainty[slot] = compute_checkpoint_forward_certainty(cp_eval)

        cursor += len(cps)
    cp_offsets[n_stocks] = cursor
    return PortfolioSignals(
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
        fcf_roic=fcf_roic,
        fcf_to_ni=fcf_to_ni,
        neg_fcf_years=neg_fcf_years,
        net_debt_to_fcf=net_debt_to_fcf,
        win_years=win_years,
        forward_certainty=forward_certainty,
        hard_red_trap=hard_red_trap,
    )


def align_portfolio_panel(
    panel: PanelDataset,
    signals: PortfolioSignals,
    *,
    stock_indices: Sequence[int] | None = None,
    fee_bps_by_market: Mapping[str, float] | None = None,
    fee_bps_override: float | None = None,
    ignore_fx: bool = True,
    cash_market: str = "us",
    bench_mode: str = "50_50",
) -> PortfolioAlignedMatrix:
    """Align selected stocks onto the union trading calendar with holiday-safe return steps."""
    idxs = list(range(panel.n_stocks)) if stock_indices is None else [int(i) for i in stock_indices]
    if not idxs:
        raise ValueError("Cannot align empty stock list")
    all_dates = sorted({int(d) for s in idxs for d in panel.date_i32[int(panel.bar_offsets[s]):int(panel.bar_offsets[s + 1])]})
    t_len = len(all_dates)
    n_sel = len(idxs)
    dates_i32 = np.array(all_dates, dtype=np.int32)
    dates_ord = np.array([iso_to_ord(i32_to_iso(int(d))) for d in all_dates], dtype=np.int32)
    date_to_t = {int(d): i for i, d in enumerate(all_dates)}

    fmap = fee_bps_by_market if fee_bps_by_market is not None else DEFAULT_FEE_BPS_BY_MARKET
    tradable = np.zeros((t_len, n_sel), dtype=np.bool_)
    unadj_close = np.full((t_len, n_sel), np.nan, dtype=np.float64)
    stock_ret_mult = np.ones((t_len, n_sel), dtype=np.float64)
    split_ratio_mat = np.ones((t_len, n_sel), dtype=np.float64)
    fee_rates = np.zeros(n_sel, dtype=np.float64)
    first_bar_t = np.full(n_sel, t_len, dtype=np.int32)
    last_bar_t = np.full(n_sel, -1, dtype=np.int32)
    delisted_arr = np.zeros(n_sel, dtype=np.bool_)
    delisted_resid_arr = np.ones(n_sel, dtype=np.float64)
    filing_events: list[list[tuple[int, int, float]]] = [[] for _ in range(t_len)]
    filing_ts_by_stock: list[list[tuple[int, int, float]]] = [[] for _ in range(n_sel)]

    us_rep = next((s for s in idxs if panel.markets[s] == "us"), None)
    cn_rep = next((s for s in idxs if panel.markets[s] in ("cn", "hk")), None)
    us_t2_mult = np.ones(t_len, dtype=np.float64)
    cn_t2_mult = np.ones(t_len, dtype=np.float64)
    cash_rf_daily = np.full(t_len, 0.02, dtype=np.float64)

    def _fill_rep_mult(rep_s: int, out_arr: np.ndarray) -> None:
        b0 = int(panel.bar_offsets[rep_s])
        b1 = int(panel.bar_offsets[rep_s + 1])
        prev_t2 = float(panel.cum_tier2_tr[b0])
        last_pos = -1
        for k in range(b0, b1):
            ti = date_to_t[int(panel.date_i32[k])]
            cur_t2 = float(panel.cum_tier2_tr[k])
            if last_pos >= 0 and prev_t2 > 0.0:
                out_arr[ti] = cur_t2 / prev_t2
            prev_t2 = cur_t2
            last_pos = ti

    if us_rep is not None:
        _fill_rep_mult(us_rep, us_t2_mult)
    if cn_rep is not None:
        _fill_rep_mult(cn_rep, cn_t2_mult)

    # Market weights for market_matched benchmark and cash rates
    n_us_sel = sum(1 for s in idxs if panel.markets[s] == "us")
    n_cnhk_sel = sum(1 for s in idxs if panel.markets[s] in ("cn", "hk"))
    w_us = (n_us_sel / float(n_us_sel + n_cnhk_sel)) if (n_us_sel + n_cnhk_sel) > 0 else 0.5
    w_cnhk = 1.0 - w_us

    def _cash_series_for(src_s: int) -> np.ndarray:
        b0_c = int(panel.bar_offsets[src_s])
        b1_c = int(panel.bar_offsets[src_s + 1])
        c_dates = panel.date_i32[b0_c:b1_c]
        c_vals = panel.cash_rf[b0_c:b1_c]
        c_idx = np.searchsorted(c_dates, dates_i32, side="right") - 1
        c_idx = np.clip(c_idx, 0, len(c_vals) - 1)
        return np.maximum(0.0, c_vals[c_idx].astype(np.float64))

    # Idle cash yield source: 'us' | 'cn' | 'hk' | 'market_matched' | 'auto'
    want_cm = str(cash_market or "us").lower()
    if want_cm in ("market_matched", "auto"):
        us_c_src = us_rep if us_rep is not None else next((s for s in range(panel.n_stocks) if panel.markets[s] == "us"), None)
        cn_c_src = cn_rep if cn_rep is not None else next((s for s in range(panel.n_stocks) if panel.markets[s] in ("cn", "hk")), None)
        if us_c_src is not None and cn_c_src is not None:
            cash_rf_daily = w_us * _cash_series_for(us_c_src) + w_cnhk * _cash_series_for(cn_c_src)
        elif us_c_src is not None:
            cash_rf_daily = _cash_series_for(us_c_src)
        elif cn_c_src is not None:
            cash_rf_daily = _cash_series_for(cn_c_src)
    else:
        cash_src = next((s for s in idxs if panel.markets[s] == want_cm), None)
        if cash_src is None:
            cash_src = next((s for s in range(panel.n_stocks) if panel.markets[s] == want_cm), None)
        if cash_src is None:
            cash_src = us_rep if us_rep is not None else cn_rep
        if cash_src is not None:
            cash_rf_daily = _cash_series_for(cash_src)

    cash_ret_mult = np.ones(t_len, dtype=np.float64)
    for ti in range(1, t_len):
        cal_days = max(0, int(dates_ord[ti]) - int(dates_ord[ti - 1]))
        cash_ret_mult[ti] = (1.0 + cash_rf_daily[ti - 1]) ** (cal_days / 365.25)

    want_bm = str(bench_mode or "50_50").lower()
    if us_rep is not None and cn_rep is not None:
        if want_bm == "market_matched":
            bench_ret_mult = w_us * us_t2_mult + w_cnhk * cn_t2_mult
        else:
            bench_ret_mult = 0.5 * us_t2_mult + 0.5 * cn_t2_mult
    elif us_rep is not None:
        bench_ret_mult = us_t2_mult
    else:
        bench_ret_mult = cn_t2_mult

    symbols: list[str] = []
    markets: list[str] = []
    splits: list[str] = []
    for col, s in enumerate(idxs):
        sym = panel.symbols[s]
        mkt = panel.markets[s]
        symbols.append(sym)
        markets.append(mkt)
        splits.append(panel.splits[s])
        fee_rates[col] = (float(fee_bps_override) if fee_bps_override is not None else float(fmap.get(mkt, 0.0))) / 10000.0
        delisted_arr[col] = bool(panel.delisted[s])
        delisted_resid_arr[col] = float(panel.delisted_residual_ratio[s])

        b0 = int(panel.bar_offsets[s])
        b1 = int(panel.bar_offsets[s + 1])
        if b1 <= b0:
            continue
        prev_cs = float(panel.cum_stock_tr[b0])
        prev_adj = float(panel.adj_close[b0])
        first_ti = date_to_t[int(panel.date_i32[b0])]
        last_ti = date_to_t[int(panel.date_i32[b1 - 1])]
        first_bar_t[col] = first_ti
        last_bar_t[col] = last_ti
        for k in range(b0, b1):
            ti = date_to_t[int(panel.date_i32[k])]
            tradable[ti, col] = True
            unadj_close[ti, col] = float(panel.unadj_close[k])
            sr_k = float(panel.split_ratio[k])
            if sr_k > 0.0:
                split_ratio_mat[ti, col] = sr_k
            if ignore_fx:
                cur_adj = float(panel.adj_close[k])
                if k > b0 and prev_adj > 0.0 and cur_adj > 0.0:
                    stock_ret_mult[ti, col] = cur_adj / prev_adj
                prev_adj = cur_adj
            else:
                cur_cs = float(panel.cum_stock_tr[k])
                if k > b0 and prev_cs > 0.0:
                    stock_ret_mult[ti, col] = cur_cs / prev_cs
                prev_cs = cur_cs

        # Map each checkpoint slot to its global date index t (latest period_end wins on collision)
        c0 = int(signals.cp_offsets[s])
        c1 = int(signals.cp_offsets[s + 1])
        by_t: dict[int, tuple[int, int]] = {}  # ti -> (pe_i32, slot)
        for slot in range(c0, c1):
            dec = int(signals.decision_bar_idx[slot])
            if dec < 0 or b0 + dec >= b1:
                continue
            ti = date_to_t[int(panel.date_i32[b0 + dec])]
            pe = int(signals.period_end_i32[slot])
            prev = by_t.get(ti)
            if prev is None or pe >= prev[0]:
                by_t[ti] = (pe, slot)
        for ti in sorted(by_t.keys()):
            _pe, slot = by_t[ti]
            filing_events[ti].append((col, slot, 1.0))
            filing_ts_by_stock[col].append((ti, slot, 1.0))

    sig_out = signals
    if sig_out.forward_certainty is None:
        fc = np.ones(int(signals.cp_offsets[-1]), dtype=np.float64)
        for s_i in range(panel.n_stocks):
            c0_i = int(signals.cp_offsets[s_i])
            for k_i, cp_i in enumerate(panel.checkpoints[s_i]):
                fc[c0_i + k_i] = compute_checkpoint_forward_certainty(cp_i)
        sig_out = replace(signals, forward_certainty=fc)

    return PortfolioAlignedMatrix(
        symbols=symbols,
        markets=markets,
        splits=splits,
        dates_i32=dates_i32,
        dates_ord=dates_ord,
        cash_ret_mult=cash_ret_mult,
        bench_ret_mult=bench_ret_mult,
        tradable=tradable,
        unadj_close=unadj_close,
        stock_ret_mult=stock_ret_mult,
        fee_rates=fee_rates,
        filing_events=filing_events,
        signals=sig_out,
        first_bar_t=first_bar_t,
        filing_ts_by_stock=filing_ts_by_stock,
        split_ratio=split_ratio_mat,
        last_bar_t=last_bar_t,
        delisted=delisted_arr,
        delisted_residual_ratio=delisted_resid_arr,
    )


def _compute_moat_score(
    sig: PortfolioSignals,
    slot: int,
    fortress_streak: int,
    cfg: PortfolioConfig,
    is_familiar: bool,
) -> float:
    tier_term = 1.0 if int(sig.quality_tier[slot]) == 2 else 0.0
    roic_term = max(0.0, min(1.0, float(sig.fcf_roic[slot]) / 0.35))
    conv_term = max(0.0, min(1.0, float(sig.fcf_to_ni[slot]) / 1.10))
    wy = max(1, int(sig.win_years[slot]))
    stab_term = max(0.0, min(1.0, 1.0 - float(sig.neg_fcf_years[slot]) / float(wy)))
    nd = float(sig.net_debt_to_fcf[slot])
    debt_term = 1.0 if nd <= 0.0 else max(0.0, min(1.0, 1.0 - nd / 3.5))
    streak_term = max(0.0, min(1.0, float(fortress_streak) / 12.0))
    raw = (
        0.5
        + cfg.w_fortress * tier_term
        + cfg.w_roic * roic_term
        + cfg.w_fcf_conv * conv_term
        + cfg.w_stability * stab_term
        + cfg.w_debt_safety * debt_term
        + cfg.w_streak * streak_term
    )
    if is_familiar and cfg.familiar_bonus > 0.0:
        raw *= (1.0 + float(cfg.familiar_bonus))
    return raw


def simulate_portfolio_fast(
    aligned: PortfolioAlignedMatrix,
    cfg: PortfolioConfig,
    *,
    start_t: int = 0,
    end_t: int | None = None,
    record_trades: bool = False,
    record_daily: bool = False,
) -> dict[str, Any]:
    """Run unified single-account multi-stock PIT portfolio simulation."""
    t_len, n_sel = aligned.unadj_close.shape
    s_t = max(0, min(t_len - 1, int(start_t)))
    e_t = (t_len - 1) if end_t is None else min(t_len - 1, int(end_t))
    if e_t < s_t:
        raise ValueError("end_t < start_t")

    sig = aligned.signals
    fam_set = set(cfg.familiar_symbols)
    is_fam = [sym in fam_set for sym in aligned.symbols]
    workup_map: dict[str, int] = {}
    for w_sym, w_dt in cfg.workup_as_of_by_symbol:
        w_i = iso_to_i32(str(w_dt)[:10])
        prev_w = workup_map.get(w_sym)
        if prev_w is None or w_i < prev_w:
            workup_map[w_sym] = w_i
    workup_i32 = [workup_map.get(sym, 99999999) for sym in aligned.symbols]
    reject_map: dict[str, int] = {}
    for r_sym, r_dt in cfg.workup_reject_as_of_by_symbol:
        r_i = iso_to_i32(str(r_dt)[:10])
        prev_r = reject_map.get(r_sym)
        if prev_r is None or r_i < prev_r:
            reject_map[r_sym] = r_i
    reject_i32 = [reject_map.get(sym, 99999999) for sym in aligned.symbols]
    w_bonus = float(cfg.workup_moat_bonus)
    unver_cap = float(cfg.unverified_max_single_weight)

    # Per-stock live anchor state (updated ONLY when a filing arrives at t <= e_t)
    anc_qual = [False] * n_sel
    anc_intact = [False] * n_sel
    anc_broken = [False] * n_sel
    anc_fragile = [False] * n_sel
    anc_hard_trap = [False] * n_sel
    anc_tier = [0] * n_sel
    anc_heavy = [math.nan] * n_sel
    anc_fair = [math.nan] * n_sel
    anc_sell = [math.nan] * n_sel
    anc_core = [0.0] * n_sel
    anc_slot = [-1] * n_sel
    anc_moat = [0.0] * n_sel
    anc_cert = [1.0] * n_sel
    fort_streak = [0] * n_sel
    # Split-adjusted cumulative sell anchor multiplier tracker (tracks unadj ratio on active holdings)
    last_trade_t = [-999999] * n_sel
    last_buy_t = [-999999] * n_sel
    entry_t = [-1] * n_sel
    window_bought = [False] * n_sel
    ladder_done = [0] * n_sel

    pos_val = np.zeros(n_sel, dtype=np.float64)
    pos_cost_val = np.zeros(n_sel, dtype=np.float64)  # tracks remaining held slice vs original cost basis for core floor
    idle_t2_w = float(cfg.idle_tier2_weight)
    etf_fee = float(cfg.tier2_etf_fee_bps) / 10000.0
    tier2_val = idle_t2_w
    cash = 1.0 - idle_t2_w
    lad = cfg.sell_ladder_mults
    n_steps = len(lad)
    stride = max(0, int(cfg.buy_check_stride_days))
    max_pos = int(cfg.max_positions)
    cap_w = float(cfg.max_single_weight)

    # Pre-attach latest filing strictly < s_t (staleness <= 220 days), hydrating full fort_streak and split adjustment
    s_ord = int(aligned.dates_ord[s_t])
    for col in range(n_sel):
        fs = aligned.filing_ts_by_stock[col]
        lat_ti = -1
        lat_slot = -1
        streak = 0
        for ti, slot, _sp in fs:
            if ti < s_t:
                lat_ti = ti
                lat_slot = slot
                if bool(sig.qualified[slot]) and not bool(sig.moat_broken[slot]) and bool(sig.moat_intact[slot]) and int(sig.quality_tier[slot]) == 2:
                    streak += 1
                else:
                    streak = 0
            else:
                break
        if lat_slot >= 0 and (s_ord - int(sig.filed_ord[lat_slot])) <= 220:
            sp_adj = 1.0
            if aligned.split_ratio is not None and lat_ti + 1 <= s_t:
                sp_prod = float(np.prod(aligned.split_ratio[lat_ti + 1 : s_t + 1, col]))
                if math.isfinite(sp_prod) and sp_prod > 0.0:
                    sp_adj = sp_prod
            q_ok = bool(sig.qualified[lat_slot])
            m_int = bool(sig.moat_intact[lat_slot])
            q_tr = int(sig.quality_tier[lat_slot])
            anc_qual[col] = q_ok
            anc_intact[col] = m_int
            anc_broken[col] = bool(sig.moat_broken[lat_slot])
            anc_fragile[col] = bool(sig.fragile_debt[lat_slot])
            anc_hard_trap[col] = bool(sig.hard_red_trap[lat_slot]) if sig.hard_red_trap is not None else False
            anc_tier[col] = q_tr
            anc_heavy[col] = float(sig.heavy_px[lat_slot]) / sp_adj if math.isfinite(float(sig.heavy_px[lat_slot])) else math.nan
            anc_fair[col] = float(sig.fair_px[lat_slot]) / sp_adj if math.isfinite(float(sig.fair_px[lat_slot])) else math.nan
            anc_sell[col] = float(sig.sell_px[lat_slot]) / sp_adj if math.isfinite(float(sig.sell_px[lat_slot])) else math.nan
            anc_core[col] = float(sig.core_frac[lat_slot])
            anc_slot[col] = lat_slot
            anc_cert[col] = float(sig.forward_certainty[lat_slot]) if sig.forward_certainty is not None else 1.0
            fort_streak[col] = streak
            anc_moat[col] = _compute_moat_score(sig, lat_slot, fort_streak[col], cfg, is_fam[col]) if q_ok and not anc_broken[col] else 0.0

    sim_len = e_t - s_t + 1
    nav_curve = np.empty(sim_len, dtype=np.float64)
    bench_curve = np.empty(sim_len, dtype=np.float64)
    cash_w_curve = np.empty(sim_len, dtype=np.float64)
    tier2_w_curve = np.empty(sim_len, dtype=np.float64)
    bench_val = 1.0
    max_holdings = 0
    max_sw_obs = 0.0
    trades_out: list[dict[str, Any]] = []
    trades_count = 0
    swap_count = 0
    daily_snapshots: list[dict[str, Any]] = []

    def _sell_slice(col: int, ti: int, frac: float, side: str, nav_now: float, *, park_in_tier2: bool = False) -> float:
        nonlocal cash, tier2_val, trades_count
        val = float(pos_val[col])
        if val <= 1e-12 or frac <= 1e-12:
            return 0.0
        eff = min(1.0, max(0.0, frac))
        gross = val * eff
        net = gross * (1.0 - aligned.fee_rates[col])
        pos_val[col] = val - gross
        pos_cost_val[col] *= (1.0 - eff)
        if park_in_tier2 and idle_t2_w > 0.0:
            to_t2 = net * idle_t2_w
            tier2_val += to_t2 * (1.0 - etf_fee)
            cash += net - to_t2
        else:
            cash += net
        if pos_val[col] <= 1e-9:
            pos_val[col] = 0.0
            pos_cost_val[col] = 0.0
            ladder_done[col] = 0
            entry_t[col] = -1
        last_trade_t[col] = ti
        trades_count += 1
        if record_trades:
            trades_out.append({
                "date": i32_to_iso(int(aligned.dates_i32[ti])),
                "symbol": aligned.symbols[col],
                "side": side,
                "price": round(float(aligned.unadj_close[ti, col]), 4),
                "amount": round(gross / max(nav_now, 1e-12), 4),
                "post_weight": round(float(pos_val[col]) / max(nav_now, 1e-12), 4),
            })
        return net

    for ti in range(s_t, e_t + 1):
        if ti > s_t:
            cash *= float(aligned.cash_ret_mult[ti])
            if idle_t2_w > 0.0:
                tier2_val *= float(aligned.bench_ret_mult[ti])
            pos_val *= aligned.stock_ret_mult[ti]
            bench_val *= float(aligned.bench_ret_mult[ti])
            if aligned.split_ratio is not None:
                sr_row = aligned.split_ratio[ti]
                sp_cols = np.flatnonzero(np.abs(sr_row - 1.0) > 1e-6)
                for sp_c in sp_cols:
                    sr_v = float(sr_row[sp_c])
                    if sr_v > 0.0 and aligned.tradable[ti, sp_c]:
                        if math.isfinite(anc_heavy[sp_c]):
                            anc_heavy[sp_c] /= sr_v
                        if math.isfinite(anc_fair[sp_c]):
                            anc_fair[sp_c] /= sr_v
                        if math.isfinite(anc_sell[sp_c]):
                            anc_sell[sp_c] /= sr_v

        filing_today: set[int] = set()
        for col, slot, _sp in aligned.filing_events[ti]:
            filing_today.add(col)
            window_bought[col] = False
            q_ok = bool(sig.qualified[slot])
            m_int = bool(sig.moat_intact[slot])
            m_brk = bool(sig.moat_broken[slot])
            is_frg = bool(sig.fragile_debt[slot])
            q_tr = int(sig.quality_tier[slot])
            anc_qual[col] = q_ok
            anc_intact[col] = m_int
            anc_broken[col] = m_brk
            anc_fragile[col] = is_frg
            anc_hard_trap[col] = bool(sig.hard_red_trap[slot]) if sig.hard_red_trap is not None else False
            anc_tier[col] = q_tr
            anc_heavy[col] = float(sig.heavy_px[slot])
            anc_fair[col] = float(sig.fair_px[slot])
            anc_sell[col] = float(sig.sell_px[slot])
            anc_core[col] = float(sig.core_frac[slot])
            anc_slot[col] = slot
            anc_cert[col] = float(sig.forward_certainty[slot]) if sig.forward_certainty is not None else 1.0
            if q_ok and not m_brk and m_int and q_tr == 2:
                fort_streak[col] += 1
            else:
                fort_streak[col] = 0
            anc_moat[col] = _compute_moat_score(sig, slot, fort_streak[col], cfg, is_fam[col]) if (q_ok and not m_brk) else 0.0

        cur_d_i32 = int(aligned.dates_i32[ti])
        nav_now = cash + tier2_val + float(pos_val.sum())

        # 1) Red-light & delisting exits on held stocks
        held_idxs = np.flatnonzero(pos_val > 1e-12)
        for col in held_idxs:
            if (
                aligned.delisted is not None
                and aligned.last_bar_t is not None
                and aligned.delisted_residual_ratio is not None
                and bool(aligned.delisted[col])
                and ti == int(aligned.last_bar_t[col])
                and ti < e_t
            ):
                resid = max(0.0, float(aligned.delisted_residual_ratio[col]))
                if resid <= 1e-12:
                    gross_loss = float(pos_val[col])
                    pos_val[col] = 0.0
                    pos_cost_val[col] = 0.0
                    ladder_done[col] = 0
                    entry_t[col] = -1
                    last_trade_t[col] = ti
                    trades_count += 1
                    if record_trades:
                        trades_out.append({
                            "date": i32_to_iso(int(aligned.dates_i32[ti])),
                            "symbol": aligned.symbols[col],
                            "side": "SELL_DELISTED",
                            "price": 0.0,
                            "amount": round(gross_loss / max(nav_now, 1e-12), 4),
                            "post_weight": 0.0,
                        })
                else:
                    pos_val[col] *= resid
                    _sell_slice(col, ti, 1.0, "SELL_DELISTED", nav_now, park_in_tier2=True)
                continue
            if not aligned.tradable[ti, col]:
                continue
            if anc_broken[col] and col in filing_today:
                _sell_slice(col, ti, 1.0, "SELL_MOAT_BROKEN", nav_now, park_in_tier2=True)
            elif cfg.fragile_debt_exit and anc_fragile[col] and col in filing_today:
                _sell_slice(col, ti, 1.0, "SELL_FRAGILE_DEBT", nav_now, park_in_tier2=True)
            elif cfg.hard_trap_exit and anc_hard_trap[col] and col in filing_today:
                _sell_slice(col, ti, 1.0, "SELL_HARD_RED_TRAP", nav_now, park_in_tier2=True)
            elif cur_d_i32 >= reject_i32[col]:
                _sell_slice(col, ti, 1.0, "SELL_WORKUP_REJECT", nav_now, park_in_tier2=True)

        # 2) 4-step valuation sell ladder (exact parity with kernel.py: multi-step gap jump + FORTRESS core_frac floor)
        nav_now = cash + tier2_val + float(pos_val.sum())
        held_idxs = np.flatnonzero(pos_val > 1e-12)
        for col in held_idxs:
            if not aligned.tradable[ti, col]:
                continue
            sl = anc_sell[col]
            if not math.isfinite(sl) or sl <= 0.0:
                continue
            if ti - last_trade_t[col] < cfg.min_inter_trade_days:
                continue
            px = float(aligned.unadj_close[ti, col])
            done = ladder_done[col]
            if done >= n_steps:
                continue
            hit_level = sum(1 for mult in lad if px >= sl * float(mult))
            if hit_level > done:
                c_floor = anc_core[col] if anc_tier[col] == 2 else 0.0
                r_prev = 1.0 - (1.0 - c_floor) * (done / float(n_steps))
                r_next = 1.0 - (1.0 - c_floor) * (hit_level / float(n_steps))
                sell_frac = min(1.0, max(0.0, (r_prev - r_next) / r_prev)) if r_prev > 1e-12 else 0.0
                if sell_frac > 1e-9:
                    _sell_slice(col, ti, sell_frac, f"SELL_L{hit_level}", nav_now)
                if pos_val[col] > 1e-9:
                    ladder_done[col] = hit_level

        # 2.5) Passive single-stock drift ceiling (optional; 0.0 disables mechanical trimming)
        if cfg.drift_trim_threshold > 0.0:
            nav_now = cash + tier2_val + float(pos_val.sum())
            held_idxs = np.flatnonzero(pos_val > 1e-12)
            thresh_w = float(cfg.drift_trim_threshold)
            target_w = float(cfg.drift_trim_target)
            trim_cd = int(cfg.drift_trim_cooldown_days)
            for col in held_idxs:
                if not aligned.tradable[ti, col]:
                    continue
                if ti - last_trade_t[col] < trim_cd:
                    continue
                cur_w = float(pos_val[col]) / max(nav_now, 1e-12)
                if cur_w > thresh_w:
                    fee_c = float(aligned.fee_rates[col])
                    gross = (cur_w - target_w) * nav_now / max(1e-9, 1.0 - target_w * fee_c)
                    trim_frac = min(1.0, max(0.0, gross / max(float(pos_val[col]), 1e-12)))
                    if trim_frac > 1e-4:
                        _sell_slice(col, ti, trim_frac, "SELL_DRIFT_TRIM", nav_now)
                        nav_now = cash + tier2_val + float(pos_val.sum())

        # 3) Candidate discovery & moat-depth ranking (plus familiarity tie-break & causal workup_as_of gate)
        check_all = (stride > 0 and (ti - s_t) % stride == 0)
        cand_cols = filing_today if stride == 0 else (range(n_sel) if check_all else filing_today)
        candidates: list[tuple[float, float, int, str, float, float]] = []  # (utility, moat, col, side, desired_step_w, eff_cap_w)
        c_exp = float(cfg.certainty_exp)
        for col in cand_cols:
            if cur_d_i32 >= reject_i32[col]:
                continue
            if not aligned.tradable[ti, col]:
                continue
            if not anc_qual[col] or not anc_intact[col] or anc_broken[col] or anc_fragile[col]:
                continue
            if cfg.min_buy_certainty > 0.0 and anc_cert[col] < float(cfg.min_buy_certainty):
                continue
            if ti - last_trade_t[col] < cfg.min_inter_trade_days:
                continue
            if ti - last_buy_t[col] < cfg.min_buy_cooldown_days:
                continue
            if stride == 0 and window_bought[col]:
                continue
            px = float(aligned.unadj_close[ti, col])
            fp = anc_fair[col]
            hp = anc_heavy[col]
            if not (math.isfinite(px) and px > 0.0 and math.isfinite(fp) and fp > 0.0):
                continue
            in_heavy = math.isfinite(hp) and hp > 0.0 and px <= hp
            in_deep = in_heavy and cfg.deep_heavy_ratio > 0.0 and px <= hp * cfg.deep_heavy_ratio
            in_fair = px <= fp
            if not in_fair:
                continue
            if cfg.standard_heavy_only and anc_tier[col] < 2 and not in_heavy:
                continue
            if in_deep and cfg.deep_require_certainty > 0.0 and (
                anc_cert[col] < float(cfg.deep_require_certainty)
                or anc_tier[col] < 2
                or not anc_intact[col]
            ):
                in_deep = False
            if in_deep:
                side = "BUY_DEEP"
                step_w = float(cfg.deep_step_weight)
            elif in_heavy:
                side = "BUY_HEAVY"
                step_w = float(cfg.heavy_step_weight)
            else:
                side = "BUY_FAIR"
                step_w = float(cfg.fair_step_weight)
            is_verified = cur_d_i32 >= workup_i32[col]
            eff_cap_w = cap_w if (is_verified or unver_cap <= 0.0) else min(cap_w, unver_cap)
            cur_w = float(pos_val[col]) / max(nav_now, 1e-12)
            if cur_w >= eff_cap_w - 0.005:
                continue
            moat_sc = anc_moat[col] * ((1.0 + w_bonus) if (is_verified and w_bonus > 0.0) else 1.0)
            cert_f = (max(0.2, anc_cert[col]) ** c_exp) if c_exp > 0.0 else 1.0
            util = moat_sc * cert_f * ((fp / px) ** float(cfg.valuation_gamma))
            candidates.append((util, moat_sc, col, side, step_w, eff_cap_w))

        if candidates:
            candidates.sort(key=lambda x: (x[0], x[1], -x[2]), reverse=True)
            for util_c, _m_c, col, side, step_w, eff_cap_w in candidates:
                nav_now = cash + tier2_val + float(pos_val.sum())
                held_mask = pos_val > 1e-12
                n_held = int(held_mask.sum())
                already_held = bool(held_mask[col])
                cur_w = float(pos_val[col]) / max(nav_now, 1e-12)
                target_add_w = min(step_w, eff_cap_w - cur_w)
                if target_add_w < 0.01:
                    continue
                target_add_val = target_add_w * nav_now

                # Draw needed buy funding from parked Tier-2 ETF bucket before considering stock swaps
                avail_liquid = cash + tier2_val * (1.0 - etf_fee)
                need_slot = (not already_held) and (n_held >= max_pos)
                need_cash = avail_liquid < target_add_val * (1.0 + aligned.fee_rates[col]) - 1e-9
                if need_slot or need_cash:
                    swap_in_ok = (
                        (not cfg.swap_in_require_intact or anc_intact[col])
                        and (cfg.swap_in_min_certainty <= 0.0 or anc_cert[col] >= float(cfg.swap_in_min_certainty))
                    )
                    if swap_in_ok and cfg.enable_opportunity_swap and ((not cfg.swap_only_when_full) or need_slot or avail_liquid < 0.02 * nav_now):
                        # Evaluate weakest current holding by forward certainty-adjusted utility U_{h,t}
                        weakest_col = -1
                        weakest_u = math.inf
                        for h_col in np.flatnonzero(held_mask):
                            if h_col == col or not aligned.tradable[ti, h_col]:
                                continue
                            if ti - entry_t[h_col] < cfg.swap_min_hold_days:
                                continue
                            if ti - last_trade_t[h_col] < cfg.min_inter_trade_days:
                                continue
                            h_px = float(aligned.unadj_close[ti, h_col])
                            h_fp = anc_fair[h_col]
                            if cfg.swap_protect_intact_mult > 0.0:
                                is_protected = anc_intact[h_col] and (anc_cert[h_col] >= float(cfg.swap_out_decay_certainty))
                                if is_protected and math.isfinite(h_px) and math.isfinite(h_fp) and h_fp > 0.0 and h_px < float(cfg.swap_protect_intact_mult) * h_fp:
                                    continue
                            if math.isfinite(h_px) and h_px > 0.0 and math.isfinite(h_fp) and h_fp > 0.0 and anc_qual[h_col] and not anc_broken[h_col]:
                                cert_h = (max(0.2, anc_cert[h_col]) ** c_exp) if c_exp > 0.0 else 1.0
                                h_moat = anc_moat[h_col] * ((1.0 + w_bonus) if (cur_d_i32 >= workup_i32[h_col] and w_bonus > 0.0) else 1.0)
                                h_u = h_moat * cert_h * ((h_fp / h_px) ** float(cfg.valuation_gamma))
                            else:
                                h_u = 0.0
                            if h_u < weakest_u:
                                weakest_u = h_u
                                weakest_col = int(h_col)
                        if weakest_col >= 0 and util_c >= float(cfg.swap_hurdle_ratio) * weakest_u:
                            if need_slot:
                                _sell_slice(weakest_col, ti, 1.0, "SWAP_OUT", nav_now)
                                swap_count += 1
                            else:
                                deficit = target_add_val * (1.0 + aligned.fee_rates[col]) - avail_liquid
                                w_val = float(pos_val[weakest_col])
                                sell_frac = min(1.0, (deficit / max(w_val * (1.0 - aligned.fee_rates[weakest_col]), 1e-12)))
                                if sell_frac >= 0.90:
                                    sell_frac = 1.0
                                _sell_slice(weakest_col, ti, sell_frac, "SWAP_OUT", nav_now)
                                swap_count += 1
                            nav_now = cash + tier2_val + float(pos_val.sum())
                            n_held = int((pos_val > 1e-12).sum())

                # Re-check hard slot & cash/tier2 liquid bounds
                if (not (pos_val[col] > 1e-12)) and n_held >= max_pos:
                    continue
                avail_liquid = cash + tier2_val * (1.0 - etf_fee)
                max_spend_by_cash = avail_liquid / (1.0 + aligned.fee_rates[col])
                spend = min(target_add_w * nav_now, max_spend_by_cash)
                # Enforce exact post-buy <= eff_cap_w accounting for fees reducing post-trade nav
                max_spend_by_cap = max(
                    0.0,
                    (eff_cap_w * nav_now - float(pos_val[col])) / (1.0 + eff_cap_w * aligned.fee_rates[col]),
                )
                spend = min(spend, max_spend_by_cap)
                if spend < 0.01 * nav_now:
                    continue
                fee_amt = spend * aligned.fee_rates[col]
                req_cash = spend + fee_amt
                if cash >= req_cash:
                    cash -= req_cash
                else:
                    shortfall = req_cash - cash
                    cash = 0.0
                    draw_gross = min(tier2_val, shortfall / max(1e-9, 1.0 - etf_fee))
                    tier2_val = max(0.0, tier2_val - draw_gross)
                if cash < 0.0 and cash > -1e-12:
                    cash = 0.0
                was_empty = pos_val[col] <= 1e-12
                if was_empty:
                    entry_t[col] = ti
                pos_val[col] += spend
                pos_cost_val[col] += spend
                last_trade_t[col] = ti
                last_buy_t[col] = ti
                window_bought[col] = True
                if was_empty or spend >= 0.05 * nav_now:
                    ladder_done[col] = 0
                trades_count += 1
                nav_post = cash + tier2_val + float(pos_val.sum())
                if record_trades:
                    trades_out.append({
                        "date": i32_to_iso(int(aligned.dates_i32[ti])),
                        "symbol": aligned.symbols[col],
                        "side": side,
                        "price": round(float(aligned.unadj_close[ti, col]), 4),
                        "amount": round(spend / max(nav_post, 1e-12), 4),
                        "post_weight": round(float(pos_val[col]) / max(nav_post, 1e-12), 4),
                    })

        nav_end = cash + tier2_val + float(pos_val.sum())
        idx_rel = ti - s_t
        nav_curve[idx_rel] = nav_end
        bench_curve[idx_rel] = bench_val
        cash_w_curve[idx_rel] = cash / max(nav_end, 1e-12)
        tier2_w_curve[idx_rel] = tier2_val / max(nav_end, 1e-12)
        h_cnt = int((pos_val > 1e-12).sum())
        if h_cnt > max_holdings:
            max_holdings = h_cnt
        if nav_end > 1e-12 and h_cnt > 0:
            mw = float(pos_val.max()) / nav_end
            if mw > max_sw_obs:
                max_sw_obs = mw

        if record_daily:
            w_dict = {
                aligned.symbols[c]: round(float(pos_val[c]) / nav_end, 4)
                for c in np.flatnonzero(pos_val > 1e-4)
            }
            daily_snapshots.append({
                "date": i32_to_iso(int(aligned.dates_i32[ti])),
                "nav": round(nav_end, 5),
                "bench_nav": round(bench_val, 5),
                "cash_weight": round(cash / nav_end, 4),
                "holdings": w_dict,
            })

    span_yrs = max(0.05, float(int(aligned.dates_ord[e_t]) - int(aligned.dates_ord[s_t])) / 365.25)
    total_nav = float(nav_curve[-1])
    bench_nav = float(bench_curve[-1])
    cagr = (total_nav ** (1.0 / span_yrs) - 1.0) if total_nav > 0.0 else -1.0
    bench_cagr = (bench_nav ** (1.0 / span_yrs) - 1.0) if bench_nav > 0.0 else -1.0
    peaks = np.maximum.accumulate(nav_curve)
    dd = nav_curve / np.maximum(peaks, 1e-18) - 1.0
    mdd = float(dd.min())
    ulcer = float(np.sqrt(np.mean(dd * dd)))
    pme = total_nav / max(bench_nav, 1e-12)

    out: dict[str, Any] = {
        "start_date": i32_to_iso(int(aligned.dates_i32[s_t])),
        "end_date": i32_to_iso(int(aligned.dates_i32[e_t])),
        "span_years": round(span_yrs, 3),
        "total_nav": round(total_nav, 6),
        "bench_nav": round(bench_nav, 6),
        "cagr": round(cagr, 6),
        "bench_cagr": round(bench_cagr, 6),
        "pme_vs_bench": round(pme, 6),
        "max_drawdown": round(mdd, 6),
        "ulcer_index": round(ulcer, 6),
        "mean_cash_weight": round(float(cash_w_curve.mean()), 6),
        "mean_tier2_weight": round(float(tier2_w_curve.mean()), 6),
        "max_holdings_count": max_holdings,
        "max_single_weight_observed": round(max_sw_obs, 6),
        "trades_count": trades_count,
        "trades_per_yr": round(trades_count / span_yrs, 4),
        "swap_count": swap_count,
    }
    if record_trades:
        out["trades"] = trades_out
    if record_daily:
        out["daily_snapshots"] = daily_snapshots
    return out


def run_portfolio_cohorts(
    aligned: PortfolioAlignedMatrix,
    cfg: PortfolioConfig,
    *,
    stratum_size: int = 126,
    seeds: Sequence[int] = (42, 99),
    min_horizon_trading_days: int = 504,
) -> dict[str, Any]:
    """Run stratified random multi-start cohorts across aligned portfolio matrix."""
    t_len = aligned.dates_i32.size
    max_start = t_len - int(min_horizon_trading_days)
    if max_start <= 0:
        starts = [0]
    else:
        starts_set: list[int] = []
        for sd in seeds:
            rng = np.random.default_rng(int(sd))
            pos = 0
            while pos < max_start:
                hi = min(max_start, pos + int(stratum_size))
                st = int(rng.integers(pos, hi)) if hi > pos else pos
                starts_set.append(st)
                pos += int(stratum_size)
        starts = starts_set

    runs = [simulate_portfolio_fast(aligned, cfg, start_t=st) for st in starts]
    pmes = np.array([r["pme_vs_bench"] for r in runs], dtype=np.float64)
    cagrs = np.array([r["cagr"] for r in runs], dtype=np.float64)
    bcagrs = np.array([r["bench_cagr"] for r in runs], dtype=np.float64)
    mdds = np.array([r["max_drawdown"] for r in runs], dtype=np.float64)
    ulcers = np.array([r["ulcer_index"] for r in runs], dtype=np.float64)
    cash_ws = np.array([r["mean_cash_weight"] for r in runs], dtype=np.float64)
    t2_ws = np.array([r.get("mean_tier2_weight", 0.0) for r in runs], dtype=np.float64)
    tpy = np.array([r["trades_per_yr"] for r in runs], dtype=np.float64)
    swaps = np.array([r["swap_count"] for r in runs], dtype=np.float64)

    return {
        "n_cohorts": len(runs),
        "median_pme": round(float(np.median(pmes)), 6),
        "p20_pme": round(float(np.percentile(pmes, 20)), 6),
        "median_cagr": round(float(np.median(cagrs)), 6),
        "median_bench_cagr": round(float(np.median(bcagrs)), 6),
        "p10_mdd": round(float(np.percentile(mdds, 10)), 6),
        "median_mdd": round(float(np.median(mdds)), 6),
        "median_ulcer": round(float(np.median(ulcers)), 6),
        "mean_cash_weight": round(float(np.mean(cash_ws)), 6),
        "mean_tier2_weight": round(float(np.mean(t2_ws)), 6),
        "median_trades_per_yr": round(float(np.median(tpy)), 4),
        "mean_swap_count": round(float(np.mean(swaps)), 2),
        "max_holdings_seen": max(r["max_holdings_count"] for r in runs),
    }


CONC6_MOAT_NOSWAP_CONFIG = PortfolioConfig(
    max_positions=6,
    max_single_weight=0.45,
    fair_step_weight=0.15,
    heavy_step_weight=0.30,
    deep_heavy_ratio=0.85,
    deep_step_weight=0.45,
    standard_heavy_only=False,
    buy_check_stride_days=0,
    min_inter_trade_days=5,
    sell_ladder_mults=(1.00, 1.15, 1.30, 1.45),
    fragile_debt_exit=True,
    w_fortress=1.5,
    w_roic=3.0,
    w_fcf_conv=1.0,
    w_stability=1.0,
    w_debt_safety=1.0,
    w_streak=0.5,
    valuation_gamma=0.6,
    familiar_symbols=(),
    familiar_bonus=0.08,
    enable_opportunity_swap=False,
    swap_hurdle_ratio=1.8,
    swap_min_hold_days=126,
    swap_only_when_full=True,
    min_buy_cooldown_days=0,
)

TIER2_PARKED_NOSWAP_CONFIG = replace(
    CONC6_MOAT_NOSWAP_CONFIG,
    hard_trap_exit=True,
    idle_tier2_weight=0.85,
    tier2_etf_fee_bps=5.0,
)
