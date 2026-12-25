from __future__ import annotations

from datetime import date, timedelta
import pytest

from pit_backtest.kernel import ExecutionConfig, simulate_stock_fast
from pit_backtest.panel import compile_panel
from pit_backtest.signals import build_signal_table


def _make_bars(start: str, n: int, px_fn, *, etf_fn=None) -> list[dict]:
    d0 = date.fromisoformat(start)
    out = []
    for i in range(n):
        px = float(px_fn(i))
        etf = float(etf_fn(i) if etf_fn else 100.0)
        out.append({
            "date": (d0 + timedelta(days=i)).isoformat(),
            "unadj_close": px,
            "adj_close": px,
            "split_ratio": 1.0,
            "rf_10y": 0.03,
            "cash_rf": 0.015,
            "tier2_tr": etf,
            "fx_to_base": 1.0,
        })
    return out


def _cp(d_str: str, pe_str: str, tag: str = "ok") -> dict:
    return {
        "filed_date": d_str,
        "period_end": pe_str,
        "max_filed": d_str,
        "rf_10y": 0.03,
        "financials": {"ttm_net_income": 10.0, "total_shares": 1.0, "tag": tag},
        "fy_history": [],
    }


def test_s1_sell_on_filing_only_ignores_mid_quarter_spike():
    # Filing 0 at bar 5 (px=80, buys). Spike to 200 ONLY during bars 20..30, back to 100 by filing 1 (bar 60).
    bars = _make_bars("2020-01-01", 120, lambda i: 200.0 if 20 <= i <= 30 else (80.0 if i < 10 else 100.0))
    cps = [_cp(bars[4]["date"], bars[0]["date"]), _cp(bars[59]["date"], bars[50]["date"])]
    meta = [{"symbol": "SYN_S1", "group": "A_quality", "market": "us"}]
    panel = compile_panel(meta, {"SYN_S1": bars}, {"SYN_S1": cps})
    sig = build_signal_table(
        panel,
        lambda c, r: {
            "qualified": True,
            "moat_status": "INTACT",
            "quality_tier": "STANDARD",
            "heavy_buy_line": 90.0,
            "fair_buy_line": 95.0,
            "sell_line": 120.0,
            "core_frac": 0.0,
        },
    )
    r_daily = simulate_stock_fast(panel, sig, 0, cfg=ExecutionConfig(sell_on_filing_only=False))
    r_qonly = simulate_stock_fast(panel, sig, 0, cfg=ExecutionConfig(sell_on_filing_only=True))
    assert r_daily["mode_b"]["sell_events"] > 0
    assert r_qonly["mode_b"]["sell_events"] == 0

    # Spike lasting through filing 1 (bar 60) DOES trim on filing 1 T+1
    bars2 = _make_bars("2020-01-01", 120, lambda i: 80.0 if i < 10 else 200.0)
    p2 = compile_panel(meta, {"SYN_S1": bars2}, {"SYN_S1": cps})
    s2 = build_signal_table(
        p2,
        lambda c, r: {
            "qualified": True,
            "moat_status": "INTACT",
            "quality_tier": "STANDARD",
            "heavy_buy_line": 90.0,
            "fair_buy_line": 95.0,
            "sell_line": 120.0,
            "core_frac": 0.0,
        },
    )
    r_qhit = simulate_stock_fast(p2, s2, 0, cfg=ExecutionConfig(sell_on_filing_only=True))
    assert r_qhit["mode_b"]["sell_events"] > 0
    assert all(t["date"] == bars2[60]["date"] for t in r_qhit["mode_b"]["trades"] if t["side"].startswith("SELL_"))


def test_s4_disable_price_sell_and_core_frac_overrides():
    bars = _make_bars("2020-01-01", 120, lambda i: 80.0 if i < 10 else (260.0 if i < 80 else 150.0))
    cps = [
        _cp(bars[4]["date"], bars[0]["date"], tag="intact"),
        _cp(bars[85]["date"], bars[80]["date"], tag="broken"),
    ]
    meta = [{"symbol": "SYN_S4", "group": "A_quality", "market": "us"}]
    panel = compile_panel(meta, {"SYN_S4": bars}, {"SYN_S4": cps})

    def ev_fort(c, r):
        if c["financials"]["tag"] == "broken":
            return {"qualified": False, "moat_status": "BROKEN", "quality_tier": "REJECT", "heavy_buy_line": None, "fair_buy_line": None, "sell_line": None, "core_frac": 0.0}
        return {"qualified": True, "moat_status": "INTACT", "quality_tier": "FORTRESS", "heavy_buy_line": 90.0, "fair_buy_line": 95.0, "sell_line": 110.0, "core_frac": 0.5}

    sig = build_signal_table(panel, ev_fort)
    r_dis = simulate_stock_fast(panel, sig, 0, cfg=ExecutionConfig(disable_price_sell=True))
    sides_dis = [t["side"] for t in r_dis["mode_b"]["trades"]]
    assert not any(s.startswith("SELL_L") for s in sides_dis)
    assert "SELL_MOAT_BROKEN" in sides_dis

    # fortress_core_frac_override=0.75 keeps 75% core floor after L4 sell (before moat breaks)
    cps_ok = [_cp(bars[4]["date"], bars[0]["date"], tag="intact")]
    p_ok = compile_panel(meta, {"SYN_S4": bars}, {"SYN_S4": cps_ok})
    s_ok = build_signal_table(p_ok, ev_fort)
    r_c75 = simulate_stock_fast(p_ok, s_ok, 0, cfg=ExecutionConfig(fortress_core_frac_override=0.75))
    assert r_c75["mode_b"]["sell_events"] == 4
    assert r_c75["mode_b"]["final_bullets_pct"] == pytest.approx(25.0 * 0.75, abs=1e-3)

    # standard_core_frac_override=0.50 keeps 50% core floor on STANDARD tier
    s_std = build_signal_table(
        p_ok,
        lambda c, r: {"qualified": True, "moat_status": "INTACT", "quality_tier": "STANDARD", "heavy_buy_line": 90.0, "fair_buy_line": 95.0, "sell_line": 110.0, "core_frac": 0.0},
    )
    r_sc50 = simulate_stock_fast(p_ok, s_std, 0, cfg=ExecutionConfig(standard_core_frac_override=0.50))
    assert r_sc50["mode_b"]["final_bullets_pct"] == pytest.approx(25.0 * 0.50, abs=1e-3)


def test_s3_standard_fair_cap_bullets_skips_standard_fair_but_keeps_fortress():
    bars = _make_bars("2020-01-01", 60, lambda i: 95.0)  # between heavy=80 and fair=100
    cps = [_cp(bars[4]["date"], bars[0]["date"])]
    meta = [{"symbol": "SYN_S3", "group": "A_quality", "market": "us"}]
    panel = compile_panel(meta, {"SYN_S3": bars}, {"SYN_S3": cps})

    s_std = build_signal_table(
        panel,
        lambda c, r: {"qualified": True, "moat_status": "INTACT", "quality_tier": "STANDARD", "heavy_buy_line": 80.0, "fair_buy_line": 100.0, "sell_line": 150.0, "core_frac": 0.0},
    )
    s_fort = build_signal_table(
        panel,
        lambda c, r: {"qualified": True, "moat_status": "INTACT", "quality_tier": "FORTRESS", "heavy_buy_line": 80.0, "fair_buy_line": 100.0, "sell_line": 150.0, "core_frac": 0.5},
    )
    cfg = ExecutionConfig(standard_fair_cap_bullets=0.0)
    assert simulate_stock_fast(panel, s_std, 0, cfg=cfg)["mode_b"]["buy_events"] == 0
    assert simulate_stock_fast(panel, s_fort, 0, cfg=cfg)["mode_b"]["buy_events"] == 1


def test_s5_fragile_debt_and_watch_streak_exit_trim_position_and_shadow_etf():
    bars = _make_bars("2020-01-01", 150, lambda i: 80.0, etf_fn=lambda i: 100.0 + i * 0.5)
    cps = [
        _cp(bars[4]["date"], bars[0]["date"], tag="ok"),
        _cp(bars[30]["date"], bars[25]["date"], tag="watch"),
        _cp(bars[60]["date"], bars[55]["date"], tag="watch"),
        _cp(bars[90]["date"], bars[85]["date"], tag="fragile"),
    ]
    meta = [{"symbol": "SYN_S5", "group": "C_value_trap", "market": "us"}]
    panel = compile_panel(meta, {"SYN_S5": bars}, {"SYN_S5": cps})

    def ev_fn(c, r):
        t = c["financials"]["tag"]
        if t == "watch":
            return {"qualified": False, "moat_status": "WATCH", "quality_tier": "STANDARD", "heavy_buy_line": None, "fair_buy_line": None, "sell_line": None, "core_frac": 0.0}
        if t == "fragile":
            return {"qualified": False, "moat_status": "WATCH", "quality_tier": "REJECT", "red_flags": ["RED_FRAGILE_DEBT"], "heavy_buy_line": None, "fair_buy_line": None, "sell_line": None, "core_frac": 0.0}
        return {"qualified": True, "moat_status": "INTACT", "quality_tier": "FORTRESS", "heavy_buy_line": 90.0, "fair_buy_line": 100.0, "sell_line": 150.0, "core_frac": 0.5}

    sig = build_signal_table(panel, ev_fn)
    assert bool(sig.fragile_debt[3]) is True
    assert bool(sig.fragile_debt[0]) is False

    res = simulate_stock_fast(
        panel,
        sig,
        0,
        cfg=ExecutionConfig(fragile_debt_exit_frac=1.0, watch_streak_trim_filings=2, watch_trim_frac=0.5),
        fee_bps_override=0.0,
    )
    sides = [t["side"] for t in res["mode_b"]["trades"]]
    assert "BUY_HEAVY" in sides
    assert "SELL_WATCH_TRIM" in sides
    assert "SELL_FRAGILE_DEBT" in sides
    assert res["mode_b"]["final_deployed_pct"] == 0.0
    # After 2 watch trims (50% sold) + fragile exit (remaining sold), no stock left; Shadow ETF trimmed symmetrically so pme < 1.0 (stock stayed flat 80 while ETF rallied)
    assert res["mode_b"]["pme_vs_tier2"] < 1.0


def test_s6_weekly_min_inter_trade_days_and_quarter_max_bullets():
    # Constantly cheap price at 80 (<= heavy=90); filing 0 at bar 5, filing 1 at bar 65.
    bars = _make_bars("2020-01-01", 100, lambda i: 80.0)
    cps = [_cp(bars[4]["date"], bars[0]["date"]), _cp(bars[64]["date"], bars[60]["date"])]
    meta = [{"symbol": "SYN_S6", "group": "A_quality", "market": "us"}]
    panel = compile_panel(meta, {"SYN_S6": bars}, {"SYN_S6": cps})
    sig = build_signal_table(
        panel,
        lambda c, r: {"qualified": True, "moat_status": "INTACT", "quality_tier": "FORTRESS", "heavy_buy_line": 90.0, "fair_buy_line": 100.0, "sell_line": 200.0, "core_frac": 0.5},
    )
    cfg = ExecutionConfig(
        buy_check_stride_days=5,
        window_trading_days=5,
        window_heavy_cap_bullets=1.0,
        window_fair_cap_bullets=1.0,
        min_inter_trade_days=5,
        quarter_max_bullets=3.0,
    )
    res = simulate_stock_fast(panel, sig, 0, cfg=cfg, fee_bps_override=0.0)
    buys = [t for t in res["mode_b"]["trades"] if t["side"].startswith("BUY_")]
    # Quarter 0 capped at 3 bullets (3 weekly buys of 1.0); Quarter 1 resumes on bar 65 -> 3 more buys = 6 total (75%)
    assert len(buys) == 6
    assert res["mode_b"]["max_deployed_pct"] == pytest.approx(75.0, abs=1e-3)
    buy_ords = [date.fromisoformat(t["date"]).toordinal() for t in buys]
    assert all((buy_ords[i] - buy_ords[i - 1]) >= 5 for i in range(1, len(buy_ords)))


def test_candidate_presets_s5_and_s3_retain_price_sell_ladder():
    import pit_backtest as pb

    base = pb.ExecutionConfig()
    assert base.disable_price_sell is False
    assert base.sell_ladder_mults == (1.00, 1.15, 1.30, 1.45)
    assert base.fragile_debt_exit_frac == 0.0
    assert base.standard_fair_cap_bullets is None
    assert base.deep_heavy_ratio == 0.0
    assert base.min_inter_trade_days == 0

    s5 = pb.S5_FRAGILE_EXIT_CONFIG
    assert s5 == pb.ExecutionConfig.s5_fragile_exit()
    assert s5.disable_price_sell is False
    assert s5.sell_ladder_mults == (1.00, 1.15, 1.30, 1.45)
    assert s5.fragile_debt_exit_frac == pytest.approx(1.0)

    s3 = pb.S3_HEAVY_SWING_CONFIG
    assert s3 == pb.ExecutionConfig.s3_heavy_swing()
    assert s3.disable_price_sell is False
    assert s3.sell_ladder_mults == (1.00, 1.15, 1.30, 1.45)
    assert s3.standard_fair_cap_bullets == 0.0
    assert s3.deep_heavy_ratio == pytest.approx(0.85)
    assert s3.window_deep_cap_bullets == pytest.approx(3.0)
    assert s3.min_inter_trade_days == 5

    combo = pb.S5_S3_COMBO_CONFIG
    assert combo == pb.ExecutionConfig.s5_s3_combo()
    assert combo.disable_price_sell is False
    assert combo.sell_ladder_mults == (1.00, 1.15, 1.30, 1.45)
    assert combo.fragile_debt_exit_frac == pytest.approx(1.0)
    assert combo.standard_fair_cap_bullets == 0.0
    assert combo.deep_heavy_ratio == pytest.approx(0.85)
    assert combo.window_deep_cap_bullets == pytest.approx(3.0)
    assert combo.min_inter_trade_days == 5
