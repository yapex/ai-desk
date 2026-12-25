"""Piece-wise NumPy vectorized PIT multi-cohort backtest kernel."""
from __future__ import annotations

import math
import statistics
from dataclasses import asdict, dataclass
from typing import Any, Mapping, Sequence

import numpy as np

from pit_backtest.cohorts import CohortEntry, CohortSamplingSpec, generate_cohort_entries
from pit_backtest.dates import i32_to_iso, iso_to_ord
from pit_backtest.errors import HoldoutLockedError
from pit_backtest.ledger import TrialLedger
from pit_backtest.panel import DEFAULT_FEE_BPS_BY_MARKET, PanelDataset
from pit_backtest.signals import SignalTable

TOTAL_BULLETS = 8.0


@dataclass(frozen=True)
class ExecutionConfig:
    buy_check_stride_days: int = 0
    window_trading_days: int = 0
    window_fair_cap_bullets: float = 1.0
    window_mid_cap_bullets: float = 0.0
    window_heavy_cap_bullets: float = 2.0
    deep_heavy_ratio: float = 0.0
    window_deep_cap_bullets: float = 2.0
    deep_min_step_down_ratio: float = 0.92
    min_buy_cooldown_days: int = 0
    step_down_ratio: float = 1.0
    stabilize_close: bool = False
    max_anchor_age_days: int = 0
    allow_post_trim_reentry: bool = True
    one_buy_per_window: bool = False
    intra_quarter_fortress_only: bool = False
    persistent_fortress_min_years: float = 0.0
    persistent_fortress_stride_days: int = 0
    persistent_fortress_mid_cap_bullets: float = 0.0
    sell_cooldown_days: int = 0
    sell_ladder_mults: tuple[float, ...] = (1.00, 1.15, 1.30, 1.45)
    buy_line_mult: float = 1.0
    sell_on_filing_only: bool = False
    disable_price_sell: bool = False
    standard_fair_cap_bullets: float | None = None
    fortress_core_frac_override: float | None = None
    standard_core_frac_override: float | None = None
    fragile_debt_exit_frac: float = 0.0
    watch_streak_trim_filings: int = 0
    watch_trim_frac: float = 0.5
    min_inter_trade_days: int = 0
    quarter_max_bullets: float = 0.0

    @classmethod
    def s5_fragile_exit(cls) -> "ExecutionConfig":
        """Next-round validation candidate: exit on fragile debt red flag while retaining the [1.00, 1.15, 1.30, 1.45] sell ladder."""
        return cls(
            fragile_debt_exit_frac=1.0,
            disable_price_sell=False,
        )

    @classmethod
    def s3_heavy_swing(cls) -> "ExecutionConfig":
        """Next-round validation candidate: STANDARD waits for heavy zone, deep discount deploys 3 bullets, retaining the [1.00, 1.15, 1.30, 1.45] sell ladder."""
        return cls(
            standard_fair_cap_bullets=0.0,
            deep_heavy_ratio=0.85,
            window_deep_cap_bullets=3.0,
            min_inter_trade_days=5,
            disable_price_sell=False,
        )

    @classmethod
    def s5_s3_combo(cls) -> "ExecutionConfig":
        """Next-round validation candidate: combine S5 fragile-debt exit and S3 heavy-swing sizing while retaining the [1.00, 1.15, 1.30, 1.45] sell ladder."""
        return cls(
            fragile_debt_exit_frac=1.0,
            standard_fair_cap_bullets=0.0,
            deep_heavy_ratio=0.85,
            window_deep_cap_bullets=3.0,
            min_inter_trade_days=5,
            disable_price_sell=False,
        )


S5_FRAGILE_EXIT_CONFIG = ExecutionConfig.s5_fragile_exit()
S3_HEAVY_SWING_CONFIG = ExecutionConfig.s3_heavy_swing()
S5_S3_COMBO_CONFIG = ExecutionConfig.s5_s3_combo()


def _compute_mdd_and_ulcer(nav_arr: np.ndarray) -> tuple[float, float]:
    if nav_arr.size == 0:
        return 0.0, 0.0
    peaks = np.maximum.accumulate(nav_arr)
    dd = nav_arr / np.maximum(peaks, 1e-18) - 1.0
    mdd = float(dd.min())
    ulcer = float(np.sqrt(np.mean(dd * dd)))
    return mdd, ulcer


def _fill_slice(
    nav_arr: np.ndarray,
    etf_arr: np.ndarray | None,
    s_idx: int,
    lo: int,
    hi: int,
    cash_u: float,
    stk_u: float,
    cc: np.ndarray,
    cs: np.ndarray,
    sh_cash_u: float,
    sh_etf_u: float,
    ct2: np.ndarray,
) -> None:
    if hi <= lo:
        return
    sl = slice(lo - s_idx, hi - s_idx)
    if stk_u == 0.0:
        nav_arr[sl] = cash_u * cc[lo:hi]
    else:
        nav_arr[sl] = cash_u * cc[lo:hi] + stk_u * cs[lo:hi]
    if etf_arr is not None:
        if sh_etf_u == 0.0:
            etf_arr[sl] = sh_cash_u * cc[lo:hi]
        else:
            etf_arr[sl] = sh_cash_u * cc[lo:hi] + sh_etf_u * ct2[lo:hi]


def _make_state(start_idx: int, cc0: float) -> dict[str, Any]:
    inv_cc0 = 1.0 / cc0 if cc0 > 0.0 else 1.0
    return {
        "cash_u": inv_cc0,
        "stk_u": 0.0,
        "adj_units": 0.0,
        "cost_basis_val": 0.0,
        "bullets_used": 0.0,
        "ladder_step_done": 0,
        "sell_anchor_s0": None,
        "window_used": 0.0,
        "window_buy_count": 0,
        "window_start_idx": start_idx,
        "quarter_used": 0.0,
        "last_buy_bar_idx": None,
        "last_buy_unadj": None,
        "last_sell_bar_idx": None,
        "last_any_trade_bar_idx": None,
        "buy_events": 0,
        "delayed_buy_events": 0,
        "sell_events": 0,
        "fair_buys": 0,
        "heavy_buys": 0,
        "first_buy_date": None,
        "first_full_date": None,
        "filings_to_full": None,
        "filings_since_cycle": 0,
        "total_sell_cycles": 0,
        "max_deployed_pct": 0.0,
        "trades": [],
        "sh_cash_u": inv_cc0,
        "sh_etf_u": 0.0,
        "fill_pos": start_idx,
    }


def simulate_stock_fast(
    panel: PanelDataset,
    signals: SignalTable,
    stock_idx: int,
    *,
    cfg: ExecutionConfig,
    entry_bar_idx: int | None = None,
    attach_latest_filing_as_of_entry: bool = False,
    max_filing_staleness_days: int = 220,
    end_bar_idx: int | None = None,
    cohort_end_ord: int | None = None,
    fee_bps_by_market: Mapping[str, float] | None = None,
    fee_bps_override: float | None = None,
    return_curves: bool = False,
    record_trades: bool = True,
) -> dict[str, Any]:
    """Run exact piece-wise vectorized Mode A & Mode B simulation for one stock."""
    b0 = int(panel.bar_offsets[stock_idx])
    b1 = int(panel.bar_offsets[stock_idx + 1])
    n_bars = b1 - b0
    if n_bars <= 0:
        raise ValueError(f"{panel.symbols[stock_idx]}: empty bars")

    last_idx = (n_bars - 1) if end_bar_idx is None else min(n_bars - 1, int(end_bar_idx))
    c0 = int(signals.cp_offsets[stock_idx])
    c1 = int(signals.cp_offsets[stock_idx + 1])

    # Slice stock views (zero copy!)
    d_i32 = panel.date_i32[b0:b1]
    d_ord = panel.date_ord[b0:b1]
    unadj = panel.unadj_close[b0:b1]
    adj = panel.adj_close[b0:b1]
    sr = panel.split_ratio[b0:b1]
    cum_sp = panel.cum_split[b0:b1]
    crf_arr = panel.cash_rf[b0:b1]
    cs = panel.cum_stock_tr[b0:b1]
    cc = panel.cum_cash_rf[b0:b1]
    ct1 = panel.cum_tier1_rf[b0:b1]
    ct2 = panel.cum_tier2_tr[b0:b1]

    mkt = panel.markets[stock_idx]
    if fee_bps_override is not None:
        fee = float(fee_bps_override) / 10000.0
    else:
        fmap = fee_bps_by_market if fee_bps_by_market is not None else DEFAULT_FEE_BPS_BY_MARKET
        fee = float(fmap.get(mkt, 0.0)) / 10000.0

    # Map valid decision_bar_idx -> signal slot (latest period_end wins on collision)
    sig_dec = signals.decision_bar_idx
    sig_pe = signals.period_end_i32
    sig_fl_ord = signals.filed_ord
    filing_slots: dict[int, int] = {}
    for k in range(c0, c1):
        dec = int(sig_dec[k])
        if dec < 0 or dec > last_idx:
            continue
        prev_slot = filing_slots.get(dec)
        if prev_slot is None or int(sig_pe[k]) >= int(sig_pe[prev_slot]):
            filing_slots[dec] = k

    if not filing_slots and entry_bar_idx is None:
        raise ValueError(f"{panel.symbols[stock_idx]}: no filings inside daily bar window")

    # Determine start_idx and optional attached prior filing (for random entry dates)
    attached_slot: int | None = None
    if entry_bar_idx is not None:
        start_idx = max(0, min(last_idx, int(entry_bar_idx)))
        if attach_latest_filing_as_of_entry and start_idx not in filing_slots:
            prior_decs = [d for d in filing_slots.keys() if d <= start_idx]
            if prior_decs:
                lat_dec = max(prior_decs)
                lat_slot = filing_slots[lat_dec]
                if max_filing_staleness_days <= 0 or (int(d_ord[start_idx]) - int(sig_fl_ord[lat_slot])) <= max_filing_staleness_days:
                    attached_slot = lat_slot
    else:
        start_idx = min(filing_slots.keys())

    sim_len = last_idx - start_idx + 1
    nav_a = np.empty(sim_len, dtype=np.float64)
    nav_b = np.empty(sim_len, dtype=np.float64)
    etf_a = np.empty(sim_len, dtype=np.float64) if return_curves else None
    etf_b = np.empty(sim_len, dtype=np.float64) if return_curves else None

    st_a = _make_state(start_idx, float(cc[start_idx]))
    st_b = _make_state(start_idx, float(cc[start_idx]))

    fpy = max(1, int(panel.filings_per_year[stock_idx]))
    bullet_scale = 4.0 / fpy
    unit_bullet = 1.0 if cfg.window_trading_days > 0 else bullet_scale
    buy_mult = float(cfg.buy_line_mult)
    lad = cfg.sell_ladder_mults
    n_steps = len(lad)
    stride_cfg = max(0, int(cfg.buy_check_stride_days))
    window_td = max(0, int(cfg.window_trading_days))
    fair_cap = float(cfg.window_fair_cap_bullets)
    mid_cap = float(cfg.window_mid_cap_bullets)
    heavy_cap = float(cfg.window_heavy_cap_bullets)
    deep_ratio = float(cfg.deep_heavy_ratio)
    deep_cap = float(cfg.window_deep_cap_bullets)
    deep_step_down = float(cfg.deep_min_step_down_ratio)
    buy_cooldown = max(0, int(cfg.min_buy_cooldown_days))
    step_down_ratio = float(cfg.step_down_ratio)
    stabilize_close = bool(cfg.stabilize_close)
    max_anchor_age = max(0, int(cfg.max_anchor_age_days))
    allow_post_trim = bool(cfg.allow_post_trim_reentry)
    one_buy_per_window = bool(cfg.one_buy_per_window)
    iq_fortress_only = bool(cfg.intra_quarter_fortress_only)
    persist_min_years = max(0.0, float(cfg.persistent_fortress_min_years))
    persist_stride = max(0, int(cfg.persistent_fortress_stride_days))
    persist_mid_cap = max(0.0, float(cfg.persistent_fortress_mid_cap_bullets))
    sell_cooldown = max(0, int(cfg.sell_cooldown_days))
    sell_on_filing_only = bool(cfg.sell_on_filing_only)
    disable_price_sell = bool(cfg.disable_price_sell)
    std_fair_override = cfg.standard_fair_cap_bullets
    fort_core_override = cfg.fortress_core_frac_override
    std_core_override = cfg.standard_core_frac_override
    fragile_exit_frac = max(0.0, min(1.0, float(cfg.fragile_debt_exit_frac)))
    watch_streak_req = max(0, int(cfg.watch_streak_trim_filings))
    watch_trim_frac = max(0.0, min(1.0, float(cfg.watch_trim_frac)))
    min_inter_trade_days = max(0, int(cfg.min_inter_trade_days))
    q_max_bullets = max(0.0, float(cfg.quarter_max_bullets))
    persist_req = max(1, int(round(fpy * persist_min_years))) if persist_min_years > 0.0 else 0

    cur_anchor: dict[str, Any] | None = None
    fortress_streak = 0
    watch_streak = 0
    active_core_frac = 0.0
    moat_broken_exits = 0

    def _trim_states(side_tag: str, bar_i: int, frac: float, *, reset_cycle_if_empty: bool = True) -> bool:
        if frac <= 1e-12:
            return False
        cc_i = float(cc[bar_i])
        cs_i = float(cs[bar_i])
        ct2_i = float(ct2[bar_i])
        px_i = float(unadj[bar_i])
        did_exit = False
        for st, nav_arr, etf_arr in ((st_a, nav_a, etf_a), (st_b, nav_b, etf_b)):
            if st["stk_u"] <= 1e-12:
                continue
            _fill_slice(nav_arr, etf_arr, start_idx, st["fill_pos"], bar_i, st["cash_u"], st["stk_u"], cc, cs, st["sh_cash_u"], st["sh_etf_u"], ct2)
            st["fill_pos"] = bar_i
            eff_frac = min(1.0, max(0.0, frac))
            gross = (st["stk_u"] * cs_i) * eff_frac
            net = gross * (1.0 - fee)
            st["stk_u"] *= (1.0 - eff_frac)
            st["cash_u"] += net / cc_i
            st["adj_units"] = max(0.0, st["adj_units"] * (1.0 - eff_frac))
            st["cost_basis_val"] = max(0.0, st["cost_basis_val"] * (1.0 - eff_frac))
            st["bullets_used"] = max(0.0, st["bullets_used"] * (1.0 - eff_frac))
            if st["sh_etf_u"] > 1e-12:
                sh_gross = (st["sh_etf_u"] * ct2_i) * eff_frac
                st["sh_etf_u"] *= (1.0 - eff_frac)
                st["sh_cash_u"] += (sh_gross * (1.0 - fee)) / cc_i
            st["sell_events"] += 1
            if eff_frac >= 1.0 - 1e-9 or st["stk_u"] <= 1e-12:
                st["stk_u"] = 0.0
                st["adj_units"] = 0.0
                st["cost_basis_val"] = 0.0
                st["bullets_used"] = 0.0
                st["ladder_step_done"] = 0
                if reset_cycle_if_empty:
                    st["filings_since_cycle"] = 0
                st["total_sell_cycles"] += 1
                if st["sh_etf_u"] > 1e-12:
                    st["sh_cash_u"] += (st["sh_etf_u"] * ct2_i * (1.0 - fee)) / cc_i
                    st["sh_etf_u"] = 0.0
            if record_trades:
                st["trades"].append({
                    "date": i32_to_iso(int(d_i32[bar_i])),
                    "side": side_tag,
                    "price": round(px_i, 2),
                    "steps": n_steps if eff_frac >= 1.0 - 1e-9 else 1,
                    "amt": round(gross, 4),
                })
            did_exit = True
        return did_exit

    def _activate_slot(slot: int, bar_i: int, split_adj: float = 1.0) -> bool:
        nonlocal cur_anchor, fortress_streak, watch_streak, active_core_frac, moat_broken_exits
        for st in (st_a, st_b):
            st["quarter_used"] = 0.0
        if bool(signals.moat_broken[slot]):
            fortress_streak = 0
            watch_streak = 0
            active_core_frac = 0.0
            cur_anchor = None
            st_a["sell_anchor_s0"] = None
            st_b["sell_anchor_s0"] = None
            for st in (st_a, st_b):
                st["window_used"] = 0.0
                st["window_buy_count"] = 0
                st["window_start_idx"] = bar_i
                st["last_buy_bar_idx"] = None
                st["last_buy_unadj"] = None
                st["last_sell_bar_idx"] = None
            if _trim_states("SELL_MOAT_BROKEN", bar_i, 1.0):
                moat_broken_exits += 1
            return True

        q_ok = bool(signals.qualified[slot])
        m_intact = bool(signals.moat_intact[slot])
        q_tier = int(signals.quality_tier[slot])
        is_fragile = bool(signals.fragile_debt[slot])
        if q_ok and m_intact and q_tier == 2:
            fortress_streak += 1
        else:
            fortress_streak = 0
        if m_intact:
            watch_streak = 0
        else:
            watch_streak += 1

        if q_tier == 2 and fort_core_override is not None:
            active_core_frac = float(fort_core_override)
        elif q_tier == 1 and std_core_override is not None:
            active_core_frac = float(std_core_override)
        else:
            active_core_frac = float(signals.core_frac[slot])

        # S5: early deterioration exits (fragile debt & consecutive watch streak)
        if fragile_exit_frac > 0.0 and is_fragile:
            _trim_states("SELL_FRAGILE_DEBT", bar_i, fragile_exit_frac)
        elif watch_streak_req > 0 and watch_trim_frac > 0.0 and watch_streak >= watch_streak_req:
            _trim_states("SELL_WATCH_TRIM", bar_i, watch_trim_frac)

        h_raw = float(signals.heavy_px[slot])
        f_raw = float(signals.fair_px[slot])
        s_raw = float(signals.sell_px[slot])
        hl = (h_raw / split_adj) * buy_mult if math.isfinite(h_raw) else None
        fl = (f_raw / split_adj) * buy_mult if math.isfinite(f_raw) else None
        sl = (s_raw / split_adj) if math.isfinite(s_raw) else None
        st_a["sell_anchor_s0"] = sl
        st_b["sell_anchor_s0"] = sl
        cur_anchor = {
            "qualified": q_ok,
            "moat_intact": m_intact,
            "quality_tier": q_tier,
            "heavy_line": hl,
            "fair_line": fl,
            "sell_line": sl,
            "anchor_bar_idx": bar_i,
        }
        for st in (st_a, st_b):
            if st["bullets_used"] < TOTAL_BULLETS - 1e-9:
                st["filings_since_cycle"] += 1
            if window_td == 0:
                st["window_used"] = 0.0
                st["window_buy_count"] = 0
                st["window_start_idx"] = bar_i
        return False

    def _try_buy(st: dict[str, Any], is_b: bool, bar_i: int, is_filing_day: bool, eff_mid_cap: float, nav_arr: np.ndarray, etf_arr: np.ndarray | None) -> bool:
        if cur_anchor is None:
            return False
        if window_td > 0 and (bar_i - int(st["window_start_idx"])) >= window_td:
            st["window_used"] = 0.0
            st["window_buy_count"] = 0
            st["window_start_idx"] = bar_i
        if st["bullets_used"] >= TOTAL_BULLETS - 1e-9 or st["cash_u"] <= 1e-18:
            return False
        if one_buy_per_window and st["window_buy_count"] >= 1:
            return False
        if min_inter_trade_days > 0 and st["last_any_trade_bar_idx"] is not None:
            if (bar_i - int(st["last_any_trade_bar_idx"])) < min_inter_trade_days:
                return False
        if q_max_bullets > 0.0 and st["quarter_used"] >= q_max_bullets - 1e-9:
            return False
        if is_b and (not allow_post_trim) and st["ladder_step_done"] > 0:
            return False
        px_i = float(unadj[bar_i])
        if stabilize_close and not is_filing_day and bar_i > start_idx:
            sr_i = float(sr[bar_i])
            prev_basis = float(unadj[bar_i - 1]) / sr_i if (sr_i > 0.0 and abs(sr_i - 1.0) > 1e-6) else float(unadj[bar_i - 1])
            if px_i < prev_basis:
                return False

        heavy_f = float(cur_anchor["heavy_line"])
        fair_f = float(cur_anchor["fair_line"])
        eff_fair_cap = float(std_fair_override) if (int(cur_anchor["quality_tier"]) == 1 and std_fair_override is not None) else fair_cap
        eff_mid_adj = eff_mid_cap if eff_fair_cap > 0.0 else 0.0
        zone_tag = "HOLD"
        zone_cap = 0.0
        if (
            deep_ratio > 0.0
            and px_i <= deep_ratio * heavy_f
            and (st["window_used"] <= 1e-9 or st["last_buy_unadj"] is None or px_i <= float(st["last_buy_unadj"]) * deep_step_down)
        ):
            zone_tag = "HEAVY"
            zone_cap = deep_cap * unit_bullet
        elif px_i <= heavy_f:
            zone_tag = "HEAVY"
            zone_cap = heavy_cap * unit_bullet
        elif eff_mid_adj > 0.0 and px_i <= 0.5 * (fair_f + heavy_f):
            zone_tag = "FAIR"
            zone_cap = eff_mid_adj * unit_bullet
        elif eff_fair_cap > 0.0 and px_i <= fair_f:
            zone_tag = "FAIR"
            zone_cap = eff_fair_cap * unit_bullet
        if zone_cap <= 0.0:
            return False
        if (not is_filing_day) and buy_cooldown > 0 and st["window_used"] > 1e-9:
            if st["last_buy_bar_idx"] is not None and (bar_i - int(st["last_buy_bar_idx"])) < buy_cooldown:
                return False
        if (
            (not is_filing_day)
            and step_down_ratio < 1.0
            and zone_tag != "HEAVY"
            and st["bullets_used"] >= 2.0 - 1e-9
            and st["last_buy_unadj"] is not None
            and px_i > float(st["last_buy_unadj"]) * step_down_ratio
        ):
            return False
        add_req = zone_cap - st["window_used"]
        if q_max_bullets > 0.0:
            add_req = min(add_req, q_max_bullets - st["quarter_used"])
        if add_req <= 1e-9:
            return False

        _fill_slice(nav_arr, etf_arr, start_idx, st["fill_pos"], bar_i, st["cash_u"], st["stk_u"], cc, cs, st["sh_cash_u"], st["sh_etf_u"], ct2)
        st["fill_pos"] = bar_i

        cc_i = float(cc[bar_i])
        cs_i = float(cs[bar_i])
        ct2_i = float(ct2[bar_i])
        adj_i = float(adj[bar_i])
        cash_val = st["cash_u"] * cc_i
        rem = TOTAL_BULLETS - st["bullets_used"]
        use_b = min(add_req, rem)
        buy_amt = cash_val * (use_b / rem)
        cash_val -= buy_amt
        st["bullets_used"] += use_b
        st["window_used"] += use_b
        st["quarter_used"] += use_b
        st["window_buy_count"] += 1
        st["last_buy_bar_idx"] = bar_i
        st["last_any_trade_bar_idx"] = bar_i
        st["last_buy_unadj"] = px_i
        if st["bullets_used"] >= TOTAL_BULLETS - 1e-9 or cash_val < 1e-12:
            buy_amt += cash_val
            cash_val = 0.0
            st["bullets_used"] = TOTAL_BULLETS
        net_amt = buy_amt * (1.0 - fee)
        st["cash_u"] = cash_val / cc_i
        st["stk_u"] += net_amt / cs_i
        if adj_i > 0.0:
            st["adj_units"] += net_amt / adj_i
        st["cost_basis_val"] += buy_amt
        st["buy_events"] += 1
        if not is_filing_day:
            st["delayed_buy_events"] += 1
        if zone_tag == "HEAVY":
            st["heavy_buys"] += 1
        else:
            st["fair_buys"] += 1
        dep_pct = (st["bullets_used"] / TOTAL_BULLETS) * 100.0
        if dep_pct > st["max_deployed_pct"]:
            st["max_deployed_pct"] = dep_pct
        ds = i32_to_iso(int(d_i32[bar_i]))
        if st["first_buy_date"] is None:
            st["first_buy_date"] = ds
        if st["bullets_used"] >= TOTAL_BULLETS - 1e-9 and st["first_full_date"] is None:
            st["first_full_date"] = ds
            st["filings_to_full"] = st["filings_since_cycle"]
        # Shadow ETF tracks exact same cash allocation
        sh_cash_val = st["sh_cash_u"] * cc_i
        sh_amt = min(sh_cash_val, buy_amt)
        if sh_amt > 1e-12:
            st["sh_cash_u"] = (sh_cash_val - sh_amt) / cc_i
            st["sh_etf_u"] += (sh_amt * (1.0 - fee)) / ct2_i
        if record_trades:
            st["trades"].append({
                "date": ds,
                "side": f"BUY_{zone_tag}",
                "price": round(px_i, 2),
                "bullets": round(use_b, 4),
                "amt": round(buy_amt, 4),
            })
        if is_b:
            st["ladder_step_done"] = 0
        return True

    def _run_sell_segment(seg_lo: int, seg_hi: int) -> None:
        if disable_price_sell or seg_hi <= seg_lo or st_b["stk_u"] <= 1e-12 or st_b["sell_anchor_s0"] is None:
            return
        s0 = float(st_b["sell_anchor_s0"])
        if s0 <= 0.0:
            return
        t = seg_lo
        if sell_cooldown > 0 and st_b["last_sell_bar_idx"] is not None:
            t = max(t, int(st_b["last_sell_bar_idx"]) + sell_cooldown)
        if min_inter_trade_days > 0 and st_b["last_any_trade_bar_idx"] is not None:
            t = max(t, int(st_b["last_any_trade_bar_idx"]) + min_inter_trade_days)
        while t < seg_hi and st_b["stk_u"] > 1e-12 and st_b["ladder_step_done"] < n_steps:
            avg_cost_adj = (st_b["cost_basis_val"] / st_b["adj_units"]) if st_b["adj_units"] > 1e-12 else 0.0
            next_mult = float(lad[st_b["ladder_step_done"]])
            u_sl = unadj[t:seg_hi]
            thresh = s0 * next_mult
            if float(u_sl.max()) < thresh:
                break
            mask = (u_sl >= thresh) & (adj[t:seg_hi] >= avg_cost_adj)
            if not mask.any():
                break
            j = t + int(mask.argmax())
            px_j = float(unadj[j])
            hit_level = sum(1 for mult in lad if px_j >= s0 * float(mult))
            if hit_level <= st_b["ladder_step_done"]:
                t = j + 1
                continue
            _fill_slice(nav_b, etf_b, start_idx, st_b["fill_pos"], j, st_b["cash_u"], st_b["stk_u"], cc, cs, st_b["sh_cash_u"], st_b["sh_etf_u"], ct2)
            st_b["fill_pos"] = j
            c = active_core_frac
            steps_to_sell = hit_level - st_b["ladder_step_done"]
            r_prev = 1.0 - (1.0 - c) * (st_b["ladder_step_done"] / n_steps)
            r_next = 1.0 - (1.0 - c) * (hit_level / n_steps)
            sell_frac = min(1.0, max(0.0, (r_prev - r_next) / r_prev)) if r_prev > 1e-12 else 0.0
            cc_j = float(cc[j])
            cs_j = float(cs[j])
            ct2_j = float(ct2[j])
            gross = (st_b["stk_u"] * cs_j) * sell_frac
            st_b["stk_u"] *= (1.0 - sell_frac)
            st_b["cash_u"] += (gross * (1.0 - fee)) / cc_j
            st_b["adj_units"] = max(0.0, st_b["adj_units"] * (1.0 - sell_frac))
            st_b["cost_basis_val"] = max(0.0, st_b["cost_basis_val"] * (1.0 - sell_frac))
            st_b["bullets_used"] = max(0.0, st_b["bullets_used"] * (1.0 - sell_frac))
            st_b["ladder_step_done"] = hit_level
            st_b["last_sell_bar_idx"] = j
            st_b["last_any_trade_bar_idx"] = j
            st_b["sell_events"] += steps_to_sell
            sh_sell_gross = (st_b["sh_etf_u"] * ct2_j) * sell_frac
            st_b["sh_etf_u"] *= (1.0 - sell_frac)
            st_b["sh_cash_u"] += (sh_sell_gross * (1.0 - fee)) / cc_j
            if record_trades:
                st_b["trades"].append({
                    "date": i32_to_iso(int(d_i32[j])),
                    "side": f"SELL_L{hit_level}",
                    "price": round(px_j, 2),
                    "steps": steps_to_sell,
                    "amt": round(gross, 4),
                })
            if st_b["ladder_step_done"] >= n_steps or st_b["stk_u"] <= 1e-12:
                if c <= 1e-9 or st_b["stk_u"] <= 1e-12:
                    if st_b["stk_u"] > 1e-12:
                        st_b["cash_u"] += (st_b["stk_u"] * cs_j * (1.0 - fee)) / cc_j
                    st_b["stk_u"] = 0.0
                    st_b["adj_units"] = 0.0
                    st_b["cost_basis_val"] = 0.0
                    st_b["bullets_used"] = 0.0
                    st_b["ladder_step_done"] = 0
                    st_b["filings_since_cycle"] = 0
                    if st_b["sh_etf_u"] > 1e-12:
                        st_b["sh_cash_u"] += (st_b["sh_etf_u"] * ct2_j * (1.0 - fee)) / cc_j
                        st_b["sh_etf_u"] = 0.0
                else:
                    st_b["ladder_step_done"] = n_steps
                st_b["total_sell_cycles"] += 1
            t = j + max(sell_cooldown if sell_cooldown > 0 else 1, min_inter_trade_days if min_inter_trade_days > 0 else 1)

    # Event bars: union of filing decision bars in [start_idx, last_idx] and split bars in (start_idx, last_idx]
    split_local = np.flatnonzero(np.abs(sr[start_idx + 1 : last_idx + 1] - 1.0) > 1e-6) + (start_idx + 1)
    ev_set = {start_idx}
    for d in filing_slots.keys():
        if start_idx <= d <= last_idx:
            ev_set.add(d)
    for sp_i in split_local.tolist():
        ev_set.add(int(sp_i))
    events = sorted(ev_set)

    for e_pos, a in enumerate(events):
        b = events[e_pos + 1] if e_pos + 1 < len(events) else (last_idx + 1)
        # Apply split rescaling if a > start_idx and split occurred on bar a
        if a > start_idx:
            sr_a = float(sr[a])
            if sr_a > 0.0 and abs(sr_a - 1.0) > 1e-6:
                if cur_anchor is not None:
                    for ak in ("heavy_line", "fair_line", "sell_line"):
                        if cur_anchor[ak] is not None:
                            cur_anchor[ak] = float(cur_anchor[ak]) / sr_a
                for st in (st_a, st_b):
                    if st["sell_anchor_s0"] is not None:
                        st["sell_anchor_s0"] /= sr_a
                    if st["last_buy_unadj"] is not None:
                        st["last_buy_unadj"] /= sr_a

        # Activate filing if present on bar a (or attached latest filing on start_idx)
        is_f = a in filing_slots
        if is_f:
            _activate_slot(filing_slots[a], a, split_adj=1.0)
        elif a == start_idx and attached_slot is not None:
            lat_dec = int(signals.decision_bar_idx[attached_slot])
            sp_denom = float(cum_sp[lat_dec])
            sp_adj = (float(cum_sp[start_idx]) / sp_denom) if sp_denom > 0.0 else 1.0
            _activate_slot(attached_slot, a, split_adj=sp_adj)
            is_f = True  # treat attached entry-day evaluation as initial active check

        # Determine effective stride & mid cap for this segment
        is_pf = stride_cfg > 0 and persist_req > 0 and fortress_streak >= persist_req
        eff_stride = persist_stride if (is_pf and persist_stride > 0) else stride_cfg
        eff_mid_cap = persist_mid_cap if (is_pf and persist_mid_cap > 0.0) else mid_cap

        # Filing-day buy check on bar a
        bought_b_on_a = False
        anchor_buyable = (
            cur_anchor is not None
            and cur_anchor["qualified"]
            and cur_anchor["moat_intact"]
            and cur_anchor["heavy_line"] is not None
            and cur_anchor["fair_line"] is not None
        )
        if anchor_buyable and is_f:
            _try_buy(st_a, False, a, True, eff_mid_cap, nav_a, etf_a)
            bought_b_on_a = _try_buy(st_b, True, a, True, eff_mid_cap, nav_b, etf_b)

        # Intra-segment buy candidates (strictly > a, on anchor_age % eff_stride == 0)
        can_buy_a = (
            st_a["bullets_used"] < TOTAL_BULLETS - 1e-9
            and st_a["cash_u"] > 1e-18
            and not (one_buy_per_window and window_td == 0 and st_a["window_buy_count"] >= 1)
            and not (q_max_bullets > 0.0 and st_a["quarter_used"] >= q_max_bullets - 1e-9)
        )
        can_buy_b = (
            st_b["bullets_used"] < TOTAL_BULLETS - 1e-9
            and st_b["cash_u"] > 1e-18
            and not (one_buy_per_window and window_td == 0 and st_b["window_buy_count"] >= 1)
            and not (q_max_bullets > 0.0 and st_b["quarter_used"] >= q_max_bullets - 1e-9)
            and (allow_post_trim or st_b["ladder_step_done"] == 0)
        )
        iq_allowed = (
            anchor_buyable
            and eff_stride > 0
            and (can_buy_a or can_buy_b)
            and ((not iq_fortress_only) or int(cur_anchor["quality_tier"]) == 2)
        )
        if iq_allowed and b > a + 1:
            anc_idx = int(cur_anchor["anchor_bar_idx"])
            max_end = b if max_anchor_age == 0 else min(b, anc_idx + max_anchor_age + 1)
            rem_a = (a + 1 - anc_idx) % eff_stride
            first_c = (a + 1) if rem_a == 0 else (a + 1 + eff_stride - rem_a)
            if first_c < max_end:
                trig_px = max(float(cur_anchor["fair_line"]), float(cur_anchor["heavy_line"]))
                cands = np.arange(first_c, max_end, eff_stride, dtype=np.int32)
                c_mask = unadj[cands] <= trig_px
                if c_mask.any():
                    hit_bars = cands[c_mask].tolist()
                    if can_buy_a:
                        for hb in hit_bars:
                            if (
                                st_a["bullets_used"] < TOTAL_BULLETS - 1e-9
                                and not (one_buy_per_window and window_td == 0 and st_a["window_buy_count"] >= 1)
                                and not (q_max_bullets > 0.0 and st_a["quarter_used"] >= q_max_bullets - 1e-9)
                            ):
                                _try_buy(st_a, False, hb, False, eff_mid_cap, nav_a, etf_a)
                            else:
                                break
                    prev_sell_lo = a if not bought_b_on_a else (a + 1)
                    if can_buy_b:
                        for hb in hit_bars:
                            if (
                                st_b["bullets_used"] >= TOTAL_BULLETS - 1e-9
                                or (one_buy_per_window and window_td == 0 and st_b["window_buy_count"] >= 1)
                                or (q_max_bullets > 0.0 and st_b["quarter_used"] >= q_max_bullets - 1e-9)
                            ):
                                break
                            if (not allow_post_trim) and st_b["ladder_step_done"] > 0:
                                break
                            if not sell_on_filing_only:
                                _run_sell_segment(prev_sell_lo, hb)
                            elif prev_sell_lo == a and is_f and not bought_b_on_a:
                                _run_sell_segment(a, a + 1)
                            b_bought = _try_buy(st_b, True, hb, False, eff_mid_cap, nav_b, etf_b)
                            if b_bought:
                                prev_sell_lo = hb + 1
                            else:
                                prev_sell_lo = hb
                    if not sell_on_filing_only:
                        _run_sell_segment(prev_sell_lo, b)
                    elif prev_sell_lo == a and is_f and not bought_b_on_a:
                        _run_sell_segment(a, a + 1)
                    continue

        # No intra-segment buy hits for Mode B: scan sells directly across [a (or a+1), b)
        if not sell_on_filing_only:
            _run_sell_segment(a if not bought_b_on_a else (a + 1), b)
        elif is_f and not bought_b_on_a:
            _run_sell_segment(a, a + 1)

    # Flush final daily NAV & ETF curve slices through last_idx inclusive
    for st, nav_arr, etf_arr in ((st_a, nav_a, etf_a), (st_b, nav_b, etf_b)):
        _fill_slice(nav_arr, etf_arr, start_idx, st["fill_pos"], last_idx + 1, st["cash_u"], st["stk_u"], cc, cs, st["sh_cash_u"], st["sh_etf_u"], ct2)
        st["fill_pos"] = last_idx + 1

    # Delisting tail liquidation & cash compounding to cohort_end_ord
    last_bar_ord = int(d_ord[last_idx])
    delisted_tail = False
    if bool(panel.delisted[stock_idx]) and cohort_end_ord is not None and last_bar_ord < cohort_end_ord:
        delisted_tail = True
        resid = float(panel.delisted_residual_ratio[stock_idx])
        cc_l = float(cc[last_idx])
        cs_l = float(cs[last_idx])
        ct2_l = float(ct2[last_idx])
        px_l = float(unadj[last_idx])
        tail_days = max(0, cohort_end_ord - last_bar_ord)
        tail_mult = (1.0 + max(0.0, float(crf_arr[last_idx]))) ** (tail_days / 365.25)
        for st, nav_arr in ((st_a, nav_a), (st_b, nav_b)):
            if st["stk_u"] > 1e-12:
                gross_liq = (st["stk_u"] * cs_l) * resid
                net_liq = gross_liq * (1.0 - fee)
                st["cash_u"] += net_liq / cc_l
                st["stk_u"] = 0.0
                st["adj_units"] = 0.0
                st["cost_basis_val"] = 0.0
                st["bullets_used"] = 0.0
                if record_trades:
                    st["trades"].append({
                        "date": i32_to_iso(int(d_i32[last_idx])),
                        "side": "SELL_DELISTED",
                        "price": round(px_l * resid, 2),
                        "amt": round(gross_liq, 4),
                    })
            if st["sh_etf_u"] > 1e-12:
                st["sh_cash_u"] += (st["sh_etf_u"] * ct2_l * (1.0 - fee)) / cc_l
                st["sh_etf_u"] = 0.0
            st["cash_u"] *= tail_mult
            st["sh_cash_u"] *= tail_mult
            nav_arr[-1] = st["cash_u"] * cc_l  # updated final NAV at cohort_end_ord

    t1_final = float(ct1[last_idx] / ct1[start_idx])
    tb_final = float(cc[last_idx] / cc[start_idx])
    t2_final = float(ct2[last_idx] / ct2[start_idx])
    bh_final = float(cs[last_idx] / cs[start_idx])
    if delisted_tail and cohort_end_ord is not None:
        tail_days = max(0, cohort_end_ord - last_bar_ord)
        tail_mult = (1.0 + max(0.0, float(crf_arr[last_idx]))) ** (tail_days / 365.25)
        tb_final *= tail_mult
        t1_final *= tail_mult
    end_ord_eff = cohort_end_ord if (delisted_tail and cohort_end_ord is not None) else last_bar_ord
    span_years = max((end_ord_eff - int(d_ord[start_idx])) / 365.25, 1.0 / 365.25)

    def _finalize(st: dict[str, Any], nav_arr: np.ndarray) -> dict[str, Any]:
        final_nav = float(nav_arr[-1])
        shadow_final = float(st["sh_cash_u"] * cc[last_idx] + st["sh_etf_u"] * ct2[last_idx])
        pme = (final_nav / shadow_final) if shadow_final > 1e-12 else 1.0
        mdd, ulcer = _compute_mdd_and_ulcer(nav_arr)
        cagr = ((final_nav ** (1.0 / span_years)) - 1.0) if (span_years > 0 and final_nav > 0) else None
        stk_val_end = float(st["stk_u"] * cs[last_idx])
        return {
            "final_nav": final_nav,
            "shadow_etf_final_nav": shadow_final,
            "pme_vs_tier2": pme,
            "cagr": cagr,
            "max_drawdown": mdd,
            "ulcer_index": ulcer,
            "beat_tier1": final_nav >= t1_final,
            "beat_tier2": final_nav >= t2_final,
            "max_deployed_pct": st["max_deployed_pct"],
            "final_bullets_pct": (st["bullets_used"] / TOTAL_BULLETS) * 100.0,
            "final_deployed_pct": (stk_val_end / final_nav) * 100.0 if final_nav > 0 else 0.0,
            "buy_events": st["buy_events"],
            "delayed_buy_events": st["delayed_buy_events"],
            "fair_buys": st["fair_buys"],
            "heavy_buys": st["heavy_buys"],
            "sell_events": st["sell_events"],
            "total_sell_cycles": st["total_sell_cycles"],
            "first_buy_date": st["first_buy_date"],
            "first_full_date": st["first_full_date"],
            "filings_to_full": st["filings_to_full"],
            "trades": st["trades"],
        }

    out: dict[str, Any] = {
        "symbol": panel.symbols[stock_idx],
        "group": panel.groups[stock_idx],
        "market": mkt,
        "split": panel.splits[stock_idx],
        "start_date": i32_to_iso(int(d_i32[start_idx])),
        "end_date": i32_to_iso(int(d_i32[last_idx])),
        "span_years": span_years,
        "moat_broken_exits": moat_broken_exits,
        "tier1_final_nav": t1_final,
        "tbill_final_nav": tb_final,
        "tier2_final_nav": t2_final,
        "stock_bh_final_nav": bh_final,
        "mode_a": _finalize(st_a, nav_a),
        "mode_b": _finalize(st_b, nav_b),
        "_start_bar_idx": start_idx,
    }
    if return_curves:
        out["mode_a_nav_curve"] = nav_a
        out["mode_b_nav_curve"] = nav_b
        out["mode_a_etf_curve"] = etf_a
        out["mode_b_etf_curve"] = etf_b
    return out


def _select_stock_indices(panel: PanelDataset, splits: Sequence[str], unlock_holdout: bool) -> list[int]:
    want = set(splits)
    if "sealed_holdout" in want and not unlock_holdout:
        raise HoldoutLockedError("Access to 'sealed_holdout' requires unlock_holdout=True")
    return [i for i in range(panel.n_stocks) if panel.splits[i] in want]


def run_backtest(
    panel: PanelDataset,
    signals: SignalTable,
    *,
    cfg: ExecutionConfig,
    splits: tuple[str, ...] = ("train", "val"),
    unlock_holdout: bool = False,
    fee_bps_by_market: Mapping[str, float] | None = None,
    ledger: TrialLedger | None = None,
    label: str = "backtest",
) -> dict[str, Any]:
    idxs = _select_stock_indices(panel, splits, unlock_holdout)
    results = [
        simulate_stock_fast(panel, signals, s, cfg=cfg, fee_bps_by_market=fee_bps_by_market)
        for s in idxs
    ]
    summary = {
        "n_stocks": len(results),
        "median_nav_a": float(statistics.median([r["mode_a"]["final_nav"] for r in results])) if results else 1.0,
        "median_nav_b": float(statistics.median([r["mode_b"]["final_nav"] for r in results])) if results else 1.0,
        "median_pme_b": float(statistics.median([r["mode_b"]["pme_vs_tier2"] for r in results])) if results else 1.0,
        "median_ulcer_b": float(statistics.median([r["mode_b"]["ulcer_index"] for r in results])) if results else 0.0,
    }
    if ledger is not None:
        ledger.append(
            label=label,
            splits=splits,
            unlock_holdout=unlock_holdout,
            params={"cfg": asdict(cfg)},
            summary=summary,
            source_sha256=panel.source_sha256,
        )
    return {"summary": summary, "results": results}


def run_cohort_matrix(
    panel: PanelDataset,
    signals: SignalTable,
    *,
    cfg: ExecutionConfig,
    sampling: CohortSamplingSpec,
    splits: tuple[str, ...] = ("train", "val"),
    unlock_holdout: bool = False,
    fee_bps_by_market: Mapping[str, float] | None = None,
    ledger: TrialLedger | None = None,
    label: str = "cohort_matrix",
    record_trades: bool = False,
) -> dict[str, Any]:
    idxs = _select_stock_indices(panel, splits, unlock_holdout)
    entries = generate_cohort_entries(panel, sampling, stock_indices=idxs)
    cohort_end_ord = iso_to_ord(sampling.end_date) if sampling.end_date else None

    nav_a_list: list[float] = []
    nav_b_list: list[float] = []
    pme_b_list: list[float] = []
    ulcer_b_list: list[float] = []
    mdd_a_list: list[float] = []
    paths: list[dict[str, Any]] = []
    for ent in entries:
        res = simulate_stock_fast(
            panel,
            signals,
            ent.stock_idx,
            cfg=cfg,
            entry_bar_idx=ent.entry_bar_idx,
            attach_latest_filing_as_of_entry=sampling.attach_latest_filing_as_of_entry,
            max_filing_staleness_days=sampling.max_filing_staleness_days,
            cohort_end_ord=cohort_end_ord,
            fee_bps_by_market=fee_bps_by_market,
            record_trades=record_trades,
        )
        nav_a_list.append(res["mode_a"]["final_nav"])
        nav_b_list.append(res["mode_b"]["final_nav"])
        pme_b_list.append(res["mode_b"]["pme_vs_tier2"])
        ulcer_b_list.append(res["mode_b"]["ulcer_index"])
        mdd_a_list.append(res["mode_a"]["max_drawdown"])
        paths.append({
            "symbol": res["symbol"],
            "group": res["group"],
            "cohort_id": ent.cohort_id,
            "start_date": res["start_date"],
            "nav_a": res["mode_a"]["final_nav"],
            "nav_b": res["mode_b"]["final_nav"],
            "pme_b": res["mode_b"]["pme_vs_tier2"],
            "mdd_a": res["mode_a"]["max_drawdown"],
            "ulcer_b": res["mode_b"]["ulcer_index"],
            "buys_a": res["mode_a"]["buy_events"],
        })

    if nav_a_list:
        arr_b = np.array(nav_b_list, dtype=np.float64)
        arr_pme = np.array(pme_b_list, dtype=np.float64)
        summary = {
            "total_paths": len(paths),
            "median_nav_a": float(np.median(nav_a_list)),
            "median_nav_b": float(np.median(arr_b)),
            "p20_nav_b": float(np.percentile(arr_b, 20)),
            "median_pme_b": float(np.median(arr_pme)),
            "p20_pme_b": float(np.percentile(arr_pme, 20)),
            "worst_mdd_a": float(min(mdd_a_list)),
            "median_ulcer_b": float(np.median(ulcer_b_list)),
        }
    else:
        summary = {"total_paths": 0, "median_nav_a": 1.0, "median_nav_b": 1.0, "p20_nav_b": 1.0, "median_pme_b": 1.0, "p20_pme_b": 1.0, "worst_mdd_a": 0.0, "median_ulcer_b": 0.0}

    if ledger is not None:
        ledger.append(
            label=label,
            splits=splits,
            unlock_holdout=unlock_holdout,
            params={"cfg": asdict(cfg), "sampling": asdict(sampling)},
            summary=summary,
            source_sha256=panel.source_sha256,
        )
    return {"total_paths": len(paths), "summary": summary, "paths": paths}


def run_multi_seed_check(
    panel: PanelDataset,
    signals: SignalTable,
    *,
    cfg: ExecutionConfig,
    sampling: CohortSamplingSpec,
    seeds: Sequence[int] = (7, 19, 42, 73, 101),
    splits: tuple[str, ...] = ("train", "val"),
    unlock_holdout: bool = False,
    fee_bps_by_market: Mapping[str, float] | None = None,
) -> dict[str, Any]:
    per_seed: list[dict[str, Any]] = []
    meds: list[float] = []
    pmes: list[float] = []
    for sd in seeds:
        s_spec = CohortSamplingSpec(**{**asdict(sampling), "mode": "stratified_random", "seed": int(sd)})
        out = run_cohort_matrix(
            panel,
            signals,
            cfg=cfg,
            sampling=s_spec,
            splits=splits,
            unlock_holdout=unlock_holdout,
            fee_bps_by_market=fee_bps_by_market,
            ledger=None,
            label=f"seed_{sd}",
            record_trades=False,
        )
        m = float(out["summary"]["median_nav_b"])
        p = float(out["summary"]["median_pme_b"])
        meds.append(m)
        pmes.append(p)
        per_seed.append({"seed": int(sd), **out["summary"]})

    return {
        "seeds": [int(s) for s in seeds],
        "median_of_seed_medians": float(statistics.median(meds)) if meds else 1.0,
        "seed_dispersion_std": float(statistics.stdev(meds)) if len(meds) >= 2 else 0.0,
        "median_pme_across_seeds": float(statistics.median(pmes)) if pmes else 1.0,
        "per_seed": per_seed,
    }
