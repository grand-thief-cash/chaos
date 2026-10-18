from datetime import date
import pytest
from artemis.services.macro_sources import (
    batch_quotes,
    brent_quote,
    fred_rows,
    collect,
    yield_daily,
)


def test_eastmoney_quote_precision_time_and_identity():
    rows = batch_quotes(
        {
            "data": {
                "diff": [
                    {
                        "f12": "US10Y",
                        "f14": "美国10年期国债收益率",
                        "f13": 171,
                        "f124": 1792187207,
                        "f2": 5.0811,
                        "f18": 5.0684,
                    }
                ]
            }
        }
    )
    assert rows[0]["value"] == 5.0811
    assert rows[0]["observed_at"].startswith("2026-10-16")
    assert rows[0]["metadata"]["previous_close"] == 5.0684
    with pytest.raises(ValueError):
        batch_quotes({"data": {"diff": [{"f12": "US10Y", "f14": "美国国债价格"}]}})


def test_brent_is_future_not_cfd_and_uses_source_time():
    row = brent_quote(
        {
            "list": [
                {
                    "dm": "B00Y",
                    "name": "布伦特原油当月连续",
                    "utime": 1792188000,
                    "p": 109.95,
                    "zjsj": 105.92,
                }
            ]
        }
    )[0]
    assert row["metadata"]["instrument"] == "B00Y"
    assert row["metadata"]["baseline_type"] == "previous_settlement"
    assert row["value"] == 109.95


def test_fred_missing_value_is_not_forward_filled():
    rows = fred_rows(
        "observation_date,DGS10\n2026-10-12,\n2026-10-13,5.21\n",
        "DGS10",
        date(2026, 10, 1),
    )
    assert len(rows) == 1 and rows[0]["value"] == 5.21


def test_quote_failure_still_downloads_daily_yield():
    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {
                "result": {
                    "data": [{"SOLAR_DATE": "2026-10-16 00:00:00", "EMG00001310": 5.09}]
                }
            }

    def get(url, **kwargs):
        if "datacenter-web" not in url:
            raise ConnectionError("source failure")
        return Response()

    rows, errors = collect("quotes", get=get)
    assert rows[0]["series_code"] == "US10Y_DAILY" and "batch_quote" in errors


def test_no_source_success_is_a_failed_task():
    def get(*a, **k):
        raise ConnectionError("offline")

    with pytest.raises(RuntimeError):
        collect("quotes", get=get)
