# pit-backtest

Standalone, zero-coupling, high-speed Point-in-Time (PIT) multi-cohort fundamental backtest framework.

- **Zero coupling**: depends only on Python standard library and `numpy` — can be extracted directly as a standalone repo (`cp -r packages/pit-backtest ...` or `git subtree split`).
- **Strict PIT integrity**: single-pass SEC XBRL concept indexer (`filed <= as_of`), dateless secondary-source whitelist join check, CSR `.npz` binary panel store with `source_sha256` auto-invalidation, and physical `sealed_holdout` locking.
- **Configurable cohorts**: rolling-step, fixed-date, or stratified seeded random entry cohorts (`stratum_unit` / `stratum_size` / `samples_per_stratum` / `seed` / `attach_latest_filing_as_of_entry` all configurable per strategy run).
- **Piece-wise NumPy kernel**: exact daily NAV, daily MDD, Ulcer Index (`ulcer_index`), Shadow Broad-Market ETF PME (`pme_vs_tier2`), market fee deduction (`fee_bps_by_market`), delisting residual liquidation to short-term T-bills, and append-only `trial_ledger.jsonl`.

## Quick Start

```bash
uv sync --project packages/pit-backtest
uv run --project packages/pit-backtest --frozen pytest -q
uv run --project packages/pit-backtest --frozen pit-backtest --help
```
