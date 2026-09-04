from __future__ import annotations

from typing import Any, Dict, List

import akshare as ak
import pandas as pd

from artemis.consts import TaskCode
from artemis.core import TaskContext
from artemis.engines.task_engine.fanout_unit import FanoutOrchestratorUnit
from .bar_utils import (
    configured_specs,
    resolve_bar_specs,
    sink_bars_by_asset_type,
)
from artemis.engines.task_engine.download.risk_download_utils import (
    date_string,
    optional_number,
    rate_limited_call,
    skip_if_optional_vpn_unavailable,
    yahoo_chart_daily,
)
from artemis.engines.task_engine.worker_unit import WorkerUnit


class GlobalCommodityDailyChild(WorkerUnit):
    """Download a configured international-futures whitelist into standard Bars."""

    def load_dynamic_parameters(self, ctx: TaskContext) -> None:
        specs = configured_specs(ctx.params or {}, "symbols")
        if not specs:
            ctx.fail(
                "GLOBAL_COMMODITY_DAILY requires a symbols whitelist",
                phase="load_dynamic_parameters",
            )
            return
        ctx.params["pending_specs"] = resolve_bar_specs(
            ctx,
            specs,
            default_asset_type="futures",
        )

    def execute(self, ctx: TaskContext) -> Dict[str, Any]:
        result: Dict[str, Any] = {}
        pending = (ctx.params or {}).get("pending_specs", [])
        end_date = date_string(
            (ctx.params or {}).get("end_date") or pd.Timestamp.now(),
        )
        for spec in pending:
            symbol = spec["symbol"]
            source_api = str(
                spec.get("source_api") or "futures_global_hist_em",
            )
            source_symbol = str(spec.get("source_symbol") or symbol)
            if source_api == "yahoo_chart":
                frame = yahoo_chart_daily(
                    ctx,
                    f"yahoo_chart:{source_symbol}",
                    source_symbol,
                    spec["effective_start_date"],
                    end_date,
                )
            elif source_api == "futures_global_hist_em":
                frame = rate_limited_call(
                    ctx,
                    f"futures_global_hist_em:{source_symbol}",
                    lambda source_symbol=source_symbol:
                    ak.futures_global_hist_em(symbol=source_symbol),
                )
            else:
                ctx.fail(
                    f"unsupported commodity source_api: {source_api}",
                    phase="execute",
                )
                continue
            result[symbol] = {
                "spec": spec,
                "frame": frame,
            }
        failed = [
            symbol for symbol, item in result.items()
            if not isinstance(item["frame"], pd.DataFrame)
        ]
        ctx.stats["requested_symbol_count"] = len(pending)
        ctx.stats["failed_symbol_count"] = len(failed)
        if pending and len(failed) == len(pending):
            reason = (
                "global commodity sources unavailable; optional VPN routes "
                f"exhausted: {failed}"
            )
            if not skip_if_optional_vpn_unavailable(
                ctx,
                reason,
                phase="execute",
            ):
                ctx.fail(
                    f"all global commodity source calls failed: {failed}",
                    phase="execute",
                )
        return result

    def post_process(
        self,
        ctx: TaskContext,
        result: Any,
    ) -> List[Dict[str, Any]]:
        rows: List[Dict[str, Any]] = []
        end_date = date_string(
            (ctx.params or {}).get("end_date") or pd.Timestamp.now(),
        )
        for item in result.values() if isinstance(result, dict) else []:
            spec, frame = item["spec"], item["frame"]
            if not isinstance(frame, pd.DataFrame):
                continue
            source_api = str(
                spec.get("source_api") or "futures_global_hist_em",
            )
            for record in frame.to_dict("records"):
                trade_date = date_string(record.get("日期"))
                values = {
                    "open": optional_number(record.get("开盘")),
                    "high": optional_number(record.get("最高")),
                    "low": optional_number(record.get("最低")),
                    "close": optional_number(record.get(
                        "收盘" if source_api == "yahoo_chart" else "最新价"
                    )),
                }
                if (
                    not trade_date
                    or trade_date < spec["effective_start_date"]
                    or trade_date > end_date
                    or any(value is None for value in values.values())
                ):
                    continue
                volume_value = optional_number(record.get(
                    "成交量" if source_api == "yahoo_chart" else "总量"
                ))
                rows.append({
                    "asset_type": "futures",
                    "security_id": spec["security_id"],
                    "trade_date": trade_date,
                    **values,
                    "volume": (
                        None
                        if volume_value is None
                        else int(round(volume_value))
                    ),
                    "amount": None,
                    "preclose": optional_number(record.get("昨收")),
                    "pct_chg": optional_number(record.get(
                        "涨跌幅" if source_api == "yahoo_chart" else "涨幅"
                    )),
                })
        return rows

    def sink(self, ctx: TaskContext, rows: List[Dict[str, Any]]) -> None:
        sink_bars_by_asset_type(ctx, rows)


class GlobalCommodityDaily(FanoutOrchestratorUnit):
    worker_cls = GlobalCommodityDailyChild
    child_task_code = TaskCode.GLOBAL_COMMODITY_DAILY_CHILD
    fanout_param = 'pending_specs'
    preserve_partial_success = True
