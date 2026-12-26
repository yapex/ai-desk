"""Append-only trial ledger for overfitting awareness and holdout unlock auditing."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


from pit_backtest.errors import HoldoutLockedError


def stable_hash(obj: Any) -> str:
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


class TrialLedger:
    """Append-only JSONL record of every backtest / cohort-matrix run."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)

    def append(
        self,
        *,
        label: str,
        splits: tuple[str, ...],
        unlock_holdout: bool,
        params: dict[str, Any],
        summary: dict[str, Any],
        source_sha256: str = "",
    ) -> dict[str, Any]:
        rec = {
            "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "label": str(label),
            "splits": list(splits),
            "unlock_holdout": bool(unlock_holdout),
            "params_hash": stable_hash(params),
            "source_sha256": str(source_sha256),
            "params": params,
            "summary": summary,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
        return rec

    def read_all(self) -> list[dict[str, Any]]:
        if not self.path.is_file():
            return []
        return [
            json.loads(line)
            for line in self.path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    def count_holdout_unseals(self, split_name: str, *, exclude_source_sha256: str = "") -> int:
        """Count distinct candidate SHA-256 versions that already unlocked `split_name`."""
        seen_keys: set[str] = set()
        excl = str(exclude_source_sha256 or "").strip()
        for rec in self.read_all():
            if not rec.get("unlock_holdout"):
                continue
            if split_name not in (rec.get("splits") or ()):
                continue
            sha = str(rec.get("source_sha256") or "").strip()
            if excl and sha == excl:
                continue
            key = sha if sha else str(rec.get("params_hash") or rec.get("label") or rec.get("ts") or "")
            seen_keys.add(key)
        return len(seen_keys)

    def enforce_holdout_budget(
        self,
        split_name: str,
        *,
        max_unseals: int = 1,
        source_sha256: str = "",
        allow_override: bool = False,
    ) -> int:
        """Block repeated holdout unseals by mutated candidates once generation budget is exhausted."""
        if max_unseals < 0:
            raise ValueError(f"max_unseals must be >= 0, got {max_unseals}")
        used = self.count_holdout_unseals(split_name, exclude_source_sha256=source_sha256)
        if not allow_override and used >= max_unseals:
            raise HoldoutLockedError(
                f"Holdout split {split_name!r} unseal budget exhausted ({used}/{max_unseals}); "
                "ingest a fresh blind generation before testing new candidates."
            )
        return used
