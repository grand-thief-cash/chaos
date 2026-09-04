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
from artemis.engines.task_engine.worker_unit import WorkerUnit


def _list_param(value: Any) -> List[str]:
    if isinstance(value, str):
        return [item.strip().zfill(5) for item in value.split(",") if item.strip()]
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip().zfill(5) for item in value if str(item).strip()]
    return []


class StockHKDailyChild(WorkerUnit):
    """Download a bounded Hong Kong technology/semiconductor whitelist."""

    def load_dynamic_parameters(self, ctx: TaskContext) -> None:
        params = ctx.params or {}
        symbols = _list_param(params.get("symbols"))
        if not symbols:
            ctx.fail(
                "STOCK_HK_DAILY requires a symbols whitelist",
                phase="load_dynamic_parameters",
            )
            return
        phoenix = ctx.dept_http[DeptServices.PHOENIXA]
        registry = phoenix.get_securities(
            symbols=symbols,
            exchanges=["HK"],
            asset_type="stock",
            market="hk",
            status="active",
            limit=20000,
        )
        securities = sorted(registry.values(), key=lambda row: row["symbol"])
        visible = {row["symbol"] for row in securities}
        missing = [symbol for symbol in symbols if symbol not in visible]
        if missing:
            ctx.fail(
                "Hong Kong identities missing from security_registry; "
                f"run STOCK_HK_LIST first: {missing}",
                phase="load_dynamic_parameters",
            )
            return
        max_symbols = max(int(params.get("max_symbols_per_run") or 20), 1)
        securities = securities[:max_symbols]
        last_updates = phoenix.get_bars_last_update(
            asset_type="stock",
            market="hk",
            period="daily",
            adjust="nf",
            security_ids=[int(row["security_id"]) for row in securities],
        ) if securities else {}
        end_date = date_string(params.get("end_date") or pd.Timestamp.now())
        ctx.params["pending_securities"] = [
            {
                **security,
                "effective_start_date": incremental_start_date(
                    params.get("start_date"),
                    last_updates.get(int(security["security_id"])),
                    "2015-01-01",
                ),
            }
            for security in securities
            if incremental_start_date(
                params.get("start_date"),
                last_updates.get(int(security["security_id"])),
                "2015-01-01",
            ) <= end_date
        ]

    def execute(self, ctx: TaskContext) -> Dict[str, Any]:
        result: Dict[str, Any] = {}
        pending = (ctx.params or {}).get("pending_securities", [])
        for security in pending:
            symbol = security["symbol"]
            result[symbol] = {
                "security": security,
                "frame": rate_limited_call(
                    ctx,
                    f"stock_hk_daily:{symbol}",
                    lambda symbol=symbol: ak.stock_hk_daily(
                        symbol=symbol,
                        adjust="",
                    ),
                ),
            }
        failed = [
            symbol for symbol, item in result.items()
            if not isinstance(item["frame"], pd.DataFrame)
        ]
        ctx.stats["requested_symbol_count"] = len(pending)
        ctx.stats["failed_symbol_count"] = len(failed)
        if pending and len(failed) == len(pending):
            ctx.fail(
                f"all Hong Kong daily source calls failed: {failed}",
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
            security, frame = item["security"], item["frame"]
            if not isinstance(frame, pd.DataFrame) or frame.empty:
                continue
            normalized = frame.copy()
            normalized["date"] = pd.to_datetime(normalized["date"], errors="coerce")
            normalized.sort_values("date", inplace=True)
            normalized["_preclose"] = pd.to_numeric(
                normalized["close"], errors="coerce",
            ).shift(1)
            for record in normalized.to_dict("records"):
                trade_date = date_string(record.get("date"))
                values = {
                    "open": optional_number(record.get("open")),
                    "high": optional_number(record.get("high")),
                    "low": optional_number(record.get("low")),
                    "close": optional_number(record.get("close")),
                }
                if (
                    not trade_date
                    or trade_date < security["effective_start_date"]
                    or trade_date > end_date
                    or any(value is None for value in values.values())
                ):
                    continue
                preclose = optional_number(record.get("_preclose"))
                pct_chg = (
                    None
                    if preclose in (None, 0)
                    else round((values["close"] / preclose - 1) * 100, 6)
                )

                def optional_int(field: str):
                    value = optional_number(record.get(field))
                    return None if value is None else int(round(value))

                rows.append({
                    "security_id": int(security["security_id"]),
                    "trade_date": trade_date,
                    **values,
                    "volume": optional_int("volume"),
                    "amount": optional_int("amount"),
                    "preclose": preclose,
                    "pct_chg": pct_chg,
                })
        ctx.stats["downloaded_bar_count"] = len(rows)
        return rows

    def sink(self, ctx: TaskContext, rows: List[Dict[str, Any]]) -> None:
        if not rows:
            return
        phoenix = ctx.dept_http[DeptServices.PHOENIXA]
        if not phoenix.upsert_bars(
            asset_type="stock",
            market="hk",
            period="daily",
            adjust="nf",
            bars=rows,
            run_id=ctx.run_id,
        ):
            ctx.fail("failed to sink Hong Kong stock bars", phase="sink")


class StockHKDaily(FanoutOrchestratorUnit):
    worker_cls = StockHKDailyChild
    child_task_code = TaskCode.STOCK_HK_DAILY_CHILD
    fanout_param = 'pending_securities'
    preserve_partial_success = True
