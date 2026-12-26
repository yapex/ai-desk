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


def test_parse_edgar_instance_multiclass_shares_asc260_and_nonconverting():
    from pit_backtest.xbrl_index import (
        inject_multiclass_shares_into_payload,
        parse_edgar_instance_multiclass_shares,
    )

    xml_asc260 = """<?xml version="1.0" encoding="utf-8"?>
    <xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance"
                xmlns:xbrldi="http://xbrl.org/2006/xbrldi"
                xmlns:us-gaap="http://fasb.org/us-gaap/2024"
                xmlns:v="http://example.com/v">
      <xbrli:context id="c_cons">
        <xbrli:entity><xbrli:identifier scheme="http://www.sec.gov/CIK">0001403161</xbrli:identifier></xbrli:entity>
        <xbrli:period><xbrli:startDate>2024-10-01</xbrli:startDate><xbrli:endDate>2025-09-30</xbrli:endDate></xbrli:period>
      </xbrli:context>
      <xbrli:context id="c_clsA">
        <xbrli:entity>
          <xbrli:identifier scheme="http://www.sec.gov/CIK">0001403161</xbrli:identifier>
          <xbrli:segment><xbrldi:explicitMember dimension="us-gaap:StatementClassOfStockAxis">us-gaap:CommonClassAMember</xbrldi:explicitMember></xbrli:segment>
        </xbrli:entity>
        <xbrli:period><xbrli:startDate>2024-10-01</xbrli:startDate><xbrli:endDate>2025-09-30</xbrli:endDate></xbrli:period>
      </xbrli:context>
      <xbrli:context id="c_clsB">
        <xbrli:entity>
          <xbrli:identifier scheme="http://www.sec.gov/CIK">0001403161</xbrli:identifier>
          <xbrli:segment><xbrldi:explicitMember dimension="us-gaap:StatementClassOfStockAxis">v:CommonClassB1Member</xbrldi:explicitMember></xbrli:segment>
        </xbrli:entity>
        <xbrli:period><xbrli:startDate>2024-10-01</xbrli:startDate><xbrli:endDate>2025-09-30</xbrli:endDate></xbrli:period>
      </xbrli:context>
      <us-gaap:NetIncomeLoss contextRef="c_cons">20053200000</us-gaap:NetIncomeLoss>
      <us-gaap:WeightedAverageNumberOfDilutedSharesOutstanding contextRef="c_clsA">1966000000</us-gaap:WeightedAverageNumberOfDilutedSharesOutstanding>
      <us-gaap:EarningsPerShareDiluted contextRef="c_clsA">10.20</us-gaap:EarningsPerShareDiluted>
      <us-gaap:WeightedAverageNumberOfDilutedSharesOutstanding contextRef="c_clsB">120000000</us-gaap:WeightedAverageNumberOfDilutedSharesOutstanding>
    </xbrli:xbrl>
    """
    items_a = parse_edgar_instance_multiclass_shares(xml_asc260, filed_date="2025-11-06", form="10-K")
    assert len(items_a) == 1
    assert items_a[0]["val"] == pytest.approx(1_966_000_000.0)
    assert items_a[0]["filed"] == "2025-11-06"

    xml_nonconv = """<?xml version="1.0" encoding="utf-8"?>
    <xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance"
                xmlns:xbrldi="http://xbrl.org/2006/xbrldi"
                xmlns:us-gaap="http://fasb.org/us-gaap/2024">
      <xbrli:context id="c_cons">
        <xbrli:entity><xbrli:identifier scheme="http://www.sec.gov/CIK">0009999999</xbrli:identifier></xbrli:entity>
        <xbrli:period><xbrli:startDate>2024-01-01</xbrli:startDate><xbrli:endDate>2024-12-31</xbrli:endDate></xbrli:period>
      </xbrli:context>
      <xbrli:context id="c_clsA">
        <xbrli:entity>
          <xbrli:identifier scheme="http://www.sec.gov/CIK">0009999999</xbrli:identifier>
          <xbrli:segment><xbrldi:explicitMember dimension="us-gaap:StatementClassOfStockAxis">us-gaap:CommonClassAMember</xbrldi:explicitMember></xbrli:segment>
        </xbrli:entity>
        <xbrli:period><xbrli:startDate>2024-01-01</xbrli:startDate><xbrli:endDate>2024-12-31</xbrli:endDate></xbrli:period>
      </xbrli:context>
      <xbrli:context id="c_clsB">
        <xbrli:entity>
          <xbrli:identifier scheme="http://www.sec.gov/CIK">0009999999</xbrli:identifier>
          <xbrli:segment><xbrldi:explicitMember dimension="us-gaap:StatementClassOfStockAxis">us-gaap:CommonClassBMember</xbrldi:explicitMember></xbrli:segment>
        </xbrli:entity>
        <xbrli:period><xbrli:startDate>2024-01-01</xbrli:startDate><xbrli:endDate>2024-12-31</xbrli:endDate></xbrli:period>
      </xbrli:context>
      <us-gaap:NetIncomeLoss contextRef="c_cons">5000000000</us-gaap:NetIncomeLoss>
      <us-gaap:WeightedAverageNumberOfDilutedSharesOutstanding contextRef="c_clsA">600000000</us-gaap:WeightedAverageNumberOfDilutedSharesOutstanding>
      <us-gaap:EarningsPerShareDiluted contextRef="c_clsA">5.00</us-gaap:EarningsPerShareDiluted>
      <us-gaap:WeightedAverageNumberOfDilutedSharesOutstanding contextRef="c_clsB">400000000</us-gaap:WeightedAverageNumberOfDilutedSharesOutstanding>
      <us-gaap:EarningsPerShareDiluted contextRef="c_clsB">5.00</us-gaap:EarningsPerShareDiluted>
    </xbrli:xbrl>
    """
    items_b = parse_edgar_instance_multiclass_shares(xml_nonconv, filed_date="2025-02-20", form="10-K")
    assert len(items_b) == 1
    assert items_b[0]["val"] == pytest.approx(1_000_000_000.0)

    # Inject strictly PIT & verify no future leak
    base_payload = {
        "facts": {
            "us-gaap": {
                "Revenues": {"units": {"USD": [
                    {"form": "10-K", "start": "2023-10-01", "end": "2024-09-30", "filed": "2024-11-13", "fp": "FY", "val": 350e8},
                    {"form": "10-K", "start": "2024-10-01", "end": "2025-09-30", "filed": "2025-11-06", "fp": "FY", "val": 400e8},
                ]}},
                "NetIncomeLoss": {"units": {"USD": [
                    {"form": "10-K", "start": "2023-10-01", "end": "2024-09-30", "filed": "2024-11-13", "fp": "FY", "val": 180e8},
                    {"form": "10-K", "start": "2024-10-01", "end": "2025-09-30", "filed": "2025-11-06", "fp": "FY", "val": 200.532e8},
                ]}},
            }
        }
    }
    injected = inject_multiclass_shares_into_payload(base_payload, items_a)
    cps = extract_us_pit_checkpoints(
        CompanyFactsIndex.from_payload(injected),
        us10y_pts=[("2024-01-01", 0.04)],
        start_date="2024-01-01",
        end_date="2025-12-31",
    )
    assert len(cps) == 2
    assert cps[0]["financials"]["total_shares"] == pytest.approx(0.0)
    assert cps[1]["financials"]["total_shares"] == pytest.approx(19.66)
    assert cps[1]["max_filed"] <= cps[1]["filed_date"]

    # Tier-4 fallback: NI / EarningsPerShareDiluted when share count tags are absent
    eps_payload = {
        "facts": {
            "us-gaap": {
                "Revenues": {"units": {"USD": [
                    {"form": "10-K", "start": "2024-01-01", "end": "2024-12-31", "filed": "2025-02-20", "fp": "FY", "val": 100e8},
                ]}},
                "NetIncomeLoss": {"units": {"USD": [
                    {"form": "10-K", "start": "2024-01-01", "end": "2024-12-31", "filed": "2025-02-20", "fp": "FY", "val": 20e8},
                ]}},
                "EarningsPerShareDiluted": {"units": {"USD/shares": [
                    {"form": "10-K", "start": "2024-01-01", "end": "2024-12-31", "filed": "2025-02-20", "fp": "FY", "val": 2.0},
                ]}},
            }
        }
    }
    eps_cps = extract_us_pit_checkpoints(
        CompanyFactsIndex.from_payload(eps_payload),
        us10y_pts=[("2024-01-01", 0.04)],
        start_date="2025-01-01",
        end_date="2025-12-31",
    )
    assert eps_cps[0]["financials"]["total_shares"] == pytest.approx(10.0)
    assert eps_cps[0]["shares_source"].startswith("NI_div_EPSDiluted@")


def test_consolidated_revenue_disambiguation_and_op_reported_flag():
    payload = {
        "facts": {
            "us-gaap": {
                # Sub-item footnote in higher-priority Revenues tag vs full consolidated SalesRevenueNet
                "Revenues": {"units": {"USD": [
                    {"form": "10-K", "start": "2013-07-01", "end": "2014-06-30", "filed": "2014-08-08", "fp": "FY", "val": 28.4e9},
                ]}},
                "SalesRevenueNet": {"units": {"USD": [
                    {"form": "10-K", "start": "2013-07-01", "end": "2014-06-30", "filed": "2014-08-08", "fp": "FY", "val": 82.0e9},
                    {"form": "10-K", "start": "2014-07-01", "end": "2015-06-30", "filed": "2015-08-07", "fp": "FY", "val": 76.0e9},
                ]}},
                "OperatingIncomeLoss": {"units": {"USD": [
                    {"form": "10-K", "start": "2013-07-01", "end": "2014-06-30", "filed": "2014-08-08", "fp": "FY", "val": 21.0e9},
                    # Intentionally omitted for FY2015
                ]}},
                "NetIncomeLoss": {"units": {"USD": [
                    {"form": "10-K", "start": "2013-07-01", "end": "2014-06-30", "filed": "2014-08-08", "fp": "FY", "val": 15.0e9},
                    {"form": "10-K", "start": "2014-07-01", "end": "2015-06-30", "filed": "2015-08-07", "fp": "FY", "val": 16.5e9},
                ]}},
            }
        }
    }
    cps = extract_us_pit_checkpoints(
        CompanyFactsIndex.from_payload(payload),
        us10y_pts=[("2014-01-01", 0.025)],
        start_date="2014-01-01",
        end_date="2015-12-31",
    )
    assert cps[0]["financials"]["ttm_revenue"] == pytest.approx(820.0)
    assert cps[0]["fy_history"][0]["revenue"] == pytest.approx(820.0)
    assert cps[0]["fy_history"][0]["op_reported"] is True
    assert cps[1]["fy_history"][1]["operating_profit"] == pytest.approx(0.0)
    assert cps[1]["fy_history"][1]["op_reported"] is False


def test_multiclass_shares_prefer_class_b_for_convertible_dual_class():
    from pit_backtest.xbrl_index import parse_edgar_instance_multiclass_shares

    xml_conv = """<?xml version="1.0" encoding="UTF-8"?>
    <xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance" xmlns:xbrldi="http://xbrl.org/2006/xbrldi" xmlns:us-gaap="http://fasb.org/us-gaap/2024">
      <xbrli:context id="c_cons">
        <xbrli:entity><xbrli:identifier scheme="http://www.sec.gov/CIK">0008888888</xbrli:identifier></xbrli:entity>
        <xbrli:period><xbrli:startDate>2024-01-01</xbrli:startDate><xbrli:endDate>2024-12-31</xbrli:endDate></xbrli:period>
      </xbrli:context>
      <xbrli:context id="c_clsA">
        <xbrli:entity>
          <xbrli:identifier scheme="http://www.sec.gov/CIK">0008888888</xbrli:identifier>
          <xbrli:segment><xbrldi:explicitMember dimension="us-gaap:StatementClassOfStockAxis">us-gaap:CommonClassAMember</xbrldi:explicitMember></xbrli:segment>
        </xbrli:entity>
        <xbrli:period><xbrli:startDate>2024-01-01</xbrli:startDate><xbrli:endDate>2024-12-31</xbrli:endDate></xbrli:period>
      </xbrli:context>
      <xbrli:context id="c_clsB">
        <xbrli:entity>
          <xbrli:identifier scheme="http://www.sec.gov/CIK">0008888888</xbrli:identifier>
          <xbrli:segment><xbrldi:explicitMember dimension="us-gaap:StatementClassOfStockAxis">us-gaap:CommonClassBMember</xbrldi:explicitMember></xbrli:segment>
        </xbrli:entity>
        <xbrli:period><xbrli:startDate>2024-01-01</xbrli:startDate><xbrli:endDate>2024-12-31</xbrli:endDate></xbrli:period>
      </xbrli:context>
      <us-gaap:NetIncomeLoss contextRef="c_cons">30000000000</us-gaap:NetIncomeLoss>
      <us-gaap:WeightedAverageNumberOfSharesOutstandingBasic contextRef="c_clsA">1000000</us-gaap:WeightedAverageNumberOfSharesOutstandingBasic>
      <us-gaap:EarningsPerShareBasic contextRef="c_clsA">30000.00</us-gaap:EarningsPerShareBasic>
      <us-gaap:WeightedAverageNumberOfSharesOutstandingBasic contextRef="c_clsB">1500000000</us-gaap:WeightedAverageNumberOfSharesOutstandingBasic>
      <us-gaap:EarningsPerShareBasic contextRef="c_clsB">20.00</us-gaap:EarningsPerShareBasic>
    </xbrli:xbrl>
    """
    items_default = parse_edgar_instance_multiclass_shares(xml_conv, filed_date="2025-03-01", form="10-K")
    items_b = parse_edgar_instance_multiclass_shares(
        xml_conv,
        filed_date="2025-03-01",
        form="10-K",
        prefer_class_substring="CommonClassBMember",
    )
    assert items_default[0]["val"] == pytest.approx(1_000_000.0)
    assert items_b[0]["val"] == pytest.approx(1_500_000_000.0)


def test_per_field_longest_duration_keeps_3m_field_alongside_9m_revenue_and_checks_ytd_days():
    payload = {
        "facts": {
            "us-gaap": {
                "Revenues": {
                    "units": {
                        "USD": [
                            {"form": "10-K", "start": "2023-01-01", "end": "2023-12-31", "filed": "2024-02-15", "fp": "FY", "val": 1000e8},
                            {"form": "10-Q", "start": "2023-01-01", "end": "2023-09-30", "filed": "2023-10-25", "fp": "Q3", "val": 700e8},
                            # Q3 2024 Revenues has 9M (273d) YTD
                            {"form": "10-Q", "start": "2024-01-01", "end": "2024-09-30", "filed": "2024-10-25", "fp": "Q3", "val": 800e8},
                        ]
                    }
                },
                "NetIncomeLoss": {
                    "units": {
                        "USD": [
                            {"form": "10-K", "start": "2023-01-01", "end": "2023-12-31", "filed": "2024-02-15", "fp": "FY", "val": 200e8},
                            {"form": "10-Q", "start": "2023-01-01", "end": "2023-09-30", "filed": "2023-10-25", "fp": "Q3", "val": 140e8},
                            {"form": "10-Q", "start": "2024-01-01", "end": "2024-09-30", "filed": "2024-10-25", "fp": "Q3", "val": 160e8},
                        ]
                    }
                },
                "InterestExpense": {
                    "units": {
                        "USD": [
                            {"form": "10-K", "start": "2023-01-01", "end": "2023-12-31", "filed": "2024-02-15", "fp": "FY", "val": 40e8},
                            # 2023 Q3 InterestExpense reported as 9M (273d) while 2024 Q3 ONLY reports 3M (91d)
                            {"form": "10-Q", "start": "2023-01-01", "end": "2023-09-30", "filed": "2023-10-25", "fp": "Q3", "val": 30e8},
                            {"form": "10-Q", "start": "2024-07-01", "end": "2024-09-30", "filed": "2024-10-25", "fp": "Q3", "val": 11e8},
                        ]
                    }
                },
            }
        }
    }
    idx = CompanyFactsIndex.from_payload(payload)
    cps = extract_us_pit_checkpoints(
        idx,
        us10y_pts=[("2023-01-01", 0.04)],
        start_date="2024-09-01",
        end_date="2024-12-31",
    )
    assert len(cps) == 1
    # Revenues Q3 TTM = 1000 + 800 - 700 = 1100
    assert cps[0]["financials"]["ttm_revenue"] == pytest.approx(1100.0)
    # InterestExpense MUST NOT subtract 273d(30) from 91d(11) -> 21! Falls back cleanly to FY2023 (40)!
    assert cps[0]["financials"]["ttm_interest_expense"] == pytest.approx(40.0)


def test_risk_scan_fields_extract_and_leave_missing_as_none():
    payload = {
        "facts": {
            "us-gaap": {
                "Revenues": {
                    "units": {
                        "USD": [
                            {"form": "10-K", "start": "2023-01-01", "end": "2023-12-31", "filed": "2024-02-15", "fp": "FY", "val": 1000e8},
                        ]
                    }
                },
                "CostOfRevenue": {
                    "units": {
                        "USD": [
                            {"form": "10-K", "start": "2023-01-01", "end": "2023-12-31", "filed": "2024-02-15", "fp": "FY", "val": 400e8},
                        ]
                    }
                },
                "NetIncomeLoss": {
                    "units": {
                        "USD": [
                            {"form": "10-K", "start": "2023-01-01", "end": "2023-12-31", "filed": "2024-02-15", "fp": "FY", "val": 200e8},
                        ]
                    }
                },
                "Assets": {
                    "units": {
                        "USD": [
                            {"form": "10-K", "end": "2023-12-31", "filed": "2024-02-15", "fp": "FY", "val": 1500e8},
                        ]
                    }
                },
                "AccountsReceivableNetCurrent": {
                    "units": {
                        "USD": [
                            {"form": "10-K", "end": "2023-12-31", "filed": "2024-02-15", "fp": "FY", "val": 120e8},
                        ]
                    }
                },
                "InventoryNet": {
                    "units": {
                        "USD": [
                            {"form": "10-K", "end": "2023-12-31", "filed": "2024-02-15", "fp": "FY", "val": 80e8},
                        ]
                    }
                },
                "PropertyPlantAndEquipmentNet": {
                    "units": {
                        "USD": [
                            {"form": "10-K", "end": "2023-12-31", "filed": "2024-02-15", "fp": "FY", "val": 300e8},
                        ]
                    }
                },
                "ContractWithCustomerLiabilityCurrent": {
                    "units": {
                        "USD": [
                            {"form": "10-K", "end": "2023-12-31", "filed": "2024-02-15", "fp": "FY", "val": 50e8},
                        ]
                    }
                },
            }
        }
    }
    idx = CompanyFactsIndex.from_payload(payload)
    cps = extract_us_pit_checkpoints(
        idx,
        us10y_pts=[("2023-01-01", 0.04)],
        start_date="2024-01-01",
        end_date="2024-12-31",
    )
    assert len(cps) == 1
    fin = cps[0]["financials"]
    assert fin["ttm_gross_profit"] == pytest.approx(600.0)
    assert fin["accounts_receivable"] == pytest.approx(120.0)
    assert fin["inventories"] == pytest.approx(80.0)
    assert fin["prepayments"] is None
    assert fin["other_receivables"] is None
    assert fin["fixed_assets"] == pytest.approx(300.0)
    assert fin["contract_liabilities"] == pytest.approx(50.0)
    fy0 = cps[0]["fy_history"][0]
    assert fy0["gross_profit"] == pytest.approx(600.0)
    assert fy0["accounts_receivable"] == pytest.approx(120.0)
    assert fy0["inventories"] == pytest.approx(80.0)
    assert fy0["fixed_assets"] == pytest.approx(300.0)


def test_xbrl_extracts_sbc_and_leaves_missing_as_none():
    payload_with_sbc = {
        "facts": {
            "us-gaap": {
                "Revenues": {"units": {"USD": [
                    {"form": "10-K", "start": "2023-01-01", "end": "2023-12-31", "filed": "2024-02-15", "fp": "FY", "val": 100e8},
                ]}},
                "NetIncomeLoss": {"units": {"USD": [
                    {"form": "10-K", "start": "2023-01-01", "end": "2023-12-31", "filed": "2024-02-15", "fp": "FY", "val": 20e8},
                ]}},
                "NetCashProvidedByUsedInOperatingActivities": {"units": {"USD": [
                    {"form": "10-K", "start": "2023-01-01", "end": "2023-12-31", "filed": "2024-02-15", "fp": "FY", "val": 30e8},
                ]}},
                "PaymentsToAcquirePropertyPlantAndEquipment": {"units": {"USD": [
                    {"form": "10-K", "start": "2023-01-01", "end": "2023-12-31", "filed": "2024-02-15", "fp": "FY", "val": 5e8},
                ]}},
                "ShareBasedCompensation": {"units": {"USD": [
                    {"form": "10-K", "start": "2023-01-01", "end": "2023-12-31", "filed": "2024-02-15", "fp": "FY", "val": 10e8},
                ]}},
            }
        }
    }
    cps = extract_us_pit_checkpoints(
        CompanyFactsIndex.from_payload(payload_with_sbc),
        us10y_pts=[("2023-01-01", 0.04)],
        start_date="2024-01-01",
        end_date="2024-12-31",
    )
    assert len(cps) == 1
    assert cps[0]["financials"]["ttm_fcf"] == pytest.approx(25.0)
    assert cps[0]["financials"]["ttm_sbc"] == pytest.approx(10.0)
    assert cps[0]["fy_history"][0]["fcf"] == pytest.approx(25.0)
    assert cps[0]["fy_history"][0]["sbc"] == pytest.approx(10.0)

    payload_no_sbc = {
        "facts": {
            "us-gaap": {
                "Revenues": {"units": {"USD": [
                    {"form": "10-K", "start": "2023-01-01", "end": "2023-12-31", "filed": "2024-02-15", "fp": "FY", "val": 100e8},
                ]}},
                "NetIncomeLoss": {"units": {"USD": [
                    {"form": "10-K", "start": "2023-01-01", "end": "2023-12-31", "filed": "2024-02-15", "fp": "FY", "val": 20e8},
                ]}},
            }
        }
    }
    cps_none = extract_us_pit_checkpoints(
        CompanyFactsIndex.from_payload(payload_no_sbc),
        us10y_pts=[("2023-01-01", 0.04)],
        start_date="2024-01-01",
        end_date="2024-12-31",
    )
    assert cps_none[0]["financials"]["ttm_sbc"] is None
    assert cps_none[0]["fy_history"][0]["sbc"] is None


def test_ttm_op_reported_flag_distinguishes_unreported_operating_income_from_zero():
    payload_missing_op = {
        "facts": {
            "us-gaap": {
                "Revenues": {"units": {"USD": [
                    {"form": "10-K", "start": "2023-01-01", "end": "2023-12-31", "filed": "2024-02-15", "fp": "FY", "val": 100e8},
                ]}},
                "NetIncomeLoss": {"units": {"USD": [
                    {"form": "10-K", "start": "2023-01-01", "end": "2023-12-31", "filed": "2024-02-15", "fp": "FY", "val": 20e8},
                ]}},
            }
        }
    }
    cps_miss = extract_us_pit_checkpoints(
        CompanyFactsIndex.from_payload(payload_missing_op),
        us10y_pts=[("2023-01-01", 0.04)],
        start_date="2024-01-01",
        end_date="2024-12-31",
    )
    assert cps_miss[-1]["financials"]["ttm_op_reported"] is False

    payload_with_op = {
        "facts": {
            "us-gaap": {
                "Revenues": {"units": {"USD": [
                    {"form": "10-K", "start": "2023-01-01", "end": "2023-12-31", "filed": "2024-02-15", "fp": "FY", "val": 100e8},
                ]}},
                "OperatingIncomeLoss": {"units": {"USD": [
                    {"form": "10-K", "start": "2023-01-01", "end": "2023-12-31", "filed": "2024-02-15", "fp": "FY", "val": 25e8},
                ]}},
                "NetIncomeLoss": {"units": {"USD": [
                    {"form": "10-K", "start": "2023-01-01", "end": "2023-12-31", "filed": "2024-02-15", "fp": "FY", "val": 20e8},
                ]}},
            }
        }
    }
    cps_ok = extract_us_pit_checkpoints(
        CompanyFactsIndex.from_payload(payload_with_op),
        us10y_pts=[("2023-01-01", 0.04)],
        start_date="2024-01-01",
        end_date="2024-12-31",
    )
    assert cps_ok[-1]["financials"]["ttm_op_reported"] is True
    assert cps_ok[-1]["financials"]["ttm_operating_profit"] == pytest.approx(25.0)
