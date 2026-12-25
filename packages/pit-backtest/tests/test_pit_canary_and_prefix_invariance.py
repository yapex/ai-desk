from __future__ import annotations

from datetime import date, timedelta
import pytest

from pit_backtest.errors import PitLeakError
from pit_backtest.kernel import ExecutionConfig, simulate_stock_fast
from pit_backtest.panel import compile_panel, validate_cn_whitelist_join
from pit_backtest.signals import build_signal_table


def _synthetic_bars(start: str, n: int, price_fn=None) -> list[dict]:
    d0 = date.fromisoformat(start)
    out = []
    for i in range(n):
        d = (d0 + timedelta(days=i)).isoformat()
        px = float(price_fn(i) if price_fn else 100.0)
        out.append({
            "date": d,
            "unadj_close": px,
            "adj_close": px,
            "split_ratio": 1.0,
            "rf_10y": 0.03,
            "cash_rf": 0.015,
            "tier2_tr": 100.0 + i * 0.05,
            "fx_to_base": 1.0,
        })
    return out


def _synthetic_cp(filed: str, pe: str, *, max_filed: str | None = None, fy_hist: list | None = None) -> dict:
    return {
        "filed_date": filed,
        "period_end": pe,
        "max_filed": max_filed if max_filed is not None else filed,
        "rf_10y": 0.03,
        "financials": {"ttm_net_income": 10.0, "total_shares": 1.0},
        "fy_history": fy_hist or [],
    }


def test_compile_panel_rejects_max_filed_leak():
    bars = _synthetic_bars("2020-01-01", 200)
    cps = [_synthetic_cp("2020-03-01", "2019-12-31", max_filed="2020-04-15")]
    meta = [{"symbol": "SYN_A", "group": "A_quality", "market": "us"}]
    with pytest.raises(PitLeakError):
        compile_panel(meta, {"SYN_A": bars}, {"SYN_A": cps})


def test_compile_panel_rejects_period_end_after_filed_date():
    bars = _synthetic_bars("2020-01-01", 200)
    cps = [_synthetic_cp("2020-03-01", "2020-03-31", max_filed="2020-03-01")]
    meta = [{"symbol": "SYN_A", "group": "A_quality", "market": "us"}]
    with pytest.raises(PitLeakError):
        compile_panel(meta, {"SYN_A": bars}, {"SYN_A": cps})


def test_compile_panel_rejects_fy_history_future_filed_or_period_end():
    bars = _synthetic_bars("2020-01-01", 200)
    meta = [{"symbol": "SYN_A", "group": "A_quality", "market": "us"}]

    bad_filed = [_synthetic_cp("2020-03-01", "2019-12-31", fy_hist=[{"fy": 2019, "period_end": "2019-12-31", "filed": "2020-06-01"}])]
    with pytest.raises(PitLeakError):
        compile_panel(meta, {"SYN_A": bars}, {"SYN_A": bad_filed})

    bad_pe = [_synthetic_cp("2020-03-01", "2019-12-31", fy_hist=[{"fy": 2020, "period_end": "2020-12-31", "filed": "2020-02-01"}])]
    with pytest.raises(PitLeakError):
        compile_panel(meta, {"SYN_A": bars}, {"SYN_A": bad_pe})


def test_validate_cn_whitelist_join_rejects_unanchored_future_period():
    validate_cn_whitelist_join(
        allowed_westock_period_ends={"2020-12-31", "2021-03-31"},
        secondary_period_ends=["2020-12-31", "2021-03-31"],
        checkpoint_period_end="2021-03-31",
    )
    with pytest.raises(PitLeakError):
        validate_cn_whitelist_join(
            allowed_westock_period_ends={"2020-12-31", "2021-03-31"},
            secondary_period_ends=["2020-12-31", "2021-06-30"],
            checkpoint_period_end="2021-03-31",
        )
    with pytest.raises(PitLeakError):
        validate_cn_whitelist_join(
            allowed_westock_period_ends={"2020-12-31"},
            secondary_period_ends=["2020-09-30"],
            checkpoint_period_end="2020-12-31",
        )


def test_prefix_invariance_canary_exact_zero_diff_before_cutoff():
    cut_idx = 220
    n_days = 420
    meta = [{"symbol": "SYN_CANARY", "group": "A_quality", "market": "us"}]
    bars_base = _synthetic_bars("2020-01-01", n_days, lambda i: 80.0 + (i % 50) * 0.8)
    bars_mut = _synthetic_bars(
        "2020-01-01",
        n_days,
        lambda i: (80.0 + (i % 50) * 0.8) if i <= cut_idx else (80.0 + (i % 50) * 0.8) * 0.50,
    )
    cps_base = [
        _synthetic_cp(bars_base[10]["date"], bars_base[5]["date"]),
        _synthetic_cp(bars_base[100]["date"], bars_base[95]["date"]),
        _synthetic_cp(bars_base[200]["date"], bars_base[195]["date"]),
        _synthetic_cp(bars_base[280]["date"], bars_base[275]["date"]),
    ]
    cps_mut = [
        dict(cps_base[0]),
        dict(cps_base[1]),
        dict(cps_base[2]),
        {**cps_base[3], "financials": {"ttm_net_income": -999.0, "total_shares": 1.0}},
    ]

    def evaluator(cp: dict, rf_10y: float) -> dict:
        ni = float(cp["financials"]["ttm_net_income"])
        if ni <= 0:
            return {"qualified": False, "moat_status": "BROKEN", "quality_tier": "REJECT", "heavy_buy_line": None, "fair_buy_line": None, "sell_line": None, "core_frac": 0.0}
        return {"qualified": True, "moat_status": "INTACT", "quality_tier": "FORTRESS", "heavy_buy_line": 85.0, "fair_buy_line": 105.0, "sell_line": 110.0, "core_frac": 0.5}

    p_base = compile_panel(meta, {"SYN_CANARY": bars_base}, {"SYN_CANARY": cps_base})
    p_mut = compile_panel(meta, {"SYN_CANARY": bars_mut}, {"SYN_CANARY": cps_mut})
    sig_base = build_signal_table(p_base, evaluator)
    sig_mut = build_signal_table(p_mut, evaluator)
    cfg = ExecutionConfig(buy_check_stride_days=1, one_buy_per_window=True, sell_cooldown_days=20)

    r_base = simulate_stock_fast(p_base, sig_base, 0, cfg=cfg, return_curves=True)
    r_mut = simulate_stock_fast(p_mut, sig_mut, 0, cfg=cfg, return_curves=True)

    cut_date = bars_base[cut_idx]["date"]
    for mode in ("mode_a", "mode_b"):
        tr_b = [t for t in r_base[mode]["trades"] if t["date"] <= cut_date]
        tr_m = [t for t in r_mut[mode]["trades"] if t["date"] <= cut_date]
        assert tr_b == tr_m
        s_idx = int(r_base["_start_bar_idx"])
        rel_cut = cut_idx - s_idx + 1
        assert rel_cut > 10
        assert (abs(r_base[f"{mode}_nav_curve"][:rel_cut] - r_mut[f"{mode}_nav_curve"][:rel_cut])).max() == 0.0
        assert (abs(r_base[f"{mode}_etf_curve"][:rel_cut] - r_mut[f"{mode}_etf_curve"][:rel_cut])).max() == 0.0
