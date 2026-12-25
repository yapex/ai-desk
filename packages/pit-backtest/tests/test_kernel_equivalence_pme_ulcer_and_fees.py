from __future__ import annotations

from datetime import date, timedelta
import math
import pytest

from pit_backtest.kernel import ExecutionConfig, simulate_stock_fast
from pit_backtest.panel import compile_panel
from pit_backtest.signals import build_signal_table


def _ref_simulate(bars: list[dict], cps: list[dict], eval_fn, cfg: ExecutionConfig, *, fee_bps: float = 0.0) -> dict:
    """Simple pure-Python day-by-day reference simulator for exact equivalence tests."""
    import bisect

    dates = [b["date"] for b in bars]
    fee = fee_bps / 10000.0
    by_idx = {}
    for cp in sorted(cps, key=lambda x: x["filed_date"]):
        idx = bisect.bisect_right(dates, cp["filed_date"])
        if idx < len(dates):
            by_idx[idx] = cp
    start_idx = min(by_idx.keys())
    end_idx = len(bars) - 1

    def _new():
        return {
            "cash": 1.0,
            "stk": 0.0,
            "adj_u": 0.0,
            "cost": 0.0,
            "bullets": 0.0,
            "step": 0,
            "s0": None,
            "win_used": 0.0,
            "win_cnt": 0,
            "win_start": start_idx,
            "last_buy": None,
            "last_buy_px": None,
            "last_sell": None,
            "navs": [],
            "trades": [],
            "sh_cash": 1.0,
            "sh_etf": 0.0,
        }

    sa, sb = _new(), _new()
    anchor = None
    fort_streak = 0
    core_frac = 0.0
    lad = cfg.sell_ladder_mults
    n_steps = len(lad)
    prev_d = date.fromisoformat(dates[start_idx])
    prev_unadj = bars[start_idx]["unadj_close"]
    prev_adj = bars[start_idx]["adj_close"]
    prev_rf = bars[start_idx]["rf_10y"]
    prev_crf = bars[start_idx]["cash_rf"]
    prev_t2 = bars[start_idx]["tier2_tr"]
    prev_fx = bars[start_idx]["fx_to_base"]

    for i in range(start_idx, end_idx + 1):
        b = bars[i]
        d = date.fromisoformat(b["date"])
        unadj = b["unadj_close"]
        adj = b["adj_close"]
        sr = b["split_ratio"]
        fx = b["fx_to_base"]
        t2 = b["tier2_tr"]
        is_split = False
        if i > start_idx:
            cal = max(0, (d - prev_d).days)
            cm = (1.0 + max(0.0, prev_crf)) ** (cal / 365.25)
            sm = (adj / prev_adj) * (fx / prev_fx)
            em = t2 / prev_t2
            is_split = abs(sr - 1.0) > 1e-6
            if is_split and anchor is not None:
                for k in ("heavy", "fair", "sell"):
                    if anchor[k] is not None:
                        anchor[k] /= sr
            for st in (sa, sb):
                st["cash"] *= cm
                st["stk"] *= sm
                st["sh_cash"] *= cm
                st["sh_etf"] *= em
                if is_split:
                    if st["s0"] is not None:
                        st["s0"] /= sr
                    if st["last_buy_px"] is not None:
                        st["last_buy_px"] /= sr

        bought_b = False
        is_f = i in by_idx
        if is_f:
            cp = by_idx[i]
            # scale shares for split between filed_date and i
            sm_f = 1.0
            for j in range(i + 1):
                if dates[j] > cp["filed_date"]:
                    sm_f *= bars[j]["split_ratio"]
            cp_e = dict(cp, financials=dict(cp["financials"], total_shares=cp["financials"]["total_shares"] * sm_f))
            ev = eval_fn(cp_e, b["rf_10y"])
            if ev["moat_status"] == "BROKEN":
                fort_streak = 0
                core_frac = 0.0
                anchor = None
                for st in (sa, sb):
                    st["s0"] = None
                    st["win_used"] = 0.0
                    st["win_cnt"] = 0
                    st["win_start"] = i
                    st["last_buy"] = None
                    st["last_buy_px"] = None
                    st["last_sell"] = None
                    if st["stk"] > 1e-12:
                        gross = st["stk"]
                        net = gross * (1.0 - fee)
                        st["cash"] += net
                        st["stk"] = 0.0
                        st["adj_u"] = 0.0
                        st["cost"] = 0.0
                        st["bullets"] = 0.0
                        st["step"] = 0
                        st["trades"].append({"date": b["date"], "side": "SELL_MOAT_BROKEN", "price": round(unadj, 2), "amt": round(gross, 4)})
                        if st["sh_etf"] > 1e-12:
                            st["sh_cash"] += st["sh_etf"] * (1.0 - fee)
                            st["sh_etf"] = 0.0
            else:
                if ev["qualified"] and ev["moat_status"] == "INTACT" and ev["quality_tier"] == "FORTRESS":
                    fort_streak += 1
                else:
                    fort_streak = 0
                core_frac = float(ev["core_frac"])
                sa["s0"] = ev["sell_line"]
                sb["s0"] = ev["sell_line"]
                anchor = {
                    "q": bool(ev["qualified"]),
                    "m": ev["moat_status"],
                    "t": ev["quality_tier"],
                    "heavy": ev["heavy_buy_line"],
                    "fair": ev["fair_buy_line"],
                    "sell": ev["sell_line"],
                    "idx": i,
                }
                for st in (sa, sb):
                    if cfg.window_trading_days == 0:
                        st["win_used"] = 0.0
                        st["win_cnt"] = 0
                        st["win_start"] = i

        p_req = max(1, int(round(4 * cfg.persistent_fortress_min_years))) if cfg.persistent_fortress_min_years > 0 else 0
        is_pf = cfg.buy_check_stride_days > 0 and p_req > 0 and fort_streak >= p_req
        eff_stride = cfg.persistent_fortress_stride_days if (is_pf and cfg.persistent_fortress_stride_days > 0) else cfg.buy_check_stride_days
        eff_mid = cfg.persistent_fortress_mid_cap_bullets if (is_pf and cfg.persistent_fortress_mid_cap_bullets > 0) else cfg.window_mid_cap_bullets

        chk = False
        if anchor and anchor["q"] and anchor["m"] == "INTACT" and anchor["heavy"] is not None and anchor["fair"] is not None:
            if is_f:
                chk = True
            elif eff_stride > 0 and ((not cfg.intra_quarter_fortress_only) or anchor["t"] == "FORTRESS"):
                age = i - anchor["idx"]
                if age > 0 and age % eff_stride == 0:
                    chk = True

        if chk and anchor:
            hf, ff = anchor["heavy"], anchor["fair"]
            for is_b, st in ((False, sa), (True, sb)):
                if st["bullets"] >= 8.0 - 1e-9 or st["cash"] <= 1e-12:
                    continue
                if cfg.one_buy_per_window and st["win_cnt"] >= 1:
                    continue
                zt, zc = "HOLD", 0.0
                if unadj <= hf:
                    zt, zc = "HEAVY", cfg.window_heavy_cap_bullets
                elif eff_mid > 0 and unadj <= 0.5 * (ff + hf):
                    zt, zc = "FAIR", eff_mid
                elif unadj <= ff:
                    zt, zc = "FAIR", cfg.window_fair_cap_bullets
                if zc <= 0.0:
                    continue
                if (not is_f) and cfg.min_buy_cooldown_days > 0 and st["win_used"] > 1e-9 and st["last_buy"] is not None and (i - st["last_buy"]) < cfg.min_buy_cooldown_days:
                    continue
                req = zc - st["win_used"]
                if req <= 1e-9:
                    continue
                rem = 8.0 - st["bullets"]
                use_b = min(req, rem)
                amt = st["cash"] * (use_b / rem)
                st["cash"] -= amt
                st["bullets"] += use_b
                st["win_used"] += use_b
                st["win_cnt"] += 1
                st["last_buy"] = i
                st["last_buy_px"] = unadj
                if st["bullets"] >= 8.0 - 1e-9 or st["cash"] < 1e-12:
                    amt += st["cash"]
                    st["cash"] = 0.0
                    st["bullets"] = 8.0
                net_amt = amt * (1.0 - fee)
                st["stk"] += net_amt
                st["adj_u"] += net_amt / adj
                st["cost"] += amt
                # Shadow ETF tracks exact same cash allocation
                sh_amt = min(st["sh_cash"], amt)
                if sh_amt > 1e-12:
                    st["sh_cash"] -= sh_amt
                    st["sh_etf"] += sh_amt * (1.0 - fee)
                st["trades"].append({"date": b["date"], "side": f"BUY_{zt}", "price": round(unadj, 2), "bullets": round(use_b, 4), "amt": round(amt, 4)})
                if is_b:
                    bought_b = True
                    st["step"] = 0

        cd_ok = cfg.sell_cooldown_days == 0 or sb["last_sell"] is None or (i - sb["last_sell"]) >= cfg.sell_cooldown_days
        if (not bought_b) and cd_ok and sb["stk"] > 1e-12 and sb["s0"] is not None:
            s0 = sb["s0"]
            avg_cost = (sb["cost"] / sb["adj_u"]) if sb["adj_u"] > 1e-12 else 0.0
            if s0 > 0 and adj >= avg_cost:
                hit = sum(1 for m in lad if unadj >= s0 * m)
                if hit > sb["step"]:
                    r_prev = 1.0 - (1.0 - core_frac) * (sb["step"] / n_steps)
                    r_next = 1.0 - (1.0 - core_frac) * (hit / n_steps)
                    frac = (r_prev - r_next) / r_prev
                    gross = sb["stk"] * frac
                    sb["stk"] -= gross
                    sb["cash"] += gross * (1.0 - fee)
                    sb["adj_u"] *= (1.0 - frac)
                    sb["cost"] *= (1.0 - frac)
                    sb["bullets"] *= (1.0 - frac)
                    sb["step"] = hit
                    sb["last_sell"] = i
                    sh_sell = sb["sh_etf"] * frac
                    sb["sh_etf"] -= sh_sell
                    sb["sh_cash"] += sh_sell * (1.0 - fee)
                    sb["trades"].append({"date": b["date"], "side": f"SELL_L{hit}", "price": round(unadj, 2), "steps": hit, "amt": round(gross, 4)})
                    if hit >= n_steps and core_frac <= 1e-9:
                        sb["cash"] += sb["stk"] * (1.0 - fee)
                        sb["stk"] = 0.0
                        sb["adj_u"] = 0.0
                        sb["cost"] = 0.0
                        sb["bullets"] = 0.0
                        sb["step"] = 0
                        if sb["sh_etf"] > 1e-12:
                            sb["sh_cash"] += sb["sh_etf"] * (1.0 - fee)
                            sb["sh_etf"] = 0.0
        for st in (sa, sb):
            st["navs"].append(st["cash"] + st["stk"])
        prev_d, prev_unadj, prev_adj, prev_rf, prev_crf, prev_t2, prev_fx = d, unadj, adj, b["rf_10y"], b["cash_rf"], t2, fx

    def _mdd(arr):
        pk, m = arr[0], 0.0
        for v in arr:
            pk = max(pk, v)
            m = min(m, (v - pk) / pk)
        return m

    return {
        "mode_a": {"nav": sa["navs"][-1], "mdd": _mdd(sa["navs"]), "trades": sa["trades"]},
        "mode_b": {"nav": sb["navs"][-1], "mdd": _mdd(sb["navs"]), "trades": sb["trades"]},
    }


def _build_split_and_rally_fixture():
    d0 = date.fromisoformat("2020-01-01")
    bars = []
    # Split 5x on day 10 (T+1 of filing 0!), reverse 0.2x on day 80, rally to trigger sell ladder, then broken moat at day 190
    adj_px = 100.0
    cum_split = 1.0
    for i in range(260):
        sr = 1.0
        if i == 10:
            sr = 5.0
        elif i == 80:
            sr = 0.2
        cum_split *= sr
        if i < 60:
            adj_px = 88.0 + (i % 7) * 2.0
        elif i < 140:
            adj_px = 95.0 + (i - 60) * 1.4
        else:
            adj_px = 180.0 - (i - 140) * 0.4
        unadj_px = adj_px / cum_split
        bars.append({
            "date": (d0 + timedelta(days=i)).isoformat(),
            "unadj_close": unadj_px,
            "adj_close": adj_px,
            "split_ratio": sr,
            "rf_10y": 0.03,
            "cash_rf": 0.015,
            "tier2_tr": 100.0 * (1.0005 ** i),
            "fx_to_base": 1.0 + 0.0002 * i,
        })
    cps = [
        {"filed_date": bars[9]["date"], "period_end": bars[5]["date"], "max_filed": bars[9]["date"], "rf_10y": 0.03, "financials": {"ttm_net_income": 10.0, "total_shares": 1.0}, "fy_history": []},
        {"filed_date": bars[50]["date"], "period_end": bars[45]["date"], "max_filed": bars[50]["date"], "rf_10y": 0.03, "financials": {"ttm_net_income": 12.0, "total_shares": 5.0}, "fy_history": []},
        {"filed_date": bars[120]["date"], "period_end": bars[115]["date"], "max_filed": bars[120]["date"], "rf_10y": 0.03, "financials": {"ttm_net_income": 12.0, "total_shares": 1.0}, "fy_history": []},
        {"filed_date": bars[190]["date"], "period_end": bars[185]["date"], "max_filed": bars[190]["date"], "rf_10y": 0.03, "financials": {"ttm_net_income": -5.0, "total_shares": 1.0}, "fy_history": []},
    ]
    return bars, cps


@pytest.mark.parametrize(
    "cfg,fee_bps",
    [
        (ExecutionConfig(), 0.0),
        (ExecutionConfig(buy_check_stride_days=1, one_buy_per_window=True, intra_quarter_fortress_only=False), 0.0),
        (ExecutionConfig(buy_check_stride_days=1, one_buy_per_window=True, intra_quarter_fortress_only=True, sell_cooldown_days=20, sell_ladder_mults=(1.0, 1.2, 1.4, 1.6)), 25.0),
        (ExecutionConfig(buy_check_stride_days=21, persistent_fortress_min_years=0.25, persistent_fortress_stride_days=1, persistent_fortress_mid_cap_bullets=1.5, min_buy_cooldown_days=10), 10.0),
    ],
)
def test_fast_kernel_matches_day_by_day_reference_within_1e11(cfg: ExecutionConfig, fee_bps: float):
    bars, cps = _build_split_and_rally_fixture()

    def eval_fn(cp: dict, rf: float) -> dict:
        ni = float(cp["financials"]["ttm_net_income"])
        sh = float(cp["financials"]["total_shares"])
        if ni <= 0:
            return {"qualified": False, "moat_status": "BROKEN", "quality_tier": "REJECT", "heavy_buy_line": None, "fair_buy_line": None, "sell_line": None, "core_frac": 0.0}
        return {
            "qualified": True,
            "moat_status": "INTACT",
            "quality_tier": "FORTRESS",
            "heavy_buy_line": 92.0 / sh,
            "fair_buy_line": 102.0 / sh,
            "sell_line": 120.0 / sh,
            "core_frac": 0.5,
        }

    meta = [{"symbol": "SYN_EQ", "group": "A_quality", "market": "hk"}]
    panel = compile_panel(meta, {"SYN_EQ": bars}, {"SYN_EQ": cps})
    sig = build_signal_table(panel, eval_fn)
    fast = simulate_stock_fast(panel, sig, 0, cfg=cfg, fee_bps_override=fee_bps)
    ref = _ref_simulate(bars, cps, eval_fn, cfg, fee_bps=fee_bps)

    for mode in ("mode_a", "mode_b"):
        assert [(t["date"], t["side"]) for t in fast[mode]["trades"]] == [(t["date"], t["side"]) for t in ref[mode]["trades"]]
        assert abs(fast[mode]["final_nav"] - ref[mode]["nav"]) < 1e-11
        assert abs(fast[mode]["max_drawdown"] - ref[mode]["mdd"]) < 1e-11


def test_pme_vs_tier2_and_ulcer_index_semantics():
    d0 = date.fromisoformat("2020-01-01")
    def _mk(px_fn, etf_fn):
        return [
            {
                "date": (d0 + timedelta(days=i)).isoformat(),
                "unadj_close": px_fn(i),
                "adj_close": px_fn(i),
                "split_ratio": 1.0,
                "rf_10y": 0.02,
                "cash_rf": 0.02,
                "tier2_tr": etf_fn(i),
                "fx_to_base": 1.0,
            }
            for i in range(200)
        ]

    cp = [{"filed_date": "2020-01-01", "period_end": "2019-12-31", "max_filed": "2020-01-01", "rf_10y": 0.02, "financials": {"ttm_net_income": 10.0, "total_shares": 1.0}, "fy_history": []}]
    # 1. Zero buys => pme_vs_tier2 == 1.0 exactly
    meta = [{"symbol": "S0", "group": "A_quality", "market": "us"}]
    p_none = compile_panel(meta, {"S0": _mk(lambda i: 500.0, lambda i: 100.0 + i)}, {"S0": cp})
    s_none = build_signal_table(p_none, lambda c, r: {"qualified": True, "moat_status": "INTACT", "quality_tier": "STANDARD", "heavy_buy_line": 50.0, "fair_buy_line": 80.0, "sell_line": 200.0, "core_frac": 0.0})
    r_none = simulate_stock_fast(p_none, s_none, 0, cfg=ExecutionConfig())
    assert r_none["mode_a"]["buy_events"] == 0
    assert r_none["mode_a"]["pme_vs_tier2"] == pytest.approx(1.0, abs=1e-12)

    # 2. Equal MDD (-30%) V-dip vs prolonged underwater => prolonged has much higher ulcer_index
    p_vdip = compile_panel(meta, {"S0": _mk(lambda i: 70.0 if 10 <= i <= 12 else 100.0, lambda i: 100.0)}, {"S0": cp})
    p_long = compile_panel(meta, {"S0": _mk(lambda i: 70.0 if 10 <= i <= 150 else 100.0, lambda i: 100.0)}, {"S0": cp})
    ev_buy = lambda c, r: {"qualified": True, "moat_status": "INTACT", "quality_tier": "FORTRESS", "heavy_buy_line": 120.0, "fair_buy_line": 150.0, "sell_line": 400.0, "core_frac": 0.5}
    r_v = simulate_stock_fast(p_vdip, build_signal_table(p_vdip, ev_buy), 0, cfg=ExecutionConfig())
    r_l = simulate_stock_fast(p_long, build_signal_table(p_long, ev_buy), 0, cfg=ExecutionConfig())
    assert r_v["mode_a"]["max_drawdown"] == pytest.approx(r_l["mode_a"]["max_drawdown"], abs=1e-6)
    assert r_l["mode_a"]["ulcer_index"] > r_v["mode_a"]["ulcer_index"] * 3.0

    # 3. Winner beats ETF => pme_vs_tier2 > 1.0; loser lags ETF => pme_vs_tier2 < 1.0
    p_win = compile_panel(meta, {"S0": _mk(lambda i: 100.0 + i * 2.0, lambda i: 100.0 + i * 0.2)}, {"S0": cp})
    p_los = compile_panel(meta, {"S0": _mk(lambda i: 100.0 + i * 0.1, lambda i: 100.0 + i * 1.5)}, {"S0": cp})
    assert simulate_stock_fast(p_win, build_signal_table(p_win, ev_buy), 0, cfg=ExecutionConfig())["mode_a"]["pme_vs_tier2"] > 1.0
    assert simulate_stock_fast(p_los, build_signal_table(p_los, ev_buy), 0, cfg=ExecutionConfig())["mode_a"]["pme_vs_tier2"] < 1.0
