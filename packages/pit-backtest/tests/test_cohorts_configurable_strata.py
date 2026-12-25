from __future__ import annotations

from datetime import date, timedelta
import pytest

from pit_backtest.cohorts import CohortSamplingSpec, generate_cohort_entries
from pit_backtest.kernel import ExecutionConfig, run_multi_seed_check, simulate_stock_fast
from pit_backtest.panel import compile_panel
from pit_backtest.signals import build_signal_table


def _make_panel(n_days: int = 800):
    d0 = date.fromisoformat("2018-01-01")
    bars = [
        {
            "date": (d0 + timedelta(days=i)).isoformat(),
            "unadj_close": 90.0 + (i % 17),
            "adj_close": 90.0 + (i % 17),
            "split_ratio": 1.0,
            "rf_10y": 0.03,
            "cash_rf": 0.01,
            "tier2_tr": 100.0 + i * 0.03,
            "fx_to_base": 1.0,
        }
        for i in range(n_days)
    ]
    cps = [
        {
            "filed_date": bars[idx]["date"],
            "period_end": bars[max(0, idx - 5)]["date"],
            "max_filed": bars[idx]["date"],
            "rf_10y": 0.03,
            "financials": {"ttm_net_income": 10.0, "total_shares": 1.0},
            "fy_history": [],
        }
        for idx in range(5, n_days - 30, 90)
    ]
    meta = [{"symbol": "SYN_COH", "group": "A_quality", "market": "us"}]
    return compile_panel(meta, {"SYN_COH": bars}, {"SYN_COH": cps})


@pytest.mark.parametrize(
    "unit,size",
    [
        ("trading_days", 42),
        ("trading_days", 63),
        ("trading_days", 126),
        ("trading_days", 252),
        ("calendar_months", 3),
        ("calendar_months", 6),
        ("calendar_months", 12),
    ],
)
def test_configurable_stratum_windows_and_common_random_numbers(unit: str, size: int):
    panel = _make_panel(800)
    spec = CohortSamplingSpec(
        mode="stratified_random",
        stratum_unit=unit,
        stratum_size=size,
        samples_per_stratum=2,
        min_horizon_trading_days=120,
        seed=42,
    )
    e1 = generate_cohort_entries(panel, spec)
    e2 = generate_cohort_entries(panel, spec)
    assert len(e1) >= 2
    assert [(x.stock_idx, x.entry_bar_idx) for x in e1] == [(x.stock_idx, x.entry_bar_idx) for x in e2]

    spec_other = CohortSamplingSpec(
        mode="stratified_random",
        stratum_unit=unit,
        stratum_size=size,
        samples_per_stratum=2,
        min_horizon_trading_days=120,
        seed=99,
    )
    e3 = generate_cohort_entries(panel, spec_other)
    assert [(x.stock_idx, x.entry_bar_idx) for x in e1] != [(x.stock_idx, x.entry_bar_idx) for x in e3]


def test_attach_latest_filing_as_of_entry_and_staleness_guard():
    panel = _make_panel(400)
    sig = build_signal_table(
        panel,
        lambda cp, rf: {
            "qualified": True,
            "moat_status": "INTACT",
            "quality_tier": "FORTRESS",
            "heavy_buy_line": 150.0,
            "fair_buy_line": 200.0,
            "sell_line": 300.0,
            "core_frac": 0.5,
        },
    )
    # Filing 0 is at bar ~6, Filing 1 is at bar ~96. Enter at bar 40 (34 days after filing 0).
    r_attach = simulate_stock_fast(
        panel, sig, 0, cfg=ExecutionConfig(), entry_bar_idx=40, attach_latest_filing_as_of_entry=True, max_filing_staleness_days=120
    )
    assert r_attach["mode_a"]["first_buy_date"] == panel.date_iso(40)

    # Without attaching latest filing, waits until next filing (> bar 90)
    r_wait = simulate_stock_fast(
        panel, sig, 0, cfg=ExecutionConfig(), entry_bar_idx=40, attach_latest_filing_as_of_entry=False
    )
    assert r_wait["mode_a"]["first_buy_date"] > panel.date_iso(80)

    # Tight staleness guard (10 days < 34 days age) forces wait until next filing
    r_stale = simulate_stock_fast(
        panel, sig, 0, cfg=ExecutionConfig(), entry_bar_idx=40, attach_latest_filing_as_of_entry=True, max_filing_staleness_days=10
    )
    assert r_stale["mode_a"]["first_buy_date"] > panel.date_iso(80)


def test_multi_seed_check_reports_cross_seed_dispersion():
    panel = _make_panel(800)
    sig = build_signal_table(
        panel,
        lambda cp, rf: {
            "qualified": True,
            "moat_status": "INTACT",
            "quality_tier": "FORTRESS",
            "heavy_buy_line": 92.0,
            "fair_buy_line": 99.0,
            "sell_line": 106.0,
            "core_frac": 0.5,
        },
    )
    spec = CohortSamplingSpec(
        mode="stratified_random",
        stratum_unit="trading_days",
        stratum_size=90,
        samples_per_stratum=1,
        min_horizon_trading_days=150,
    )
    ms = run_multi_seed_check(panel, sig, cfg=ExecutionConfig(), sampling=spec, seeds=(7, 19, 42, 101))
    assert len(ms["per_seed"]) == 4
    assert ms["median_of_seed_medians"] > 0.0
    assert ms["seed_dispersion_std"] >= 0.0
