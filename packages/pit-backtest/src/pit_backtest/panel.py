"""CSR binary (.npz) PIT panel compiler, validator, and fingerprint-checked loader."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

from pit_backtest.dates import i32_to_iso, iso_to_i32, iso_to_ord
from pit_backtest.errors import PitLeakError

DEFAULT_COMPILER_VERSION = "3.0.0"

DEFAULT_FEE_BPS_BY_MARKET: dict[str, float] = {
    "us": 10.0,
    "cn": 20.0,
    "hk": 30.0,
}


@dataclass
class PanelDataset:
    """Flat CSR NumPy arrays for zero-dict, cache-friendly multi-cohort simulation."""

    symbols: list[str]
    groups: list[str]
    markets: list[str]
    splits: list[str]
    filings_per_year: np.ndarray        # int16 [n_stocks]
    delisted: np.ndarray                # bool [n_stocks]
    delisted_residual_ratio: np.ndarray # float64 [n_stocks]
    bar_offsets: np.ndarray             # int32 [n_stocks + 1]

    date_i32: np.ndarray                # int32 [total_bars]
    date_ord: np.ndarray                # int32 [total_bars]
    unadj_close: np.ndarray             # float64 [total_bars]
    adj_close: np.ndarray               # float64 [total_bars]
    split_ratio: np.ndarray             # float64 [total_bars]
    cum_split: np.ndarray               # float64 [total_bars]
    rf_10y: np.ndarray                  # float64 [total_bars]
    cash_rf: np.ndarray                 # float64 [total_bars]
    fx_to_base: np.ndarray              # float64 [total_bars]
    cum_stock_tr: np.ndarray            # float64 [total_bars]
    cum_cash_rf: np.ndarray             # float64 [total_bars]
    cum_tier1_rf: np.ndarray            # float64 [total_bars]
    cum_tier2_tr: np.ndarray            # float64 [total_bars]

    _checkpoints: list[list[dict[str, Any]]] | None
    source_sha256: str
    compiler_version: str = DEFAULT_COMPILER_VERSION
    _checkpoints_raw: bytes | None = None

    @property
    def checkpoints(self) -> list[list[dict[str, Any]]]:
        if self._checkpoints is None:
            raw = self._checkpoints_raw or b"[]"
            self._checkpoints = json.loads(raw.decode("utf-8"))
            self._checkpoints_raw = None
        return self._checkpoints

    @property
    def n_stocks(self) -> int:
        return len(self.symbols)

    def date_iso(self, global_or_local_idx: int, stock_idx: int = 0) -> str:
        base = int(self.bar_offsets[stock_idx])
        return i32_to_iso(int(self.date_i32[base + global_or_local_idx]))


def validate_cn_whitelist_join(
    *,
    allowed_westock_period_ends: set[str],
    secondary_period_ends: Sequence[str],
    checkpoint_period_end: str,
) -> None:
    """Ensure dateless secondary-source rows only attach to PIT-verified period_ends <= checkpoint_period_end."""
    cp_pe = str(checkpoint_period_end)[:10]
    for raw_pe in secondary_period_ends:
        pe = str(raw_pe)[:10]
        if pe not in allowed_westock_period_ends:
            raise PitLeakError(f"Unanchored secondary row period_end={pe!r} missing from PIT whitelist")
        if pe > cp_pe:
            raise PitLeakError(f"Secondary row period_end={pe!r} exceeds checkpoint period_end={cp_pe!r}")


def _validate_checkpoint_pit(sym: str, cp: Mapping[str, Any]) -> str:
    filed = str(cp.get("filed_date") or "")[:10]
    if len(filed) != 10:
        raise PitLeakError(f"{sym}: checkpoint missing valid filed_date: {cp.get('filed_date')!r}")
    max_filed = str(cp.get("max_filed") or filed)[:10]
    if max_filed > filed:
        raise PitLeakError(f"{sym}: checkpoint max_filed={max_filed} > filed_date={filed}")
    pe = str(cp.get("period_end") or "")[:10]
    if pe and pe > filed:
        raise PitLeakError(f"{sym}: checkpoint period_end={pe} > filed_date={filed}")
    for fy_row in (cp.get("fy_history") or []):
        if not isinstance(fy_row, Mapping):
            continue
        fy_filed = str(fy_row.get("filed") or "")[:10]
        if fy_filed and fy_filed > filed:
            raise PitLeakError(f"{sym}: fy_history filed={fy_filed} > checkpoint filed_date={filed}")
        fy_pe = str(fy_row.get("period_end") or "")[:10]
        if fy_pe and fy_pe > filed:
            raise PitLeakError(f"{sym}: fy_history period_end={fy_pe} > checkpoint filed_date={filed}")
    return filed


def compile_panel(
    universe: Sequence[Mapping[str, Any]],
    bars_by_symbol: Mapping[str, Sequence[Mapping[str, Any]]],
    checkpoints_by_symbol: Mapping[str, Sequence[Mapping[str, Any]]],
    *,
    default_market: str = "us",
    source_sha256: str = "",
    compiler_version: str = DEFAULT_COMPILER_VERSION,
) -> PanelDataset:
    """Validate PIT invariants and compile cross-market dicts into flat CSR NumPy arrays."""
    symbols: list[str] = []
    groups: list[str] = []
    markets: list[str] = []
    splits: list[str] = []
    fpy_list: list[int] = []
    delisted_list: list[bool] = []
    residual_list: list[float] = []
    checkpoints_all: list[list[dict[str, Any]]] = []

    bar_offsets = np.zeros(len(universe) + 1, dtype=np.int32)
    total_bars = sum(len(bars_by_symbol.get(str(r["symbol"])) or ()) for r in universe)

    date_i32 = np.empty(total_bars, dtype=np.int32)
    date_ord = np.empty(total_bars, dtype=np.int32)
    unadj_close = np.empty(total_bars, dtype=np.float64)
    adj_close = np.empty(total_bars, dtype=np.float64)
    split_ratio = np.empty(total_bars, dtype=np.float64)
    cum_split = np.empty(total_bars, dtype=np.float64)
    rf_10y = np.empty(total_bars, dtype=np.float64)
    cash_rf = np.empty(total_bars, dtype=np.float64)
    fx_to_base = np.empty(total_bars, dtype=np.float64)
    cum_stock_tr = np.empty(total_bars, dtype=np.float64)
    cum_cash_rf = np.empty(total_bars, dtype=np.float64)
    cum_tier1_rf = np.empty(total_bars, dtype=np.float64)
    cum_tier2_tr = np.empty(total_bars, dtype=np.float64)

    cursor = 0
    for s_idx, row in enumerate(universe):
        sym = str(row["symbol"])
        mkt = str(row.get("market") or default_market).lower()
        grp = str(row.get("group") or "A_quality")
        sp_tag = str(row.get("split") or "train")
        fpy = max(1, int(row.get("filings_per_year") or 4))
        is_del = bool(row.get("delisted", False))
        resid = float(row.get("delisted_residual_ratio", 0.0 if is_del else 1.0))

        bars = bars_by_symbol.get(sym) or ()
        if not bars:
            raise ValueError(f"{sym}: empty daily bars")

        # Validate & sort checkpoints strictly by filed_date (and keep latest period_end on same date tie)
        raw_cps = checkpoints_by_symbol.get(sym) or ()
        norm_cps: list[dict[str, Any]] = []
        for cp in raw_cps:
            filed = _validate_checkpoint_pit(sym, cp)
            cp_copy = dict(cp)
            cp_copy["_filed_i32"] = iso_to_i32(filed)
            cp_copy["_filed_ord"] = iso_to_ord(filed)
            norm_cps.append(cp_copy)
        norm_cps.sort(key=lambda x: (x["_filed_i32"], str(x.get("period_end") or "")))
        # Collapse exact same filed_date keeping latest period_end (matches val_backtest behavior)
        dedup_cps: list[dict[str, Any]] = []
        for cp in norm_cps:
            if dedup_cps and dedup_cps[-1]["_filed_i32"] == cp["_filed_i32"]:
                if str(cp.get("period_end") or "") >= str(dedup_cps[-1].get("period_end") or ""):
                    dedup_cps[-1] = cp
            else:
                dedup_cps.append(cp)

        bar_offsets[s_idx] = cursor
        n_b = len(bars)
        prev_ord = 0
        prev_adj = 1.0
        prev_fx = 1.0
        prev_rf = 0.0
        prev_crf = 0.0
        prev_t2 = 1.0
        cs_acc = 1.0
        cc_acc = 1.0
        t1_acc = 1.0
        t2_acc = 1.0
        sp_acc = 1.0

        for j, b in enumerate(bars):
            idx = cursor + j
            ds = str(b["date"])[:10]
            di32 = iso_to_i32(ds)
            dord = iso_to_ord(ds)
            if j > 0 and dord < prev_ord:
                raise ValueError(f"{sym}: unsorted daily bars at {ds}")

            unadj = float(b["unadj_close"])
            adj = float(b["adj_close"])
            sr = float(b.get("split_ratio") or 1.0)
            rf = float(b.get("rf_10y") or 0.0)
            raw_crf = b.get("cash_rf")
            crf = float(raw_crf if raw_crf is not None else rf)
            fx = float(b.get("fx_to_base") or 1.0)
            # Cross-market field normalization: A/H uses tier2_tr, US uses sp500tr
            raw_t2 = b.get("tier2_tr")
            if raw_t2 is None:
                raw_t2 = b.get("sp500tr")
            t2 = float(raw_t2 if raw_t2 is not None else 1.0)

            if sr > 0.0:
                sp_acc *= sr
            if j > 0:
                cal_days = max(0, dord - prev_ord)
                cc_acc *= (1.0 + max(0.0, prev_crf)) ** (cal_days / 365.25)
                t1_acc *= (1.0 + max(0.0, prev_rf)) ** (cal_days / 365.25)
                local_m = (adj / prev_adj) if (prev_adj > 0.0 and adj > 0.0) else 1.0
                fx_m = (fx / prev_fx) if (prev_fx > 0.0 and fx > 0.0) else 1.0
                cs_acc *= local_m * fx_m
                t2_m = (t2 / prev_t2) if (prev_t2 > 0.0 and t2 > 0.0) else 1.0
                t2_acc *= t2_m

            date_i32[idx] = di32
            date_ord[idx] = dord
            unadj_close[idx] = unadj
            adj_close[idx] = adj
            split_ratio[idx] = sr
            cum_split[idx] = sp_acc
            rf_10y[idx] = rf
            cash_rf[idx] = crf
            fx_to_base[idx] = fx
            cum_stock_tr[idx] = cs_acc
            cum_cash_rf[idx] = cc_acc
            cum_tier1_rf[idx] = t1_acc
            cum_tier2_tr[idx] = t2_acc

            prev_ord = dord
            prev_adj = adj
            prev_fx = fx
            prev_rf = rf
            prev_crf = crf
            prev_t2 = t2

        cursor += n_b
        symbols.append(sym)
        groups.append(grp)
        markets.append(mkt)
        splits.append(sp_tag)
        fpy_list.append(fpy)
        delisted_list.append(is_del)
        residual_list.append(resid)
        checkpoints_all.append(dedup_cps)

    bar_offsets[len(universe)] = cursor
    if not source_sha256:
        h = hashlib.sha256()
        h.update(compiler_version.encode("utf-8"))
        h.update(json.dumps(symbols).encode("utf-8"))
        h.update(str(total_bars).encode("utf-8"))
        source_sha256 = h.hexdigest()

    return PanelDataset(
        symbols=symbols,
        groups=groups,
        markets=markets,
        splits=splits,
        filings_per_year=np.array(fpy_list, dtype=np.int16),
        delisted=np.array(delisted_list, dtype=np.bool_),
        delisted_residual_ratio=np.array(residual_list, dtype=np.float64),
        bar_offsets=bar_offsets,
        date_i32=date_i32,
        date_ord=date_ord,
        unadj_close=unadj_close,
        adj_close=adj_close,
        split_ratio=split_ratio,
        cum_split=cum_split,
        rf_10y=rf_10y,
        cash_rf=cash_rf,
        fx_to_base=fx_to_base,
        cum_stock_tr=cum_stock_tr,
        cum_cash_rf=cum_cash_rf,
        cum_tier1_rf=cum_tier1_rf,
        cum_tier2_tr=cum_tier2_tr,
        _checkpoints=checkpoints_all,
        source_sha256=source_sha256,
        compiler_version=compiler_version,
    )


def save_panel_npz(panel: PanelDataset, npz_path: Path | str) -> Path:
    out_p = Path(npz_path)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    meta_json = json.dumps(
        {
            "symbols": panel.symbols,
            "groups": panel.groups,
            "markets": panel.markets,
            "splits": panel.splits,
            "source_sha256": panel.source_sha256,
            "compiler_version": panel.compiler_version,
        },
        ensure_ascii=False,
    )
    cp_bytes = (
        panel._checkpoints_raw
        if (panel._checkpoints is None and panel._checkpoints_raw is not None)
        else json.dumps(panel.checkpoints, ensure_ascii=False).encode("utf-8")
    )
    np.savez(
        out_p,
        meta_json=np.frombuffer(meta_json.encode("utf-8"), dtype=np.uint8),
        checkpoints_json=np.frombuffer(cp_bytes, dtype=np.uint8),
        filings_per_year=panel.filings_per_year,
        delisted=panel.delisted,
        delisted_residual_ratio=panel.delisted_residual_ratio,
        bar_offsets=panel.bar_offsets,
        date_i32=panel.date_i32,
        date_ord=panel.date_ord,
        unadj_close=panel.unadj_close,
        adj_close=panel.adj_close,
        split_ratio=panel.split_ratio,
        cum_split=panel.cum_split,
        rf_10y=panel.rf_10y,
        cash_rf=panel.cash_rf,
        fx_to_base=panel.fx_to_base,
        cum_stock_tr=panel.cum_stock_tr,
        cum_cash_rf=panel.cum_cash_rf,
        cum_tier1_rf=panel.cum_tier1_rf,
        cum_tier2_tr=panel.cum_tier2_tr,
    )
    return out_p


def load_panel_npz(npz_path: Path | str) -> PanelDataset:
    with np.load(Path(npz_path), allow_pickle=False) as z:
        meta = json.loads(z["meta_json"].tobytes().decode("utf-8"))
        cp_raw = z["checkpoints_json"].tobytes() if "checkpoints_json" in z.files else None
        cps_eager = meta.get("checkpoints") if cp_raw is None else None
        return PanelDataset(
            symbols=list(meta["symbols"]),
            groups=list(meta["groups"]),
            markets=list(meta["markets"]),
            splits=list(meta["splits"]),
            filings_per_year=z["filings_per_year"].copy(),
            delisted=z["delisted"].copy(),
            delisted_residual_ratio=z["delisted_residual_ratio"].copy(),
            bar_offsets=z["bar_offsets"].copy(),
            date_i32=z["date_i32"].copy(),
            date_ord=z["date_ord"].copy(),
            unadj_close=z["unadj_close"].copy(),
            adj_close=z["adj_close"].copy(),
            split_ratio=z["split_ratio"].copy(),
            cum_split=z["cum_split"].copy(),
            rf_10y=z["rf_10y"].copy(),
            cash_rf=z["cash_rf"].copy(),
            fx_to_base=z["fx_to_base"].copy(),
            cum_stock_tr=z["cum_stock_tr"].copy(),
            cum_cash_rf=z["cum_cash_rf"].copy(),
            cum_tier1_rf=z["cum_tier1_rf"].copy(),
            cum_tier2_tr=z["cum_tier2_tr"].copy(),
            _checkpoints=cps_eager,
            _checkpoints_raw=cp_raw,
            source_sha256=str(meta["source_sha256"]),
            compiler_version=str(meta.get("compiler_version") or ""),
        )


def compute_sources_fingerprint(
    universe: Sequence[Mapping[str, Any]],
    *,
    bars_dir: Path,
    checkpoints_dir: Path,
    compiler_version: str = DEFAULT_COMPILER_VERSION,
) -> str:
    h = hashlib.sha256()
    h.update(compiler_version.encode("utf-8"))
    # Include compiler module source digest so code changes invalidate stale .npz automatically
    h.update(Path(__file__).read_bytes())
    h.update(json.dumps(list(universe), ensure_ascii=False, sort_keys=True).encode("utf-8"))
    for row in universe:
        sym = str(row["symbol"])
        for p in (bars_dir / f"{sym}.json", checkpoints_dir / f"{sym}.json"):
            h.update(str(p.name).encode("utf-8"))
            if p.is_file():
                st = p.stat()
                h.update(f"{st.st_size}:{st.st_mtime_ns}".encode("utf-8"))
                h.update(hashlib.sha256(p.read_bytes()).digest())
            else:
                h.update(b"MISSING")
    return h.hexdigest()


def load_or_compile_panel(
    npz_path: Path | str,
    universe: Sequence[Mapping[str, Any]],
    *,
    bars_dir: Path | str,
    checkpoints_dir: Path | str,
    default_market: str = "us",
    compiler_version: str = DEFAULT_COMPILER_VERSION,
) -> tuple[PanelDataset, bool]:
    """Load cached .npz if fingerprint matches; otherwise recompile and persist atomically."""
    out_p = Path(npz_path)
    b_dir = Path(bars_dir)
    c_dir = Path(checkpoints_dir)
    fp = compute_sources_fingerprint(
        universe, bars_dir=b_dir, checkpoints_dir=c_dir, compiler_version=compiler_version
    )
    if out_p.is_file():
        cached = load_panel_npz(out_p)
        if cached.source_sha256 == fp and cached.compiler_version == compiler_version:
            return cached, False

    bars_map: dict[str, list[dict[str, Any]]] = {}
    cps_map: dict[str, list[dict[str, Any]]] = {}
    for row in universe:
        sym = str(row["symbol"])
        b_obj = json.loads((b_dir / f"{sym}.json").read_text(encoding="utf-8"))
        bars_map[sym] = b_obj["bars"] if isinstance(b_obj, dict) else b_obj
        c_obj = json.loads((c_dir / f"{sym}.json").read_text(encoding="utf-8"))
        cps_map[sym] = c_obj["checkpoints"] if isinstance(c_obj, dict) else c_obj

    panel = compile_panel(
        universe,
        bars_map,
        cps_map,
        default_market=default_market,
        source_sha256=fp,
        compiler_version=compiler_version,
    )
    save_panel_npz(panel, out_p)
    return panel, True
