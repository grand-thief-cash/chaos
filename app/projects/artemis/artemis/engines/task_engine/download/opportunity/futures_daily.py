from __future__ import annotations

from importlib import import_module
from typing import Any, Dict, List

import akshare as ak
import pandas as pd

from artemis.consts import TaskCode
from artemis.core import TaskContext
from artemis.engines.task_engine.fanout_unit import FanoutOrchestratorUnit
from artemis.engines.task_engine.download.risk_download_utils import (
    date_string,
    optional_number,
    rate_limited_call,
)
from artemis.engines.task_engine.worker_unit import WorkerUnit


_bar_utils = import_module("artemis.engines.task_engine.download.global.bar_utils")
configured_specs = _bar_utils.configured_specs
resolve_bar_specs = _bar_utils.resolve_bar_specs
sink_bars_by_asset_type = _bar_utils.sink_bars_by_asset_type


class OpportunityZhFuturesDailyChild(WorkerUnit):
    """Download configured mainland continuous-futures daily bars."""

    def load_dynamic_parameters(self, ctx: TaskContext) -> None:
        specs = configured_specs(ctx.params or {}, "contracts")
        if not specs:
            ctx.fail("OPPORTUNITY_ZH_FUTURES_DAILY requires contracts", phase="load_dynamic_parameters")
            return
        ctx.params["pending_specs"] = resolve_bar_specs(
            ctx, specs, default_asset_type="futures", market="zh",
        )

    def execute(self, ctx: TaskContext) -> Dict[str, Any]:
        end_date = date_string((ctx.params or {}).get("end_date") or pd.Timestamp.now()).replace("-", "")
        result: Dict[str, Any] = {}
        for spec in (ctx.params or {}).get("pending_specs", []):
            symbol = spec["symbol"]
            start_date = spec["effective_start_date"].replace("-", "")
            result[symbol] = {
                "spec": spec,
                "frame": rate_limited_call(
                    ctx,
                    f"futures_main_sina:{symbol}",
                    lambda symbol=symbol, start_date=start_date, end_date=end_date: ak.futures_main_sina(
                        symbol=symbol, start_date=start_date, end_date=end_date,
                    ),
                ),
            }
        return result

    def post_process(self, ctx: TaskContext, result: Any) -> List[Dict[str, Any]]:
        rows: List[Dict[str, Any]] = []
        for item in result.values() if isinstance(result, dict) else []:
            spec, frame = item["spec"], item["frame"]
            if not isinstance(frame, pd.DataFrame):
                continue
            previous_close = None
            for record in frame.sort_values("日期").to_dict("records"):
                trade_date = date_string(record.get("日期"))
                values = {
                    "open": optional_number(record.get("开盘价")),
                    "high": optional_number(record.get("最高价")),
                    "low": optional_number(record.get("最低价")),
                    "close": optional_number(record.get("收盘价")),
                }
                if not trade_date or any(value is None for value in values.values()):
                    continue
                volume = optional_number(record.get("成交量"))
                pct_chg = None if not previous_close else (values["close"] / previous_close - 1.0) * 100.0
                rows.append({
                    "asset_type": "futures",
                    "security_id": spec["security_id"],
                    "trade_date": trade_date,
                    **values,
                    "volume": None if volume is None else int(round(volume)),
                    "amount": None,
                    "preclose": previous_close,
                    "pct_chg": pct_chg,
                })
                previous_close = values["close"]
        return rows

    def sink(self, ctx: TaskContext, rows: List[Dict[str, Any]]) -> None:
        sink_bars_by_asset_type(ctx, rows, market="zh")
        ctx.stats["rows"] = len(rows)


class OpportunityZhFuturesDaily(FanoutOrchestratorUnit):
    worker_cls = OpportunityZhFuturesDailyChild
    child_task_code = TaskCode.OPPORTUNITY_ZH_FUTURES_DAILY_CHILD
    fanout_param = 'pending_specs'
