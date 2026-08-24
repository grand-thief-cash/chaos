import pandas as pd

from artemis.engines.task_engine.download.opportunity.common import (
    frame_rows,
    observation_date,
    opportunity_start_date,
)
from artemis.engines.task_engine.download.opportunity.sec_capex import OpportunityUSCapex
def test_observation_date_normalizes_month_labels_to_period_end():
    assert observation_date("2026年07月份") == "2026-07-31"
    assert observation_date("202603") == "2026-03-31"
    assert observation_date("2026-08-21") == "2026-08-21"


def test_frame_rows_filters_by_series_cursor():
    frame = pd.DataFrame([
        {"月份": "2026年06月份", "同比增长": 4.0},
        {"月份": "2026年07月份", "同比增长": 4.5},
    ])
    rows = frame_rows(
        frame,
        date_field="月份",
        value_fields={"CN_TEST": "同比增长"},
        identities={"CN_TEST": {"series_id": 15}},
        id_field="series_id",
        date_output_field="observation_date",
        value_output_field="value",
        start_dates={15: "2026-07-01"},
        end_date="2026-07-31",
    )
    assert rows == [{
        "series_id": 15,
        "observation_date": "2026-07-31",
        "value": 4.5,
        "extra_json": {"source_field": "同比增长"},
    }]


def test_explicit_backfill_start_date_bypasses_incremental_cursor():
    assert opportunity_start_date(
        {"start_date": "2024-01-01", "backfill_start_date": "2015-01-01"},
        "2026-08-20",
    ) == "2015-01-01"


def test_regular_start_date_remains_incremental():
    assert opportunity_start_date(
        {"start_date": "2015-01-01"},
        "2026-08-20",
    ) == "2026-08-21"


def test_sec_capex_keeps_earliest_filing_for_comparative_period():
    class Context:
        params = {"start_date": "2024-01-01"}

    units = [
        {"start": "2024-09-29", "end": "2025-06-28", "val": 100, "filed": "2026-07-31", "form": "10-Q", "fy": 2026, "fp": "Q3", "accn": "late"},
        {"start": "2024-09-29", "end": "2025-06-28", "val": 90, "filed": "2025-08-01", "form": "10-Q", "fy": 2025, "fp": "Q3", "accn": "original"},
    ]
    result = {
        "AAPL": {
            "company": {"security_id": 1, "security_name": "Apple"},
            "payload": {"facts": {"us-gaap": {
                "PaymentsToAcquirePropertyPlantAndEquipment": {"units": {"USD": units}},
            }}},
        },
    }
    rows = OpportunityUSCapex().post_process(Context(), result)
    assert len(rows) == 1
    assert rows[0]["actual_ann_date"] == "2025-08-01"
    assert rows[0]["data_json"]["capex"] == 90
    assert rows[0]["data_json"]["period_label"] == "9M YTD"


def test_sec_capex_selects_standard_ytd_context_and_productive_assets_tag():
    class Context:
        params = {"backfill_start_date": "2025-01-01"}

    units = [
        {"start": "2025-07-01", "end": "2026-06-30", "val": 173_028, "filed": "2026-07-31", "form": "10-Q", "fy": 2026, "fp": "Q2", "accn": "ttm"},
        {"start": "2026-01-01", "end": "2026-06-30", "val": 98_411, "filed": "2026-07-31", "form": "10-Q", "fy": 2026, "fp": "Q2", "accn": "ytd"},
        {"start": "2026-04-01", "end": "2026-06-30", "val": 54_208, "filed": "2026-07-31", "form": "10-Q", "fy": 2026, "fp": "Q2", "accn": "quarter"},
    ]
    result = {
        "AMZN": {
            "company": {"security_id": 2, "security_name": "Amazon"},
            "payload": {"facts": {"us-gaap": {
                "PaymentsToAcquireProductiveAssets": {"units": {"USD": units}},
            }}},
        },
    }

    rows = OpportunityUSCapex().post_process(Context(), result)

    assert len(rows) == 1
    assert rows[0]["data_json"]["capex"] == 98_411
    assert rows[0]["data_json"]["tag"] == "PaymentsToAcquireProductiveAssets"
    assert rows[0]["data_json"]["period_label"] == "6M YTD"
    assert rows[0]["data_json"]["duration_days"] == 181
