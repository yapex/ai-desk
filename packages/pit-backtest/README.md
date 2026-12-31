# pit-backtest

Standalone, zero-coupling, high-speed Point-in-Time (PIT) multi-cohort fundamental backtest framework.

- **Zero coupling**: depends only on Python standard library and `numpy` — can be extracted directly as a standalone repo (`cp -r packages/pit-backtest ...` or `git subtree split`).
- **Strict PIT integrity**: single-pass SEC XBRL concept indexer (`filed <= as_of`), multi-class share extraction & injection (`parse_edgar_instance_multiclass_shares` / `inject_multiclass_shares_into_payload`), SBC (`sbc` / `ttm_sbc`), risk-scan fields, `ttm_op_reported` flag (separating unreported operating income from zero), dateless secondary-source whitelist join check, CSR `.npz` binary panel store with `source_sha256` auto-invalidation, and physical `sealed_holdout` locking.
- **Configurable cohorts**: rolling-step, fixed-date, or stratified seeded random entry cohorts (`stratum_unit` / `stratum_size` / `samples_per_stratum` / `seed` / `attach_latest_filing_as_of_entry` all configurable per strategy run).
- **Single-stock kernel & S5/S3 presets (`kernel.py`)**: piece-wise NumPy kernel with exact daily NAV, daily MDD, Ulcer Index (`ulcer_index`), Shadow Broad-Market ETF PME (`pme_vs_tier2`), market fee deduction (`DEFAULT_FEE_BPS_BY_MARKET`), delisting residual liquidation to short-term T-bills, and sell-ladder presets (`S5_FRAGILE_EXIT_CONFIG`, `S3_HEAVY_SWING_CONFIG`, `S5_S3_COMBO_CONFIG`).
- **Multi-stock portfolio engine & causal Gate 2 (`portfolio.py`)**: `align_portfolio_panel`, `build_portfolio_signals`, `simulate_portfolio_fast`, and `run_portfolio_cohorts` with `CONC6_MOAT_NOSWAP_CONFIG` and `TIER2_PARKED_NOSWAP_CONFIG` (Tier-2 parking & market-matched benchmarks); strictly causal Gate 2 (`workup_as_of_by_symbol`, `workup_reject_as_of_by_symbol` → `SELL_WORKUP_REJECT`, and `hard_trap_exit` on XBRL hard-red flags).
- **Generational holdout ratchet (`ledger.py`)**: append-only `trial_ledger.jsonl` via `TrialLedger.count_holdout_unseals` and `enforce_holdout_budget` to block repeated holdout unseals within the same blind generation.

## Quick Start

```bash
uv sync --directory packages/pit-backtest
uv run --directory packages/pit-backtest --frozen pytest -q
uv run --directory packages/pit-backtest --frozen pit-backtest --help
```
