from __future__ import annotations

import json
from importlib import import_module

import pandas as pd

from artemis.consts import DeptServices
from artemis.engines.task_engine.download.risk_download_utils import (
    incremental_start_date,
    optional_vpn_akshare_call,
    optional_vpn_http_get,
    quantcoda_fx_daily,
    within_date_range,
    yahoo_chart_daily,
)
from artemis.engines.task_engine.download.us.stock_us_daily import StockUSDaily
from artemis.engines.task_engine.download.us.stock_us_list import StockUSList
from artemis.engines.task_engine.download.hk.stock_hk_daily import StockHKDaily
from artemis.engines.task_engine.download.hk.stock_hk_list import StockHKList
from artemis.engines.task_engine.download.zh.index_zh_a_daily import (
    IndexZhADaily,
    IndexZhADailyChild,
)
from artemis.engines.task_engine.download.zh.index_zh_a_option_qvix import (
    IndexZhAOptionQVIX,
)
from artemis.engines.task_engine.download.zh.option_zh_a_daily_stats import (
    OptionZhADailyStats,
)
from artemis.engines.task_engine.download.zh.stock_zh_a_hsgt_hist import (
    StockZhAHsgtHist,
)
from artemis.engines.task_engine.download.zh.stock_zh_a_margin_summary import (
    StockZhAMarginSummary,
)
from artemis.engines.task_engine.download.zh.stock_zh_a_disclosure_schedule import (
    StockZhADisclosureSchedule,
    disclosure_periods,
)
from artemis.engines.task_engine.download.zh.stock_zh_a_list import (
    SECURITY_TYPE_SPECS,
    StockZHAList,
)
from artemis.engines.task_engine.download.zh.stock_zh_a_notice import StockZhANotice
from artemis.engines.task_engine.download.zh.utils import get_security_map_for_task


bar_utils = import_module(
    "artemis.engines.task_engine.download.global.bar_utils",
)
configured_specs = bar_utils.configured_specs
resolve_bar_specs = bar_utils.resolve_bar_specs
sink_bars_by_asset_type = bar_utils.sink_bars_by_asset_type
GlobalCommodityDaily = import_module(
    "artemis.engines.task_engine.download.global.commodity_daily",
).GlobalCommodityDaily
GlobalIndexDaily = import_module(
    "artemis.engines.task_engine.download.global.index_daily",
).GlobalIndexDaily
GlobalFxDailyChild = import_module(
    "artemis.engines.task_engine.download.global.fx_daily",
).GlobalFxDailyChild
GlobalRateDaily = import_module(
    "artemis.engines.task_engine.download.global.rate_daily",
).GlobalRateDaily
GlobalSecurityList = import_module(
    "artemis.engines.task_engine.download.global.security_list",
).GlobalSecurityList


class FakeLogger:
    def info(self, _message):
        pass

    def warning(self, _message):
        pass


class FakeCtx:
    def __init__(self, params=None):
        self.params = params or {}
        self.run_id = "risk-test"
        self.logger = FakeLogger()
        self.stats = {}


def test_optional_vpn_call_prefers_direct_route(monkeypatch):
    ctx = FakeCtx({
        "request_interval_seconds": 0,
        "request_jitter_seconds": 0,
        "vpn_proxy_urls": ["http://192.168.31.170:7890"],
    })
    frame = pd.DataFrame([{"代码": "105.NVDA"}])

    def unexpected_proxy_call(*_args, **_kwargs):
        raise AssertionError("proxy fallback must not run after direct success")

    monkeypatch.setattr(
        "artemis.engines.task_engine.download.risk_download_utils._call_akshare_in_subprocess",
        unexpected_proxy_call,
    )
    result = optional_vpn_akshare_call(
        ctx,
        "stock_us_spot_em",
        "stock_us_spot_em",
        direct_func=lambda: frame,
    )

    assert result is frame
    assert ctx.stats["network_routes"]["stock_us_spot_em"] == "direct"
    assert "vpn_unavailable" not in ctx.stats


def test_optional_vpn_call_uses_isolated_proxy_fallback(monkeypatch):
    ctx = FakeCtx({
        "request_interval_seconds": 0,
        "request_jitter_seconds": 0,
        "vpn_proxy_urls": ["http://192.168.31.170:7890"],
    })
    frame = pd.DataFrame([{"代码": "105.NVDA"}])
    monkeypatch.setattr(
        "artemis.engines.task_engine.download.risk_download_utils._call_akshare_in_subprocess",
        lambda *_args, **_kwargs: (frame, None),
    )

    def direct_failure():
        raise RuntimeError("direct route unavailable")

    result = optional_vpn_akshare_call(
        ctx,
        "stock_us_spot_em",
        "stock_us_spot_em",
        direct_func=direct_failure,
    )

    assert result is frame
    assert ctx.stats["network_routes"]["stock_us_spot_em"] == (
        "proxy:192.168.31.170:7890"
    )
    assert "vpn_unavailable" not in ctx.stats


def test_optional_vpn_call_marks_unavailable_without_failing_service(monkeypatch):
    ctx = FakeCtx({
        "request_interval_seconds": 0,
        "request_jitter_seconds": 0,
        "vpn_proxy_urls": ["http://192.168.31.170:7890"],
    })
    monkeypatch.setattr(
        "artemis.engines.task_engine.download.risk_download_utils._call_akshare_in_subprocess",
        lambda *_args, **_kwargs: (None, "proxy route unavailable"),
    )

    result = optional_vpn_akshare_call(
        ctx,
        "stock_us_spot_em",
        "stock_us_spot_em",
        direct_func=lambda: None,
    )

    assert result is None
    assert ctx.stats["network_routes"]["stock_us_spot_em"] == "unavailable"
    assert ctx.stats["vpn_unavailable"] is True


def test_optional_vpn_http_get_uses_per_request_proxy(monkeypatch):
    ctx = FakeCtx({
        "request_interval_seconds": 0,
        "request_jitter_seconds": 0,
        "vpn_proxy_urls": ["http://192.168.31.170:7890"],
    })
    seen = []

    def fake_request(_url, **kwargs):
        seen.append(kwargs["proxy_url"])
        if kwargs["proxy_url"] is None:
            raise RuntimeError("direct route unavailable")
        return {"ok": True}

    monkeypatch.setattr(
        "artemis.engines.task_engine.download.risk_download_utils._request_http_payload",
        fake_request,
    )
    result = optional_vpn_http_get(
        ctx,
        "yahoo_chart:NVDA",
        "https://query1.finance.yahoo.com/example",
        response_type="json",
    )

    assert result == {"ok": True}
    assert seen == [None, "http://192.168.31.170:7890"]
    assert ctx.stats["network_routes"]["yahoo_chart:NVDA"] == (
        "proxy:192.168.31.170:7890"
    )


def test_optional_vpn_http_get_can_require_vpn_without_direct_probe(monkeypatch):
    ctx = FakeCtx({
        "request_interval_seconds": 0,
        "request_jitter_seconds": 0,
        "vpn_direct_attempts": 0,
        "vpn_proxy_urls": ["http://192.168.31.170:7890"],
    })
    seen = []

    def fake_request(_url, **kwargs):
        seen.append(kwargs["proxy_url"])
        return {"ok": True}

    monkeypatch.setattr(
        "artemis.engines.task_engine.download.risk_download_utils._request_http_payload",
        fake_request,
    )
    result = optional_vpn_http_get(
        ctx,
        "yahoo_chart:NVDA",
        "https://query1.finance.yahoo.com/example",
        response_type="json",
    )

    assert result == {"ok": True}
    assert seen == ["http://192.168.31.170:7890"]


def test_yahoo_chart_daily_normalizes_ohlcv(monkeypatch):
    timestamps = [
        int(pd.Timestamp("2024-08-01 13:30:00", tz="UTC").timestamp()),
        int(pd.Timestamp("2024-08-02 13:30:00", tz="UTC").timestamp()),
    ]
    payload = {
        "chart": {
            "error": None,
            "result": [{
                "meta": {
                    "symbol": "NVDA",
                    "exchangeTimezoneName": "America/New_York",
                    "chartPreviousClose": 99,
                },
                "timestamp": timestamps,
                "indicators": {"quote": [{
                    "open": [100, 102],
                    "high": [103, 105],
                    "low": [98, 101],
                    "close": [102, 104],
                    "volume": [1000, 1200],
                }]},
            }],
        },
    }
    monkeypatch.setattr(
        "artemis.engines.task_engine.download.risk_download_utils.optional_vpn_http_get",
        lambda *_args, **_kwargs: payload,
    )
    frame = yahoo_chart_daily(
        FakeCtx(),
        "yahoo_chart:NVDA",
        "NVDA",
        "2024-08-01",
        "2024-08-02",
    )

    assert frame is not None
    assert frame["日期"].tolist() == ["2024-08-01", "2024-08-02"]
    assert frame["收盘"].tolist() == [102, 104]
    assert frame["昨收"].tolist() == [99.0, 102.0]
    assert frame["成交量"].tolist() == [1000, 1200]


def test_quantcoda_fx_daily_normalizes_bid_and_filters_micro_sessions(monkeypatch):
    seen = {}

    class FakeQuantCoda:
        def __init__(self, *, token, base_url, timeout):
            seen.update(token=token, base_url=base_url, timeout=timeout)

        def fx_daily(self, **kwargs):
            seen["params"] = kwargs
            return pd.DataFrame([
                {
                    "symbol": "USDCNH.FXCM",
                    "trade_date": "20260901",
                    "bid_open": 6.71,
                    "bid_high": 6.73,
                    "bid_low": 6.70,
                    "bid_close": 6.72,
                    "tick_qty": 60000,
                },
                {
                    "symbol": "USDCNH.FXCM",
                    "trade_date": "20260830",
                    "bid_open": 6.70,
                    "bid_high": 6.71,
                    "bid_low": 6.69,
                    "bid_close": 6.70,
                    "tick_qty": 50000,
                },
                {
                    "symbol": "USDCNH.FXCM",
                    "trade_date": "20260829",
                    "bid_open": 6.70,
                    "bid_high": 6.71,
                    "bid_low": 6.69,
                    "bid_close": 6.70,
                    "tick_qty": 50,
                },
                {
                    "symbol": "USDCNH.FXCM",
                    "trade_date": "20260831",
                    "bid_open": 6.69,
                    "bid_high": 6.72,
                    "bid_low": 6.68,
                    "bid_close": 6.71,
                    "tick_qty": 55000,
                },
            ])

    monkeypatch.setenv("QUANTCODA_TOKEN", "test-token")
    monkeypatch.setattr("quantcoda.client.QuantCoda", FakeQuantCoda)
    ctx = FakeCtx({
        "request_interval_seconds": 0,
        "request_jitter_seconds": 0,
        "quantcoda_retry_attempts": 1,
    })
    frame = quantcoda_fx_daily(
        ctx,
        "quantcoda_fx_daily:USDCNH.FXCM",
        "USDCNH.FXCM",
        "2026-09-01",
        "2026-09-02",
        price_side="bid",
        min_tick_qty=1000,
    )

    assert frame is not None
    assert seen == {
        "token": "test-token",
        "base_url": "https://quantcoda.com",
        "timeout": 30.0,
        "params": {
            "symbol": "USDCNH.FXCM",
            "start_date": "20260825",
            "end_date": "20260902",
        },
    }
    assert frame["日期"].tolist() == [
        "2026-08-30", "2026-08-31", "2026-09-01",
    ]
    assert frame["开盘"].tolist() == [6.70, 6.69, 6.71]
    assert frame["收盘"].tolist() == [6.70, 6.71, 6.72]
    assert pd.isna(frame["昨收"].iloc[0])
    assert frame["昨收"].iloc[1] == 6.70
    assert frame["成交量"].tolist() == [None, None, None]
    assert ctx.stats["quantcoda_low_activity_rows_dropped"] == 1
    assert ctx.stats["network_routes"][
        "quantcoda_fx_daily:USDCNH.FXCM"
    ] == "direct"


def test_quantcoda_fx_daily_fails_closed_without_token(monkeypatch):
    monkeypatch.delenv("QUANTCODA_TOKEN", raising=False)
    ctx = FakeCtx()

    frame = quantcoda_fx_daily(
        ctx,
        "quantcoda_fx_daily:USDCNH.FXCM",
        "USDCNH.FXCM",
        "2026-09-01",
        "2026-09-02",
    )

    assert frame is None
    assert ctx.stats["network_routes"][
        "quantcoda_fx_daily:USDCNH.FXCM"
    ] == "configuration-error"


def test_global_fx_child_dispatches_quantcoda_source(monkeypatch):
    seen = {}
    source_frame = pd.DataFrame(columns=[
        "日期", "开盘", "最高", "最低", "收盘",
        "昨收", "涨跌幅", "成交量", "成交额",
    ])

    def fake_download(_ctx, label, symbol, start_date, end_date, **kwargs):
        seen.update(
            label=label,
            symbol=symbol,
            start_date=start_date,
            end_date=end_date,
            **kwargs,
        )
        return source_frame

    module = import_module(
        "artemis.engines.task_engine.download.global.fx_daily",
    )
    monkeypatch.setattr(module, "quantcoda_fx_daily", fake_download)
    ctx = FakeCtx({
        "end_date": "2026-09-05",
        "pending_specs": [{
            "symbol": "USDCNH",
            "source_api": "quantcoda_fx_daily",
            "source_symbol": "USDCNH.FXCM",
            "source_price_side": "bid",
            "min_tick_qty": 1000,
            "effective_start_date": "2012-02-18",
        }],
    })

    result = GlobalFxDailyChild().execute(ctx)

    assert result["USDCNH"]["frame"] is source_frame
    assert seen == {
        "label": "quantcoda_fx_daily:USDCNH.FXCM",
        "symbol": "USDCNH.FXCM",
        "start_date": "2012-02-18",
        "end_date": "2026-09-05",
        "price_side": "bid",
        "min_tick_qty": 1000,
        "base_url": "https://quantcoda.com",
    }
    assert ctx.stats["failed_symbol_count"] == 0


def test_within_date_range_incremental_overrides_historical_start():
    today = pd.Timestamp.now().normalize()
    old = (today - pd.Timedelta(days=30)).strftime("%Y-%m-%d")
    recent = (today - pd.Timedelta(days=2)).strftime("%Y-%m-%d")
    params = {"mode": "incremental", "lookback_days": 10, "start_date": "2015-01-01"}
    assert within_date_range(recent, params)
    assert not within_date_range(old, params)


def test_incremental_start_uses_max_of_config_and_last_update_plus_one():
    assert incremental_start_date(
        "2026-07-01", "2026-07-10", "2015-01-01",
    ) == "2026-07-11"
    assert incremental_start_date(
        "2026-07-20", "2026-07-10", "2015-01-01",
    ) == "2026-07-20"
    assert incremental_start_date(
        None, None, "2015-01-01",
    ) == "2015-01-01"


def test_index_zh_a_post_process_preserves_optional_null():
    task = IndexZhADaily()
    task._security_by_code = {
        "000300.SH": {"security_id": 7, "symbol": "000300"},
    }
    frame = pd.DataFrame([{
        "kline_time": "2026-07-27",
        "open": 4000,
        "high": 4050,
        "low": 3980,
        "close": 4020,
        "volume": None,
        "amount": 123.0,
    }])
    rows = task.post_process(FakeCtx(), {"000300.SH": frame})
    assert rows == [{
        "security_id": 7,
        "trade_date": "2026-07-27",
        "symbol": "000300",
        "open": 4000.0,
        "high": 4050.0,
        "low": 3980.0,
        "close": 4020.0,
        "volume": None,
        "amount": 123,
        "preclose": None,
        "pct_chg": None,
    }]


def test_security_registry_task_supports_documented_identity_families():
    assert {
        "stock", "index", "etf", "cb", "hk_connect", "repo", "futures", "option",
    } <= set(SECURITY_TYPE_SPECS)
    frame = pd.DataFrame(
        [{"symbol": "上证指数"}],
        index=pd.Index(["000001.SH"], name="code"),
    )
    rows = StockZHAList._rows_from_code_info(
        frame,
        SECURITY_TYPE_SPECS["index"],
        "ALL",
    )
    assert rows == [{
        "symbol": "000001",
        "name": "上证指数",
        "exchange": "SH",
        "asset_type": "index",
        "market": "zh_a",
        "status": "active",
    }]


def test_security_registry_task_can_limit_identity_snapshot_to_sh_and_sz():
    frame = pd.DataFrame(
        [
            {"symbol": "上证样本"},
            {"symbol": "深证样本"},
            {"symbol": "北证样本"},
        ],
        index=pd.Index(["600000.SH", "000001.SZ", "430047.BJ"], name="code"),
    )

    rows = StockZHAList._rows_from_code_info(
        frame,
        SECURITY_TYPE_SPECS["stock"],
        ["SH", "SZ"],
    )

    assert [row["exchange"] for row in rows] == ["SH", "SZ"]


def test_registry_based_downloads_forward_exchange_filters_to_phoenixa():
    class Phoenix:
        def __init__(self):
            self.exchanges = None

        def get_securities(self, **kwargs):
            self.exchanges = kwargs.get("exchanges")
            return {
                1: {"security_id": 1, "symbol": "600000", "exchange": "SH"},
            }

    phoenix = Phoenix()
    ctx = FakeCtx({"exchanges": ["SH", "SZ"]})
    ctx.dept_http = {DeptServices.PHOENIXA: phoenix}

    securities = get_security_map_for_task(ctx)

    assert phoenix.exchanges == ["SH", "SZ"]
    assert list(securities) == ["600000.SH"]


def test_security_registry_task_only_upserts_changed_identities():
    downloaded = [
        {
            "symbol": "000001", "name": "上证指数", "exchange": "SH",
            "asset_type": "index", "market": "zh_a", "status": "active",
        },
        {
            "symbol": "000300", "name": "沪深300", "exchange": "SH",
            "asset_type": "index", "market": "zh_a", "status": "active",
        },
    ]
    existing = {
        ("index", "zh_a"): {
            ("SH", "000001"): {
                "symbol": "000001", "name": "上证指数", "exchange": "SH",
                "asset_type": "index", "market": "zh_a", "status": "active",
            },
        },
    }
    assert StockZHAList._changed_rows(downloaded, existing) == [downloaded[1]]


def test_index_zh_a_has_no_code_default_and_uses_registry_watermarks():
    class Phoenix:
        def get_securities(self, **_kwargs):
            return {
                11: {
                    "security_id": 11, "symbol": "000001",
                    "exchange": "SH", "asset_type": "index", "market": "zh_a",
                },
            }

        def get_bars_last_update(self, **_kwargs):
            return {11: "2026-07-27"}

    task = IndexZhADaily()
    assert task._index_codes({}) == []
    ctx = FakeCtx({
        "indexes": ["000001.SH"],
        "start_date": "2026-07-01",
    })
    ctx.dept_http = {DeptServices.PHOENIXA: Phoenix()}
    task.load_dynamic_parameters(ctx)
    assert ctx.params["effective_start_dates"] == {
        "000001.SH": "2026-07-28",
    }
    assert ctx.params["pending_index_codes"] == ["000001.SH"]
    assert task._security_by_code["000001.SH"]["security_id"] == 11


def test_index_zh_a_noop_watermark_skips_market_client():
    class Phoenix:
        def get_securities(self, **_kwargs):
            return {
                11: {
                    "security_id": 11, "symbol": "000001",
                    "exchange": "SH", "asset_type": "index", "market": "zh_a",
                },
            }

        def get_bars_last_update(self, **_kwargs):
            return {11: "2026-07-28"}

    task = IndexZhADaily()
    ctx = FakeCtx({
        "indexes": ["000001.SH"],
        "start_date": "2026-07-01",
        "end_date": "2026-07-28",
    })
    ctx.dept_http = {DeptServices.PHOENIXA: Phoenix()}
    task.load_dynamic_parameters(ctx)
    assert ctx.params["pending_index_codes"] == []
    task.before_execute(ctx)
    assert not hasattr(task, "_market_data")
    assert task.execute(ctx) == {}


def test_index_zh_a_replay_start_overrides_watermark():
    class Phoenix:
        def get_securities(self, **_kwargs):
            return {
                11: {
                    "security_id": 11, "symbol": "000001",
                    "exchange": "SH", "asset_type": "index", "market": "zh_a",
                },
            }

        def get_bars_last_update(self, **_kwargs):
            return {11: "2026-09-02"}

    task = IndexZhADaily()
    ctx = FakeCtx({
        "indexes": ["000001.SH"],
        "start_date": "2010-01-01",
        "replay_start_date": "2010-01-01",
    })
    ctx.dept_http = {DeptServices.PHOENIXA: Phoenix()}
    task.load_dynamic_parameters(ctx)
    assert ctx.params["effective_start_dates"] == {
        "000001.SH": "2010-01-01",
    }
    assert ctx.params["pending_index_codes"] == ["000001.SH"]


def test_index_zh_a_replay_start_cannot_precede_configured_start():
    class Phoenix:
        def get_securities(self, **_kwargs):
            return {
                11: {
                    "security_id": 11, "symbol": "000001",
                    "exchange": "SH", "asset_type": "index", "market": "zh_a",
                },
            }

        def get_bars_last_update(self, **_kwargs):
            return {}

    task = IndexZhADaily()
    ctx = FakeCtx({
        "indexes": ["000001.SH"],
        "start_date": "2015-01-01",
        "replay_start_date": "2010-01-01",
    })
    ctx.dept_http = {DeptServices.PHOENIXA: Phoenix()}
    task.load_dynamic_parameters(ctx)
    assert ctx.params["effective_start_dates"] == {
        "000001.SH": "2015-01-01",
    }


class _RecordingMarket:
    """Fake AmazingData MarketData capturing one row per query window."""

    def __init__(self):
        self.calls = []

    def query_kline(self, codes, begin_date, end_date, period):
        self.calls.append((tuple(codes), begin_date, end_date))
        frames = {}
        for code in codes:
            frames[code.upper()] = pd.DataFrame(
                {
                    "open": [1.0],
                    "high": [2.0],
                    "low": [0.5],
                    "close": [1.5],
                    "volume": [100],
                    "amount": [150],
                },
                index=pd.DatetimeIndex(
                    [pd.to_datetime(str(begin_date), format="%Y%m%d")],
                    name="kline_time",
                ),
            )
        return frames


def test_index_zh_a_execute_splits_long_ranges_into_windows():
    task = IndexZhADailyChild()
    market = _RecordingMarket()
    task._market_data = market
    task._security_by_code = {
        "000001.SH": {"security_id": 11, "symbol": "000001"},
    }
    ctx = FakeCtx({
        "pending_index_codes": ["000001.SH"],
        "effective_start_dates": {"000001.SH": "2010-01-01"},
        "end_date": "2013-01-01",
        "replay_window_days": 365,
    })
    result = task.execute(ctx)
    assert [call[1:] for call in market.calls] == [
        (20100101, 20101231),
        (20110101, 20111231),
        (20120101, 20121230),
        (20121231, 20130101),
    ]
    merged = result["000001.SH"]
    assert len(merged) == 4
    bars = task.post_process(ctx, result)
    assert len(bars) == 4
    assert {bar["trade_date"] for bar in bars} == {
        "2010-01-01", "2011-01-01", "2012-01-01", "2012-12-31",
    }


def test_index_zh_a_execute_short_range_stays_single_query():
    task = IndexZhADailyChild()
    market = _RecordingMarket()
    task._market_data = market
    task._security_by_code = {
        "000001.SH": {"security_id": 11, "symbol": "000001"},
    }
    ctx = FakeCtx({
        "pending_index_codes": ["000001.SH"],
        "effective_start_dates": {"000001.SH": "2026-09-01"},
        "end_date": "2026-09-02",
    })
    result = task.execute(ctx)
    assert len(market.calls) == 1
    assert market.calls[0][1:] == (20260901, 20260902)
    assert len(result["000001.SH"]) == 1


def test_index_zh_a_execute_fails_closed_on_invalid_window_days():
    task = IndexZhADailyChild()
    task._market_data = _RecordingMarket()
    task._security_by_code = {
        "000001.SH": {"security_id": 11, "symbol": "000001"},
    }
    ctx = FakeCtx({
        "pending_index_codes": ["000001.SH"],
        "effective_start_dates": {"000001.SH": "2026-09-01"},
        "end_date": "2026-09-02",
        "replay_window_days": 0,
    })
    try:
        task.execute(ctx)
    except ValueError as exc:
        assert "replay_window_days" in str(exc)
    else:
        raise AssertionError("expected ValueError for replay_window_days=0")


def test_cn_margin_summary_skips_missing_without_zero_fill():
    task = StockZhAMarginSummary()
    frame = pd.DataFrame([{
        "TRADE_DATE": "2026-07-27",
        "SUM_BORROW_MONEY_BALANCE": 10.0,
        "SUM_PURCH_WITH_BORROW_MONEY": None,
    }])
    rows = task.post_process(FakeCtx({
        "effective_start_date": "2026-07-27",
        "end_date": "2026-07-27",
    }), frame)
    assert rows == [{
        "trade_date": "2026-07-27",
        "financing_balance": 10.0,
    }]


def test_cn_margin_summary_aggregates_source_market_rows_per_date():
    task = StockZhAMarginSummary()
    frame = pd.DataFrame([
        {
            "TRADE_DATE": "2026-07-27",
            "SUM_BORROW_MONEY_BALANCE": 10.0,
            "SUM_PURCH_WITH_BORROW_MONEY": 2.0,
        },
        {
            "TRADE_DATE": "2026-07-27",
            "SUM_BORROW_MONEY_BALANCE": 20.0,
            "SUM_PURCH_WITH_BORROW_MONEY": None,
        },
    ])
    rows = task.post_process(FakeCtx({
        "effective_start_date": "2026-07-27",
        "end_date": "2026-07-27",
    }), frame)
    assert rows == [{
        "trade_date": "2026-07-27",
        "financing_balance": 30.0,
        "financing_buy": 2.0,
    }]


def test_cn_margin_summary_retries_transient_sdk_none(monkeypatch):
    """SDK 瞬时空返回时（run 894）有界重试，而非直接失败。"""
    monkeypatch.setattr(
        "artemis.engines.task_engine.download.zh.stock_zh_a_margin_summary.time.sleep",
        lambda _seconds: None,
    )
    calls = {"count": 0}

    class _FlakyInfoData:
        def get_margin_summary(self, **kwargs):
            calls["count"] += 1
            if calls["count"] < 3:
                raise TypeError("'NoneType' object is not subscriptable")
            return pd.DataFrame([{"TRADE_DATE": "2026-07-27"}])

    task = StockZhAMarginSummary()
    task._info_data = _FlakyInfoData()
    result = task.execute(FakeCtx({
        "effective_start_date": "2026-07-27",
        "end_date": "2026-07-27",
    }))

    assert calls["count"] == 3
    assert not result.empty


def test_cn_margin_summary_fails_after_retries_exhausted(monkeypatch):
    monkeypatch.setattr(
        "artemis.engines.task_engine.download.zh.stock_zh_a_margin_summary.time.sleep",
        lambda _seconds: None,
    )
    failures = {"count": 0}

    class _Ctx(FakeCtx):
        def __init__(self, params=None):
            super().__init__(params)
            self.failed = []

        def fail(self, message, phase=None):
            self.failed.append((message, phase))

    class _BrokenInfoData:
        def get_margin_summary(self, **kwargs):
            failures["count"] += 1
            raise TypeError("'NoneType' object is not subscriptable")

    task = StockZhAMarginSummary()
    task._info_data = _BrokenInfoData()
    ctx = _Ctx({
        "effective_start_date": "2026-07-27",
        "end_date": "2026-07-27",
    })
    task.execute(ctx)

    assert failures["count"] == 3
    assert ctx.failed and ctx.failed[0][1] == "execute"


def test_notice_post_process_deduplicates_conflict_keys():
    """CNInfo 同日同标题公告重复行必须折叠，否则 PhoenixA 批内
    ON CONFLICT DO UPDATE 报 21000（run 900）。"""
    task = StockZhANotice()
    task._security_by_symbol = {
        "000001": {"security_id": 101, "symbol": "000001"},
    }
    frame = pd.DataFrame(
        [
            {
                "公告时间": "2026-08-01",
                "公告标题": "2026年半年度报告",
                "公告链接": "http://example.com/a",
                "简称": "平安银行",
            },
            {
                "公告时间": "2026-08-01",
                "公告标题": "2026年半年度报告",
                "公告链接": "http://example.com/b",
                "简称": "平安银行",
            },
            {
                "公告时间": "2026-08-02",
                "公告标题": "2026年半年度报告",
                "公告链接": "http://example.com/c",
                "简称": "平安银行",
            },
        ]
    )

    rows = task.post_process(FakeCtx({
        "effective_start_dates": {"000001": "2026-08-01"},
        "end_date": "2026-08-31",
    }), {"000001": frame})

    assert len(rows) == 2
    keys = {(row["security_id"], row["event_date"], row["title"]) for row in rows}
    assert len(keys) == 2
    # 重复行保留后见行（最新 URL）。
    kept = next(r for r in rows if r["event_date"] == "2026-08-01")
    assert kept["url"] == "http://example.com/b"


def test_hsgt_keeps_symbol_and_only_rows_after_its_watermark():
    task = StockZhAHsgtHist()
    frame = pd.DataFrame([
        {"日期": "2026-07-26", "当日成交净买额": 1},
        {
            "日期": "2026-07-27",
            "当日成交净买额": 2,
            "买入成交额": 3,
            "沪深300": 4500,
            "领涨股": "测试股票",
            "领涨股-代码": "600000.SH",
        },
    ])
    ctx = FakeCtx({
        "symbols": ["北向资金"],
        "effective_start_dates": {"北向资金": "2026-07-27"},
        "end_date": "2026-07-27",
    })
    rows = task.post_process(ctx, {"北向资金": frame})
    assert rows == [{
        "symbol": "北向资金",
        "trade_date": "2026-07-27",
        "net_buy": 2.0,
        "buy_amount": 3.0,
        "benchmark_value": 4500.0,
        "leading_stock_name": "测试股票",
        "leading_stock_symbol": "600000.SH",
    }]


def test_qvix_keeps_real_ohlc_and_filters_per_symbol_watermark():
    task = IndexZhAOptionQVIX()
    frame = pd.DataFrame([
        {"date": "2026-07-26", "open": 10, "high": 12, "low": 9, "close": 11},
        {"date": "2026-07-27", "open": 11, "high": 13, "low": 10, "close": 12},
    ])
    ctx = FakeCtx({
        "symbols": ["500ETF"],
        "effective_start_dates": {"500ETF": "2026-07-27"},
        "end_date": "2026-07-27",
    })
    rows = task.post_process(ctx, {"500ETF": frame})
    assert rows == [{
        "symbol": "500ETF",
        "trade_date": "2026-07-27",
        "source": "OPTBBS",
        "methodology": "PROVIDER_OHLC",
        "open": 11.0,
        "high": 13.0,
        "low": 10.0,
        "close": 12.0,
    }]


def test_qvix_degrades_invalid_provider_ohlc_to_traceable_close_only():
    task = IndexZhAOptionQVIX()
    frame = pd.DataFrame([{
        "date": "2026-04-22", "open": 22, "high": 21,
        "low": 22, "close": 21.5,
    }])
    ctx = FakeCtx({
        "symbols": ["100ETF"],
        "effective_start_dates": {"100ETF": "2026-04-22"},
        "end_date": "2026-04-22",
    })

    rows = task.post_process(ctx, {"100ETF": frame})

    assert rows == [{
        "symbol": "100ETF",
        "trade_date": "2026-04-22",
        "source": "OPTBBS",
        "methodology": "PROVIDER_CLOSE_ONLY_INVALID_OHLC",
        "open": None,
        "high": None,
        "low": None,
        "close": 21.5,
    }]


def test_option_daily_stats_supports_sse_and_szse_fields():
    task = OptionZhADailyStats()
    result = {
        ("SSE", "2026-07-27"): pd.DataFrame([{
            "合约标的代码": "510050",
            "合约标的名称": "上证50ETF",
            "合约数量": 120,
            "总成交额": 500,
            "总成交量": 1000,
            "认购成交量": 600,
            "认沽成交量": 400,
            "认沽/认购": 66.67,
            "未平仓合约总数": 2000,
            "未平仓认购合约数": 1200,
            "未平仓认沽合约数": 800,
            "交易日": "2026-07-27",
        }]),
        ("SZSE", "2026-07-27"): pd.DataFrame([{
            "合约标的代码": 159915,
            "合约标的名称": "创业板ETF",
            "成交量": 900,
            "认购成交量": 500,
            "认沽成交量": 400,
            "认沽/认购持仓比": 88.8,
            "未平仓合约总数": 1800,
            "未平仓认购合约数": 1000,
            "未平仓认沽合约数": 800,
            "交易日": "2026-07-27",
        }]),
    }
    rows = task.post_process(
        FakeCtx({"exchanges": ["SSE", "SZSE"]}),
        result,
    )
    assert rows[0]["exchange"] == "SSE"
    assert rows[0]["underlying_symbol"] == "510050"
    assert rows[0]["put_call_volume_ratio"] == 66.67
    assert rows[1]["exchange"] == "SZSE"
    assert rows[1]["underlying_symbol"] == "159915"
    assert rows[1]["volume"] == 900
    assert rows[1]["put_call_open_interest_ratio"] == 88.8


def test_option_daily_stats_resolves_registry_identity_before_sink():
    class Phoenix:
        def __init__(self):
            self.payload = None

        def get_securities(self, **kwargs):
            if kwargs["asset_type"] != "etf":
                return {}
            return {
                51: {
                    "security_id": 51,
                    "symbol": "510050",
                    "exchange": "SH",
                },
                159915: {
                    "security_id": 159915,
                    "symbol": "159915",
                    "exchange": "SZ",
                },
            }

        def upsert_option_daily_stats(self, *, rows, run_id):
            self.payload = rows
            return run_id == "risk-test"

    phoenix = Phoenix()
    ctx = FakeCtx()
    ctx.dept_http = {DeptServices.PHOENIXA: phoenix}
    OptionZhADailyStats().sink(ctx, [
        {
            "exchange": "SSE",
            "underlying_symbol": "510050",
            "trade_date": "2026-07-27",
        },
        {
            "exchange": "SZSE",
            "underlying_symbol": "159915",
            "trade_date": "2026-07-27",
        },
    ])
    assert phoenix.payload == [
        {
            "exchange": "SSE",
            "underlying_security_id": 51,
            "trade_date": "2026-07-27",
        },
        {
            "exchange": "SZSE",
            "underlying_security_id": 159915,
            "trade_date": "2026-07-27",
        },
    ]


def test_global_index_requires_real_ohlc():
    task = GlobalIndexDaily()
    result = {
        "SPX": {
            "spec": {
                "symbol": "SPX",
                "security_id": 17,
                "effective_start_date": "2026-07-27",
            },
            "frame": pd.DataFrame([
                {"日期": "2026-07-27", "今开": 1, "最高": 2, "最低": 0.5, "最新价": 1.5},
                {"日期": "2026-07-28", "今开": 1, "最高": 2, "最低": None, "最新价": 1.5},
            ]),
        },
    }
    rows = task.post_process(
        FakeCtx({"end_date": "2026-07-28"}),
        result,
    )
    assert len(rows) == 1
    assert rows[0]["security_id"] == 17
    assert rows[0]["asset_type"] == "index"


def test_global_index_has_no_code_default():
    assert configured_specs({}, "indexes") == []


def test_global_bar_specs_selects_configured_exchange_deterministically():
    class Phoenix:
        def get_securities(self, **_kwargs):
            return {
                101: {
                    "security_id": 101,
                    "symbol": "GC00Y",
                    "name": "legacy gold",
                    "exchange": "GLOBAL",
                },
                202: {
                    "security_id": 202,
                    "symbol": "GC00Y",
                    "name": "COMEX gold",
                    "exchange": "COMEX",
                },
            }

        def get_bars_last_update(self, **_kwargs):
            return {}

    ctx = FakeCtx({"start_date": "2010-01-01", "end_date": "2010-01-03"})
    ctx.dept_http = {DeptServices.PHOENIXA: Phoenix()}
    resolved = resolve_bar_specs(
        ctx,
        [{"symbol": "GC00Y", "exchange": "COMEX"}],
        default_asset_type="futures",
    )

    assert len(resolved) == 1
    assert resolved[0]["security_id"] == 202
    assert resolved[0]["exchange"] == "COMEX"


def test_global_bar_specs_rejects_ambiguous_symbol_without_exchange():
    class Phoenix:
        def get_securities(self, **_kwargs):
            return {
                101: {
                    "security_id": 101,
                    "symbol": "GC00Y",
                    "name": "legacy gold",
                    "exchange": "GLOBAL",
                },
                202: {
                    "security_id": 202,
                    "symbol": "GC00Y",
                    "name": "COMEX gold",
                    "exchange": "COMEX",
                },
            }

    class Ctx(FakeCtx):
        failure = None

        def fail(self, message, **kwargs):
            self.failure = (message, kwargs)

    ctx = Ctx({"start_date": "2010-01-01", "end_date": "2010-01-03"})
    ctx.dept_http = {DeptServices.PHOENIXA: Phoenix()}
    resolved = resolve_bar_specs(
        ctx,
        [{"symbol": "GC00Y"}],
        default_asset_type="futures",
    )

    assert resolved == []
    assert "ambiguous identities" in ctx.failure[0]
    assert ctx.failure[1]["phase"] == "load_dynamic_parameters"


def test_global_bar_sink_deduplicates_same_security_and_trade_date():
    class Phoenix:
        payload = None

        def upsert_bars(self, **kwargs):
            self.payload = kwargs
            return True

    phoenix = Phoenix()
    ctx = FakeCtx()
    ctx.dept_http = {DeptServices.PHOENIXA: phoenix}
    sink_bars_by_asset_type(ctx, [
        {
            "asset_type": "fx",
            "security_id": 51,
            "trade_date": "2026-08-28",
            "open": 7.0,
            "high": 7.3,
            "low": 6.9,
            "close": 7.1,
        },
        {
            "asset_type": "fx",
            "security_id": 51,
            "trade_date": "2026-08-28",
            "open": 7.1,
            "high": 7.3,
            "low": 7.0,
            "close": 7.2,
        },
    ])

    assert ctx.stats["deduplicated_bar_count"] == 1
    assert phoenix.payload["bars"] == [{
        "security_id": 51,
        "trade_date": "2026-08-28",
        "open": 7.1,
        "high": 7.3,
        "low": 7.0,
        "close": 7.2,
    }]


def test_global_bar_sink_rejects_invalid_ohlc_and_keeps_valid_siblings():
    class Phoenix:
        payload = None

        def upsert_bars(self, **kwargs):
            self.payload = kwargs
            return True

    phoenix = Phoenix()
    ctx = FakeCtx()
    ctx.dept_http = {DeptServices.PHOENIXA: phoenix}
    sink_bars_by_asset_type(ctx, [
        {
            "asset_type": "fx", "security_id": 51,
            "trade_date": "2026-08-27", "open": 7.1,
            "high": 7.0, "low": 6.9, "close": 7.2,
        },
        {
            "asset_type": "fx", "security_id": 51,
            "trade_date": "2026-08-28", "open": 7.1,
            "high": 7.3, "low": 7.0, "close": 7.2,
        },
    ])

    assert ctx.stats["rejected_invalid_ohlc_count"] == 1
    assert phoenix.payload["bars"] == [{
        "security_id": 51,
        "trade_date": "2026-08-28",
        "open": 7.1,
        "high": 7.3,
        "low": 7.0,
        "close": 7.2,
    }]


def test_global_index_normalizes_hstech_ohlc():
    task = GlobalIndexDaily()
    result = {
        "HSTECH": {
            "spec": {
                "symbol": "HSTECH",
                "security_id": 19,
                "effective_start_date": "2026-07-27",
                "source_api": "stock_hk_index_daily_sina",
            },
            "frame": pd.DataFrame([{
                "date": "2026-07-27", "open": "5100.1", "high": 5200,
                "low": 5050, "close": 5180, "volume": 1234,
            }]),
        },
    }
    rows = task.post_process(
        FakeCtx({"end_date": "2026-07-27"}),
        result,
    )
    assert rows == [{
        "asset_type": "index",
        "security_id": 19,
        "trade_date": "2026-07-27",
        "open": 5100.1,
        "high": 5200.0,
        "low": 5050.0,
        "close": 5180.0,
        "volume": 1234,
        "amount": None,
        "preclose": None,
        "pct_chg": None,
    }]


def test_global_rate_persists_governed_series_rows():
    task = GlobalRateDaily()
    pending = [
        {
            "series_id": 2,
            "series_code": "CN_GOVT_5Y",
            "source_field": "中国国债收益率5年",
            "effective_start_date": "2026-07-27",
        },
        {
            "series_id": 12,
            "series_code": "US_GDP_YOY",
            "source_field": "美国GDP年增率",
            "effective_start_date": "2026-07-27",
        },
    ]
    frame = pd.DataFrame([{
        "日期": "2026-07-27",
        "中国国债收益率5年": 2.5,
        "美国GDP年增率": 3.1,
    }])
    rows = task.post_process(
        FakeCtx({
            "pending_series": pending,
            "end_date": "2026-07-27",
        }),
        frame,
    )
    assert [
        (row["series_id"], row["observation_date"], row["value"])
        for row in rows
    ] == [
        (2, "2026-07-27", 2.5),
        (12, "2026-07-27", 3.1),
    ]


def test_global_registry_normalizes_source_snapshots_and_deltas():
    task = GlobalSecurityList()
    rows = list(task._snapshot_rows(
        "index",
        pd.DataFrame([{"代码": "SPX", "名称": "标普500"}]),
    ))
    assert rows == [{
        "symbol": "SPX",
        "name": "标普500",
        "exchange": "US",
        "asset_type": "index",
        "market": "global",
        "status": "active",
    }]
    existing = {
        ("index", "global"): {
            ("US", "SPX"): rows[0],
        },
    }
    assert task._changed_rows(rows, existing) == []


def test_global_commodity_is_standard_futures_bar_not_wide_row():
    task = GlobalCommodityDaily()
    result = {
        "HG00Y": {
            "spec": {
                "symbol": "HG00Y",
                "security_id": 31,
                "effective_start_date": "2026-07-27",
            },
            "frame": pd.DataFrame([{
                "日期": "2026-07-27",
                "开盘": 4.1,
                "最高": 4.3,
                "最低": 4.0,
                "最新价": 4.2,
                "总量": 100,
                "涨幅": 1.2,
            }]),
        },
    }
    rows = task.post_process(
        FakeCtx({"end_date": "2026-07-27"}),
        result,
    )
    assert rows[0]["asset_type"] == "futures"
    assert rows[0]["security_id"] == 31
    assert "copper" not in rows[0]


def test_stock_us_list_and_daily_use_registry_identity():
    identity_rows = StockUSList().post_process(
        FakeCtx(),
        {
            "nasdaq": (
                "Symbol|Security Name|Market Category|Test Issue|"
                "Financial Status|Round Lot Size|ETF|NextShares\n"
                "NVDA|NVIDIA Corporation|Q|N|N|100|N|N\n"
            ),
        },
    )
    assert identity_rows == [{
        "symbol": "NVDA",
        "name": "NVIDIA Corporation",
        "full_name": "NVIDIA Corporation",
        "exchange": "NASDAQ",
        "asset_type": "stock",
        "market": "us",
        "status": "active",
    }]

    task = StockUSDaily()
    result = {
        "NVDA": {
            "security": {
                "symbol": "NVDA",
                "security_id": 23,
                "effective_start_date": "2026-07-27",
            },
            "frame": pd.DataFrame([{
                "日期": "2026-07-27", "开盘": 100, "最高": 110, "最低": 98,
                "收盘": 108, "成交量": 1000, "成交额": None, "涨跌幅": 2.3,
            }]),
        },
    }
    rows = task.post_process(
        FakeCtx({"end_date": "2026-07-27"}),
        result,
    )
    assert rows[0]["security_id"] == 23
    assert rows[0]["amount"] is None
    assert rows[0]["volume"] == 1000


def test_stock_hk_list_and_daily_use_registry_identity():
    identity_rows = StockHKList().post_process(
        FakeCtx(),
        pd.DataFrame([{
            "代码": "700", "中文名称": "腾讯控股", "英文名称": "TENCENT",
        }]),
    )
    assert identity_rows == [{
        "symbol": "00700",
        "name": "腾讯控股",
        "full_name": "TENCENT",
        "exchange": "HK",
        "asset_type": "stock",
        "market": "hk",
        "status": "active",
    }]

    task = StockHKDaily()
    result = {
        "00700": {
            "security": {
                "symbol": "00700",
                "security_id": 700,
                "effective_start_date": "2026-07-27",
            },
            "frame": pd.DataFrame([
                {
                    "date": "2026-07-26", "open": 500, "high": 505,
                    "low": 495, "close": 500, "volume": 900, "amount": 450000,
                },
                {
                    "date": "2026-07-27", "open": 501, "high": 510,
                    "low": 500, "close": 505, "volume": 1000, "amount": 505000,
                },
            ]),
        },
    }
    rows = task.post_process(
        FakeCtx({"end_date": "2026-07-27"}),
        result,
    )
    assert rows == [{
        "security_id": 700,
        "trade_date": "2026-07-27",
        "open": 501.0,
        "high": 510.0,
        "low": 500.0,
        "close": 505.0,
        "volume": 1000,
        "amount": 505000,
        "preclose": 500.0,
        "pct_chg": 1.0,
    }]


def test_notice_and_disclosure_schedule_resolve_security_ids():
    notice = StockZhANotice()
    notice._security_by_symbol = {"000001": {"security_id": 11}}
    notice_rows = notice.post_process(
        FakeCtx(),
        {"000001": pd.DataFrame([{
            "公告标题": "测试公告", "公告时间": "2026-07-27",
            "公告链接": "https://example.invalid/a", "简称": "平安银行",
        }])},
    )
    assert notice_rows[0]["security_id"] == 11

    schedule = StockZhADisclosureSchedule()
    schedule._security_by_symbol = {"000001": {"security_id": 11}}
    schedule_rows = schedule.post_process(
        FakeCtx(),
        {"2026半年报": pd.DataFrame([{
            "股票代码": "000001", "股票简称": "平安银行",
            "首次预约": "2026-08-20", "初次变更": None,
            "二次变更": None, "三次变更": None, "实际披露": None,
        }])},
    )
    assert schedule_rows[0]["event_date"] == "2026-08-20"
    assert schedule_rows[0]["title"] == "2026半年报披露计划"


def test_notice_filters_rows_before_each_security_watermark():
    task = StockZhANotice()
    task._security_by_symbol = {"000001": {"security_id": 11}}
    rows = task.post_process(
        FakeCtx({
            "effective_start_dates": {"000001": "2026-07-28"},
            "end_date": "2026-07-29",
        }),
        {"000001": pd.DataFrame([
            {"公告标题": "旧公告", "公告时间": "2026-07-27"},
            {"公告标题": "新公告", "公告时间": "2026-07-28"},
        ])},
    )
    assert [row["title"] for row in rows] == ["新公告"]


def test_disclosure_periods_are_derived_from_run_date():
    assert disclosure_periods({}, pd.Timestamp("2026-01-15")) == ["2025年报"]
    assert disclosure_periods({}, pd.Timestamp("2026-03-15")) == [
        "2025年报", "2026一季",
    ]
    assert disclosure_periods({}, pd.Timestamp("2026-07-15")) == ["2026半年报"]
    assert disclosure_periods({}, pd.Timestamp("2026-08-29")) == ["2026半年报"]
    assert disclosure_periods({}, pd.Timestamp("2026-09-15")) == ["2026三季"]
    assert disclosure_periods(
        {"year": 2027, "report_types": ["一季", "半年报"]},
        pd.Timestamp("2026-09-15"),
    ) == ["2027一季", "2027半年报"]


def test_disclosure_schedule_skips_unchanged_existing_event():
    task = StockZhADisclosureSchedule()
    task._security_by_symbol = {"000001": {"security_id": 11}}
    frame = pd.DataFrame([{
        "股票代码": "000001", "股票简称": "平安银行",
        "首次预约": "2026-08-20", "初次变更": None,
        "二次变更": None, "三次变更": None, "实际披露": None,
    }])
    first = task.post_process(FakeCtx(), {"2026半年报": frame})
    row = first[0]
    task._existing_events = {
        (11, "2026-08-20", "2026半年报披露计划"):
            json.dumps(
                row["data_json"],
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ),
    }
    assert task.post_process(FakeCtx(), {"2026半年报": frame}) == []
