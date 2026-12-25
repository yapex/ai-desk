from __future__ import annotations

import pytest

from pit_backtest.xbrl_index import CompanyFactsIndex, extract_us_pit_checkpoints


def test_single_pass_xbrl_index_pre2012_ytd_pit_and_total_debt():
    payload = {
        "facts": {
            "us-gaap": {
                "Revenues": {
                    "units": {
                        "USD": [
                            {"form": "10-K", "start": "2010-01-01", "end": "2010-12-31", "filed": "2011-02-22", "fp": "FY", "val": 1000e8},
                            {"form": "10-Q", "start": "2010-01-01", "end": "2010-06-30", "filed": "2010-07-28", "fp": "Q2", "val": 480e8},
                            # Short 3-mo Q2 vs longer 6-mo YTD Q2 -> must pick 6-mo YTD (520e8)
                            {"form": "10-Q", "start": "2011-04-01", "end": "2011-06-30", "filed": "2011-07-27", "fp": "Q2", "val": 270e8},
                            {"form": "10-Q", "start": "2011-01-01", "end": "2011-06-30", "filed": "2011-07-27", "fp": "Q2", "val": 520e8},
                            # Future restatement filed in 2012 must NOT leak into 2011-02-22 snapshot
                            {"form": "10-K/A", "start": "2010-01-01", "end": "2010-12-31", "filed": "2012-03-01", "fp": "FY", "val": 9999e8},
                        ]
                    }
                },
                "NetIncomeLoss": {
                    "units": {
                        "USD": [
                            {"form": "10-K", "start": "2010-01-01", "end": "2010-12-31", "filed": "2011-02-22", "fp": "FY", "val": 100e8},
                            {"form": "10-Q", "start": "2010-01-01", "end": "2010-06-30", "filed": "2010-07-28", "fp": "Q2", "val": 45e8},
                            {"form": "10-Q", "start": "2011-01-01", "end": "2011-06-30", "filed": "2011-07-27", "fp": "Q2", "val": 55e8},
                        ]
                    }
                },
                "Assets": {
                    "units": {
                        "USD": [
                            {"form": "10-K", "end": "2010-12-31", "filed": "2011-02-22", "fp": "FY", "val": 500e8},
                            {"form": "10-Q", "end": "2011-06-30", "filed": "2011-07-27", "fp": "Q2", "val": 520e8},
                        ]
                    }
                },
                "LongTermDebtCurrent": {
                    "units": {
                        "USD": [
                            {"form": "10-K", "end": "2010-12-31", "filed": "2011-02-22", "fp": "FY", "val": 20e8},
                        ]
                    }
                },
                "CommercialPaper": {
                    "units": {
                        "USD": [
                            {"form": "10-K", "end": "2010-12-31", "filed": "2011-02-22", "fp": "FY", "val": 15e8},
                        ]
                    }
                },
                "LongTermDebtNoncurrent": {
                    "units": {
                        "USD": [
                            {"form": "10-K", "end": "2010-12-31", "filed": "2011-02-22", "fp": "FY", "val": 65e8},
                        ]
                    }
                },
                "CommonStockSharesOutstanding": {
                    "units": {
                        "shares": [
                            {"form": "10-K", "end": "2010-12-31", "filed": "2011-02-22", "fp": "FY", "val": 10e8},
                            {"form": "10-Q", "end": "2011-06-30", "filed": "2011-07-27", "fp": "Q2", "val": 9.5e8},
                        ]
                    }
                },
            }
        }
    }
    idx = CompanyFactsIndex.from_payload(payload)
    cps = extract_us_pit_checkpoints(
        idx,
        us10y_pts=[("2010-01-01", 0.035), ("2011-07-01", 0.030)],
        start_date="2011-01-01",
        end_date="2011-12-31",
    )
    assert [c["filed_date"] for c in cps] == ["2011-02-22", "2011-07-27"]
    c0, c1 = cps
    assert c0["max_filed"] <= c0["filed_date"]
    assert c0["financials"]["ttm_revenue"] == pytest.approx(1000.0)
    # Disjoint ShortTermDebt (LongTermDebtCurrent=20 + CommercialPaper=15) + LT(65) = 100
    assert c0["financials"]["short_term_debt"] == pytest.approx(35.0)
    assert c0["financials"]["total_debt"] == pytest.approx(100.0)
    # Q2 TTM = FY2010 (1000) + YTD2011Q2 (520) - YTD2010Q2 (480) = 1040
    assert c1["financials"]["ttm_revenue"] == pytest.approx(1040.0)
    assert c1["financials"]["ttm_net_income"] == pytest.approx(110.0)
    assert c1["financials"]["total_shares"] == pytest.approx(9.5)
