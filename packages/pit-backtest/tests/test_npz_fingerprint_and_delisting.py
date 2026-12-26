from __future__ import annotations

from datetime import date, timedelta
import json
from pathlib import Path
import pytest

from pit_backtest.cohorts import CohortSamplingSpec
from pit_backtest.errors import HoldoutLockedError
from pit_backtest.kernel import ExecutionConfig, run_cohort_matrix, simulate_stock_fast
from pit_backtest.ledger import TrialLedger
from pit_backtest.panel import compile_panel, load_or_compile_panel
from pit_backtest.signals import build_signal_table


def _bars(start: str, n: int, px: float = 100.0, cash_rf: float = 0.04) -> list[dict]:
    d0 = date.fromisoformat(start)
    return [
        {
            "date": (d0 + timedelta(days=i)).isoformat(),
            "unadj_close": px,
            "adj_close": px,
            "split_ratio": 1.0,
            "rf_10y": 0.04,
            "cash_rf": cash_rf,
            "tier2_tr": 100.0,
            "fx_to_base": 1.0,
        }
        for i in range(n)
    ]


def _always_buy_eval(cp: dict, rf: float) -> dict:
    return {
        "qualified": True,
        "moat_status": "INTACT",
        "quality_tier": "FORTRESS",
        "heavy_buy_line": 120.0,
        "fair_buy_line": 150.0,
        "sell_line": 300.0,
        "core_frac": 0.5,
    }


def test_npz_fingerprint_reuses_and_invalidates_on_source_or_version_change(tmp_path: Path):
    src_dir = tmp_path / "src"
    (src_dir / "daily_bars").mkdir(parents=True)
    (src_dir / "checkpoints").mkdir(parents=True)
    bars = _bars("2020-01-01", 60, px=100.0)
    cps = [{"filed_date": "2020-01-05", "period_end": "2019-12-31", "max_filed": "2020-01-05", "rf_10y": 0.04, "financials": {"ttm_net_income": 10.0, "total_shares": 1.0}, "fy_history": []}]
    bp = src_dir / "daily_bars" / "SYN_1.json"
    cp = src_dir / "checkpoints" / "SYN_1.json"
    bp.write_text(json.dumps({"bars": bars}), encoding="utf-8")
    cp.write_text(json.dumps({"checkpoints": cps}), encoding="utf-8")
    reg = [{"symbol": "SYN_1", "group": "A_quality", "market": "us"}]
    npz_path = tmp_path / "panel.npz"

    p1, recompiled1 = load_or_compile_panel(npz_path, reg, bars_dir=src_dir / "daily_bars", checkpoints_dir=src_dir / "checkpoints")
    assert recompiled1 is True
    assert npz_path.is_file()

    p2, recompiled2 = load_or_compile_panel(npz_path, reg, bars_dir=src_dir / "daily_bars", checkpoints_dir=src_dir / "checkpoints")
    assert recompiled2 is False
    assert p2.source_sha256 == p1.source_sha256

    # Mutate source JSON content -> must auto-recompile
    bars_mod = _bars("2020-01-01", 60, px=105.0)
    bp.write_text(json.dumps({"bars": bars_mod}), encoding="utf-8")
    p3, recompiled3 = load_or_compile_panel(npz_path, reg, bars_dir=src_dir / "daily_bars", checkpoints_dir=src_dir / "checkpoints")
    assert recompiled3 is True
    assert p3.source_sha256 != p1.source_sha256
    assert float(p3.unadj_close[0]) == pytest.approx(105.0)

    # Bump compiler_version -> must auto-recompile
    p4, recompiled4 = load_or_compile_panel(npz_path, reg, bars_dir=src_dir / "daily_bars", checkpoints_dir=src_dir / "checkpoints", compiler_version="9.9.9")
    assert recompiled4 is True
    assert p4.source_sha256 != p3.source_sha256


def test_delisted_stock_liquidates_at_residual_and_compounds_cash_to_end():
    # Live peer defines full cohort timeline (0..400 days); delisted stock ends on day 40 (39 days held, 365 days in cash)
    live_bars = _bars("2020-01-01", 406, px=100.0, cash_rf=0.05)
    del_bars = _bars("2020-01-01", 41, px=100.0, cash_rf=0.05)
    cp_live = [{"filed_date": "2020-01-01", "period_end": "2019-12-31", "max_filed": "2020-01-01", "rf_10y": 0.04, "financials": {"ttm_net_income": 10.0, "total_shares": 1.0}, "fy_history": []}]
    meta = [
        {"symbol": "SYN_LIVE", "group": "A_quality", "market": "us"},
        {"symbol": "SYN_DEL", "group": "C_value_trap", "market": "us", "delisted": True, "delisted_residual_ratio": 0.40},
    ]
    panel = compile_panel(meta, {"SYN_LIVE": live_bars, "SYN_DEL": del_bars}, {"SYN_LIVE": cp_live, "SYN_DEL": cp_live})
    sig = build_signal_table(panel, _always_buy_eval)
    cohort_end_ord = int(panel.date_ord[int(panel.bar_offsets[1]) - 1])
    res = simulate_stock_fast(panel, sig, 1, cfg=ExecutionConfig(), cohort_end_ord=cohort_end_ord, fee_bps_override=0.0)

    # Bought 2/8 (25%) at day 1 (px=100 <= heavy=120), 75% stays in cash earning 5%
    # On day 40 (delisting day), 25% stock liquidates at 0.40 residual => 0.10 added to cash, then compounds 365 days at 5%.
    assert any(t["side"] == "SELL_DELISTED" for t in res["mode_a"]["trades"])
    expected_cash_39 = 0.75 * (1.05 ** (39.0 / 365.25))
    expected_after_delist = expected_cash_39 + 0.25 * 0.40
    expected_final = expected_after_delist * (1.05 ** (365.0 / 365.25))
    assert res["mode_a"]["final_nav"] == pytest.approx(expected_final, rel=1e-4)
    assert res["mode_a"]["final_deployed_pct"] == 0.0


def test_sealed_holdout_is_locked_until_explicit_unlock_and_logged(tmp_path: Path):
    bars = _bars("2020-01-01", 300)
    cps = [{"filed_date": "2020-01-02", "period_end": "2019-12-31", "max_filed": "2020-01-02", "rf_10y": 0.04, "financials": {"ttm_net_income": 10.0, "total_shares": 1.0}, "fy_history": []}]
    meta = [
        {"symbol": "SYN_TR", "group": "A_quality", "market": "us", "split": "train"},
        {"symbol": "SYN_HO", "group": "A_quality", "market": "us", "split": "sealed_holdout"},
    ]
    panel = compile_panel(meta, {"SYN_TR": bars, "SYN_HO": bars}, {"SYN_TR": cps, "SYN_HO": cps})
    sig = build_signal_table(panel, _always_buy_eval)
    ledger = TrialLedger(tmp_path / "trial_ledger.jsonl")
    spec = CohortSamplingSpec(mode="fixed_dates", fixed_dates=("2020-01-02",))

    # Default run targeting only train skips sealed_holdout safely
    ok_train = run_cohort_matrix(panel, sig, cfg=ExecutionConfig(), sampling=spec, splits=("train",), ledger=ledger, label="train_only")
    assert ok_train["total_paths"] == 1

    # Requesting sealed_holdout without unlock_holdout must fail closed
    with pytest.raises(HoldoutLockedError):
        run_cohort_matrix(panel, sig, cfg=ExecutionConfig(), sampling=spec, splits=("sealed_holdout",), ledger=ledger, label="blocked")

    # Requesting with unlock_holdout=True succeeds and logs unlock_holdout: true
    ok_ho = run_cohort_matrix(
        panel, sig, cfg=ExecutionConfig(), sampling=spec, splits=("sealed_holdout",), unlock_holdout=True, ledger=ledger, label="final_blind"
    )
    assert ok_ho["total_paths"] == 1
    lines = [json.loads(ln) for ln in (tmp_path / "trial_ledger.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(lines) == 2
    assert lines[0]["unlock_holdout"] is False
    assert lines[1]["unlock_holdout"] is True
    assert lines[1]["label"] == "final_blind"


def test_trial_ledger_generation_holdout_budget_ratchet(tmp_path: Path):
    ledger = TrialLedger(tmp_path / "ledger.jsonl")
    # Fresh blind_gen_1 allows first candidate SHA_1
    assert ledger.enforce_holdout_budget("blind_gen_1", max_unseals=1, source_sha256="sha_cand_1") == 0
    ledger.append(
        label="gen1_c1",
        splits=("blind_gen_1",),
        unlock_holdout=True,
        params={"k": 1},
        summary={"score": 1.0},
        source_sha256="sha_cand_1",
    )
    # Re-verifying the exact same SHA_1 is idempotent and allowed
    assert ledger.enforce_holdout_budget("blind_gen_1", max_unseals=1, source_sha256="sha_cand_1") == 0
    # Mutated SHA_2 against burned blind_gen_1 MUST fail closed with HoldoutLockedError
    with pytest.raises(HoldoutLockedError):
        ledger.enforce_holdout_budget("blind_gen_1", max_unseals=1, source_sha256="sha_cand_2")
    # Fresh blind_gen_2 has an independent budget and allows SHA_2
    assert ledger.enforce_holdout_budget("blind_gen_2", max_unseals=1, source_sha256="sha_cand_2") == 0
    # Explicit override bypasses the ratchet check
    assert ledger.enforce_holdout_budget(
        "blind_gen_1", max_unseals=1, source_sha256="sha_cand_2", allow_override=True
    ) == 1
