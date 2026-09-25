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
        }
        cashflow[period] = {"NET_CASH_FLOW_OPERA_ACT": 12}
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
    assert all(item["roic"] is not None for item in trend)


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


def test_config_is_explicitly_pilot_and_raw_data_only():
    config = BIService().get_company_quality_config()
    assert config["status"] == "pilot"
    assert config["raw_data_only"] is True
    assert config["feature_platform_used"] is False
    assert config["official_company_score_published"] is False
    assert len(config["metrics"]) == 7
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
        "security_id", "reporting_period", "report_type", "OPERA_REV",
    ]


def test_nested_data_json_is_normalized_for_raw_api_compatibility():
    rows = CompanyQualityMixin._extract_rows({
        "rows": [{"security_id": 1, "data_json": '{"OPERA_REV": 123.5}'}],
    })
    assert rows[0]["security_id"] == 1
    assert rows[0]["OPERA_REV"] == 123.5
