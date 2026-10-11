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
            "pilot_score": 96.0, "company_score": 96.0, "industry_percentile": 98.0,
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
            "pilot_score": 82.0, "company_score": 82.0, "industry_percentile": 70.0,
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
    assert service.get_company_quality_watchlist()["total"] == 2
    all_companies = service.get_company_quality_watchlist(include_excluded=True)
    assert all_companies["total"] == 3
    assert all_companies["summary"]["average_score"] == 89.0
    assert all_companies["summary"]["scored"] == 2

    excluded_lookup = service.get_company_quality_watchlist(query="牧原", limit=10)
    assert excluded_lookup["total"] == 1
    assert excluded_lookup["items"][0]["eligible_for_pilot_watchlist"] is False


def test_config_is_full_financial_model_and_raw_data_only():
    config = BIService().get_company_quality_config()
    assert config["status"] == "financial_v1"
    assert config["raw_data_only"] is True
    assert config["feature_platform_used"] is False
    assert config["official_company_score_published"] is True
    assert len(config["metrics"]) == 12
    assert sum(m["weight"] for m in config["metrics"]) == 100
    assert all(m["weight"] == 0 for m in config["supplemental_metrics"])
    assert config["cache"]["ttl_seconds"] == 72 * 60 * 60


def test_anonymous_ai_packet_does_not_include_company_identity():
    detail = {
        "version": "v", "security_id": 99, "symbol": "002847", "name": "盐津铺子",
        "exchange": "SZ", "industry": {"category_id": 1, "name": "食品"},
        "pilot_score": 80, "coverage": 1, "confidence": "high", "metrics": {},
        "modules": [], "current_pulse": {}, "operating_analysis": {}, "trend": [],
        "quarterly_trend": [], "warnings": [], "boundaries": [],
        "report_revision_warnings": [{"reason": "adjusted_revision_missing_score_fields"}],
    }
    packet = CompanyQualityMixin._anonymous_review_packet(detail)
    rendered = str(packet)
    assert "盐津铺子" not in rendered
    assert "002847" not in rendered
    assert "security_id" not in packet
    assert packet["report_revision_warnings"] == detail["report_revision_warnings"]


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

        def __init__(self):
            self.requests = []

        def get(self, _path, params):
            self.params = params
            self.requests.append(params)
            return FakeResponse()

    client = FakeClient()
    service = BIService()
    monkeypatch.setattr(service, "_client", lambda _environment: client)

    service._fetch_financial_rows(
        "production", "amazing_data", "income", ["OPERA_REV"],
        "2019-01-01", "2025-12-31",
    )

    assert client.params["fields"].split(",") == [
        "security_id", "reporting_period", "report_type", "ann_date", "actual_ann_date", "statement_code", "OPERA_REV",
    ]
    assert [p["statement_code"] for p in client.requests] == ["1", "4"]


def test_adjusted_consolidated_revision_is_selected_as_a_whole_row():
    cls = CompanyQualityMixin
    original = {"security_id": 1, "reporting_period": "2020-12-31", "ann_date": "2021-04-01",
                "statement_code": "1", "LEASE_LIABILITY": 10, "CURRENCY_CAP": 20}
    adjusted = {**original, "ann_date": "2022-04-01", "statement_code": "4",
                "LEASE_LIABILITY": None, "CURRENCY_CAP": None}
    parent = {**original, "ann_date": "2023-04-01", "statement_code": "6", "CURRENCY_CAP": 999}
    single = {**parent, "statement_code": "2"}
    for rows in ([original, adjusted, parent, single], [single, parent, adjusted, original]):
        selected = cls._index_annual_rows(rows)[1]["2020-12-31"]
        assert selected["statement_code"] == "1"
        assert selected["CURRENCY_CAP"] == 20  # Not spliced from the adjusted report.
        assert selected["_revision_warning"]["missing_fields"] == ["CURRENCY_CAP"]
        assert cls._index_period_rows(rows)["2020-12-31"] == selected
    complete = {**adjusted, "CURRENCY_CAP": 30}
    assert cls._index_period_rows([original, complete])["2020-12-31"] == complete
    # A newer ordinary revision wins over an older adjusted report.
    newer = {**original, "ann_date": "2023-04-01"}
    assert cls._index_period_rows([adjusted, newer])["2020-12-31"] == newer
    tied = {**complete, "ann_date": original["ann_date"]}
    assert cls._index_period_rows([tied, original])["2020-12-31"] == tied
    assert complete['LEASE_LIABILITY'] is None  # Optional gap must not force an older report or be filled.


def test_variants_paginate_independently_and_filter_future_revisions(monkeypatch):
    from types import SimpleNamespace
    requests = []

    class FakeClient:
        def get(self, _path, params):
            code, page = params["statement_code"], int(params["page"])
            requests.append((code, page))
            row = {"security_id": 1, "reporting_period": "2020-12-31",
                   "ann_date": "2021-04-01", "statement_code": code, "OPERA_REV": 100}
            if code == "1" and page == 1:
                payload = {"rows": [row] * 1000, "total": 1001}
            elif code == "1":
                payload = {"rows": [{**row, "ann_date": "2099-04-01"}], "total": 1001}
            else:
                payload = {"rows": [{**row, "ann_date": "2022-04-01", "OPERA_REV": 200}], "total": 1}
            return SimpleNamespace(raise_for_status=lambda: None, json=lambda: payload)

    service = BIService()
    monkeypatch.setattr(service, "_client", lambda _: FakeClient())
    rows = service._fetch_financial_rows("production", "amazing_data", "income", ["OPERA_REV"],
                                         "2020-01-01", "2025-12-31")
    assert requests == [("1", 1), ("1", 2), ("4", 1)]
    assert len(rows) == 1001
    assert all(row["ann_date"] != "2099-04-01" for row in rows)
    assert service._index_annual_rows(rows)[1]["2020-12-31"]["OPERA_REV"] == 200


def test_roic_gap_locates_opening_year_without_zero_or_adoption_assumptions():
    periods, income, balance, cashflow = _annual_fixture()
    balance[periods[0]]["LEASE_LIABILITY"] = None
    balance[periods[0]]["statement_code"] = "4"
    metrics, _ = CompanyQualityMixin._calculate_raw_metrics(
        periods=periods, income=income, balance=balance, cashflow=cashflow)
    roic = metrics["roic_5y_median"]
    assert roic["raw_value"] is None
    assert len(roic["data_gaps"]) == 1
    gap = roic["data_gaps"][0]
    assert gap["affected_period"] == "2021-12-31"
    assert gap["source_period"] == "2020-12-31"
    assert gap["role"] == "opening_balance"
    assert gap["field"] == "LEASE_LIABILITY"
    assert gap["statement_code"] == "4"
    assert gap["reason_code"] == "historical_lease_opening_balance_requires_verification"
    assert gap["raw_value"] is None
    assert balance[periods[0]]["LEASE_LIABILITY"] is None
    income[periods[-1]]["EBIT"] = None
    gaps = CompanyQualityMixin._roic_data_gaps(periods[-5:], income, balance)
    assert any(g["field"] == "EBIT" and g["role"] == "income" for g in gaps)


def test_published_score_and_default_rank_have_one_coverage_gate(monkeypatch):
    periods, income, balance, cashflow = _annual_fixture()
    row = CompanyQualityMixin._calculate_company_record(security={"security_id": 1},
        income=income, balance=balance, cashflow=cashflow, industry={"category_id": 10})
    for metric in row["metrics"].values():
        metric["metric_score"] = 75
    row["supplemental_metrics"]["roic_5y_median"]["raw_value"] = None
    CompanyQualityMixin._attach_company_scores([row])
    assert row["coverage"] == 1
    assert row["company_score"] is not None
    assert row["eligible_for_pilot_watchlist"] is True
    assert row["core_exclusion_reasons"] == []
    service = BIService()
    snapshot = {"items": [row], "generated_at": "2026-10-11T00:00:00+00:00", "as_of_period": periods[-1]}
    monkeypatch.setattr(service, "_get_company_quality_snapshot", lambda **_: snapshot)
    assert service.get_company_quality_watchlist()["total"] == 1
    packet = CompanyQualityMixin._anonymous_review_packet(row)
    assert "pilot_score" not in packet["score"]
    assert packet["score"]["company_score"] == row["company_score"]


def test_roic_non_positive_capital_is_distinct_from_missing_fields():
    periods, income, balance, cashflow = _annual_fixture()
    for row in balance.values():
        row["CURRENCY_CAP"] = 200
    metrics, _ = CompanyQualityMixin._calculate_raw_metrics(
        periods=periods, income=income, balance=balance, cashflow=cashflow)
    assert metrics["roic_5y_median"]["raw_value"] is None
    assert len(metrics["roic_5y_median"]["data_gaps"]) == 5
    assert all(g["reason_code"] == "non_positive_average_invested_capital"
               for g in metrics["roic_5y_median"]["data_gaps"])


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
    from artemis.services.bi.company_quality_core import CORE_METRICS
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
    assert rows[0]["metrics"]["liabilities_to_assets_recent"]["relative_score"] > rows[-1]["metrics"]["liabilities_to_assets_recent"]["relative_score"]
    assert rows[0]["metric_count"] == len(CORE_METRICS)
    assert rows[0]["valid_metric_count"] == 12
    assert rows[0]["coverage"] == 1
    assert rows[0]["company_score"] is not None
    assert math.isclose(sum(m["contribution"] or 0 for m in rows[0]["metrics"].values()), rows[0]["company_score"], abs_tol=.01)
    rows[0]["metrics"]["cash_to_assets_recent"].update(metric_score=None, absolute_score=None)
    CompanyQualityMixin._attach_company_scores(rows)
    assert rows[0]["coverage"] == .95
    assert rows[0]["company_score"] is None
    assert "missing_core_metrics" in rows[0]["score_unpublished_reasons"]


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


def _publish_core(income, balance, cashflow, security_id=1):
    row = CompanyQualityMixin._calculate_company_record(security={"security_id": security_id},
        income=income, balance=balance, cashflow=cashflow, industry={"category_id": 10, "name": "测试行业"})
    CompanyQualityMixin._attach_cross_section_scores([row])
    CompanyQualityMixin._attach_company_scores([row])
    return row


def test_core_needs_only_2021_onwards_and_four_year_growth():
    periods, income, balance, cashflow = _annual_fixture()
    for table in (income, balance, cashflow):
        del table['2020-12-31']
    row = _publish_core(income, balance, cashflow)
    assert row['company_score'] is not None and row['coverage'] == 1
    assert row['scoring_window']['start_period'] == '2021-12-31'
    assert row['scoring_window']['growth_years'] == 4
    assert math.isclose(row['metrics']['revenue_cagr_recent']['raw_value'], .1)
    assert row['metrics']['adjusted_roe_recent']['raw_value'] == .1
    assert row['supplemental_metrics']['roic_5y_median']['raw_value'] is None
    assert all(m['weight'] == 0 and m['metric_score'] is None for m in row['supplemental_metrics'].values())


def test_optional_debt_goodwill_ebitda_eps_gaps_do_not_change_score():
    periods, income, balance, cashflow = _annual_fixture()
    before = _publish_core(income, balance, cashflow)['company_score']
    for p in periods:
        for field in ('BONDS_PAYABLE', 'LEASE_LIABILITY', 'GOODWILL', 'ST_BORROWING', 'TOT_SHARE'):
            balance[p][field] = None
        income[p]['EBITDA'] = None
    after = _publish_core(income, balance, cashflow)
    assert after['company_score'] == before
    assert balance[periods[-1]]['BONDS_PAYABLE'] is None
    assert after['missing_metrics'] == []


def test_losses_and_turnaround_are_observed_not_missing_cagr():
    periods, income, balance, cashflow = _annual_fixture()
    for p in periods:
        income[p]['NET_PRO_AFTER_DED_NR_GL'] = -10
    income['2025-12-31']['NET_PRO_AFTER_DED_NR_GL'] = 5
    row = _publish_core(income, balance, cashflow)
    assert row['company_score'] is not None and not row['missing_metrics']
    assert row['metrics']['positive_profit_year_ratio_recent']['raw_value'] == .2
    assert row['metrics']['adjusted_margin_change_recent']['raw_value'] > 0
    assert row['supplemental_metrics']['adjusted_eps_cagr_5y']['metric_score'] is None


def test_negative_equity_is_risk_without_inventing_ratio():
    periods, income, balance, cashflow = _annual_fixture()
    balance['2025-12-31']['TOT_SHARE_EQUITY_EXCL_MIN_INT'] = -1
    income['2025-12-31']['NET_PRO_AFTER_DED_NR_GL'] = -10
    row = _publish_core(income, balance, cashflow)
    assert row['company_score'] is not None
    metric = row['metrics']['adjusted_roe_recent']
    assert metric['status'] == 'risk' and metric['raw_value'] is None and metric['metric_score'] == 0
    assert 'non_positive_equity_risk' in row['risk_flags']
    assert 'latest_adjusted_profit_non_positive' in row['risk_flags']


def test_missing_core_input_withholds_without_reweighting():
    periods, income, balance, cashflow = _annual_fixture()
    balance['2024-12-31']['CURRENCY_CAP'] = None
    row = _publish_core(income, balance, cashflow)
    assert row['company_score'] is None and row['pilot_score'] is None
    assert row['coverage'] == .95
    assert row['missing_metrics'][0]['code'] == 'cash_to_assets_recent'
    assert row['metrics']['cash_to_assets_recent']['data_gaps'][0]['source_period'] == '2024-12-31'
    assert all(m['weight'] > 0 for m in row['metrics'].values())


def test_explicit_zero_current_liabilities_has_bounded_treatment():
    periods, income, balance, cashflow = _annual_fixture()
    for p in periods:
        balance[p]['TOTAL_CUR_LIAB'] = 0
    row = _publish_core(income, balance, cashflow)
    metric = row['metrics']['current_ratio_recent']
    assert metric['raw_value'] is None and metric['absolute_score'] == 100
    assert metric['status'] == 'valid' and row['company_score'] is not None
    assert metric['reason_code'] == 'disclosed_zero_current_liabilities'
    balance['2025-12-31']['TOTAL_CUR_LIAB'] = None
    assert _publish_core(income, balance, cashflow)['company_score'] is None


def test_ranking_coverage_includes_unscored_and_labels_market_fallback():
    periods, income, balance, cashflow = _annual_fixture()
    scored = _publish_core(income, balance, cashflow)
    balance['2025-12-31']['CURRENCY_CAP'] = None
    missing = _publish_core(income, balance, cashflow, 2)
    coverage = CompanyQualityMixin._ranking_coverage([scored, missing])
    assert coverage['universe'] == 2 and coverage['ranked'] == 1
    assert coverage['industries'][0]['coverage'] == .5
    assert scored['industry_rank_scope'] == 'market'


def test_anonymous_core_packet_includes_precision_evidence_and_window():
    periods, income, balance, cashflow = _annual_fixture()
    row = _publish_core(income, balance, cashflow)
    packet = CompanyQualityMixin._anonymous_review_packet(row)
    assert len(packet['score']['metrics']) == 12
    assert packet['supplemental_metrics']['roic_5y_median']['weight'] == 0
    assert packet['scoring_window']['growth_years'] == 4
    assert 'pilot_score' not in packet['score']


def test_peer_comparison_exposes_units_without_changing_scores():
    _, income, balance, cashflow = _annual_fixture()
    row = _publish_core(income, balance, cashflow)
    current = row['metrics']['current_ratio_recent']
    assert current['raw_value'] == 1.5
    assert current['comparison']['basis'] == 'absolute_score'
    assert current['comparison']['unit'] == current['peer']['comparison_unit'] == 'score'
    assert current['comparison']['value'] == current['absolute_score']
    assert current['comparison']['winsorized_value'] == current['winsorized_value']
    assert current['comparison']['winsor_lower'] == current['peer']['winsor_lower']
    assert current['peer']['comparison_basis'] == 'absolute_score'
    margin = row['metrics']['adjusted_net_margin_recent']
    assert margin['comparison']['basis'] == 'raw_value'
    assert margin['comparison']['unit'] == margin['unit'] == 'ratio'
    assert margin['comparison']['value'] == margin['raw_value']
    for metric in row['metrics'].values():
        assert math.isclose(metric['metric_score'], math.sqrt(metric['absolute_score'] * metric['relative_score']), abs_tol=.0001)
    assert row['company_score'] == round(sum(m['weight'] * m['metric_score'] / 100 for m in row['metrics'].values()), 2)


def test_zero_denominator_peer_comparison_is_score_not_invented_raw_ratio():
    periods, income, balance, cashflow = _annual_fixture()
    for p in periods:
        balance[p]['TOTAL_CUR_LIAB'] = 0
    row = _publish_core(income, balance, cashflow)
    current = row['metrics']['current_ratio_recent']
    assert current['raw_value'] is None
    assert current['comparison']['basis'] == 'absolute_score'
    assert current['comparison']['unit'] == 'score'
    assert current['comparison']['value'] == 100


def test_anonymous_packet_and_config_explain_attribution_and_cache_schema():
    from artemis.services.bi.company_quality import EVIDENCE_CONTRACT_VERSION, PILOT_VERSION
    _, income, balance, cashflow = _annual_fixture()
    row = _publish_core(income, balance, cashflow)
    packet = CompanyQualityMixin._anonymous_review_packet(row)
    config = BIService().get_company_quality_config()
    assert packet['evidence_contract_version'] == config['evidence_contract_version'] == EVIDENCE_CONTRACT_VERSION
    assert packet['score_method'] == config['score_method']
    assert packet['score_method']['metric_formula'] == 'sqrt(absolute_score * relative_score)'
    assert 'does not reduce score' in packet['score_method']['supplemental_effect']
    assert 'does not change annual score' in packet['score_method']['current_pulse_effect']
    assert EVIDENCE_CONTRACT_VERSION in CompanyQualityMixin._redis_snapshot_key('production', 'amazing_data')
    assert config['version'] == PILOT_VERSION == 'company-quality-operations-v2.0'


def test_ai_review_prompt_separates_scored_and_context_evidence(monkeypatch):
    from types import SimpleNamespace
    from artemis.services import ai_review
    monkeypatch.setattr(ai_review.cfg_mgr, 'get_config', lambda: SimpleNamespace(ai_review=SimpleNamespace(
        enabled=True, api_key_env='CQ_TEST_AI_KEY', model='test/model', temperature=0,
        maximum_output_tokens=500, provider='openrouter')))
    monkeypatch.setenv('CQ_TEST_AI_KEY', 'test-only')
    captured = []
    def fake_post(_config, _key, payload):
        captured.append(payload)
        return {'choices': [{'message': {'content': '{"conclusion":"证据有限"}'}}]}
    monkeypatch.setattr(ai_review.AIReviewService, '_post', staticmethod(fake_post))
    result = ai_review.AIReviewService().review_company_operations({'metrics': {}, 'supplemental_metrics': {}})
    prompt = captured[0]['messages'][0]['content']
    assert 'role=scored' in prompt and '零权重补充证据' in prompt
    assert 'comparison.unit' in prompt and '不另造动能评分' in prompt
    assert '不等于利润真实性' in prompt
    assert result['review']['conclusion'] == '证据有限'


def test_shared_window_rolls_in_may_not_early_disclosure(monkeypatch):
    from datetime import datetime
    from artemis.services.bi import company_quality as module
    class Clock:
        month = 2
        @classmethod
        def now(cls, _zone):
            return datetime(2027, cls.month, 1)
    monkeypatch.setattr(module, 'datetime', Clock)
    assert CompanyQualityMixin._core_window()['start_period'] == '2021-12-31'
    assert CompanyQualityMixin._core_window()['end_period'] == '2025-12-31'
    Clock.month = 5
    assert CompanyQualityMixin._core_window()['start_period'] == '2022-12-31'
    assert CompanyQualityMixin._core_window()['end_period'] == '2026-12-31'


def test_unmapped_company_scores_in_market_without_breaking_industry_filter(monkeypatch):
    periods, income, balance, cashflow = _annual_fixture()
    row = CompanyQualityMixin._calculate_company_record(security={'security_id': 1},
        income=income, balance=balance, cashflow=cashflow, industry=None)
    CompanyQualityMixin._attach_cross_section_scores([row])
    CompanyQualityMixin._attach_company_scores([row])
    assert row['company_score'] is not None and row['industry_rank_scope'] == 'market'
    service = BIService()
    snapshot = {'items': [row], 'generated_at': '2026-10-11T00:00:00Z', 'as_of_period': '2025-12-31'}
    monkeypatch.setattr(service, '_get_company_quality_snapshot', lambda **_: snapshot)
    assert service.get_company_quality_watchlist(industry_category_id=10)['total'] == 0
    assert service.get_company_quality_watchlist()['ranking_coverage']['industries'][0]['category_id'] is None


def test_detail_pulse_roe_baseline_uses_the_core_window(monkeypatch):
    periods, income, balance, cashflow = _annual_fixture()
    row = _publish_core(income, balance, cashflow)
    service = BIService()
    snapshot = {'items': [row], 'by_id': {1: row}, 'generated_at': '2026-10-11T00:00:00Z', 'as_of_period': '2025-12-31'}
    monkeypatch.setattr(service, '_get_company_quality_snapshot', lambda **_: snapshot)
    captured = {}
    def pulse(**kwargs):
        captured.update(kwargs['annual_metrics'])
        return {'current_pulse': {'ttm': {}}}
    monkeypatch.setattr(service, '_build_current_pulse', pulse)
    detail = service.get_company_quality_detail(security_id=1)
    assert captured['adjusted_roe_5y_median'] is row['metrics']['adjusted_roe_recent']
    assert len(detail['metrics']) == 12 and len(detail['supplemental_metrics']) == 8
