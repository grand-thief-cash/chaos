"""Company Quality pilot tests: formulas, TTM semantics and query filters."""
from __future__ import annotations

import math

from artemis.services.bi import BIService
from artemis.services.bi.company_quality import CompanyQualityMixin


def _annual_fixture():
    periods = [f"{year}-12-31" for year in range(2020, 2026)]
    income = {}
    balance = {}
    cashflow = {}
    for index, period in enumerate(periods):
        income[period] = {
            "OPERA_REV": 100 * (1.1 ** index),
            "NET_PRO_AFTER_DED_NR_GL": 10,
            "EBIT": 15,
            "TOTAL_PROFIT": 20,
            "INCOME_TAX": 5,
            "LESS_OPERA_COST": 60 * (1.1 ** index), "EBITDA": 20, "FIN_EXP_INT_EXP": 2,
            "ann_date": f"{int(period[:4]) + 1}-03-01",
        }
        balance[period] = {
            "TOT_SHARE_EQUITY_INCL_MIN_INT": 120,
            "TOT_SHARE_EQUITY_EXCL_MIN_INT": 100,
            "CURRENCY_CAP": 20,
            "TOTAL_ASSETS": 200,
            "TOTAL_LIAB": 80,
            "TOTAL_CUR_ASSETS": 90,
            "TOTAL_CUR_LIAB": 60,
            "ST_BORROWING": 0,
            "NONCUR_LIAB_DUE_WITHIN_1Y": 0,
            "LT_LOAN": 0,
            "BONDS_PAYABLE": 0,
            "LEASE_LIABILITY": 0,
            "ACCT_RECEIVABLE": 10, "INV": 15, "GOODWILL": 0, "TOT_SHARE": 10,
            "ann_date": f"{int(period[:4]) + 1}-03-01",
        }
        cashflow[period] = {"NET_CASH_FLOW_OPERA_ACT": 12, "FREE_CASH_FLOW": 8,
                            "ann_date": f"{int(period[:4]) + 1}-03-01"}
    return periods, income, balance, cashflow


def test_seven_metric_formulas_are_auditable():
    periods, income, balance, cashflow = _annual_fixture()
    metrics, trend = CompanyQualityMixin._calculate_raw_metrics(
        periods=periods,
        income=income,
        balance=balance,
        cashflow=cashflow,
    )

    assert math.isclose(metrics["roic_5y_median"]["raw_value"], 0.1125)
    assert math.isclose(metrics["adjusted_roe_5y_median"]["raw_value"], 0.10)
    assert math.isclose(metrics["cfo_to_adjusted_ni_5y_aggregate"]["raw_value"], 1.20)
    assert math.isclose(metrics["revenue_cagr_5y"]["raw_value"], 0.10)
    assert math.isclose(metrics["current_ratio_5y_median"]["raw_value"], 1.5)
    assert math.isclose(metrics["liabilities_to_assets_5y_median"]["raw_value"], 0.4)
    assert math.isclose(metrics["cash_to_short_debt_latest"]["raw_value"], 5.0)
    assert len(trend) == 6
    assert trend[0]["roic"] is None  # No opening balance, do not substitute closing capital.
    assert all(item["roic"] is not None for item in trend[1:])


def test_ttm_uses_ytd_plus_prior_annual_minus_prior_ytd():
    rows = {
        "2023-06-30": {"VALUE": 45},
        "2023-12-31": {"VALUE": 100},
        "2024-06-30": {"VALUE": 60},
    }
    getter = lambda row: CompanyQualityMixin._number(row.get("VALUE"))
    assert CompanyQualityMixin._ttm_value(rows, "2024-06-30", getter) == 115
    yoy = CompanyQualityMixin._yoy_value(rows, "2024-06-30", getter)
    assert yoy == {"current": 60.0, "previous": 45.0, "delta": 15.0, "growth": 1 / 3}


def test_watchlist_query_filters_and_paginates(monkeypatch):
    service = BIService()
    items = [
        {
            "security_id": 1, "symbol": "600001", "name": "甲公司", "exchange": "SH",
            "industry": {"category_id": 10, "name": "软件"}, "as_of_period": "2025-12-31",
            "pilot_score": 96.0, "company_score": None, "industry_percentile": 98.0,
            "pilot_band": "95+ pilot", "coverage": 1.0, "confidence": "high",
            "eligible_for_pilot_watchlist": True, "exclusion_reasons": [], "warnings": [],
        },
        {
            "security_id": 3, "symbol": "002714", "name": "牧原股份", "exchange": "SZ",
            "industry": {"category_id": 30, "name": "养殖"}, "as_of_period": "2025-12-31",
            "pilot_score": 62.0, "company_score": None, "industry_percentile": 40.0,
            "pilot_band": "below-70 pilot", "coverage": 0.77, "confidence": "excluded",
            "eligible_for_pilot_watchlist": False,
            "exclusion_reasons": ["coverage_below_80_percent"], "warnings": [],
        },
        {
            "security_id": 2, "symbol": "000002", "name": "乙公司", "exchange": "SZ",
            "industry": {"category_id": 20, "name": "零售"}, "as_of_period": "2025-12-31",
            "pilot_score": 82.0, "company_score": None, "industry_percentile": 70.0,
            "pilot_band": "80-89 pilot", "coverage": 1.0, "confidence": "high",
            "eligible_for_pilot_watchlist": True, "exclusion_reasons": [], "warnings": [],
        },
    ]
    snapshot = {
        "generated_at": "2026-09-24T00:00:00+00:00",
        "as_of_period": "2025-12-31",
        "items": items,
        "by_id": {row["security_id"]: row for row in items},
        "industries": [],
    }
    monkeypatch.setattr(service, "_get_company_quality_snapshot", lambda **_: snapshot)

    response = service.get_company_quality_watchlist(query="甲", min_score=90, limit=10)
    assert response["total"] == 1
    assert response["items"][0]["security_id"] == 1
    assert response["summary"]["pilot_95_plus"] == 1

    excluded_lookup = service.get_company_quality_watchlist(query="牧原", limit=10)
    assert excluded_lookup["total"] == 1
    assert excluded_lookup["items"][0]["eligible_for_pilot_watchlist"] is False


def test_config_is_full_financial_model_and_raw_data_only():
    config = BIService().get_company_quality_config()
    assert config["status"] == "financial_v1"
    assert config["raw_data_only"] is True
    assert config["feature_platform_used"] is False
    assert config["official_company_score_published"] is True
    assert len(config["metrics"]) == 21
    assert sum(m["weight"] for m in config["metrics"]) == 100
    assert config["cache"]["ttl_seconds"] == 72 * 60 * 60


def test_anonymous_ai_packet_does_not_include_company_identity():
    detail = {
        "version": "v", "security_id": 99, "symbol": "002847", "name": "盐津铺子",
        "exchange": "SZ", "industry": {"category_id": 1, "name": "食品"},
        "pilot_score": 80, "coverage": 1, "confidence": "high", "metrics": {},
        "modules": [], "current_pulse": {}, "operating_analysis": {}, "trend": [],
        "quarterly_trend": [], "warnings": [], "boundaries": [],
    }
    packet = CompanyQualityMixin._anonymous_review_packet(detail)
    rendered = str(packet)
    assert "盐津铺子" not in rendered
    assert "002847" not in rendered
    assert "security_id" not in packet


def test_share_evidence_is_preserved_in_anonymous_packet():
    detail = {'metrics': {'adjusted_eps_cagr_5y': {'evidence': {'status': 'valid', 'annual': [{'period': '2025-12-31', 'reconstructed_adjusted_eps': 2.3}]}}}}
    assert CompanyQualityMixin._anonymous_review_packet(detail)['score']['metrics']['adjusted_eps_cagr_5y']['evidence']['annual'][0]['reconstructed_adjusted_eps'] == 2.3


def test_nested_share_rows_keep_top_level_identity_and_raw_values():
    rows = CompanyQualityMixin._extract_rows({'rows': [{'top_level': {'security_id': 1, 'is_valid': 1}, 'data_json': {'TOT_SHARE': 100}}]})
    assert rows[0]['security_id'] == 1
    assert rows[0]['is_valid'] == 1
    assert rows[0]['TOT_SHARE'] == 100


def test_ai_review_parser_accepts_fenced_or_prefixed_json():
    from artemis.services.ai_review import AIReviewService

    assert AIReviewService._parse_json_object('```json\n{"conclusion": "稳健"}\n```') == {"conclusion": "稳健"}
    assert AIReviewService._parse_json_object('审查如下：\n{"conclusion": "关注增长"}\n以上。') == {"conclusion": "关注增长"}


def test_ai_review_parser_raises_provider_format_error_for_invalid_json():
    import pytest
    from artemis.services.ai_review import AIReviewResponseFormatError, AIReviewService

    with pytest.raises(AIReviewResponseFormatError):
        AIReviewService._parse_json_object("{conclusion: 'not-json'}")


def test_financial_projection_preserves_identity_columns(monkeypatch):
    class FakeResponse:
        status_code = 200

        @staticmethod
        def raise_for_status():
            return None

        @staticmethod
        def json():
            return {"rows": [], "total": 0}

    class FakeClient:
        params = None

        def get(self, _path, params):
            self.params = params
            return FakeResponse()

    client = FakeClient()
    service = BIService()
    monkeypatch.setattr(service, "_client", lambda _environment: client)

    service._fetch_financial_rows(
        "production", "amazing_data", "income", ["OPERA_REV"],
        "2019-01-01", "2025-12-31",
    )

    assert client.params["fields"].split(",") == [
        "security_id", "reporting_period", "report_type", "ann_date", "actual_ann_date", "OPERA_REV",
    ]


def test_nested_data_json_is_normalized_for_raw_api_compatibility():
    rows = CompanyQualityMixin._extract_rows({
        "rows": [{"security_id": 1, "data_json": '{"OPERA_REV": 123.5}'}],
    })
    assert rows[0]["security_id"] == 1
    assert rows[0]["OPERA_REV"] == 123.5


def test_full_model_values_and_unverified_eps():
    periods, income, balance, cashflow = _annual_fixture()
    metrics, _ = CompanyQualityMixin._calculate_raw_metrics(periods=periods, income=income, balance=balance, cashflow=cashflow)
    assert len(metrics) == 21
    assert math.isclose(metrics["gross_margin_5y_median"]["raw_value"], .4)
    assert math.isclose(metrics["ebit_margin_5y_median"]["raw_value"], 15 / income[periods[3]]["OPERA_REV"], abs_tol=1e-8)
    assert math.isclose(metrics["accruals_to_assets_5y_median"]["raw_value"], -.01)
    assert metrics["positive_cfo_year_ratio_5y"]["raw_value"] == 1
    assert metrics["adjusted_ni_cagr_5y"]["raw_value"] == 0
    assert metrics["net_debt_to_ebitda_5y_median"]["raw_value"] == -1
    assert metrics["interest_coverage_5y_median"]["raw_value"] == 7.5
    assert metrics["goodwill_to_equity_latest"]["raw_value"] == 0
    assert metrics["adjusted_eps_cagr_5y"]["status"] == "missing"
    assert metrics["adjusted_eps_cagr_5y"]["reason_code"] == "corporate_action_adjustment_unverified"


def test_sparse_debt_and_goodwill_never_become_zero():
    periods, income, balance, cashflow = _annual_fixture()
    for p in periods:
        balance[p].pop("LEASE_LIABILITY")
    balance[periods[-1]].pop("ST_BORROWING")
    balance[periods[-1]].pop("GOODWILL")
    metrics, _ = CompanyQualityMixin._calculate_raw_metrics(periods=periods, income=income, balance=balance, cashflow=cashflow)
    for code in ("roic_5y_median", "net_debt_to_ebitda_5y_median", "cash_to_short_debt_latest", "goodwill_to_equity_latest"):
        assert metrics[code]["raw_value"] is None
        assert metrics[code]["reason_code"]


def test_annual_gap_cannot_be_treated_as_five_year_window():
    periods, income, balance, cashflow = _annual_fixture()
    periods[0] = "2018-12-31"
    income[periods[0]] = income.pop("2020-12-31")
    balance[periods[0]] = balance.pop("2020-12-31")
    cashflow[periods[0]] = cashflow.pop("2020-12-31")
    metrics, _ = CompanyQualityMixin._calculate_raw_metrics(periods=periods, income=income, balance=balance, cashflow=cashflow)
    assert all(m["raw_value"] is None for m in metrics.values())


def test_lower_is_better_and_contributions_reconcile_to_score():
    from artemis.services.bi.company_quality import METRICS
    rows = []
    for i in range(20):
        periods, income, balance, cashflow = _annual_fixture()
        for p in periods:
            balance[p]["TOTAL_LIAB"] = 10 + i * 5
        row = CompanyQualityMixin._calculate_company_record(security={"security_id": i + 1},
            income=income, balance=balance, cashflow=cashflow, industry={"category_id": 10})
        rows.append(row)
    CompanyQualityMixin._attach_cross_section_scores(rows)
    CompanyQualityMixin._attach_company_scores(rows)
    assert rows[0]["metrics"]["liabilities_to_assets_5y_median"]["relative_score"] > rows[-1]["metrics"]["liabilities_to_assets_5y_median"]["relative_score"]
    assert rows[0]["metric_count"] == len(METRICS)
    assert rows[0]["valid_metric_count"] == 20
    assert rows[0]["coverage"] == .96
    assert rows[0]["company_score"] is not None
    assert math.isclose(sum(m["contribution"] or 0 for m in rows[0]["metrics"].values()), rows[0]["company_score"], abs_tol=.01)
    rows[0]["metrics"]["roic_5y_median"]["metric_score"] = None
    rows[0]["metrics"]["cfo_to_adjusted_ni_5y_aggregate"]["metric_score"] = None
    CompanyQualityMixin._attach_company_scores(rows)
    assert rows[0]["coverage"] == .76
    assert rows[0]["company_score"] is None
    assert "coverage_below_80_percent" in rows[0]["score_unpublished_reasons"]


def test_four_trend_views_use_independent_flow_periods_and_long_history():
    income, balance, cashflow = {}, {}, {}
    for year in range(2014, 2027):
        for index, suffix in enumerate(("03-31", "06-30", "09-30", "12-31")):
            if year == 2026 and index > 1:
                continue
            p = f"{year}-{suffix}"
            income[p] = {"OPERA_REV": (index + 1) * (year - 2010) * 10,
                         "NET_PRO_AFTER_DED_NR_GL": (index + 1) * 5, "LESS_OPERA_COST": (index + 1) * 20}
            cashflow[p] = {"NET_CASH_FLOW_OPERA_ACT": (index + 1) * 3}
    views = CompanyQualityMixin._build_trend_views(income, balance, cashflow)
    assert views["metadata"]["history_start"] == "2014-03-31"
    assert len(views["annual"]) == 12
    quarter = {p["period"]: p for p in views["quarterly"]}
    half = {p["period"]: p for p in views["half_yearly"]}
    ttm = {p["period"]: p for p in views["ttm"]}
    assert quarter["2026-06-30"]["revenue"] == 160
    assert quarter["2026-06-30"]["revenue_yoy"] == (160 - 150) / 150
    assert half["2025-12-31"]["revenue"] == 300
    assert ttm["2026-06-30"]["revenue"] == 620
    assert quarter["2026-06-30"]["gross_margin"] == .875
    assert all(p["revenue_cagr"] is not None for p in views["growth_horizons"])
    del income["2026-03-31"]
    views = CompanyQualityMixin._build_trend_views(income, balance, cashflow)
    quarter = {p["period"]: p for p in views["quarterly"]}
    assert quarter["2026-06-30"]["revenue"] is None
    assert "revenue" in quarter["2026-06-30"]["missing_fields"]


def test_report_visibility_and_revision_dates():
    cls = CompanyQualityMixin
    assert not cls._row_is_visible({"reporting_period": "2026-06-30", "actual_ann_date": "20261101"}, "2026-10-09")
    assert not cls._row_is_visible({"reporting_period": "2026-12-31", "ann_date": "2026-09-01"}, "2026-10-09")
    assert cls._row_is_visible({"reporting_period": "2026-06-30", "ann_date": "20260830"}, "2026-10-09")
    rows = [{"reporting_period": "2025-12-31", "ann_date": "2026-03-01", "OPERA_REV": 1},
            {"reporting_period": "2025-12-31", "actual_ann_date": "2026-04-01", "OPERA_REV": 2}]
    assert cls._index_period_rows(rows)["2025-12-31"]["OPERA_REV"] == 2


def test_negative_profit_endpoints_and_ebitda_are_not_high_quality():
    periods, income, balance, cashflow = _annual_fixture()
    income[periods[0]]["NET_PRO_AFTER_DED_NR_GL"] = -5
    income[periods[-1]]["EBITDA"] = -1
    metrics, _ = CompanyQualityMixin._calculate_raw_metrics(periods=periods, income=income, balance=balance, cashflow=cashflow)
    assert metrics["adjusted_ni_cagr_5y"]["raw_value"] is None
    assert metrics["adjusted_ni_cagr_5y"]["reason_code"] == "non_positive_cagr_endpoint"
    assert metrics["net_debt_to_ebitda_5y_median"]["raw_value"] is None
