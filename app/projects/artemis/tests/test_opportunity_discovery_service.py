from artemis.services.opportunity_discovery import (
    build_capex_change_summary,
    build_change_summary,
)


def test_change_summary_reports_coverage_and_horizons():
    rows = [
        {"observation_date": "2025-06-30", "value": 80},
        {"observation_date": "2026-03-31", "value": 90},
        {"observation_date": "2026-05-31", "value": 95},
        {"observation_date": "2026-06-30", "value": 100},
    ]

    summary = build_change_summary(
        rows,
        date_field="observation_date",
        value_field="value",
        domain="macro",
        identity_id=1,
        source="fred",
        name="Test",
        code="TEST",
        unit="index",
    )

    assert summary["coverage"]["row_count"] == 4
    assert summary["coverage"]["first_date"] == "2025-06-30"
    assert summary["latest"] == {"date": "2026-06-30", "value": 100.0}
    assert summary["changes"]["previous"]["absolute_change"] == 5.0
    assert summary["changes"]["1m"]["reference_date"] == "2026-05-31"
    assert summary["changes"]["3m"]["percent_change"] == 100 / 9
    assert summary["changes"]["12m"]["percent_change"] == 25.0
    assert summary["direction"] == "up"
    assert summary["primary_period"] == "3m"


def test_change_summary_deduplicates_dates_and_handles_empty_rows():
    summary = build_change_summary(
        [],
        date_field="quote_date",
        value_field="price",
        domain="spot",
        identity_id=2,
        source="akshare",
    )

    assert summary["coverage"]["row_count"] == 0
    assert summary["latest"] is None
    assert summary["direction"] == "unknown"


def test_capex_summary_compares_same_fiscal_period_despite_calendar_day_shift():
    rows = [
        {
            "start": "2024-09-29", "end": "2025-06-28", "capex": 90,
            "form": "10-Q", "fy": 2025, "fp": "Q3", "duration_days": 273,
            "period_kind": "ytd", "period_label": "9M YTD",
        },
        {
            "start": "2025-09-28", "end": "2026-06-27", "capex": 100,
            "form": "10-Q", "fy": 2026, "fp": "Q3", "duration_days": 273,
            "period_kind": "ytd", "period_label": "9M YTD",
        },
    ]

    summary = build_capex_change_summary(
        rows, identity_id=1, source="sec", name="Apple", code="AAPL",
    )

    assert summary["latest"]["period_label"] == "9M YTD"
    assert summary["comparison_status"] == "aligned"
    assert summary["changes"]["12m"]["reference_date"] == "2025-06-28"
    assert summary["changes"]["12m"]["percent_change"] == 100 / 9
    assert summary["changes"]["previous"] is None


def test_capex_summary_refuses_mismatched_cumulative_period():
    rows = [
        {
            "start": "2025-01-01", "end": "2025-03-31", "capex": 50,
            "form": "10-Q", "fy": 2025, "fp": "Q1", "duration_days": 90,
            "period_kind": "ytd", "period_label": "3M YTD",
        },
        {
            "start": "2026-01-01", "end": "2026-06-30", "capex": 100,
            "form": "10-Q", "fy": 2026, "fp": "Q2", "duration_days": 181,
            "period_kind": "ytd", "period_label": "6M YTD",
        },
    ]

    summary = build_capex_change_summary(
        rows, identity_id=2, source="sec", name="Test", code="TEST",
    )

    assert summary["comparison_status"] == "unavailable"
    assert summary["changes"]["12m"] is None
    assert summary["direction"] == "unknown"
