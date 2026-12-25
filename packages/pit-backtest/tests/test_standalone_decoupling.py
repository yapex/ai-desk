from __future__ import annotations

import ast
from pathlib import Path
import re

PKG_ROOT = Path(__file__).resolve().parent.parent

FORBIDDEN_IMPORTS = {
    "ai_desk",
    "wiki_desk",
    "val_backtest",
    "v2_fcf_valuation",
    "pit_us_data",
    "pit_cn_hk_data",
}

FORBIDDEN_TICKERS = [
    "us" + "AAPL",
    "us" + "IBM",
    "us" + "HPQ",
    "us" + "KHC",
    "us" + "KO",
    "us" + "MCO",
    "sh" + "600519",
    "hk" + "00700",
    "hk" + "02020",
]


def test_zero_external_project_imports_and_zero_hardcoded_tickers():
    py_files = sorted(PKG_ROOT.rglob("*.py"))
    py_files = [p for p in py_files if ".venv" not in p.parts]
    assert py_files
    for p in py_files:
        src = p.read_text(encoding="utf-8")
        tree = ast.parse(src, filename=str(p))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    assert top not in FORBIDDEN_IMPORTS, f"{p}: forbidden import {alias.name}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                top = node.module.split(".")[0]
                assert top not in FORBIDDEN_IMPORTS, f"{p}: forbidden import from {node.module}"
        for tok in FORBIDDEN_TICKERS:
            assert re.search(r"\b" + re.escape(tok) + r"\b", src) is None, f"{p}: hardcoded ticker {tok}"
