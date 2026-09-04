from __future__ import annotations

from types import SimpleNamespace

import pandas as pd

from artemis.consts import DeptServices
from artemis.engines.task_engine.download.zh._amazing_data_industry_batch import (
    fetch_industry_frames,
    quarantine_corrupt_cache,
)
from artemis.engines.task_engine.download.zh.index_zh_a_option_qvix import (
    _validated_qvix_frame,
)
from artemis.engines.task_engine.download.zh.option_zh_a_daily_stats import (
    OptionZhADailyStats, OptionZhADailyStatsChild,
)
from artemis.engines.task_engine.download.zh.stock_zh_a_industry_weight_swhy_parent import (
    StockZHAIndustryWeightSWHY,
)


class _Logger:
    def __init__(self):
        self.events = []

    def info(self, event):
        self.events.append(event)

    def warning(self, event):
        self.events.append(event)


def _ctx(params=None, phoenix=None):
    failures = []
    ctx = SimpleNamespace(
        params=params or {},
        stats={},
        dept_http=({DeptServices.PHOENIXA: phoenix} if phoenix else {}),
        run_id="incremental-test",
        logger=_Logger(),
        fail=lambda message, **kwargs: failures.append((message, kwargs)),
    )
    ctx.failures = failures
    return ctx


def test_qvix_rejects_stale_frame_for_material_backlog():
    stale = pd.DataFrame([
        {
            "date": "2026-05-29",
            "open": 1,
            "high": 2,
            "low": 0.5,
            "close": 1.5,
        },
        {
            "date": "2026-09-04",
            "open": "#NAME?",
            "high": "#NAME?",
            "low": "#NAME?",
            "close": "#NAME?",
        },
    ])

    try:
        _validated_qvix_frame(
            "300INDEX",
            lambda: stale,
            "2015-02-09",
            "2026-09-04",
            5,
        )
    except ValueError as exc:
        assert "source is stale" in str(exc)
    else:
        raise AssertionError("stale QVIX response must be retried")


def test_option_stats_exhaustion_fails_exact_date(monkeypatch):
    def unavailable(*_args, **_kwargs):
        raise RuntimeError("temporary provider failure")

    monkeypatch.setattr(
        "artemis.engines.task_engine.download.zh.option_zh_a_daily_stats.OPTION_APIS",
        {"SSE": ("option_daily_stats_sse", unavailable)},
    )
    ctx = _ctx({
        "pending_requests": [{
            "exchange": "SSE",
            "fallback_date": "2026-09-03",
            "api_date": "20260903",
        }],
        "request_interval_seconds": 0,
        "request_jitter_seconds": 0,
        "request_retry_attempts": 2,
    })

    OptionZhADailyStatsChild().execute(ctx)

    assert len(ctx.failures) == 1
    assert "2026-09-03" in ctx.failures[0][0]


def test_option_stats_plans_only_actual_trading_days(monkeypatch):
    class Phoenix:
        @staticmethod
        def get_option_daily_stats_last_updates(_exchanges):
            return {"SSE": "2015-02-17"}

    calendar = pd.DataFrame({
        "trade_date": pd.to_datetime([
            "2015-02-17",
            "2015-02-25",
            "2015-02-26",
            "2015-02-27",
        ]),
    })
    monkeypatch.setattr(
        "artemis.engines.task_engine.download.zh.option_zh_a_daily_stats."
        "ak.tool_trade_date_hist_sina",
        lambda: calendar,
    )
    ctx = _ctx({
        "exchanges": ["SSE"],
        "start_date": "2015-02-09",
        "end_date": "2015-02-27",
        "max_days_per_run": 10,
        "request_interval_seconds": 0,
        "request_jitter_seconds": 0,
    }, phoenix=Phoenix())

    OptionZhADailyStats().load_dynamic_parameters(ctx)

    assert [item["fallback_date"] for item in ctx.params["pending_requests"]] == [
        "2015-02-25", "2015-02-26", "2015-02-27",
    ]


def test_industry_batch_splits_and_preserves_successful_siblings(tmp_path):
    calls = []

    def fetcher(codes, **_kwargs):
        calls.append(list(codes))
        if "BAD.SI" in codes:
            raise RuntimeError("query failed")
        return {
            code: pd.DataFrame([{"INDEX_CODE": code}])
            for code in codes
        }

    ctx = _ctx({
        "sdk_retry_attempts": 1,
        "sdk_retry_initial_backoff_seconds": 0,
    })
    rows, failures = fetch_industry_frames(
        ctx,
        fetcher,
        dataset="industry_daily",
        codes=["GOOD1.SI", "BAD.SI", "GOOD2.SI"],
        cache_dir=str(tmp_path),
        date_kwargs={},
    )

    assert set(rows) == {"GOOD1.SI", "GOOD2.SI"}
    assert failures == [{"code": "BAD.SI", "error": "query failed"}]
    assert calls[0] == ["GOOD1.SI", "BAD.SI", "GOOD2.SI"]
    assert ["BAD.SI"] in calls


def test_corrupt_cache_quarantine_is_exact_and_generic(tmp_path):
    cache_dir = tmp_path / "amazing_data"
    folder = cache_dir / "infodata" / "industry_weight"
    folder.mkdir(parents=True)
    bad = folder / "850121.SI.h5"
    good = folder / "850122.SI.h5"
    bad.write_bytes(b"bad")
    good.write_bytes(b"good")
    ctx = _ctx()

    moved = quarantine_corrupt_cache(
        ctx,
        str(cache_dir),
        "industry_weight",
        ["850121.SI", "850122.SI"],
        RuntimeError(
            "Attribute 'block1_items_variety' does not exist in node: "
            "'/850121.SI'"
        ),
    )

    assert not bad.exists()
    assert good.read_bytes() == b"good"
    assert len(moved) == 1
    assert ".corrupt." in moved[0]


def test_industry_parent_uses_one_watermark_call_and_skips_inactive():
    class Phoenix:
        def __init__(self):
            self.calls = []

        def query_industry_categories(self, **_kwargs):
            return {"list": [
                {"index_code": "ACTIVE1.SI", "attrs": '{"is_pub": 1}'},
                {"index_code": "OLD.SI", "attrs": '{"is_pub": 0}'},
                {"index_code": "ACTIVE2.SI", "attrs": '{"is_pub": 1}'},
            ]}

        def get_industry_weight_last_updates(self, codes, **_kwargs):
            self.calls.append(list(codes))
            return {
                "ACTIVE1.SI": "2026-09-03",
                "ACTIVE2.SI": "2026-09-01",
            }

    phoenix = Phoenix()
    ctx = _ctx({
        "start_date": "2010-01-01",
        "end_date": "2026-09-03",
        "current_only": False,
        "codes_per_child": 10,
    }, phoenix)

    specs = StockZHAIndustryWeightSWHY().plan(ctx)

    assert phoenix.calls == [["ACTIVE1.SI", "ACTIVE2.SI"]]
    assert ctx.stats["inactive_industries_skipped"] == 1
    assert ctx.stats["industry_codes_caught_up"] == 1
    assert len(specs) == 1
    assert specs[0]["params"]["index_codes"] == ["ACTIVE2.SI"]
    assert specs[0]["params"]["start_date"] == "2026-09-02"
    assert ctx.params["fail_after_child_failures"] is True
