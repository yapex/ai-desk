"""Standalone high-speed Point-in-Time (PIT) multi-cohort backtest framework."""

from pit_backtest.cohorts import CohortEntry, CohortSamplingSpec, generate_cohort_entries
from pit_backtest.errors import HoldoutLockedError, PitBacktestError, PitLeakError
from pit_backtest.kernel import (
    S3_HEAVY_SWING_CONFIG,
    S5_FRAGILE_EXIT_CONFIG,
    S5_S3_COMBO_CONFIG,
    ExecutionConfig,
    run_backtest,
    run_cohort_matrix,
    run_multi_seed_check,
    simulate_stock_fast,
)
from pit_backtest.ledger import TrialLedger
from pit_backtest.panel import (
    DEFAULT_COMPILER_VERSION,
    DEFAULT_FEE_BPS_BY_MARKET,
    PanelDataset,
    compile_panel,
    load_or_compile_panel,
    load_panel_npz,
    save_panel_npz,
    validate_cn_whitelist_join,
)
from pit_backtest.portfolio import (
    CONC6_MOAT_NOSWAP_CONFIG,
    TIER2_PARKED_NOSWAP_CONFIG,
    PortfolioAlignedMatrix,
    PortfolioConfig,
    PortfolioSignals,
    align_portfolio_panel,
    build_portfolio_signals,
    run_portfolio_cohorts,
    simulate_portfolio_fast,
)
from pit_backtest.signals import SignalTable, build_signal_table
from pit_backtest.xbrl_index import (
    CompanyFactsIndex,
    extract_us_pit_checkpoints,
    inject_multiclass_shares_into_payload,
    parse_edgar_instance_multiclass_shares,
)

__version__ = "0.1.0"

__all__ = [
    "CONC6_MOAT_NOSWAP_CONFIG",
    "CohortEntry",
    "CohortSamplingSpec",
    "CompanyFactsIndex",
    "DEFAULT_COMPILER_VERSION",
    "DEFAULT_FEE_BPS_BY_MARKET",
    "ExecutionConfig",
    "HoldoutLockedError",
    "PanelDataset",
    "PitBacktestError",
    "PitLeakError",
    "PortfolioAlignedMatrix",
    "PortfolioConfig",
    "PortfolioSignals",
    "S3_HEAVY_SWING_CONFIG",
    "S5_FRAGILE_EXIT_CONFIG",
    "S5_S3_COMBO_CONFIG",
    "SignalTable",
    "TIER2_PARKED_NOSWAP_CONFIG",
    "TrialLedger",
    "align_portfolio_panel",
    "build_portfolio_signals",
    "build_signal_table",
    "compile_panel",
    "extract_us_pit_checkpoints",
    "generate_cohort_entries",
    "inject_multiclass_shares_into_payload",
    "load_or_compile_panel",
    "load_panel_npz",
    "parse_edgar_instance_multiclass_shares",
    "run_backtest",
    "run_cohort_matrix",
    "run_multi_seed_check",
    "run_portfolio_cohorts",
    "save_panel_npz",
    "simulate_portfolio_fast",
    "simulate_stock_fast",
    "validate_cn_whitelist_join",
]
