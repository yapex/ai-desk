"""Minimal standalone CLI for pit-backtest."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from pit_backtest.panel import load_or_compile_panel, load_panel_npz


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="pit-backtest", description="Standalone PIT multi-cohort backtest framework")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_cmp = sub.add_parser("compile", help="Compile daily_bars + checkpoints JSON directories into a CSR .npz panel")
    p_cmp.add_argument("--registry", required=True, help="JSON file with 'universe' list")
    p_cmp.add_argument("--bars-dir", required=True)
    p_cmp.add_argument("--checkpoints-dir", required=True)
    p_cmp.add_argument("--out", required=True)
    p_cmp.add_argument("--default-market", default="us")

    p_ins = sub.add_parser("inspect", help="Inspect a compiled .npz panel")
    p_ins.add_argument("npz_path")

    args = ap.parse_args(argv)
    if args.cmd == "compile":
        reg = json.loads(Path(args.registry).read_text(encoding="utf-8"))
        uni = reg["universe"]
        def_mkt = str(reg.get("market") or args.default_market)
        panel, recompiled = load_or_compile_panel(
            args.out,
            uni,
            bars_dir=args.bars_dir,
            checkpoints_dir=args.checkpoints_dir,
            default_market=def_mkt,
        )
        print(json.dumps({
            "out": args.out,
            "recompiled": recompiled,
            "n_stocks": panel.n_stocks,
            "total_bars": int(panel.bar_offsets[-1]),
            "source_sha256": panel.source_sha256,
        }, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "inspect":
        panel = load_panel_npz(args.npz_path)
        print(json.dumps({
            "n_stocks": panel.n_stocks,
            "total_bars": int(panel.bar_offsets[-1]),
            "symbols": panel.symbols,
            "markets": sorted(set(panel.markets)),
            "splits": sorted(set(panel.splits)),
            "compiler_version": panel.compiler_version,
            "source_sha256": panel.source_sha256,
        }, ensure_ascii=False, indent=2))
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
