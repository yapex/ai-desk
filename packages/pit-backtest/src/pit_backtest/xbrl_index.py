"""Single-pass SEC EDGAR XBRL CompanyFacts indexer for fast PIT checkpoint extraction."""
from __future__ import annotations

import bisect
from dataclasses import dataclass
from typing import Any, Optional
import xml.etree.ElementTree as ET

from pit_backtest.dates import iso_to_i32, iso_to_ord

YI = 1e8

_ANNUAL_FORMS = frozenset({"10-K", "10-K/A", "20-F", "20-F/A"})
_QUARTERLY_FORMS = frozenset({"10-Q", "10-Q/A"})
_ALLOWED_FORMS = _ANNUAL_FORMS | _QUARTERLY_FORMS
_SCAN_FORMS = frozenset({"10-K", "10-Q"})

_FILING_SCAN_TAGS: tuple[tuple[str, str], ...] = (
    ("us-gaap", "NetIncomeLoss"),
    ("us-gaap", "ProfitLoss"),
    ("us-gaap", "Revenues"),
    ("us-gaap", "RevenueFromContractWithCustomerExcludingAssessedTax"),
    ("us-gaap", "SalesRevenueNet"),
    ("us-gaap", "SalesRevenueGoodsNet"),
)

# Tag candidate priority tables (exact parity with SEC XBRL GAAP/IFRS hierarchy)
FieldSpec = tuple[str, str, tuple[tuple[str, str], ...]]

INCOME_SPECS: tuple[FieldSpec, ...] = (
    ("Revenue", "currency", (
        ("us-gaap", "RevenueFromContractWithCustomerExcludingAssessedTax"),
        ("us-gaap", "Revenues"),
        ("us-gaap", "SalesRevenueNet"),
        ("us-gaap", "SalesRevenueGoodsNet"),
        ("us-gaap", "RevenueFromContractWithCustomerIncludingAssessedTax"),
        ("us-gaap", "SalesRevenueServicesNet"),
        ("ifrs-full", "Revenue"),
        ("ifrs-full", "RevenueFromContractsWithCustomers"),
    )),
    ("_ServicesRevenue", "currency", (("us-gaap", "SalesRevenueServicesNet"),)),
    ("OperatingIncome", "currency", (
        ("us-gaap", "OperatingIncomeLoss"),
        ("ifrs-full", "ProfitLossFromOperatingActivities"),
    )),
    ("GrossProfit", "currency", (
        ("us-gaap", "GrossProfit"),
        ("ifrs-full", "GrossProfit"),
    )),
    ("CostOfRevenue", "currency", (
        ("us-gaap", "CostOfGoodsAndServicesSold"),
        ("us-gaap", "CostOfRevenue"),
        ("us-gaap", "CostOfGoodsSold"),
        ("ifrs-full", "CostOfSales"),
    )),
    ("NetIncome", "currency", (
        ("us-gaap", "NetIncomeLoss"),
        ("us-gaap", "ProfitLoss"),
        ("us-gaap", "NetIncomeLossAvailableToCommonStockholdersBasic"),
        ("ifrs-full", "ProfitLossAttributableToOwnersOfParent"),
        ("ifrs-full", "ProfitLoss"),
    )),
    ("InterestExpense", "currency", (
        ("us-gaap", "InterestExpense"),
        ("us-gaap", "InterestExpenseDebt"),
        ("us-gaap", "InterestAndDebtExpense"),
        ("us-gaap", "InterestExpenseNonoperating"),
        ("us-gaap", "InterestExpenseBorrowings"),
        ("us-gaap", "InterestExpenseOther"),
        ("ifrs-full", "FinanceCosts"),
    )),
    ("_IncomeSBC", "currency", (
        ("us-gaap", "AllocatedShareBasedCompensationExpense"),
        ("us-gaap", "ShareBasedCompensation"),
    )),
    ("WeightedAverageSharesBasic", "shares", (
        ("us-gaap", "WeightedAverageNumberOfSharesOutstandingBasic"),
        ("ifrs-full", "WeightedAverageShares"),
    )),
    ("WeightedAverageSharesDiluted", "shares", (
        ("us-gaap", "WeightedAverageNumberOfDilutedSharesOutstanding"),
        ("ifrs-full", "AdjustedWeightedAverageShares"),
    )),
    ("EarningsPerShareBasic", "per_share", (
        ("us-gaap", "EarningsPerShareBasic"),
        ("ifrs-full", "BasicEarningsLossPerShare"),
    )),
    ("EarningsPerShareDiluted", "per_share", (
        ("us-gaap", "EarningsPerShareDiluted"),
        ("ifrs-full", "DilutedEarningsLossPerShare"),
    )),
)

BALANCE_SPECS: tuple[FieldSpec, ...] = (
    ("TotalAssets", "currency", (("us-gaap", "Assets"), ("ifrs-full", "Assets"))),
    ("TotalCurrentAssets", "currency", (("us-gaap", "AssetsCurrent"), ("ifrs-full", "CurrentAssets"))),
    ("TotalLiability", "currency", (("us-gaap", "Liabilities"), ("ifrs-full", "Liabilities"))),
    ("TotalCurrentLiabilities", "currency", (("us-gaap", "LiabilitiesCurrent"), ("ifrs-full", "CurrentLiabilities"))),
    ("TotalShareholderEquity", "currency", (
        ("us-gaap", "StockholdersEquity"),
        ("us-gaap", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"),
        ("ifrs-full", "EquityAttributableToOwnersOfParent"),
        ("ifrs-full", "Equity"),
    )),
    ("CashEquivalents", "currency", (
        ("us-gaap", "CashAndCashEquivalentsAtCarryingValue"),
        ("us-gaap", "CashCashEquivalentsAndShortTermInvestments"),
        ("us-gaap", "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"),
        ("ifrs-full", "CashAndCashEquivalents"),
    )),
    ("ShortTermInvestments", "currency", (
        ("us-gaap", "ShortTermInvestments"),
        ("us-gaap", "MarketableSecuritiesCurrent"),
        ("us-gaap", "AvailableForSaleSecuritiesDebtSecuritiesCurrent"),
        ("us-gaap", "AvailableForSaleSecuritiesCurrent"),
        ("ifrs-full", "CurrentFinancialAssets"),
    )),
    ("LongTermMarketableSecurities", "currency", (
        ("us-gaap", "MarketableSecuritiesNoncurrent"),
        ("us-gaap", "AvailableForSaleSecuritiesDebtSecuritiesNoncurrent"),
        ("us-gaap", "AvailableForSaleSecuritiesNoncurrent"),
    )),
    ("LongTermDebt", "currency", (
        ("us-gaap", "LongTermDebtNoncurrent"),
        ("us-gaap", "LongTermDebt"),
        ("us-gaap", "LongTermDebtAndCapitalLeaseObligations"),
        ("ifrs-full", "NoncurrentBorrowings"),
        ("ifrs-full", "Borrowings"),
    )),
    ("ShortTermDebt", "currency", (
        ("us-gaap", "ShortTermBorrowings"),
        ("us-gaap", "DebtCurrent"),
        ("us-gaap", "LongTermDebtCurrent"),
        ("us-gaap", "CommercialPaper"),
        ("ifrs-full", "CurrentBorrowings"),
    )),
    ("CommercialPaper", "currency", (("us-gaap", "CommercialPaper"),)),
    ("LongTermBankLoans", "currency", (("us-gaap", "LongTermLoansFromBank"),)),
    ("SeniorLongTermNotes", "currency", (("us-gaap", "SeniorLongTermNotes"),)),
    ("SeniorNotesCurrent", "currency", (("us-gaap", "SeniorNotesCurrent"),)),
    ("Goodwill", "currency", (("us-gaap", "Goodwill"), ("ifrs-full", "Goodwill"))),
    ("AccountsReceivable", "currency", (
        ("us-gaap", "AccountsReceivableNetCurrent"),
        ("us-gaap", "ReceivablesNetCurrent"),
        ("ifrs-full", "TradeAndOtherReceivablesCurrent"),
    )),
    ("Inventories", "currency", (
        ("us-gaap", "InventoryNet"),
        ("ifrs-full", "Inventories"),
    )),
    ("Prepayments", "currency", (
        ("us-gaap", "PrepaidExpenseAndOtherAssetsCurrent"),
        ("us-gaap", "PrepaidExpenseCurrent"),
    )),
    ("FixedAssets", "currency", (
        ("us-gaap", "PropertyPlantAndEquipmentNet"),
        ("ifrs-full", "PropertyPlantAndEquipment"),
    )),
    ("ContractLiabilities", "currency", (
        ("us-gaap", "ContractWithCustomerLiabilityCurrent"),
        ("us-gaap", "DeferredRevenueCurrent"),
    )),
    ("CommonSharesOutstanding", "shares", (
        ("us-gaap", "CommonStockSharesOutstanding"),
        ("dei", "EntityCommonStockSharesOutstanding"),
        ("ifrs-full", "NumberOfSharesIssued"),
    )),
)

CASHFLOW_SPECS: tuple[FieldSpec, ...] = (
    ("NetOperateCashFlow", "currency", (
        ("us-gaap", "NetCashProvidedByUsedInOperatingActivities"),
        ("us-gaap", "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"),
        ("ifrs-full", "CashFlowsFromUsedInOperatingActivities"),
    )),
    ("CapEx", "currency", (
        ("us-gaap", "PaymentsToAcquirePropertyPlantAndEquipment"),
        ("us-gaap", "CapitalExpendituresIncurredButNotYetPaid"),
        ("us-gaap", "PaymentsToAcquireProductiveAssets"),
        ("us-gaap", "PaymentsToAcquireOtherPropertyPlantAndEquipment"),
        ("ifrs-full", "PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities"),
    )),
    ("DividendsPaid", "currency", (
        ("us-gaap", "PaymentsOfDividendsCommonStock"),
        ("us-gaap", "PaymentsOfDividends"),
        ("us-gaap", "PaymentsOfOrdinaryDividends"),
        ("ifrs-full", "DividendsPaidClassifiedAsFinancingActivities"),
    )),
    ("ShareRepurchase", "currency", (
        ("us-gaap", "PaymentsForRepurchaseOfCommonStock"),
        ("us-gaap", "PaymentsForRepurchaseOfEquity"),
        ("ifrs-full", "PurchaseOfTreasuryShares"),
    )),
    ("ShareBasedCompensation", "currency", (
        ("us-gaap", "ShareBasedCompensation"),
        ("us-gaap", "AllocatedShareBasedCompensationExpense"),
        ("ifrs-full", "AdjustmentsForSharebasedPayments"),
        ("ifrs-full", "ExpenseFromSharebasedPaymentTransactions"),
    )),
)

INTANG_TAGS: tuple[tuple[str, str], ...] = (
    ("us-gaap", "IntangibleAssetsNetExcludingGoodwill"),
    ("us-gaap", "FiniteLivedIntangibleAssetsNet"),
    ("ifrs-full", "IntangibleAssetsOtherThanGoodwill"),
)


@dataclass(frozen=True)
class FactRecord:
    filed_i32: int
    filed_str: str
    end_i32: int
    end_str: str
    end_ord: int
    period_type: str  # "FY" | "Q"
    days: int         # -1 for instant
    amend_rank: int   # 1 for /A else 0
    val: float
    fp: str
    fp_trusted: bool


def _select_unit_items(units: dict[str, Any], unit_kind: str) -> list[dict[str, Any]]:
    if not isinstance(units, dict) or not units:
        return []
    if unit_kind == "shares":
        for k in ("shares", "pure"):
            if isinstance(units.get(k), list):
                return units[k]
        for k, v in units.items():
            if "share" in k.lower() and "/" not in k and isinstance(v, list):
                return v
        return []
    if unit_kind == "per_share":
        for k in ("USD/shares", "USD / shares"):
            if isinstance(units.get(k), list):
                return units[k]
        for k, v in units.items():
            if "/" in k and "share" in k.lower() and isinstance(v, list):
                return v
        return []
    for k in ("USD", "CNY", "HKD", "EUR", "GBP", "JPY"):
        if isinstance(units.get(k), list):
            return units[k]
    for k, v in units.items():
        if len(k) == 3 and k.isalpha() and isinstance(v, list):
            return v
    return []


class CompanyFactsIndex:
    """One-pass pre-indexed SEC companyfacts allowing O(log N) PIT queries."""

    def __init__(
        self,
        facts: dict[str, Any],
        inc_recs: dict[tuple[str, int, str], list[FactRecord]],
        bal_recs: dict[tuple[str, int, str], list[FactRecord]],
        cf_recs: dict[tuple[str, int, str], list[FactRecord]],
        usd_instant_by_tag: dict[tuple[str, str], dict[str, list[tuple[str, float]]]],
        scan_items: list[tuple[str, str]],
    ) -> None:
        self._facts = facts
        self._inc_recs = inc_recs
        self._bal_recs = bal_recs
        self._cf_recs = cf_recs
        self._usd_instant_by_tag = usd_instant_by_tag
        self._scan_items = scan_items

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> "CompanyFactsIndex":
        facts = payload.get("facts") or {}

        def _index_specs(specs: tuple[FieldSpec, ...], is_instant: bool) -> dict[tuple[str, int, str], list[FactRecord]]:
            out: dict[tuple[str, int, str], list[FactRecord]] = {}
            for field_name, unit_kind, tag_cands in specs:
                for prio_idx, (tax, tag) in enumerate(tag_cands):
                    cobj = (facts.get(tax) or {}).get(tag)
                    if not isinstance(cobj, dict):
                        continue
                    items = _select_unit_items(cobj.get("units") or {}, unit_kind)
                    recs: list[FactRecord] = []
                    fp_trusted = tax == "dei"
                    for it in items:
                        if not isinstance(it, dict):
                            continue
                        val = it.get("val")
                        if not isinstance(val, (int, float)) or isinstance(val, bool):
                            continue
                        form = str(it.get("form") or "").upper()
                        if form not in _ALLOWED_FORMS:
                            continue
                        end_s = str(it.get("end") or "")[:10]
                        filed_s = str(it.get("filed") or "")[:10]
                        if len(end_s) != 10 or len(filed_s) != 10 or end_s > filed_s:
                            continue
                        end_ord = iso_to_ord(end_s)
                        end_i32 = iso_to_i32(end_s)
                        filed_i32 = iso_to_i32(filed_s)
                        if is_instant:
                            pt = "FY" if form in _ANNUAL_FORMS else "Q"
                            days = -1
                        else:
                            start_s = str(it.get("start") or "")[:10]
                            if len(start_s) != 10:
                                continue
                            days = end_ord - iso_to_ord(start_s)
                            if form in _ANNUAL_FORMS and 300 <= days <= 400:
                                pt = "FY"
                            elif form in _QUARTERLY_FORMS and 60 <= days <= 300:
                                pt = "Q"
                            else:
                                continue
                        fp = "FY" if pt == "FY" else str(it.get("fp") or "Q")
                        amend_rank = 1 if form.endswith("/A") else 0
                        recs.append(FactRecord(filed_i32, filed_s, end_i32, end_s, end_ord, pt, days, amend_rank, float(val), fp, fp_trusted))
                    if recs:
                        recs.sort(key=lambda r: r.filed_i32)
                        out[(field_name, prio_idx, tag)] = recs
            return out

        inc_recs = _index_specs(INCOME_SPECS, is_instant=False)
        bal_recs = _index_specs(BALANCE_SPECS, is_instant=True)
        cf_recs = _index_specs(CASHFLOW_SPECS, is_instant=False)

        # Pre-index instant USD tags needed by pick_winning_tag_value
        needed_instant_tags: set[tuple[str, str]] = set(INTANG_TAGS)
        for _fn, _uk, tcs in BALANCE_SPECS:
            if _fn in ("CashEquivalents", "ShortTermInvestments", "LongTermMarketableSecurities", "TotalShareholderEquity", "Goodwill"):
                needed_instant_tags.update(tcs)
        usd_instant_by_tag: dict[tuple[str, str], dict[str, list[tuple[str, float]]]] = {}
        for tax, tag in needed_instant_tags:
            cobj = (facts.get(tax) or {}).get(tag)
            if not isinstance(cobj, dict):
                continue
            items = (cobj.get("units") or {}).get("USD")
            if not isinstance(items, list):
                continue
            by_end: dict[str, list[tuple[str, float]]] = {}
            for it in items:
                if not isinstance(it, dict):
                    continue
                if it.get("start") or it.get("val") is None:
                    continue
                form = str(it.get("form") or "").upper()
                if form not in _ALLOWED_FORMS:
                    continue
                end_s = str(it.get("end") or "")[:10]
                filed_s = str(it.get("filed") or "")[:10]
                if len(end_s) == 10 and len(filed_s) == 10 and end_s <= filed_s:
                    by_end.setdefault(end_s, []).append((filed_s, float(it["val"])))
            for lst in by_end.values():
                lst.sort(key=lambda x: x[0])
            usd_instant_by_tag[(tax, tag)] = by_end

        scan_items: list[tuple[str, str]] = []
        for tax, tag in _FILING_SCAN_TAGS:
            cobj = (facts.get(tax) or {}).get(tag)
            if not isinstance(cobj, dict):
                continue
            for it in (cobj.get("units") or {}).get("USD") or []:
                if not isinstance(it, dict):
                    continue
                form = str(it.get("form") or "").upper()
                if form not in _SCAN_FORMS:
                    continue
                pe = str(it.get("end") or "")[:10]
                fl = str(it.get("filed") or "")[:10]
                if len(pe) == 10 and len(fl) == 10 and pe <= fl:
                    scan_items.append((pe, fl))

        return cls(facts, inc_recs, bal_recs, cf_recs, usd_instant_by_tag, scan_items)

    def discover_filing_dates(self, start_date: str, end_date: str) -> list[tuple[str, str]]:
        min_period_end = f"{max(1990, int(str(start_date)[:4]) - 1):04d}-01-01"
        end_to_filed: dict[str, str] = {}
        for p_end, filed in self._scan_items:
            if p_end < min_period_end or filed < start_date or filed > end_date:
                continue
            prev = end_to_filed.get(p_end)
            if prev is None or filed < prev:
                end_to_filed[p_end] = filed
        raw = sorted(end_to_filed.items(), key=lambda x: (x[1], x[0]))
        dedup: list[tuple[str, str]] = []
        for pe, fl in raw:
            if dedup:
                if (iso_to_ord(fl) - iso_to_ord(dedup[-1][1])) < 20 or abs(iso_to_ord(pe) - iso_to_ord(dedup[-1][0])) < 45:
                    if pe > dedup[-1][0]:
                        dedup[-1] = (pe, fl)
                    continue
            dedup.append((pe, fl))
        return dedup

    def pick_usd_instant(
        self,
        tag_candidates: tuple[tuple[str, str], ...],
        end_date: str,
        as_of: str,
    ) -> tuple[Optional[float], Optional[str], Optional[str]]:
        if not end_date or end_date > as_of:
            return None, None, None
        for tax, tag in tag_candidates:
            by_end = self._usd_instant_by_tag.get((tax, tag))
            if not by_end:
                continue
            lst = by_end.get(end_date)
            if not lst:
                continue
            # lst is sorted ascending by filed_str
            best_v: Optional[float] = None
            best_f: Optional[str] = None
            for fl, v in lst:
                if fl > as_of:
                    break
                best_f, best_v = fl, v
            if best_v is not None:
                return best_v, tag, best_f
        return None, None, None

    def _build_table_as_of(
        self,
        recs_map: dict[tuple[str, int, str], list[FactRecord]],
        cutoff_i32: int,
        *,
        is_instant: bool,
    ) -> list[dict[str, Any]]:
        # Pass 1: determine longest duration per (end_i32, pt, field_name) so 3M-only sub-fields are not dropped by 9M Revenue
        longest: dict[tuple[int, str, str], int] = {}
        eligible: list[tuple[str, int, str, FactRecord]] = []
        for (fn, prio_idx, tag), recs in recs_map.items():
            for r in recs:
                if r.filed_i32 > cutoff_i32:
                    break
                if r.end_i32 > cutoff_i32:
                    continue
                eligible.append((fn, prio_idx, tag, r))
                if not is_instant:
                    rk_f = (r.end_i32, r.period_type, fn)
                    if r.days > longest.get(rk_f, 0):
                        longest[rk_f] = r.days

        rows_by_key: dict[tuple[int, str], dict[str, Any]] = {}
        best_meta: dict[tuple[int, str, str], tuple[int, int, int]] = {}
        win_tag: dict[tuple[int, str, str], str] = {}
        rev_cands: dict[tuple[int, str], dict[int, tuple[int, int, float]]] = {}

        for fn, prio_idx, tag, r in eligible:
            rk = (r.end_i32, r.period_type)
            if (not is_instant) and r.days < longest.get((r.end_i32, r.period_type, fn), 0):
                continue
            if (not is_instant) and fn == "Revenue" and prio_idx <= 4 and r.val > 0.0:
                rc_map = rev_cands.setdefault(rk, {})
                prev_rc = rc_map.get(prio_idx)
                if prev_rc is None or (r.filed_i32, r.amend_rank) > (prev_rc[0], prev_rc[1]):
                    rc_map[prio_idx] = (r.filed_i32, r.amend_rank, r.val)
            ck = (r.end_i32, r.period_type, fn)
            prev = best_meta.get(ck)
            if prev is not None:
                if prio_idx > prev[0]:
                    continue
                if prio_idx == prev[0] and (r.filed_i32, r.amend_rank) <= (prev[1], prev[2]):
                    continue
            best_meta[ck] = (prio_idx, r.filed_i32, r.amend_rank)
            win_tag[ck] = tag
            row = rows_by_key.get(rk)
            if row is None:
                row = {
                    "_date": r.end_str,
                    "_end_i32": r.end_i32,
                    "_end_ord": r.end_ord,
                    "filed": r.filed_str,
                    "_filed_i32": r.filed_i32,
                    "fp": r.fp,
                    "_field_days": {},
                }
                rows_by_key[rk] = row
            elif r.filed_i32 >= row["_filed_i32"]:
                row["filed"] = r.filed_str
                row["_filed_i32"] = r.filed_i32
            row[fn] = r.val
            if not is_instant:
                row["_field_days"][fn] = r.days

        if not is_instant:
            # Disambiguate sub-item footnote tags mapped to Revenues vs full consolidated SalesRevenueNet
            for rk, rc_map in rev_cands.items():
                row = rows_by_key.get(rk)
                if row is None:
                    continue
                top_v = float(row.get("Revenue") or 0.0)
                if top_v <= 0.0 or len(rc_map) < 2:
                    continue
                max_v = max(v for _fl, _ar, v in rc_map.values())
                if max_v > 1.25 * top_v:
                    row["Revenue"] = max_v

        if is_instant:
            # If both FY and Q exist on exact same end date with substantive fields, drop Q
            fy_dates = {
                end_i32
                for (end_i32, pt), row in rows_by_key.items()
                if pt == "FY" and any(k not in ("_date", "_end_i32", "_end_ord", "filed", "_filed_i32", "fp", "CommonSharesOutstanding") for k in row)
            }
            rows_by_key = {k: v for k, v in rows_by_key.items() if not (k[1] == "Q" and k[0] in fy_dates)}
            for rk, row in rows_by_key.items():
                lt = row.get("LongTermDebt")
                if lt is None and (row.get("LongTermBankLoans") is not None or row.get("SeniorLongTermNotes") is not None):
                    lt = float(row.get("LongTermBankLoans") or 0.0) + float(row.get("SeniorLongTermNotes") or 0.0)
                    row["LongTermDebt"] = lt
                st = row.get("ShortTermDebt")
                cp = row.get("CommercialPaper")
                st_t = win_tag.get((rk[0], rk[1], "ShortTermDebt"), "")
                if cp is not None and st_t == "LongTermDebtCurrent":
                    st = float(st or 0.0) + float(cp)
                    row["ShortTermDebt"] = st
                if row.get("SeniorNotesCurrent") is not None and st_t != "DebtCurrent":
                    st = float(st or 0.0) + float(row["SeniorNotesCurrent"])
                    row["ShortTermDebt"] = st
                if lt is not None or st is not None:
                    row["TotalDebt"] = float(lt or 0.0) + float(st or 0.0)

        return sorted(rows_by_key.values(), key=lambda r: (r["_end_i32"], 1 if r["fp"] == "FY" else 0), reverse=True)


def _extract_ttm_flow(
    rows: list[dict[str, Any]],
    field: str,
    cutoff_ord: int,
    *,
    max_lag_days: int = 200,
    strict_latest: bool = False,
) -> tuple[Optional[float], Optional[str]]:
    if not rows:
        return None, None
    latest_date = rows[0]["_date"]
    usable = [r for r in rows if isinstance(r.get(field), (int, float))]
    if not usable:
        return None, None
    cur = usable[0]
    if strict_latest and cur["_date"] != latest_date:
        return None, None
    lag = cutoff_ord - cur["_end_ord"]
    if lag < 0 or lag > max_lag_days:
        return None, None
    if cur["fp"] == "FY":
        return float(cur[field]), cur["filed"]
    prev_fy = next((r for r in usable if r["fp"] == "FY" and r["_end_i32"] < cur["_end_i32"]), None)
    if prev_fy is None:
        return None, None
    if (cur["_end_ord"] - prev_fy["_end_ord"]) > 420:
        return None, None
    cur_days = int((cur.get("_field_days") or {}).get(field, -1))
    prev_q = None
    for r in usable:
        if r["fp"] == "FY" or r["_end_i32"] >= prev_fy["_end_i32"]:
            continue
        pq_days = int((r.get("_field_days") or {}).get(field, -1))
        if cur_days > 0 and pq_days > 0 and abs(cur_days - pq_days) > 25:
            continue
        if abs((cur["_end_ord"] - r["_end_ord"]) - 365) <= 20:
            prev_q = r
            break
    if prev_q is not None:
        val = float(prev_fy[field]) + float(cur[field]) - float(prev_q[field])
        latest_fl = max(str(x or "") for x in (cur["filed"], prev_fy["filed"], prev_q["filed"]))
        return val, latest_fl
    return float(prev_fy[field]), prev_fy["filed"]


def _select_fresh_shares(bal_rows: list[dict[str, Any]], inc_rows: list[dict[str, Any]], cutoff_ord: int, max_days: int = 200) -> tuple[float, str, str]:
    for r in bal_rows:
        v = r.get("CommonSharesOutstanding")
        if isinstance(v, (int, float)) and v > 0 and 0 <= (cutoff_ord - r["_end_ord"]) <= max_days:
            return float(v), r["filed"], f"CommonSharesOutstanding@{r['_date']}"
    for r in inc_rows:
        v = r.get("WeightedAverageSharesDiluted")
        if isinstance(v, (int, float)) and v > 0 and 0 <= (cutoff_ord - r["_end_ord"]) <= max_days:
            return float(v), r["filed"], f"WeightedAverageSharesDiluted@{r['_date']}"
    for r in inc_rows:
        v = r.get("WeightedAverageSharesBasic")
        if isinstance(v, (int, float)) and v > 0 and 0 <= (cutoff_ord - r["_end_ord"]) <= max_days:
            return float(v), r["filed"], f"WeightedAverageSharesBasic@{r['_date']}"
    for r in inc_rows:
        ni = r.get("NetIncome")
        eps = r.get("EarningsPerShareDiluted")
        if (
            isinstance(ni, (int, float))
            and isinstance(eps, (int, float))
            and ni > 0.0
            and eps > 0.01
            and 0 <= (cutoff_ord - r["_end_ord"]) <= max_days
        ):
            return float(ni) / float(eps), r["filed"], f"NI_div_EPSDiluted@{r['_date']}"
    return 0.0, "", "missing"


def parse_edgar_instance_multiclass_shares(
    xml_text: str,
    *,
    filed_date: str,
    form: str = "10-K",
    prefer_class_substring: str = "CommonClassAMember",
) -> list[dict[str, Any]]:
    """Extract PIT equivalent diluted common shares from SEC XBRL instance XML for multi-class filers.

    Handles both ASC 260 as-converted convertible classes (e.g. Class A diluted shares already
    reflecting Class B/C conversion, validated via WAD_primary * EPS_primary ≈ NetIncome) and
    non-converting multi-class stocks (derived via consolidated NetIncome / EPS_primary).
    """
    root = ET.fromstring(xml_text)
    contexts: dict[str, dict[str, Any]] = {}
    for el in root.iter():
        if el.tag.split("}")[-1] != "context":
            continue
        cid = el.attrib.get("id")
        if not cid:
            continue
        start_s = ""
        end_s = ""
        class_member: Optional[str] = None
        other_dim = False
        for ch in el.iter():
            ln = ch.tag.split("}")[-1]
            if ln == "startDate" and ch.text:
                start_s = ch.text.strip()[:10]
            elif ln == "endDate" and ch.text:
                end_s = ch.text.strip()[:10]
            elif ln in ("explicitMember", "typedMember"):
                dim = str(ch.attrib.get("dimension") or "")
                if dim.split(":")[-1] == "StatementClassOfStockAxis" and ch.text:
                    class_member = ch.text.strip()
                else:
                    other_dim = True
        if not start_s or not end_s or len(start_s) != 10 or len(end_s) != 10 or other_dim:
            continue
        days = iso_to_ord(end_s) - iso_to_ord(start_s)
        if not (60 <= days <= 400):
            continue
        contexts[cid] = {
            "start": start_s,
            "end": end_s,
            "days": days,
            "class_member": class_member,
        }

    ni_tags = ("NetIncomeLoss", "ProfitLoss", "NetIncomeLossAvailableToCommonStockholdersBasic")
    wad_tags = ("WeightedAverageNumberOfDilutedSharesOutstanding", "WeightedAverageNumberOfSharesOutstandingBasic")
    eps_tags = ("EarningsPerShareDiluted", "EarningsPerShareBasic")

    cons_ni: dict[tuple[str, str], tuple[int, float]] = {}
    cls_wad: dict[tuple[str, str, str], tuple[int, float]] = {}
    cls_eps: dict[tuple[str, str, str], tuple[int, float]] = {}

    for el in root.iter():
        cid = el.attrib.get("contextRef")
        if not cid or cid not in contexts:
            continue
        txt = (el.text or "").strip()
        if not txt:
            continue
        try:
            val = float(txt)
        except ValueError:
            continue
        ln = el.tag.split("}")[-1]
        ctx = contexts[cid]
        se = (ctx["start"], ctx["end"])
        cm = ctx["class_member"]
        if cm is None:
            if ln in ni_tags:
                prio = ni_tags.index(ln)
                prev = cons_ni.get(se)
                if prev is None or prio < prev[0]:
                    cons_ni[se] = (prio, val)
        else:
            key = (se[0], se[1], cm)
            if ln in wad_tags and val > 0.0:
                prio = wad_tags.index(ln)
                prev = cls_wad.get(key)
                if prev is None or prio < prev[0]:
                    cls_wad[key] = (prio, val)
            elif ln in eps_tags and val > 0.0:
                prio = eps_tags.index(ln)
                prev = cls_eps.get(key)
                if prev is None or prio < prev[0]:
                    cls_eps[key] = (prio, val)

    by_se: dict[tuple[str, str], list[str]] = {}
    for s_d, e_d, cm in cls_wad:
        by_se.setdefault((s_d, e_d), []).append(cm)

    def _pick_primary(members: list[str], se: tuple[str, str]) -> str:
        if prefer_class_substring:
            for m in members:
                if prefer_class_substring in m:
                    return m
        for m in members:
            if "CommonClassAMember" in m:
                return m
        return max(members, key=lambda m: cls_wad[(se[0], se[1], m)][1])

    out: list[dict[str, Any]] = []
    form_u = form.upper()
    fl_clean = str(filed_date)[:10]
    for se, members in sorted(by_se.items()):
        if se[1] > fl_clean:
            continue
        days = iso_to_ord(se[1]) - iso_to_ord(se[0])
        prim = _pick_primary(members, se)
        wad_p = cls_wad[(se[0], se[1], prim)][1]
        ni_rec = cons_ni.get(se)
        eps_rec = cls_eps.get((se[0], se[1], prim))
        chosen = wad_p
        if ni_rec is not None and ni_rec[1] > 0.0 and eps_rec is not None and eps_rec[1] > 0.01:
            ni_v = ni_rec[1]
            eps_v = eps_rec[1]
            implied_ni = wad_p * eps_v
            if abs(implied_ni - ni_v) / ni_v <= 0.15:
                chosen = wad_p
            elif implied_ni < 0.85 * ni_v:
                sh_eq = ni_v / eps_v
                sum_all = sum(cls_wad[(se[0], se[1], m)][1] for m in members)
                if len(members) <= 1 or (0.50 * sum_all <= sh_eq <= 1.50 * sum_all):
                    chosen = sh_eq
        fp = "FY" if (form_u in _ANNUAL_FORMS and 300 <= days <= 400) else "Q"
        out.append({
            "form": form_u,
            "start": se[0],
            "end": se[1],
            "filed": fl_clean,
            "fp": fp,
            "val": round(chosen, 2),
        })
    return out


def inject_multiclass_shares_into_payload(
    payload: dict[str, Any],
    share_items: list[dict[str, Any]],
) -> dict[str, Any]:
    """Return a shallow-cloned companyfacts payload with multi-class WADil items injected cleanly."""
    if not share_items:
        return payload
    new_payload = dict(payload)
    facts = dict(payload.get("facts") or {})
    ug = dict(facts.get("us-gaap") or {})
    tag = "WeightedAverageNumberOfDilutedSharesOutstanding"
    tag_obj = dict(ug.get(tag) or {})
    units = dict(tag_obj.get("units") or {})
    existing = list(units.get("shares") or [])
    seen = {
        (str(it.get("start") or "")[:10], str(it.get("end") or "")[:10], str(it.get("filed") or "")[:10], str(it.get("form") or "").upper())
        for it in existing
        if isinstance(it, dict)
    }
    for it in share_items:
        key = (str(it.get("start") or "")[:10], str(it.get("end") or "")[:10], str(it.get("filed") or "")[:10], str(it.get("form") or "").upper())
        if key not in seen:
            existing.append(dict(it))
            seen.add(key)
    units["shares"] = existing
    tag_obj["units"] = units
    ug[tag] = tag_obj
    facts["us-gaap"] = ug
    new_payload["facts"] = facts
    return new_payload


def extract_us_pit_checkpoints(
    index: CompanyFactsIndex,
    *,
    us10y_pts: list[tuple[str, float]],
    start_date: str,
    end_date: str,
    splits_by_date: Optional[dict[str, float]] = None,
) -> list[dict[str, Any]]:
    """Extract strictly PIT filing checkpoints from a pre-indexed CompanyFactsIndex."""
    filing_pairs = index.discover_filing_dates(start_date, end_date)
    rf_idx = 0
    rf_cur = us10y_pts[0][1] if us10y_pts else 0.02
    checkpoints: list[dict[str, Any]] = []

    cash_tags = tuple(t for fn, _u, ts in BALANCE_SPECS if fn == "CashEquivalents" for t in ts)
    st_tags = tuple(t for fn, _u, ts in BALANCE_SPECS if fn == "ShortTermInvestments" for t in ts)
    lt_sec_tags = tuple(t for fn, _u, ts in BALANCE_SPECS if fn == "LongTermMarketableSecurities" for t in ts)
    eq_tags = tuple(t for fn, _u, ts in BALANCE_SPECS if fn == "TotalShareholderEquity" for t in ts)
    gw_tags = tuple(t for fn, _u, ts in BALANCE_SPECS if fn == "Goodwill" for t in ts)

    for period_end, filed_date in filing_pairs:
        while rf_idx < len(us10y_pts) and us10y_pts[rf_idx][0] <= filed_date:
            rf_cur = us10y_pts[rf_idx][1]
            rf_idx += 1
        cutoff_i32 = iso_to_i32(filed_date)
        cutoff_ord = iso_to_ord(filed_date)

        inc_rows = index._build_table_as_of(index._inc_recs, cutoff_i32, is_instant=False)
        bal_rows = index._build_table_as_of(index._bal_recs, cutoff_i32, is_instant=True)
        cf_rows = index._build_table_as_of(index._cf_recs, cutoff_i32, is_instant=False)

        cf_fy_map: dict[int, dict[str, Any]] = {}
        for r in cf_rows:
            if r["fp"] == "FY":
                yr = r["_end_i32"] // 10000
                if yr not in cf_fy_map:
                    cf_fy_map[yr] = r
        bal_fy_map: dict[int, dict[str, Any]] = {}
        for r in bal_rows:
            if r.get("TotalAssets") is not None or r.get("CashEquivalents") is not None:
                yr = r["_end_i32"] // 10000
                if yr not in bal_fy_map:
                    bal_fy_map[yr] = r

        fy_map: dict[int, dict[str, Any]] = {}
        for r in inc_rows:
            if r["fp"] != "FY":
                continue
            rev = r.get("Revenue")
            if not isinstance(rev, (int, float)):
                rev = r.get("_ServicesRevenue")
            ni = r.get("NetIncome")
            if not isinstance(rev, (int, float)) or not isinstance(ni, (int, float)):
                continue
            yr = r["_end_i32"] // 10000
            if yr in fy_map:
                continue
            cf_y = cf_fy_map.get(yr) or {}
            b_y = bal_fy_map.get(yr) or {}
            b_end = str(b_y.get("_date") or "")
            op_v = float(r.get("OperatingIncome") or 0.0)
            gp_raw = r.get("GrossProfit")
            if not isinstance(gp_raw, (int, float)):
                cost_raw = r.get("CostOfRevenue")
                if isinstance(cost_raw, (int, float)):
                    gp_raw = float(rev) - float(cost_raw)
                else:
                    gp_raw = None
            ocf_v = cf_y.get("NetOperateCashFlow")
            cap_v = cf_y.get("CapEx")
            eq_y = b_y.get("TotalShareholderEquity")
            if eq_y is None and b_end:
                eq_y, _, _ = index.pick_usd_instant(eq_tags, b_end, filed_date)
            c_y, c_tag_y, _ = index.pick_usd_instant(cash_tags, b_end, filed_date) if b_end else (None, None, None)
            st_y, _, _ = index.pick_usd_instant(st_tags, b_end, filed_date) if b_end else (None, None, None)
            lt_y, _, _ = index.pick_usd_instant(lt_sec_tags, b_end, filed_date) if b_end else (None, None, None)
            cash_incl_y = c_tag_y == "CashCashEquivalentsAndShortTermInvestments"
            broad_c_y = (
                float(c_y if c_y is not None else (b_y.get("CashEquivalents") or 0.0))
                + (0.0 if cash_incl_y else float(st_y if st_y is not None else (b_y.get("ShortTermInvestments") or 0.0)))
                + float(lt_y if lt_y is not None else (b_y.get("LongTermMarketableSecurities") or 0.0))
            )
            debt_y = float(
                b_y.get("TotalDebt")
                if b_y.get("TotalDebt") is not None
                else (float(b_y.get("ShortTermDebt") or 0.0) + float(b_y.get("LongTermDebt") or 0.0))
            )
            entry: dict[str, Any] = {
                "fy": yr,
                "period_end": r["_date"],
                "filed": r["filed"],
                "revenue": round(float(rev) / YI, 4),
                "operating_profit": round(op_v / YI, 4),
                "op_reported": isinstance(r.get("OperatingIncome"), (int, float)),
                "net_income": round(float(ni) / YI, 4),
                "gross_profit": round(float(gp_raw) / YI, 4) if isinstance(gp_raw, (int, float)) else None,
            }
            if isinstance(ocf_v, (int, float)):
                cap_abs = abs(float(cap_v)) if isinstance(cap_v, (int, float)) else 0.0
                entry["ocf"] = round(float(ocf_v) / YI, 4)
                entry["capex"] = round(cap_abs / YI, 4)
                entry["fcf"] = round((float(ocf_v) - cap_abs) / YI, 4)
            sbc_y = cf_y.get("ShareBasedCompensation")
            if not isinstance(sbc_y, (int, float)):
                sbc_y = r.get("_IncomeSBC")
            entry["sbc"] = round(float(sbc_y) / YI, 4) if isinstance(sbc_y, (int, float)) else None
            if b_y:
                entry["equity"] = round(float(eq_y or 0.0) / YI, 4)
                entry["total_debt"] = round(debt_y / YI, 4)
                entry["broad_cash"] = round(broad_c_y / YI, 4)
                ar_y = b_y.get("AccountsReceivable")
                inv_y = b_y.get("Inventories")
                fa_y = b_y.get("FixedAssets")
                entry["accounts_receivable"] = round(float(ar_y) / YI, 4) if isinstance(ar_y, (int, float)) else None
                entry["inventories"] = round(float(inv_y) / YI, 4) if isinstance(inv_y, (int, float)) else None
                entry["fixed_assets"] = round(float(fa_y) / YI, 4) if isinstance(fa_y, (int, float)) else None
            sh_fy_raw = r.get("WeightedAverageSharesDiluted") or r.get("WeightedAverageSharesBasic") or b_y.get("CommonSharesOutstanding")
            if isinstance(sh_fy_raw, (int, float)) and sh_fy_raw > 1e5:
                mult_fy = 1.0
                if splits_by_date:
                    for sd, ratio in splits_by_date.items():
                        if r["_date"] < sd <= filed_date and ratio > 0:
                            mult_fy *= ratio
                entry["shares_norm"] = round((float(sh_fy_raw) * mult_fy) / YI, 6)
            fy_map[yr] = entry
        fy_history = [fy_map[y] for y in sorted(fy_map.keys())][-10:]

        ttm_ni, ni_fl = _extract_ttm_flow(inc_rows, "NetIncome", cutoff_ord, strict_latest=True)
        ttm_rev, rev_fl = _extract_ttm_flow(inc_rows, "Revenue", cutoff_ord, strict_latest=True)
        if ttm_rev is None:
            ttm_rev, rev_fl = _extract_ttm_flow(inc_rows, "_ServicesRevenue", cutoff_ord, strict_latest=True)
        ttm_op, op_fl = _extract_ttm_flow(inc_rows, "OperatingIncome", cutoff_ord)
        ttm_gp, gp_fl = _extract_ttm_flow(inc_rows, "GrossProfit", cutoff_ord)
        if ttm_gp is None:
            ttm_cost, cost_fl = _extract_ttm_flow(inc_rows, "CostOfRevenue", cutoff_ord)
            if ttm_rev is not None and ttm_cost is not None:
                ttm_gp = float(ttm_rev) - float(ttm_cost)
                gp_fl = cost_fl or rev_fl
        ttm_int, int_fl = _extract_ttm_flow(inc_rows, "InterestExpense", cutoff_ord)
        ttm_ocf, ocf_fl = _extract_ttm_flow(cf_rows, "NetOperateCashFlow", cutoff_ord)
        ttm_capex, cap_fl = _extract_ttm_flow(cf_rows, "CapEx", cutoff_ord)
        if ttm_ocf is None and cf_fy_map:
            lat_cf = cf_fy_map[max(cf_fy_map.keys())]
            if isinstance(lat_cf.get("NetOperateCashFlow"), (int, float)) and 0 <= (cutoff_ord - int(lat_cf["_end_ord"])) <= 420:
                ttm_ocf = float(lat_cf["NetOperateCashFlow"])
                ocf_fl = lat_cf["filed"]
        if ttm_capex is None and cf_fy_map:
            lat_cf = cf_fy_map[max(cf_fy_map.keys())]
            if isinstance(lat_cf.get("CapEx"), (int, float)) and 0 <= (cutoff_ord - int(lat_cf["_end_ord"])) <= 420:
                ttm_capex = abs(float(lat_cf["CapEx"]))
                cap_fl = lat_cf["filed"]
        ttm_cap_abs = abs(float(ttm_capex)) if ttm_capex is not None else 0.0
        ttm_fcf = (float(ttm_ocf) - ttm_cap_abs) if ttm_ocf is not None else None
        ttm_div, div_fl = _extract_ttm_flow(cf_rows, "DividendsPaid", cutoff_ord)
        ttm_bb, bb_fl = _extract_ttm_flow(cf_rows, "ShareRepurchase", cutoff_ord)
        ttm_sbc, sbc_fl = _extract_ttm_flow(cf_rows, "ShareBasedCompensation", cutoff_ord)
        if ttm_sbc is None:
            ttm_sbc, sbc_fl = _extract_ttm_flow(inc_rows, "_IncomeSBC", cutoff_ord)
        if ttm_sbc is None and cf_fy_map:
            lat_cf = cf_fy_map[max(cf_fy_map.keys())]
            if isinstance(lat_cf.get("ShareBasedCompensation"), (int, float)) and 0 <= (cutoff_ord - int(lat_cf["_end_ord"])) <= 420:
                ttm_sbc = float(lat_cf["ShareBasedCompensation"])
                sbc_fl = lat_cf["filed"]

        bs_row = next((r for r in bal_rows if r.get("TotalAssets") is not None or r.get("TotalCurrentAssets") is not None), bal_rows[0] if bal_rows else {})
        bs_end = str(bs_row.get("_date") or "")
        bs_fl = str(bs_row.get("filed") or "")

        cash_val, cash_tag, _ = index.pick_usd_instant(cash_tags, bs_end, filed_date)
        st_val, _, _ = index.pick_usd_instant(st_tags, bs_end, filed_date)
        lt_sec_val, _, _ = index.pick_usd_instant(lt_sec_tags, bs_end, filed_date)
        eq_val, _, _ = index.pick_usd_instant(eq_tags, bs_end, filed_date)
        gw_val, _, _ = index.pick_usd_instant(gw_tags, bs_end, filed_date)
        intang_val, _, _ = index.pick_usd_instant(INTANG_TAGS, bs_end, filed_date)
        cash_incl_st = cash_tag == "CashCashEquivalentsAndShortTermInvestments"

        sh_raw, sh_fl, sh_src = _select_fresh_shares(bal_rows, inc_rows, cutoff_ord)
        fl_dates = [d for d in (ni_fl, rev_fl, op_fl, gp_fl, int_fl, ocf_fl, cap_fl, div_fl, bb_fl, sbc_fl, bs_fl, sh_fl) if d and len(d) >= 10]
        max_filed = max(d[:10] for d in fl_dates) if fl_dates else filed_date

        st_debt = float(bs_row.get("ShortTermDebt") or 0.0)
        lt_debt = float(bs_row.get("LongTermDebt") or 0.0)
        tot_debt = float(bs_row.get("TotalDebt") if bs_row.get("TotalDebt") is not None else (st_debt + lt_debt))
        ar_val = bs_row.get("AccountsReceivable")
        inv_val = bs_row.get("Inventories")
        prepay_val = bs_row.get("Prepayments")
        fa_val = bs_row.get("FixedAssets")
        cl_val = bs_row.get("ContractLiabilities")

        checkpoints.append({
            "filed_date": filed_date,
            "period_end": period_end,
            "bs_period_end": bs_end,
            "max_filed": max_filed,
            "rf_10y": round(rf_cur, 5),
            "shares_source": sh_src,
            "ttm_ni_missing": ttm_ni is None,
            "financials": {
                "ttm_net_income": round((ttm_ni or 0.0) / YI, 4),
                "ttm_revenue": round((ttm_rev or 0.0) / YI, 4),
                "ttm_operating_profit": round((ttm_op or 0.0) / YI, 4),
                "ttm_op_reported": ttm_op is not None,
                "ttm_gross_profit": round(float(ttm_gp) / YI, 4) if isinstance(ttm_gp, (int, float)) else None,
                "ttm_interest_expense": round(abs(ttm_int or 0.0) / YI, 4),
                "ttm_ocf": round(float(ttm_ocf) / YI, 4) if ttm_ocf is not None else None,
                "ttm_capex": round(ttm_cap_abs / YI, 4) if ttm_ocf is not None else None,
                "ttm_fcf": round(ttm_fcf / YI, 4) if ttm_fcf is not None else None,
                "ttm_sbc": round(float(ttm_sbc) / YI, 4) if isinstance(ttm_sbc, (int, float)) else None,
                "ttm_dividends": round(abs(ttm_div or 0.0) / YI, 4),
                "ttm_buybacks": round(abs(ttm_bb or 0.0) / YI, 4),
                "total_shares": round(sh_raw / YI, 6),
                "cash_and_equivalents": round(float(cash_val if cash_val is not None else (bs_row.get("CashEquivalents") or 0.0)) / YI, 4),
                "short_term_investments": round(float(st_val if st_val is not None else (bs_row.get("ShortTermInvestments") or 0.0)) / YI, 4),
                "long_term_marketable_securities": round(float(lt_sec_val if lt_sec_val is not None else (bs_row.get("LongTermMarketableSecurities") or 0.0)) / YI, 4),
                "long_term_investments": 0.0,
                "cash_includes_st": cash_incl_st,
                "short_term_debt": round(st_debt / YI, 4),
                "long_term_debt": round(lt_debt / YI, 4),
                "total_debt": round(tot_debt / YI, 4),
                "total_assets": round(float(bs_row.get("TotalAssets") or 0.0) / YI, 4),
                "total_liabilities": round(float(bs_row.get("TotalLiability") or 0.0) / YI, 4),
                "total_equity": round(float(eq_val if eq_val is not None else (bs_row.get("TotalShareholderEquity") or 0.0)) / YI, 4),
                "goodwill": round(float(gw_val if gw_val is not None else (bs_row.get("Goodwill") or 0.0)) / YI, 4),
                "intangibles": round(float(intang_val or 0.0) / YI, 4),
                "current_assets": round(float(bs_row.get("TotalCurrentAssets") or 0.0) / YI, 4),
                "current_liabilities": round(float(bs_row.get("TotalCurrentLiabilities") or 0.0) / YI, 4),
                "accounts_receivable": round(float(ar_val) / YI, 4) if isinstance(ar_val, (int, float)) else None,
                "inventories": round(float(inv_val) / YI, 4) if isinstance(inv_val, (int, float)) else None,
                "prepayments": round(float(prepay_val) / YI, 4) if isinstance(prepay_val, (int, float)) else None,
                "other_receivables": None,
                "fixed_assets": round(float(fa_val) / YI, 4) if isinstance(fa_val, (int, float)) else None,
                "contract_liabilities": round(float(cl_val) / YI, 4) if isinstance(cl_val, (int, float)) else None,
            },
            "fy_history": fy_history,
        })
    return checkpoints
