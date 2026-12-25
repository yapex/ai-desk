"""Domain exceptions for pit-backtest."""


class PitBacktestError(Exception):
    """Base error for pit-backtest."""


class PitLeakError(PitBacktestError, ValueError):
    """Raised when point-in-time disclosure integrity is violated."""


class HoldoutLockedError(PitBacktestError, PermissionError):
    """Raised when a caller accesses a sealed_holdout split without explicit unlock."""
