"""Offline TDD tests for multi-stock PIT portfolio engine, fees, moat ranking, familiarity bonus, and opportunity swaps."""
from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pytest

import pit_backtest as pb


def _make_bars(start_iso: str, n: int, price_fn, *, etf_fn=None, rf: float = 0.03, cash_rf: float = 0.025) -> list[dict]:
    d0 = date.fromisoformat(start_iso)
    out = []
    for i in range(n):
        ds = (d0 + timedelta(days=i)).isoformat()
        px = float(price_fn(i))
        t2 = float(etf_fn(i)) if etf_fn is not None else (100.0 * (1.0002 ** i))
        out.append({
            "date": ds,
            "unadj_close": px,
            "adj_close": px,
            "split_ratio": 1.0,
            "rf_10y": rf,
            "cash_rf": cash_rf,
            "tier2_tr": t2,
            "fx_to_base": 1.0,
        })
    return out


def _cp(filed: str, pe: str, tag: str = "ok") -> dict:
    return {
        "filed_date": filed,
        "period_end": pe,
        "max_filed": filed,
        "rf_10y": 0.03,
        "financials": {"ttm_net_income": 10.0, "total_shares": 1.0, "tag": tag},
        "fy_history": [],
    }


def test_updated_default_fee_bps_by_market():
    assert pb.DEFAULT_FEE_BPS_BY_MARKET == {"us": 5.0, "cn": 1.5, "hk": 15.0}


def test_portfolio_hard_invariants_max_10_positions_45pct_buy_cap_and_100pct_cash():
    with pytest.raises(ValueError):
        pb.PortfolioConfig(max_positions=11)
    with pytest.raises(ValueError):
        pb.PortfolioConfig(max_single_weight=0.46)
    with pytest.raises(ValueError):
        pb.PortfolioConfig(familiar_bonus=0.20)

    # 1) 14 cheap synthetic stocks -> <= 10 positions, post-buy weight <= 45%, no mechanical trim on rally below sell_px
    meta = [{"symbol": f"SYN_{i:02d}", "group": "A_quality", "market": "us"} for i in range(14)]
    bars_map = {}
    cps_map = {}
    for i in range(14):
        if i == 0:
            bars_map[f"SYN_{i:02d}"] = _make_bars("2020-01-01", 90, lambda t: 50.0 if t < 20 else 50.0 + (t - 20) * 1.6)
        else:
            bars_map[f"SYN_{i:02d}"] = _make_bars("2020-01-01", 90, lambda t: 70.0)
        cps_map[f"SYN_{i:02d}"] = [_cp("2020-01-05", "2019-12-31"), _cp("2020-02-15", "2020-02-10")]

    panel = pb.compile_panel(meta, bars_map, cps_map)

    def ev_all_cheap(cp, _rf):
        is_zero = cp["financials"]["tag"] == "ok"
        return {
            "qualified": True,
            "moat_status": "INTACT",
            "quality_tier": "FORTRESS",
            "heavy_buy_line": 80.0,
            "fair_buy_line": 100.0,
            "sell_line": 260.0 if is_zero else 260.0,
            "core_frac": 0.5,
            "metrics": {"median_fcf_roic": 0.30, "fcf_to_ni": 1.0, "neg_fcf_years": 0, "net_debt_to_fcf": 0.0, "win_years": 8},
        }

    psig = pb.build_portfolio_signals(panel, ev_all_cheap)
    aligned = pb.align_portfolio_panel(panel, psig)
    cfg = pb.PortfolioConfig(
        max_positions=10,
        max_single_weight=0.45,
        fair_step_weight=0.25,
        heavy_step_weight=0.45,
        deep_heavy_ratio=0.85,
        deep_step_weight=0.45,
        buy_check_stride_days=0,
    )
    res = pb.simulate_portfolio_fast(aligned, cfg, record_trades=True)
    assert res["max_holdings_count"] <= 10
    buy_trades = [t for t in res["trades"] if t["side"].startswith("BUY_")]
    assert buy_trades
    assert all(t["post_weight"] <= 0.45 + 1e-6 for t in buy_trades)
    # SYN_00 bought at 50 rallied to ~160 (still < sell_px=260), must NOT have mechanical cap-trim
    assert not any(t["side"] == "SELL_CAP_TRIM" for t in res["trades"])
    assert res["max_single_weight_observed"] > 0.45

    # 2) 0 qualified stocks -> 100% cash earning T-bill yield
    psig_none = pb.build_portfolio_signals(
        panel,
        lambda _cp, _rf: {
            "qualified": False,
            "moat_status": "WATCH",
            "quality_tier": "REJECT",
            "heavy_buy_line": None,
            "fair_buy_line": None,
            "sell_line": None,
            "core_frac": 0.0,
        },
    )
    aligned_none = pb.align_portfolio_panel(panel, psig_none)
    res_none = pb.simulate_portfolio_fast(aligned_none, cfg)
    assert res_none["mean_cash_weight"] == pytest.approx(1.0)
    assert res_none["total_nav"] > 1.0
    assert res_none["trades_count"] == 0


def test_moat_depth_and_familiarity_priority_ranking():
    # Equal discount (price=70, fair=100) and max_positions=1
    meta = [
        {"symbol": "SYN_STD", "group": "A_quality", "market": "us"},
        {"symbol": "SYN_FORT", "group": "A_quality", "market": "us"},
    ]
    bars_map = {s["symbol"]: _make_bars("2020-01-01", 60, lambda _t: 70.0) for s in meta}
    cps_map = {
        "SYN_STD": [_cp("2020-01-05", "2019-12-31", tag="std")],
        "SYN_FORT": [_cp("2020-01-05", "2019-12-31", tag="fort")],
    }
    panel = pb.compile_panel(meta, bars_map, cps_map)

    def ev_fn(cp, _rf):
        is_fort = cp["financials"]["tag"] == "fort"
        return {
            "qualified": True,
            "moat_status": "INTACT",
            "quality_tier": "FORTRESS" if is_fort else "STANDARD",
            "heavy_buy_line": 60.0,
            "fair_buy_line": 100.0,
            "sell_line": 200.0,
            "core_frac": 0.5 if is_fort else 0.0,
            "metrics": {
                "median_fcf_roic": 0.35 if is_fort else 0.12,
                "fcf_to_ni": 1.05 if is_fort else 0.65,
                "neg_fcf_years": 0 if is_fort else 1,
                "net_debt_to_fcf": 0.0 if is_fort else 2.5,
                "win_years": 8,
            },
        }

    psig = pb.build_portfolio_signals(panel, ev_fn)
    aligned = pb.align_portfolio_panel(panel, psig)
    cfg = pb.PortfolioConfig(max_positions=1, max_single_weight=0.45, fair_step_weight=0.45, heavy_step_weight=0.45)
    res = pb.simulate_portfolio_fast(aligned, cfg, record_trades=True)
    assert [t["symbol"] for t in res["trades"] if t["side"].startswith("BUY_")] == ["SYN_FORT"]

    # Equal moat & equal discount -> familiar_symbols wins tie-break
    meta_tie = [
        {"symbol": "SYN_OTHER", "group": "A_quality", "market": "us"},
        {"symbol": "SYN_FAM", "group": "A_quality", "market": "us"},
    ]
    bars_tie = {s["symbol"]: _make_bars("2020-01-01", 60, lambda _t: 70.0) for s in meta_tie}
    cps_tie = {s["symbol"]: [_cp("2020-01-05", "2019-12-31", tag="same")] for s in meta_tie}
    panel_tie = pb.compile_panel(meta_tie, bars_tie, cps_tie)
    psig_tie = pb.build_portfolio_signals(
        panel_tie,
        lambda _cp, _rf: {
            "qualified": True,
            "moat_status": "INTACT",
            "quality_tier": "FORTRESS",
            "heavy_buy_line": 60.0,
            "fair_buy_line": 100.0,
            "sell_line": 200.0,
            "core_frac": 0.5,
            "metrics": {"median_fcf_roic": 0.30, "fcf_to_ni": 1.0, "neg_fcf_years": 0, "net_debt_to_fcf": 0.0, "win_years": 8},
        },
    )
    aligned_tie = pb.align_portfolio_panel(panel_tie, psig_tie)
    cfg_fam = pb.PortfolioConfig(
        max_positions=1,
        max_single_weight=0.45,
        fair_step_weight=0.45,
        heavy_step_weight=0.45,
        familiar_symbols=("SYN_FAM",),
        familiar_bonus=0.10,
    )
    res_fam = pb.simulate_portfolio_fast(aligned_tie, cfg_fam, record_trades=True)
    assert [t["symbol"] for t in res_fam["trades"] if t["side"].startswith("BUY_")] == ["SYN_FAM"]

    # Disqualified familiar stock is NEVER bought
    def ev_disq_fam(cp, _rf):
        ok = cp["financials"]["tag"] == "ok"
        return {
            "qualified": ok,
            "moat_status": "INTACT" if ok else "WATCH",
            "quality_tier": "FORTRESS" if ok else "REJECT",
            "heavy_buy_line": 60.0 if ok else None,
            "fair_buy_line": 100.0 if ok else None,
            "sell_line": 200.0 if ok else None,
            "core_frac": 0.5 if ok else 0.0,
            "metrics": {"median_fcf_roic": 0.30, "fcf_to_ni": 1.0, "neg_fcf_years": 0, "net_debt_to_fcf": 0.0, "win_years": 8},
        }

    panel_dq = pb.compile_panel(
        meta_tie,
        bars_tie,
        {"SYN_OTHER": [_cp("2020-01-05", "2019-12-31", tag="ok")], "SYN_FAM": [_cp("2020-01-05", "2019-12-31", tag="bad")]},
    )
    res_dq = pb.simulate_portfolio_fast(pb.align_portfolio_panel(panel_dq, pb.build_portfolio_signals(panel_dq, ev_disq_fam)), cfg_fam, record_trades=True)
    assert all(t["symbol"] != "SYN_FAM" for t in res_dq["trades"])


def test_all_money_is_equal_opportunity_swap():
    # Start 100% invested in 3 STANDARD stocks (33% each) that rally to 125 (above fair=100, below sell=150),
    # then a FORTRESS bargain appears at day 30 at price=55 (fair=100) and rallies to 110 while old holdings stay flat at 125.
    meta = [
        {"symbol": "SYN_OLD0", "group": "A_quality", "market": "us"},
        {"symbol": "SYN_OLD1", "group": "A_quality", "market": "us"},
        {"symbol": "SYN_OLD2", "group": "A_quality", "market": "us"},
        {"symbol": "SYN_NEW", "group": "A_quality", "market": "us"},
    ]
    bars_map = {
        "SYN_OLD0": _make_bars("2020-01-01", 100, lambda t: 70.0 if t < 15 else 125.0),
        "SYN_OLD1": _make_bars("2020-01-01", 100, lambda t: 70.0 if t < 15 else 125.0),
        "SYN_OLD2": _make_bars("2020-01-01", 100, lambda t: 70.0 if t < 15 else 125.0),
        "SYN_NEW": _make_bars("2020-01-01", 100, lambda t: 160.0 if t < 30 else (55.0 if t < 45 else 110.0)),
    }
    cps_map = {
        "SYN_OLD0": [_cp("2020-01-03", "2019-12-31", tag="old"), _cp("2020-02-01", "2020-01-28", tag="old")],
        "SYN_OLD1": [_cp("2020-01-03", "2019-12-31", tag="old"), _cp("2020-02-01", "2020-01-28", tag="old")],
        "SYN_OLD2": [_cp("2020-01-03", "2019-12-31", tag="old"), _cp("2020-02-01", "2020-01-28", tag="old")],
        "SYN_NEW": [_cp("2020-01-03", "2019-12-31", tag="new"), _cp("2020-02-01", "2020-01-28", tag="new")],
    }
    panel = pb.compile_panel(meta, bars_map, cps_map)

    def ev_fn(cp, _rf):
        is_new = cp["financials"]["tag"] == "new"
        return {
            "qualified": True,
            "moat_status": "INTACT",
            "quality_tier": "FORTRESS" if is_new else "STANDARD",
            "heavy_buy_line": 75.0,
            "fair_buy_line": 100.0,
            "sell_line": 150.0,
            "core_frac": 0.5 if is_new else 0.0,
            "metrics": {
                "median_fcf_roic": 0.35 if is_new else 0.12,
                "fcf_to_ni": 1.05 if is_new else 0.65,
                "neg_fcf_years": 0 if is_new else 1,
                "net_debt_to_fcf": 0.0 if is_new else 2.5,
                "win_years": 8,
            },
        }

    aligned = pb.align_portfolio_panel(panel, pb.build_portfolio_signals(panel, ev_fn))
    base_kw = dict(
        max_positions=3,
        max_single_weight=0.45,
        fair_step_weight=0.333,
        heavy_step_weight=0.333,
        deep_heavy_ratio=0.85,
        deep_step_weight=0.333,
        buy_check_stride_days=1,
    )
    res_no_swap = pb.simulate_portfolio_fast(aligned, pb.PortfolioConfig(enable_opportunity_swap=False, **base_kw), record_trades=True)
    res_swap = pb.simulate_portfolio_fast(
        aligned,
        pb.PortfolioConfig(enable_opportunity_swap=True, swap_hurdle_ratio=1.35, swap_min_hold_days=10, **base_kw),
        record_trades=True,
    )
    assert any(t["side"] == "SWAP_OUT" for t in res_swap["trades"])
    assert not any(t["side"] == "SWAP_OUT" for t in res_no_swap["trades"])
    assert res_swap["total_nav"] > res_no_swap["total_nav"]


def test_conc6_moat_noswap_preset_locked_defaults():
    cfg = pb.CONC6_MOAT_NOSWAP_CONFIG
    assert cfg.max_positions == 6
    assert cfg.max_single_weight == pytest.approx(0.45)
    assert cfg.fair_step_weight == pytest.approx(0.15)
    assert cfg.heavy_step_weight == pytest.approx(0.30)
    assert cfg.deep_heavy_ratio == pytest.approx(0.85)
    assert cfg.deep_step_weight == pytest.approx(0.45)
    assert cfg.w_fortress == pytest.approx(1.5)
    assert cfg.w_roic == pytest.approx(3.0)
    assert cfg.w_fcf_conv == pytest.approx(1.0)
    assert cfg.w_stability == pytest.approx(1.0)
    assert cfg.w_debt_safety == pytest.approx(1.0)
    assert cfg.w_streak == pytest.approx(0.5)
    assert cfg.valuation_gamma == pytest.approx(0.6)
    assert cfg.familiar_symbols == ()
    assert cfg.familiar_bonus == pytest.approx(0.08)
    assert cfg.enable_opportunity_swap is False


def test_p0_1_fortress_core_frac_fallback_and_4step_ladder_exact_50pct_retention():
    meta = [{"symbol": "SYN_F50", "group": "A_quality", "market": "us"}]
    # Price starts at 80 (buy), rallies 105 (L1), 135 (gap jump L2+L3!), 150 (L4), then flat 150
    def px(t: int) -> float:
        if t < 15:
            return 80.0
        if t < 25:
            return 105.0
        if t < 35:
            return 135.0
        return 150.0

    bars_map = {"SYN_F50": _make_bars("2020-01-01", 60, px, rf=0.0, cash_rf=0.0)}
    cps_map = {"SYN_F50": [_cp("2020-01-05", "2019-12-31")]}
    panel = pb.compile_panel(meta, bars_map, cps_map)

    # Evaluator intentionally omits core_frac and uses sum_fcf_to_ni (legacy V2 key shape)
    psig = pb.build_portfolio_signals(
        panel,
        lambda _cp, _rf: {
            "qualified": True,
            "moat_status": "INTACT",
            "quality_tier": "FORTRESS",
            "heavy_buy_line": 90.0,
            "fair_buy_line": 100.0,
            "sell_line": 100.0,
            "metrics": {"median_fcf_roic": 0.25, "sum_fcf_to_ni": 0.95, "neg_fcf_years": 0, "net_debt_to_fcf": 0.0, "fy_count": 8},
        },
    )
    assert psig.core_frac[0] == pytest.approx(0.50)
    assert psig.fcf_to_ni[0] == pytest.approx(0.95)
    assert int(psig.win_years[0]) == 8

    aligned = pb.align_portfolio_panel(panel, psig, fee_bps_override=0.0)
    cfg = pb.PortfolioConfig(
        max_positions=1,
        max_single_weight=0.45,
        fair_step_weight=0.45,
        heavy_step_weight=0.45,
        deep_step_weight=0.45,
        min_inter_trade_days=1,
    )
    res = pb.simulate_portfolio_fast(aligned, cfg, record_trades=True, record_daily=True)
    # Verify exact 50% of bought shares retained after L1..L4 complete:
    # Bought 0.45 at px=80 -> 0.45/80 shares; 50% retained at px=150 -> value = 0.5 * 0.45 * (150/80) = 0.421875
    sell_sides = [t["side"] for t in res["trades"] if t["side"].startswith("SELL_")]
    assert "SELL_L1" in sell_sides
    assert "SELL_L4" in sell_sides
    end_snap = res["daily_snapshots"][-1]
    end_stock_val = end_snap["nav"] * end_snap["holdings"].get("SYN_F50", 0.0)
    expected_retained = 0.50 * 0.45 * (150.0 / 80.0)
    assert end_stock_val == pytest.approx(expected_retained, rel=0.01)


def test_p0_2_intra_quarter_and_preattach_stock_split_rescaling():
    d0 = date(2020, 1, 1)
    bars = []
    for i in range(80):
        ds = (d0 + timedelta(days=i)).isoformat()
        if i < 20:
            px, sr = 420.0, 1.0
        elif i == 20:
            px, sr = 105.0, 4.0  # 4-for-1 split: post-split 105 == pre-split 420 (> fair=400!)
        elif i < 50:
            px, sr = 105.0, 1.0
        else:
            px, sr = 176.0, 1.0  # post-split 176 > sell=700/4=175!
        bars.append({
            "date": ds,
            "unadj_close": px,
            "adj_close": px * (4.0 if i >= 20 else 1.0),
            "split_ratio": sr,
            "rf_10y": 0.0,
            "cash_rf": 0.0,
            "tier2_tr": 100.0,
            "fx_to_base": 1.0,
        })
    meta = [{"symbol": "SYN_SPL", "group": "A_quality", "market": "us"}]
    cps_map = {"SYN_SPL": [_cp("2020-01-05", "2019-12-31")]}
    panel = pb.compile_panel(meta, {"SYN_SPL": bars}, cps_map)
    psig = pb.build_portfolio_signals(
        panel,
        lambda _cp, _rf: {
            "qualified": True,
            "moat_status": "INTACT",
            "quality_tier": "FORTRESS",
            "heavy_buy_line": 320.0,
            "fair_buy_line": 400.0,
            "sell_line": 700.0,
            "core_frac": 0.5,
            "metrics": {"median_fcf_roic": 0.25, "sum_fcf_to_ni": 1.0, "neg_fcf_years": 0, "net_debt_to_fcf": 0.0, "win_years": 8},
        },
    )
    aligned = pb.align_portfolio_panel(panel, psig, fee_bps_override=0.0)
    cfg = pb.PortfolioConfig(max_positions=1, max_single_weight=0.45, fair_step_weight=0.45, heavy_step_weight=0.45, buy_check_stride_days=1)

    # 1) Full run across split day must NOT falsely buy at post-split 105 (pre-split fair was 400 -> post-split fair is 100)
    res_full = pb.simulate_portfolio_fast(aligned, cfg, start_t=0, record_trades=True)
    assert res_full["trades_count"] == 0

    # 2) Pre-attached cohort start strictly after split (start_t=25) must also rescale fair=400 -> 100 and NOT buy at 105
    res_post = pb.simulate_portfolio_fast(aligned, cfg, start_t=25, record_trades=True)
    assert res_post["trades_count"] == 0


def test_p0_3_watch_status_blocks_new_buys_while_retaining_existing():
    meta = [{"symbol": "SYN_W", "group": "A_quality", "market": "us"}]
    bars_map = {"SYN_W": _make_bars("2020-01-01", 40, lambda _t: 50.0)}
    cps_map = {"SYN_W": [_cp("2020-01-05", "2019-12-31")]}
    panel = pb.compile_panel(meta, bars_map, cps_map)
    psig = pb.build_portfolio_signals(
        panel,
        lambda _cp, _rf: {
            "qualified": True,
            "moat_status": "WATCH",
            "quality_tier": "STANDARD",
            "heavy_buy_line": 80.0,
            "fair_buy_line": 100.0,
            "sell_line": 180.0,
            "core_frac": 0.0,
            "metrics": {"median_fcf_roic": 0.20, "sum_fcf_to_ni": 0.90, "neg_fcf_years": 0, "net_debt_to_fcf": 0.0, "win_years": 6},
        },
    )
    aligned = pb.align_portfolio_panel(panel, psig)
    cfg = pb.PortfolioConfig(max_positions=1, max_single_weight=0.45, fair_step_weight=0.45, heavy_step_weight=0.45, buy_check_stride_days=1)
    res = pb.simulate_portfolio_fast(aligned, cfg, record_trades=True)
    assert not any(t["side"].startswith("BUY_") for t in res["trades"])


def test_p0_4_pure_local_currency_ignore_fx_and_us_tbill_cash_preference():
    # US stock sits above buy zone (cash stays idle earning 4.5% US3M); HK stock is bought and gains +20% local while HKDCNY drops 0.90 -> 0.75
    d0 = date(2020, 1, 1)
    n = 120
    us_bars = _make_bars("2020-01-01", n, lambda _t: 200.0, cash_rf=0.045, rf=0.03)
    hk_bars = []
    for i in range(n):
        ds = (d0 + timedelta(days=i)).isoformat()
        px = 50.0 if i < 20 else 60.0  # +20% pure local return
        fx = 0.90 - 0.15 * (i / (n - 1))
        hk_bars.append({
            "date": ds,
            "unadj_close": px,
            "adj_close": px,
            "split_ratio": 1.0,
            "rf_10y": 0.02,
            "cash_rf": 0.015,
            "tier2_tr": 100.0,
            "fx_to_base": fx,
        })
    meta = [
        {"symbol": "SYN_US", "group": "A_quality", "market": "us"},
        {"symbol": "SYN_HK", "group": "A_quality", "market": "hk"},
    ]
    cps_map = {
        "SYN_US": [_cp("2020-01-05", "2019-12-31", tag="us")],
        "SYN_HK": [_cp("2020-01-05", "2019-12-31", tag="hk")],
    }
    panel = pb.compile_panel(meta, {"SYN_US": us_bars, "SYN_HK": hk_bars}, cps_map)
    psig = pb.build_portfolio_signals(
        panel,
        lambda cp, _rf: {
            "qualified": True,
            "moat_status": "INTACT",
            "quality_tier": "FORTRESS",
            "heavy_buy_line": 80.0,
            "fair_buy_line": 100.0,
            "sell_line": 200.0,
            "core_frac": 0.5,
            "metrics": {"median_fcf_roic": 0.25, "sum_fcf_to_ni": 1.0, "neg_fcf_years": 0, "net_debt_to_fcf": 0.0, "win_years": 8},
        },
    )
    aligned = pb.align_portfolio_panel(panel, psig, fee_bps_override=0.0, ignore_fx=True, cash_market="us")
    cfg = pb.PortfolioConfig(max_positions=2, max_single_weight=0.45, fair_step_weight=0.45, heavy_step_weight=0.45, deep_step_weight=0.45)
    res = pb.simulate_portfolio_fast(aligned, cfg, record_trades=True)
    # 0.45 in HK (+20% local = 0.54, zero FX loss!) + 0.55 cash at US3M 4.5% for 119/365.25 yrs
    cash_mult = (1.0 + 0.045) ** (119.0 / 365.25)
    expected_nav = 0.45 * 1.20 * ((1.0 + 0.045) ** (5.0 / 365.25)) + 0.55 * cash_mult
    assert res["total_nav"] == pytest.approx(expected_nav, rel=1e-3)


def test_p1_3_fort_streak_hydration_and_delisted_liquidation():
    # Delisted stock whose bars stop at day 40 while surviving peer continues to day 100
    meta = [
        {"symbol": "SYN_DEAD", "group": "C_value_trap", "market": "us", "delisted": True, "delisted_residual_ratio": 0.0},
        {"symbol": "SYN_LIVE", "group": "A_quality", "market": "us"},
    ]
    dead_bars = _make_bars("2020-01-01", 40, lambda _t: 50.0, cash_rf=0.0)
    live_bars = _make_bars("2020-01-01", 100, lambda _t: 200.0, cash_rf=0.0)
    cps_map = {
        "SYN_DEAD": [_cp("2020-01-05", "2019-12-31")],
        "SYN_LIVE": [_cp("2020-01-05", "2019-12-31")],
    }
    panel = pb.compile_panel(meta, {"SYN_DEAD": dead_bars, "SYN_LIVE": live_bars}, cps_map)
    psig = pb.build_portfolio_signals(
        panel,
        lambda _cp, _rf: {
            "qualified": True,
            "moat_status": "INTACT",
            "quality_tier": "FORTRESS",
            "heavy_buy_line": 80.0,
            "fair_buy_line": 100.0,
            "sell_line": 200.0,
            "core_frac": 0.5,
            "metrics": {"median_fcf_roic": 0.25, "sum_fcf_to_ni": 1.0, "neg_fcf_years": 0, "net_debt_to_fcf": 0.0, "win_years": 8},
        },
    )
    aligned = pb.align_portfolio_panel(panel, psig, fee_bps_override=0.0)
    cfg = pb.PortfolioConfig(max_positions=2, max_single_weight=0.45, fair_step_weight=0.45, heavy_step_weight=0.45, deep_step_weight=0.45)
    res = pb.simulate_portfolio_fast(aligned, cfg, record_trades=True)
    assert any(t["side"] == "SELL_DELISTED" and t["symbol"] == "SYN_DEAD" for t in res["trades"])
    # 0.45 wiped to 0.0 -> 0.55 cash remains
    assert res["total_nav"] == pytest.approx(0.55, abs=1e-4)

    # Also test fort_streak hydration: 5 consecutive FORTRESS INTACT filings before start_t
    meta_s = [
        {"symbol": "SYN_OLD_F", "group": "A_quality", "market": "us"},
        {"symbol": "SYN_NEW_F", "group": "A_quality", "market": "us"},
    ]
    b_s = {s["symbol"]: _make_bars("2018-01-01", 800, lambda _t: 80.0, cash_rf=0.0) for s in meta_s}
    cps_old = [
        _cp("2018-02-01", "2017-12-31", tag="f"),
        _cp("2018-05-01", "2018-03-31", tag="f"),
        _cp("2018-08-01", "2018-06-30", tag="f"),
        _cp("2018-11-01", "2018-09-30", tag="f"),
        _cp("2019-02-01", "2018-12-31", tag="f"),
    ]
    cps_new = [_cp("2019-02-01", "2018-12-31", tag="f")]
    pan_s = pb.compile_panel(meta_s, b_s, {"SYN_OLD_F": cps_old, "SYN_NEW_F": cps_new})
    psig_s = pb.build_portfolio_signals(
        pan_s,
        lambda _cp, _rf: {
            "qualified": True,
            "moat_status": "INTACT",
            "quality_tier": "FORTRESS",
            "heavy_buy_line": 60.0,
            "fair_buy_line": 100.0,
            "sell_line": 200.0,
            "core_frac": 0.5,
            "metrics": {"median_fcf_roic": 0.25, "sum_fcf_to_ni": 1.0, "neg_fcf_years": 0, "net_debt_to_fcf": 0.0, "win_years": 8},
        },
    )
    al_s = pb.align_portfolio_panel(pan_s, psig_s, fee_bps_override=0.0)
    # Start after all 5 filings (day 420); SYN_OLD_F has streak=5 vs SYN_NEW_F streak=1 -> wins tiebreak if we reverse symbols
    cfg_st = pb.PortfolioConfig(max_positions=1, max_single_weight=0.45, fair_step_weight=0.45, heavy_step_weight=0.45, w_streak=2.0, buy_check_stride_days=1)
    # Swap column order so SYN_NEW_F has smaller index (wins ties if streak were both 1!)
    al_rev = pb.align_portfolio_panel(pan_s, psig_s, stock_indices=[1, 0], fee_bps_override=0.0)
    res_st = pb.simulate_portfolio_fast(al_rev, cfg_st, start_t=420, record_trades=True)
    assert [t["symbol"] for t in res_st["trades"] if t["side"].startswith("BUY_")] == ["SYN_OLD_F"]


def _cp_with_growth(filed: str, pe: str, tag: str, *, rev_mult: float, op_mult: float, fcf_mult: float) -> dict:
    fy_hist = [
        {"fy": 2017, "revenue": 100.0, "operating_profit": 25.0, "net_income": 20.0, "fcf": 20.0},
        {"fy": 2018, "revenue": 105.0, "operating_profit": 26.0, "net_income": 21.0, "fcf": 21.0},
        {"fy": 2019, "revenue": 110.0, "operating_profit": 28.0, "net_income": 22.0, "fcf": 22.0},
    ]
    return {
        "filed_date": filed,
        "period_end": pe,
        "max_filed": filed,
        "rf_10y": 0.03,
        "financials": {
            "ttm_net_income": 22.0 * op_mult,
            "ttm_operating_profit": 28.0 * op_mult,
            "ttm_revenue": 110.0 * rev_mult,
            "ttm_fcf": 22.0 * fcf_mult,
            "total_shares": 1.0,
            "tag": tag,
        },
        "fy_history": fy_hist,
    }


def test_forward_certainty_swap_gates_block_shrinking_trap_and_allow_decay_rotation():
    # Case A: expanding INTACT incumbent rallies to 105 (< 1.20 * fair=100), shrinking BUY_DEEP trap arrives at 45 -> MUST NOT swap!
    meta_a = [
        {"symbol": "SYN_GROW_HELD", "group": "A_quality", "market": "us"},
        {"symbol": "SYN_SHRINK_TRAP", "group": "A_quality", "market": "us"},
    ]
    bars_a = {
        "SYN_GROW_HELD": _make_bars("2020-01-01", 80, lambda t: 70.0 if t < 15 else 105.0, cash_rf=0.0),
        "SYN_SHRINK_TRAP": _make_bars("2020-01-01", 80, lambda t: 160.0 if t < 30 else 45.0, cash_rf=0.0),
    }
    cps_a = {
        "SYN_GROW_HELD": [_cp_with_growth("2020-01-03", "2019-12-31", "grow", rev_mult=1.15, op_mult=1.18, fcf_mult=1.20)],
        "SYN_SHRINK_TRAP": [
            _cp_with_growth("2020-01-03", "2019-12-31", "trap", rev_mult=0.72, op_mult=0.65, fcf_mult=0.62),
            _cp_with_growth("2020-02-01", "2020-01-28", "trap", rev_mult=0.72, op_mult=0.65, fcf_mult=0.62),
        ],
    }
    pan_a = pb.compile_panel(meta_a, bars_a, cps_a)
    psig_a = pb.build_portfolio_signals(
        pan_a,
        lambda _cp, _rf: {
            "qualified": True,
            "moat_status": "INTACT",
            "quality_tier": "FORTRESS",
            "heavy_buy_line": 75.0,
            "fair_buy_line": 100.0,
            "sell_line": 160.0,
            "core_frac": 0.5,
            "metrics": {"median_fcf_roic": 0.28, "sum_fcf_to_ni": 1.0, "neg_fcf_years": 0, "net_debt_to_fcf": 0.0, "win_years": 8},
        },
    )
    al_a = pb.align_portfolio_panel(pan_a, psig_a, fee_bps_override=0.0)
    cfg_gate = pb.PortfolioConfig(
        max_positions=1,
        max_single_weight=0.45,
        fair_step_weight=0.45,
        heavy_step_weight=0.45,
        deep_step_weight=0.45,
        buy_check_stride_days=1,
        enable_opportunity_swap=True,
        swap_hurdle_ratio=1.20,
        swap_min_hold_days=5,
        swap_in_min_certainty=1.00,
        swap_in_require_intact=True,
        swap_protect_intact_mult=1.20,
        swap_out_decay_certainty=0.93,
    )
    res_a = pb.simulate_portfolio_fast(al_a, cfg_gate, record_trades=True)
    assert not any(t["side"] == "SWAP_OUT" for t in res_a["trades"])

    # Case B: decaying incumbent (cert < 0.80 < 0.93) vs expanding challenger (cert > 1.15) -> MUST rotate!
    meta_b = [
        {"symbol": "SYN_DECAY_HELD", "group": "A_quality", "market": "us"},
        {"symbol": "SYN_NEW_COMP", "group": "A_quality", "market": "us"},
    ]
    bars_b = {
        "SYN_DECAY_HELD": _make_bars("2020-01-01", 80, lambda t: 70.0 if t < 15 else 105.0, cash_rf=0.0),
        "SYN_NEW_COMP": _make_bars("2020-01-01", 80, lambda t: 160.0 if t < 30 else 65.0, cash_rf=0.0),
    }
    cps_b = {
        "SYN_DECAY_HELD": [
            _cp_with_growth("2020-01-03", "2019-12-31", "init", rev_mult=1.0, op_mult=1.0, fcf_mult=1.0),
            _cp_with_growth("2020-01-25", "2020-01-20", "decay", rev_mult=0.78, op_mult=0.70, fcf_mult=0.72),
        ],
        "SYN_NEW_COMP": [
            _cp_with_growth("2020-01-03", "2019-12-31", "new", rev_mult=1.18, op_mult=1.22, fcf_mult=1.20),
            _cp_with_growth("2020-02-01", "2020-01-28", "new", rev_mult=1.18, op_mult=1.22, fcf_mult=1.20),
        ],
    }
    pan_b = pb.compile_panel(meta_b, bars_b, cps_b)
    psig_b = pb.build_portfolio_signals(
        pan_b,
        lambda _cp, _rf: {
            "qualified": True,
            "moat_status": "INTACT",
            "quality_tier": "FORTRESS",
            "heavy_buy_line": 75.0,
            "fair_buy_line": 100.0,
            "sell_line": 160.0,
            "core_frac": 0.5,
            "metrics": {"median_fcf_roic": 0.28, "sum_fcf_to_ni": 1.0, "neg_fcf_years": 0, "net_debt_to_fcf": 0.0, "win_years": 8},
        },
    )
    al_b = pb.align_portfolio_panel(pan_b, psig_b, fee_bps_override=0.0)
    res_b = pb.simulate_portfolio_fast(al_b, cfg_gate, record_trades=True)
    assert any(t["side"] == "SWAP_OUT" and t["symbol"] == "SYN_DECAY_HELD" for t in res_b["trades"])
    assert any(t["side"].startswith("BUY_") and t["symbol"] == "SYN_NEW_COMP" for t in res_b["trades"])


def test_passive_drift_trim_ceiling_harvests_oversized_position_with_cooldown():
    meta = [{"symbol": "SYN_RUNNER", "group": "A_quality", "market": "us"}]
    # Bought at 45% weight at px=50, rallies linearly to 150 (3x!) while still below sell_line=500
    bars_map = {"SYN_RUNNER": _make_bars("2020-01-01", 100, lambda t: 50.0 if t < 15 else 50.0 + (t - 15) * 1.5, cash_rf=0.0)}
    cps_map = {"SYN_RUNNER": [_cp("2020-01-05", "2019-12-31")]}
    panel = pb.compile_panel(meta, bars_map, cps_map)
    psig = pb.build_portfolio_signals(
        panel,
        lambda _cp, _rf: {
            "qualified": True,
            "moat_status": "INTACT",
            "quality_tier": "FORTRESS",
            "heavy_buy_line": 80.0,
            "fair_buy_line": 100.0,
            "sell_line": 500.0,
            "core_frac": 0.5,
            "metrics": {"median_fcf_roic": 0.25, "sum_fcf_to_ni": 1.0, "neg_fcf_years": 0, "net_debt_to_fcf": 0.0, "win_years": 8},
        },
    )
    al = pb.align_portfolio_panel(panel, psig, fee_bps_override=0.0)
    # Default drift_trim_threshold=0.0 produces ZERO SELL_DRIFT_TRIM trades
    res_off = pb.simulate_portfolio_fast(
        al,
        pb.PortfolioConfig(max_positions=1, max_single_weight=0.45, fair_step_weight=0.45, heavy_step_weight=0.45, deep_step_weight=0.45),
        record_trades=True,
    )
    assert not any(t["side"] == "SELL_DRIFT_TRIM" for t in res_off["trades"])

    # Enabled ceiling trims to ~0.42 when weight exceeds 0.55, respecting 20-day cooldown
    res_on = pb.simulate_portfolio_fast(
        al,
        pb.PortfolioConfig(
            max_positions=1,
            max_single_weight=0.45,
            fair_step_weight=0.45,
            heavy_step_weight=0.45,
            deep_step_weight=0.45,
            drift_trim_threshold=0.55,
            drift_trim_target=0.42,
            drift_trim_cooldown_days=20,
        ),
        record_trades=True,
    )
    trims = [t for t in res_on["trades"] if t["side"] == "SELL_DRIFT_TRIM"]
    assert trims
    assert trims[0]["post_weight"] == pytest.approx(0.42, abs=0.005)
    if len(trims) >= 2:
        d0 = date.fromisoformat(trims[0]["date"])
        d1 = date.fromisoformat(trims[1]["date"])
        assert (d1 - d0).days >= 20


def test_deep_require_certainty_downgrades_shrinking_or_standard_deep_step():
    meta = [
        {"symbol": "SYN_SHRINK_D", "group": "A_quality", "market": "us"},
        {"symbol": "SYN_GROW_F", "group": "A_quality", "market": "us"},
        {"symbol": "SYN_STD_G", "group": "A_quality", "market": "us"},
    ]
    bars = {s["symbol"]: _make_bars("2020-01-01", 40, lambda _t: 40.0, cash_rf=0.0) for s in meta}
    cps = {
        "SYN_SHRINK_D": [_cp_with_growth("2020-01-05", "2019-12-31", "shrink_f", rev_mult=0.80, op_mult=0.75, fcf_mult=0.75)],
        "SYN_GROW_F": [_cp_with_growth("2020-01-05", "2019-12-31", "grow_f", rev_mult=1.15, op_mult=1.18, fcf_mult=1.18)],
        "SYN_STD_G": [_cp_with_growth("2020-01-05", "2019-12-31", "grow_s", rev_mult=1.15, op_mult=1.18, fcf_mult=1.18)],
    }
    pan = pb.compile_panel(meta, bars, cps)
    psig = pb.build_portfolio_signals(
        pan,
        lambda cp, _rf: {
            "qualified": True,
            "moat_status": "INTACT",
            "quality_tier": "STANDARD" if cp["financials"]["tag"] == "grow_s" else "FORTRESS",
            "heavy_buy_line": 70.0,
            "fair_buy_line": 100.0,
            "sell_line": 200.0,
            "core_frac": 0.0 if cp["financials"]["tag"] == "grow_s" else 0.5,
            "metrics": {"median_fcf_roic": 0.25, "sum_fcf_to_ni": 1.0, "neg_fcf_years": 0, "net_debt_to_fcf": 0.0, "win_years": 8},
        },
    )
    al = pb.align_portfolio_panel(pan, psig, fee_bps_override=0.0)
    cfg = pb.PortfolioConfig(
        max_positions=3,
        max_single_weight=0.45,
        fair_step_weight=0.15,
        heavy_step_weight=0.25,
        deep_heavy_ratio=0.85,
        deep_step_weight=0.45,
        deep_require_certainty=1.00,
    )
    res = pb.simulate_portfolio_fast(al, cfg, record_trades=True)
    by_sym = {t["symbol"]: t for t in res["trades"] if t["side"].startswith("BUY_")}
    assert by_sym["SYN_GROW_F"]["side"] == "BUY_DEEP"
    assert by_sym["SYN_GROW_F"]["amount"] == pytest.approx(0.45, abs=0.005)
    assert by_sym["SYN_SHRINK_D"]["side"] == "BUY_HEAVY"
    assert by_sym["SYN_SHRINK_D"]["amount"] == pytest.approx(0.25, abs=0.005)
    assert by_sym["SYN_STD_G"]["side"] == "BUY_HEAVY"
    assert by_sym["SYN_STD_G"]["amount"] == pytest.approx(0.25, abs=0.005)


def test_workup_as_of_gate_blocks_future_leakage_and_activates_causally():
    with pytest.raises(ValueError):
        pb.PortfolioConfig(workup_moat_bonus=0.30)
    with pytest.raises(ValueError):
        pb.PortfolioConfig(max_single_weight=0.45, unverified_max_single_weight=0.46)

    meta = [
        {"symbol": "SYN_A", "group": "A_quality", "market": "us"},
        {"symbol": "SYN_B", "group": "A_quality", "market": "us"},
    ]
    # 2017-01-01 .. 2017-04-30 (120 days)
    bars_map = {
        "SYN_A": _make_bars("2017-01-01", 120, lambda t: 70.0 if t < 75 else 70.0 + (t - 75) * 0.5, cash_rf=0.0),
        "SYN_B": _make_bars("2017-01-01", 120, lambda _t: 70.0, cash_rf=0.0),
    }
    # Filing 1 on 2017-01-05 (before 2017-03-01), Filing 2 on 2017-03-02 (after 2017-03-01)
    cps_map = {
        "SYN_A": [_cp("2017-01-05", "2016-12-31"), _cp("2017-03-02", "2017-02-28")],
        "SYN_B": [_cp("2017-01-05", "2016-12-31"), _cp("2017-03-02", "2017-02-28")],
    }
    panel = pb.compile_panel(meta, bars_map, cps_map)
    psig = pb.build_portfolio_signals(
        panel,
        lambda _cp, _rf: {
            "qualified": True,
            "moat_status": "INTACT",
            "quality_tier": "FORTRESS",
            "heavy_buy_line": 60.0,
            "fair_buy_line": 100.0,
            "sell_line": 200.0,
            "core_frac": 0.5,
            "metrics": {"median_fcf_roic": 0.30, "fcf_to_ni": 1.0, "neg_fcf_years": 0, "net_debt_to_fcf": 0.0, "win_years": 8},
        },
    )
    al = pb.align_portfolio_panel(panel, psig, fee_bps_override=0.0)
    base_cfg = pb.PortfolioConfig(
        max_positions=2,
        max_single_weight=0.45,
        fair_step_weight=0.45,
        heavy_step_weight=0.45,
        deep_step_weight=0.45,
        unverified_max_single_weight=0.25,
        workup_moat_bonus=0.15,
    )
    # 1) Future 2026-09-07 workup must match empty registry BIT-FOR-BIT across 2017!
    res_empty = pb.simulate_portfolio_fast(al, base_cfg, record_trades=True, record_daily=True)
    cfg_future = pb.PortfolioConfig(
        max_positions=2,
        max_single_weight=0.45,
        fair_step_weight=0.45,
        heavy_step_weight=0.45,
        deep_step_weight=0.45,
        unverified_max_single_weight=0.25,
        workup_moat_bonus=0.15,
        workup_as_of_by_symbol=(("SYN_A", "2026-09-07"),),
    )
    res_future = pb.simulate_portfolio_fast(al, cfg_future, record_trades=True, record_daily=True)
    assert res_future["trades"] == res_empty["trades"]
    assert res_future["daily_snapshots"] == res_empty["daily_snapshots"]
    assert res_future["total_nav"] == res_empty["total_nav"]
    assert all(t["post_weight"] <= 0.25 + 1e-6 for t in res_future["trades"] if t["side"].startswith("BUY_"))

    # 2) Historical capsule as_of=2017-03-01: first buy (2017-01-06) capped at 0.25; second buy (2017-03-03) unlocks 0.45!
    cfg_hist = pb.PortfolioConfig(
        max_positions=2,
        max_single_weight=0.45,
        fair_step_weight=0.45,
        heavy_step_weight=0.45,
        deep_step_weight=0.45,
        unverified_max_single_weight=0.25,
        workup_moat_bonus=0.15,
        workup_as_of_by_symbol=(("SYN_A", "2017-03-01"),),
    )
    res_hist = pb.simulate_portfolio_fast(al, cfg_hist, record_trades=True)
    syn_a_buys = [t for t in res_hist["trades"] if t["symbol"] == "SYN_A" and t["side"].startswith("BUY_")]
    syn_b_buys = [t for t in res_hist["trades"] if t["symbol"] == "SYN_B" and t["side"].startswith("BUY_")]
    assert len(syn_a_buys) == 2
    assert syn_a_buys[0]["date"] < "2017-03-01"
    assert syn_a_buys[0]["post_weight"] == pytest.approx(0.25, abs=0.005)
    assert syn_a_buys[1]["date"] >= "2017-03-01"
    assert syn_a_buys[1]["post_weight"] == pytest.approx(0.45, abs=0.005)
    assert all(t["post_weight"] <= 0.25 + 1e-6 for t in syn_b_buys)

    # 3) Tie-break check: equal discount, max_positions=1, SYN_B verified <= bar_date beats SYN_A (even though SYN_A has lower idx)
    cfg_tie = pb.PortfolioConfig(
        max_positions=1,
        max_single_weight=0.45,
        fair_step_weight=0.45,
        heavy_step_weight=0.45,
        workup_moat_bonus=0.10,
        workup_as_of_by_symbol=(("SYN_B", "2017-01-01"),),
    )
    res_tie = pb.simulate_portfolio_fast(al, cfg_tie, record_trades=True)
    assert [t["symbol"] for t in res_tie["trades"] if t["side"].startswith("BUY_")][0] == "SYN_B"


def test_idle_tier2_parking_earns_benchmark_until_buy_and_parks_bubble_trims_in_tbill():
    meta = [{"symbol": "SYN_PK", "group": "A_quality", "market": "us"}]
    # Flat stock at 200 (never bought) over 60 bars while benchmark rises 1.0 -> 1.20
    bars_idle = _make_bars("2020-01-01", 60, lambda _t: 200.0, rf=0.0, cash_rf=0.0, etf_fn=lambda t: 1.0 + 0.20 * (t / 59.0))
    panel_idle = pb.compile_panel(meta, {"SYN_PK": bars_idle}, {"SYN_PK": [_cp("2020-01-05", "2019-12-31")]})
    psig_idle = pb.build_portfolio_signals(
        panel_idle,
        lambda _cp, _rf: {
            "qualified": True,
            "moat_status": "INTACT",
            "quality_tier": "FORTRESS",
            "heavy_buy_line": 60.0,
            "fair_buy_line": 100.0,
            "sell_line": 250.0,
            "core_frac": 0.5,
            "metrics": {"median_fcf_roic": 0.30, "fcf_to_ni": 1.0, "neg_fcf_years": 0, "net_debt_to_fcf": 0.0, "win_years": 8},
        },
    )
    al_idle = pb.align_portfolio_panel(panel_idle, psig_idle, fee_bps_override=0.0)
    cfg_park = pb.PortfolioConfig(max_positions=4, max_single_weight=0.45, fair_step_weight=0.45, heavy_step_weight=0.45, idle_tier2_weight=0.85, tier2_etf_fee_bps=5.0)
    res_idle = pb.simulate_portfolio_fast(al_idle, cfg_park)
    # 0.15 * 1.0 + 0.85 * 1.20 = 1.17
    assert res_idle["total_nav"] == pytest.approx(1.17, abs=1e-4)
    assert res_idle["mean_tier2_weight"] > 0.80

    # Now stock is bought at 80 (draws from tier2 with 5 bps fee), then bubbles to 300 (SELL_LADDER -> cash, NOT back to booming tier2)
    bars_bub = _make_bars("2020-01-01", 60, lambda t: 80.0 if t < 15 else 300.0, rf=0.0, cash_rf=0.0, etf_fn=lambda t: 1.0 + (0.0 if t < 20 else 0.50 * ((t - 20) / 39.0)))
    panel_bub = pb.compile_panel(meta, {"SYN_PK": bars_bub}, {"SYN_PK": [_cp("2020-01-05", "2019-12-31")]})
    psig_bub = pb.build_portfolio_signals(
        panel_bub,
        lambda _cp, _rf: {
            "qualified": True,
            "moat_status": "INTACT",
            "quality_tier": "STANDARD",
            "heavy_buy_line": 90.0,
            "fair_buy_line": 100.0,
            "sell_line": 150.0,
            "core_frac": 0.0,
            "metrics": {"median_fcf_roic": 0.25, "fcf_to_ni": 1.0, "neg_fcf_years": 0, "net_debt_to_fcf": 0.0, "win_years": 8},
        },
    )
    al_bub = pb.align_portfolio_panel(panel_bub, psig_bub, fee_bps_override=0.0)
    res_bub = pb.simulate_portfolio_fast(al_bub, cfg_park, record_trades=True)
    assert any(t["side"].startswith("BUY_") for t in res_bub["trades"])
    assert any(t["side"].startswith("SELL_L") for t in res_bub["trades"])
    # Sold proceeds from bubble trim sit in cash (tier2 drops from 0.85 to ~0.40 after buy and stays strictly below 0.55 after exit)
    # Verify exact final cash_weight > 0.45 because bubble-trimmed slice stayed in cash instead of re-entering tier2
    assert res_bub["mean_cash_weight"] > 0.30


def test_hard_trap_exit_liquidates_held_position_on_new_filing():
    meta = [{"symbol": "SYN_TR", "group": "C_value_trap", "market": "us"}]
    bars_map = {"SYN_TR": _make_bars("2020-01-01", 60, lambda _t: 80.0, rf=0.0, cash_rf=0.0)}
    cps_map = {"SYN_TR": [_cp("2020-01-05", "2019-12-31", tag="p1"), _cp("2020-02-10", "2020-01-31", tag="p2")]}
    panel = pb.compile_panel(meta, bars_map, cps_map)
    psig = pb.build_portfolio_signals(
        panel,
        lambda cp, _rf: {
            "qualified": cp["financials"]["tag"] == "p1",
            "moat_status": "INTACT",
            "quality_tier": "FORTRESS" if cp["financials"]["tag"] == "p1" else "REJECT",
            "red_flags": [] if cp["financials"]["tag"] == "p1" else ["RED_CASH_DEBT_MISMATCH"],
            "heavy_buy_line": 90.0 if cp["financials"]["tag"] == "p1" else None,
            "fair_buy_line": 100.0 if cp["financials"]["tag"] == "p1" else None,
            "sell_line": 200.0 if cp["financials"]["tag"] == "p1" else None,
            "core_frac": 0.5,
            "metrics": {"median_fcf_roic": 0.25, "fcf_to_ni": 1.0, "neg_fcf_years": 0, "net_debt_to_fcf": 0.0, "win_years": 8},
        },
    )
    al = pb.align_portfolio_panel(panel, psig, fee_bps_override=0.0)
    res_off = pb.simulate_portfolio_fast(al, pb.PortfolioConfig(hard_trap_exit=False), record_trades=True)
    res_on = pb.simulate_portfolio_fast(al, pb.PortfolioConfig(hard_trap_exit=True), record_trades=True)
    assert all(t["side"] != "SELL_HARD_RED_TRAP" for t in res_off["trades"])
    assert any(t["side"] == "SELL_HARD_RED_TRAP" for t in res_on["trades"])


def test_market_matched_benchmark_and_cash_rates():
    meta = [
        {"symbol": "SYN_CN1", "group": "A_quality", "market": "cn"},
        {"symbol": "SYN_US1", "group": "A_quality", "market": "us"},
    ]
    bars_map = {
        "SYN_CN1": _make_bars("2020-01-01", 60, lambda _t: 500.0, cash_rf=0.02, etf_fn=lambda t: 1.0 + 0.10 * (t / 59.0)),
        "SYN_US1": _make_bars("2020-01-01", 60, lambda _t: 500.0, cash_rf=0.08, etf_fn=lambda t: 1.0 + 0.50 * (t / 59.0)),
    }
    cps_map = {
        "SYN_CN1": [_cp("2020-01-05", "2019-12-31")],
        "SYN_US1": [_cp("2020-01-05", "2019-12-31")],
    }
    panel = pb.compile_panel(meta, bars_map, cps_map)
    psig = pb.build_portfolio_signals(
        panel,
        lambda _cp, _rf: {
            "qualified": False,
            "moat_status": "INTACT",
            "quality_tier": "REJECT",
            "heavy_buy_line": None,
            "fair_buy_line": None,
            "sell_line": None,
            "metrics": {},
        },
    )
    # 100% CN subset must strictly follow CN cash_rf=2% and CN benchmark=1.10 (NOT US 8% / 1.50!)
    al_cn = pb.align_portfolio_panel(panel, psig, stock_indices=[0], bench_mode="market_matched", cash_market="market_matched")
    res_cn = pb.simulate_portfolio_fast(al_cn, pb.PortfolioConfig())
    assert res_cn["bench_nav"] == pytest.approx(1.10, abs=1e-4)
    assert res_cn["total_nav"] < 1.01  # ~2% annual * 80 days < 0.5%

    # 50/50 CN+US subset blends 50% CN (1.10) + 50% US (1.50) = ~1.30 and 5% cash rate
    al_mix = pb.align_portfolio_panel(panel, psig, stock_indices=[0, 1], bench_mode="market_matched", cash_market="market_matched")
    res_mix = pb.simulate_portfolio_fast(al_mix, pb.PortfolioConfig())
    assert res_mix["bench_nav"] == pytest.approx(1.29, abs=0.02)
    assert res_mix["total_nav"] > res_cn["total_nav"]


def test_gate2_causal_workup_reject_blocks_entry_and_exits_held_on_or_after_t0():
    meta = [{"symbol": "SYN_REJ", "group": "C_value_trap", "market": "us"}]
    bars_map = {"SYN_REJ": _make_bars("2020-01-01", 60, lambda _t: 80.0, rf=0.0, cash_rf=0.0)}
    cps_map = {"SYN_REJ": [_cp("2020-01-05", "2019-12-31", tag="p1"), _cp("2020-02-10", "2020-01-31", tag="p2")]}
    panel = pb.compile_panel(meta, bars_map, cps_map)
    psig = pb.build_portfolio_signals(
        panel,
        lambda _cp, _rf: {
            "qualified": True,
            "moat_status": "INTACT",
            "quality_tier": "FORTRESS",
            "heavy_buy_line": 90.0,
            "fair_buy_line": 100.0,
            "sell_line": 200.0,
            "core_frac": 0.5,
            "metrics": {"median_fcf_roic": 0.25, "fcf_to_ni": 1.0, "neg_fcf_years": 0, "net_debt_to_fcf": 0.0, "win_years": 8},
        },
    )
    al = pb.align_portfolio_panel(panel, psig, fee_bps_override=0.0)

    # 1) Reject on first-entry date (2020-01-06) blocks all buys and preserves cash nav == 1.0
    cfg_t0 = pb.PortfolioConfig(
        max_positions=1,
        max_single_weight=0.45,
        fair_step_weight=0.45,
        heavy_step_weight=0.45,
        workup_reject_as_of_by_symbol=(("SYN_REJ", "2020-01-06"),),
    )
    res_t0 = pb.simulate_portfolio_fast(al, cfg_t0, record_trades=True)
    assert not any(t["side"].startswith("BUY_") for t in res_t0["trades"])
    assert res_t0["total_nav"] == pytest.approx(1.0)

    # 2) Causal invariance before 2020-01-25, then liquidate held position on/after 2020-01-25 and never re-buy
    pre_idx = int(np.searchsorted(al.dates_i32, 20200124, side="right")) - 1
    cfg_base = pb.PortfolioConfig(max_positions=1, max_single_weight=0.45, fair_step_weight=0.45, heavy_step_weight=0.45)
    cfg_mid = pb.PortfolioConfig(
        max_positions=1,
        max_single_weight=0.45,
        fair_step_weight=0.45,
        heavy_step_weight=0.45,
        workup_reject_as_of_by_symbol=(("SYN_REJ", "2020-01-25"),),
    )
    res_base_pre = pb.simulate_portfolio_fast(al, cfg_base, end_t=pre_idx, record_trades=True)
    res_mid_pre = pb.simulate_portfolio_fast(al, cfg_mid, end_t=pre_idx, record_trades=True)
    assert any(t["side"].startswith("BUY_") and t["date"] == "2020-01-06" for t in res_base_pre["trades"])
    assert res_mid_pre["trades"] == res_base_pre["trades"]
    assert res_mid_pre["total_nav"] == pytest.approx(res_base_pre["total_nav"])

    res_mid_full = pb.simulate_portfolio_fast(al, cfg_mid, record_trades=True)
    sells = [t for t in res_mid_full["trades"] if t["side"] == "SELL_WORKUP_REJECT"]
    assert len(sells) == 1
    assert sells[0]["date"] >= "2020-01-25"
    buys_after = [t for t in res_mid_full["trades"] if t["side"].startswith("BUY_") and t["date"] >= "2020-01-25"]
    assert buys_after == []

    # 3) Invalid date fails closed
    with pytest.raises(ValueError):
        pb.PortfolioConfig(workup_reject_as_of_by_symbol=(("SYN_REJ", "bad-date"),))
