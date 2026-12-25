"""Append-only trial ledger for overfitting awareness and holdout unlock auditing."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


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
