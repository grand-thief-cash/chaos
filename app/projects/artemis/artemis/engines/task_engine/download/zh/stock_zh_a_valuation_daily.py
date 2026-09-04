from __future__ import annotations

from typing import Any, Dict, List

import akshare as ak
import pandas as pd

from artemis.consts import DeptServices, TaskCode
from artemis.core import TaskContext
from artemis.engines.task_engine.fanout_unit import FanoutOrchestratorUnit
from artemis.engines.task_engine.download.risk_download_utils import (
    date_string,
    incremental_start_date,
    optional_number,
    rate_limited_call,
)
from artemis.engines.task_engine.download.zh.utils import get_security_map_for_task
from artemis.engines.task_engine.worker_unit import WorkerUnit


SOURCE = "eastmoney"
FIELD_MAP = {
    "当日收盘价": "close",
    "当日涨跌幅": "pct_change",
    "总市值": "market_cap",
    "流通市值": "float_market_cap",
    "总股本": "total_shares",
    "流通股本": "float_shares",
    "PE(TTM)": "pe_ttm",
    "PE(静)": "pe_static",
    "市净率": "pb",
    "PEG值": "peg",
    "市现率": "pcf",
    "市销率": "ps",
}


class StockZHAValuationDailyChild(WorkerUnit):
    """Slow, resumable EastMoney daily valuation history downloader."""

    def load_dynamic_parameters(self, ctx: TaskContext) -> None:
        params = ctx.params or {}
        security_map = get_security_map_for_task(ctx)
        securities = sorted(
            security_map.values(), key=lambda row: (row["symbol"], row["security_id"]),
        )
        # Deduplicate because security_map is keyed by SDK code.
        securities = list({int(row["security_id"]): row for row in securities}.values())
        offset = max(int(params.get("symbol_offset", 0)), 0)
        max_symbols = min(max(int(params.get("max_symbols_per_run", 5)), 1), 100)
        securities = securities[offset:offset + max_symbols]
        if not securities:
            ctx.fail("no registered securities selected", phase="load_dynamic_parameters")
            return
        phoenix = ctx.dept_http[DeptServices.PHOENIXA]
        last_updates = phoenix.get_security_valuation_last_updates(
            source=SOURCE,
            security_ids=[int(row["security_id"]) for row in securities],
        )
        end_date = date_string(params.get("end_date") or pd.Timestamp.now())
        pending = []
        for row in securities:
            security_id = int(row["security_id"])
            effective_start = incremental_start_date(
                params.get("start_date"), last_updates.get(security_id), "2010-01-01",
            )
            if effective_start <= end_date:
                pending.append({**row, "effective_start_date": effective_start})
        ctx.params["pending_securities"] = pending
        ctx.params["effective_end_date"] = end_date

    def execute(self, ctx: TaskContext):
        result: Dict[int, Any] = {}
        for security in (ctx.params or {}).get("pending_securities", []):
            security_id = int(security["security_id"])
            symbol = str(security["symbol"])
            result[security_id] = rate_limited_call(
                ctx,
                f"stock_value_em:{symbol}",
                lambda symbol=symbol: ak.stock_value_em(symbol=symbol),
            )
        return result

    def post_process(self, ctx: TaskContext, result: Any) -> List[Dict[str, Any]]:
        if not isinstance(result, dict):
            return []
        pending = {
            int(row["security_id"]): row
            for row in (ctx.params or {}).get("pending_securities", [])
        }
        end_date = str((ctx.params or {}).get("effective_end_date") or "")
        rows: List[Dict[str, Any]] = []
        for security_id, frame in result.items():
            security = pending.get(int(security_id))
            if not security or not isinstance(frame, pd.DataFrame):
                continue
            for record in frame.to_dict("records"):
                trade_date = date_string(record.get("数据日期"))
                if (
                    not trade_date
                    or trade_date < security["effective_start_date"]
                    or trade_date > end_date
                ):
                    continue
                row = {
                    "security_id": int(security_id),
                    "trade_date": trade_date,
                    "extra_json": {"symbol": security["symbol"]},
                }
                for source_field, target_field in FIELD_MAP.items():
                    value = optional_number(record.get(source_field))
                    if value is not None:
                        row[target_field] = value
                if len(row) > 3:
                    rows.append(row)
        rows.sort(key=lambda row: (
            row["security_id"], row["trade_date"],
        ))
        return rows

    def sink(self, ctx: TaskContext, rows: List[Dict[str, Any]]) -> None:
        if not rows:
            return
        phoenix = ctx.dept_http[DeptServices.PHOENIXA]
        for start in range(0, len(rows), 1000):
            if not phoenix.upsert_security_valuations(
                source=SOURCE,
                rows=rows[start:start + 1000],
                run_id=ctx.run_id,
            ):
                ctx.fail("failed to sink valuation observations", phase="sink")
                return


class StockZHAValuationDaily(FanoutOrchestratorUnit):
    worker_cls = StockZHAValuationDailyChild
    child_task_code = TaskCode.STOCK_ZH_A_VALUATION_DAILY_CHILD
    fanout_param = 'pending_securities'
