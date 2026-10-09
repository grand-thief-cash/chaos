"""Auditable additions to the non-financial Company Quality scorecard.

Amounts are raw provider amounts. Unknown sparse fields stay unknown; EPS
remains unscored until split/bonus adjustments have a validated source contract.
"""
from __future__ import annotations

import statistics
from typing import Any, Dict, Sequence


def metric(label, module, weight, anchors, unit="ratio", lower_is_better=False):
    return dict(label=label, module=module, weight=weight, anchors=anchors,
                unit=unit, lower_is_better=lower_is_better)


ADDITIONAL_METRICS = {
    "gross_margin_5y_median": metric("毛利率 5年中位数", "profitability", 5,
        [(0, 0), (.10, 40), (.20, 70), (.35, 90), (.50, 100)]),
    "ebit_margin_5y_median": metric("EBIT 利润率 5年中位数", "profitability", 5,
        [(0, 0), (.05, 40), (.10, 70), (.20, 90), (.30, 100)]),
    "fcf_margin_5y_median": metric("企业自由现金流率 5年中位数", "earnings_quality", 5,
        [(-.05, 0), (0, 40), (.05, 70), (.10, 90), (.20, 100)]),
    "accruals_to_assets_5y_median": metric("应计利润 / 平均资产 5年中位数", "earnings_quality", 4,
        [(-.05, 100), (0, 90), (.03, 60), (.08, 20), (.15, 0)], lower_is_better=True),
    "receivable_intensity_trend_5y": metric("应收账款 / 收入 5年稳健斜率", "earnings_quality", 3,
        [(-.02, 100), (0, 80), (.01, 50), (.03, 0)], lower_is_better=True),
    "inventory_intensity_trend_5y": metric("存货 / 成本 5年稳健斜率", "earnings_quality", 3,
        [(-.02, 100), (0, 80), (.01, 50), (.03, 0)], lower_is_better=True),
    "positive_cfo_year_ratio_5y": metric("经营现金流为正的年份占比", "earnings_quality", 2,
        [(0, 0), (.6, 50), (.8, 80), (1, 100)]),
    "adjusted_ni_cagr_5y": metric("扣非净利润 5年 CAGR", "growth", 7,
        [(-.10, 0), (0, 0), (.08, 50), (.15, 80), (.25, 98), (.35, 100)]),
    "adjusted_eps_cagr_5y": metric("重建扣非 EPS 5年 CAGR（送转股可比口径）", "growth", 4,
        [(-.10, 0), (0, 0), (.08, 50), (.15, 80), (.25, 98), (.35, 100)]),
    "positive_growth_year_ratio_5y": metric("收入利润同时增长的年份占比", "growth", 3,
        [(0, 0), (.6, 50), (.8, 80), (1, 100)]),
    "growth_stability_5y": metric("收入与扣非利润增速 MAD", "growth", 5,
        [(0, 100), (.05, 90), (.15, 60), (.30, 20), (.50, 0)], lower_is_better=True),
    "net_debt_to_ebitda_5y_median": metric("净债务 / EBITDA 5年中位数", "financial_health", 5,
        [(0, 100), (.5, 98), (1.5, 80), (3, 50), (5, 0)], "multiple", True),
    "interest_coverage_5y_median": metric("利息保障倍数 5年中位数", "financial_health", 4,
        [(0, 0), (1, 0), (3, 50), (6, 80), (10, 100)], "multiple"),
    "goodwill_to_equity_latest": metric("最新年报商誉 / 归母权益", "financial_health", 2,
        [(0, 100), (.05, 95), (.15, 80), (.30, 50), (.60, 0)], lower_is_better=True),
}


def complete_annual_metrics(cls, periods, income, balance, cashflow):
    """Return full-model values, reasons and per-year evidence additions."""
    five = list(periods[-5:])
    series: Dict[str, list] = {code: [] for code in ADDITIONAL_METRICS}
    evidence: Dict[str, Dict[str, Any]] = {}
    reasons = {"adjusted_eps_cagr_5y": "corporate_action_adjustment_unverified"}
    previous = {p: periods[i - 1] if i else None for i, p in enumerate(periods)}

    def ratio(a, b):
        return a / b if a is not None and b is not None and b > 0 else None

    for p in periods:
        inc, bal, cf = income.get(p, {}), balance.get(p, {}), cashflow.get(p, {})
        prior = previous[p]
        prior_bal = balance.get(prior, {}) if prior else {}
        rev = cls._revenue(inc)
        cost = cls._number(inc.get("LESS_OPERA_COST"))
        ni = cls._number(inc.get("NET_PRO_AFTER_DED_NR_GL"))
        cfo = cls._number(cf.get("NET_CASH_FLOW_OPERA_ACT"))
        ebit = cls._number(inc.get("EBIT"))
        ebitda = cls._number(inc.get("EBITDA"))
        interest = cls._number(inc.get("FIN_EXP_INT_EXP"))
        debt = cls._known_debt(bal)
        cash = cls._number(bal.get("CURRENCY_CAP"))
        avg_assets = cls._strict_average(cls._number(bal.get("TOTAL_ASSETS")),
                                       cls._number(prior_bal.get("TOTAL_ASSETS")))
        annual = {
            "gross_margin": ratio(rev - cost if rev is not None and cost is not None else None, rev),
            "ebit_margin": ratio(ebit, rev),
            "fcf_margin": ratio(cls._number(cf.get("FREE_CASH_FLOW")), rev),
            "accruals_to_assets": ratio(ni - cfo if ni is not None and cfo is not None else None, avg_assets),
            "receivable_intensity": ratio(cls._number(bal.get("ACCT_RECEIVABLE")), rev),
            "inventory_intensity": ratio(cls._number(bal.get("INV")), cost),
            "net_debt_to_ebitda": ratio(debt - cash if debt is not None and cash is not None else None, ebitda),
            "interest_coverage": ratio(ebit, interest),
            "adjusted_eps_unadjusted": ratio(ni, cls._number(bal.get("TOT_SHARE"))),
        }
        # A zero interest expense alone does not prove a company has no debt.
        if debt == 0 and interest == 0 and ebit is not None and ebit > 0:
            annual["interest_coverage"] = 10.0
        evidence[p] = annual
        if p in five:
            for code, field in [
                ("gross_margin_5y_median", "gross_margin"),
                ("ebit_margin_5y_median", "ebit_margin"),
                ("fcf_margin_5y_median", "fcf_margin"),
                ("accruals_to_assets_5y_median", "accruals_to_assets"),
                ("net_debt_to_ebitda_5y_median", "net_debt_to_ebitda"),
                ("interest_coverage_5y_median", "interest_coverage"),
            ]:
                series[code].append(annual[field])
            if debt is None:
                reasons["net_debt_to_ebitda_5y_median"] = "debt_components_missing_zero_semantics_unverified"
            if interest is None or (interest <= 0 and debt != 0):
                reasons["interest_coverage_5y_median"] = "interest_expense_missing_or_non_positive"
            if ebitda is not None and ebitda <= 0:
                reasons["net_debt_to_ebitda_5y_median"] = "non_positive_ebitda"
            series["positive_cfo_year_ratio_5y"].append(None if cfo is None else float(cfo > 0))

    def median(values):
        return statistics.median(values) if len(values) == 5 and all(v is not None for v in values) else None

    values = {code: median(s) for code, s in series.items()}
    values["positive_cfo_year_ratio_5y"] = (
        sum(series["positive_cfo_year_ratio_5y"]) / 5
        if len(five) == 5 and all(v is not None for v in series["positive_cfo_year_ratio_5y"]) else None
    )
    values["adjusted_eps_cagr_5y"] = None
    six = list(periods[-6:])
    contiguous = len(six) == 6 and all(int(b[:4]) - int(a[:4]) == 1 for a, b in zip(six, six[1:]))
    ni_values = [cls._number(income.get(p, {}).get("NET_PRO_AFTER_DED_NR_GL")) for p in six]
    rev_values = [cls._revenue(income.get(p, {})) for p in six]
    values["adjusted_ni_cagr_5y"] = cls._cagr(ni_values[0], ni_values[-1], 5) if contiguous else None
    if ni_values and any(v is not None and v <= 0 for v in (ni_values[0], ni_values[-1])):
        reasons["adjusted_ni_cagr_5y"] = "non_positive_cagr_endpoint"
    growth_rev = [cls._growth_rate(b, a) for a, b in zip(rev_values, rev_values[1:])]
    growth_ni = [cls._growth_rate(b, a) for a, b in zip(ni_values, ni_values[1:])]
    if contiguous and all(v is not None for v in growth_rev + growth_ni):
        values["positive_growth_year_ratio_5y"] = sum(a > 0 and b > 0 for a, b in zip(growth_rev, growth_ni)) / 5
        def mad(s):
            m = statistics.median(s)
            return statistics.median(abs(v - m) for v in s)
        values["growth_stability_5y"] = (mad(growth_rev) + mad(growth_ni)) / 2
    for code, field in [("receivable_intensity_trend_5y", "receivable_intensity"),
                        ("inventory_intensity_trend_5y", "inventory_intensity")]:
        s = [evidence[p][field] for p in five]
        if contiguous and all(v is not None for v in s):
            values[code] = statistics.median((s[j] - s[i]) / (j - i)
                for i in range(5) for j in range(i + 1, 5))
    latest = balance.get(periods[-1], {}) if periods else {}
    values["goodwill_to_equity_latest"] = ratio(cls._number(latest.get("GOODWILL")),
                                              cls._number(latest.get("TOT_SHARE_EQUITY_EXCL_MIN_INT")))
    if cls._number(latest.get("GOODWILL")) is None:
        reasons["goodwill_to_equity_latest"] = "goodwill_missing_zero_semantics_unverified"
    return values, reasons, evidence
