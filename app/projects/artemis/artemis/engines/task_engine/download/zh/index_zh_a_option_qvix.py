from __future__ import annotations

from typing import Any, Dict, List, cast

import akshare as ak
import pandas as pd

from artemis.consts import DeptServices, TaskCode
from artemis.core import TaskContext
from artemis.core.clients.phoenixA_client import PhoenixAClient
from artemis.engines.task_engine.fanout_unit import FanoutOrchestratorUnit
from artemis.engines.task_engine.download.risk_download_utils import (
    date_string,
    incremental_start_date,
    optional_number,
    rate_limited_call,
)
from artemis.engines.task_engine.worker_unit import WorkerUnit


QVIX_APIS = {
    "50ETF": ("index_option_50etf_qvix", ak.index_option_50etf_qvix),
    "300ETF": ("index_option_300etf_qvix", ak.index_option_300etf_qvix),
    "500ETF": ("index_option_500etf_qvix", ak.index_option_500etf_qvix),
    "CYB": ("index_option_cyb_qvix", ak.index_option_cyb_qvix),
    "KCB": ("index_option_kcb_qvix", ak.index_option_kcb_qvix),
    "100ETF": ("index_option_100etf_qvix", ak.index_option_100etf_qvix),
    "300INDEX": ("index_option_300index_qvix", ak.index_option_300index_qvix),
    "1000INDEX": ("index_option_1000index_qvix", ak.index_option_1000index_qvix),
    "50INDEX": ("index_option_50index_qvix", ak.index_option_50index_qvix),
}


def _materially_overdue(start_date: str, end_date: str, grace_days: int) -> bool:
    return (
        pd.Timestamp(end_date).normalize()
        - pd.Timestamp(start_date).normalize()
    ).days >= max(grace_days, 0)


def _validated_qvix_frame(
    symbol: str,
    downloader,
    start_date: str,
    end_date: str,
    grace_days: int,
) -> pd.DataFrame:
    frame = downloader()
    if not isinstance(frame, pd.DataFrame):
        raise ValueError(
            f"QVIX {symbol} returned {type(frame).__name__}, expected DataFrame"
        )
    if not _materially_overdue(start_date, end_date, grace_days):
        return frame
    if frame.empty or "date" not in frame.columns:
        raise ValueError(
            f"QVIX {symbol} returned no dated rows for overdue window "
            f"{start_date}..{end_date}"
        )
    required_columns = ["open", "high", "low", "close"]
    if any(column not in frame.columns for column in required_columns):
        raise ValueError(
            f"QVIX {symbol} returned no complete OHLC rows for overdue window "
            f"{start_date}..{end_date}"
        )
    dates = pd.to_datetime(frame["date"], errors="coerce")
    numeric_ohlc = frame[required_columns].apply(pd.to_numeric, errors="coerce")
    complete_rows = dates.notna() & numeric_ohlc.notna().all(axis=1)
    latest = dates[complete_rows].max()
    freshness_floor = (
        pd.Timestamp(end_date).normalize() - pd.Timedelta(days=grace_days)
    )
    if pd.isna(latest) or latest.normalize() < freshness_floor:
        latest_text = "unknown" if pd.isna(latest) else latest.strftime("%Y-%m-%d")
        raise ValueError(
            f"QVIX {symbol} complete OHLC source is stale at {latest_text}; "
            f"requested {start_date}..{end_date}"
        )
    return frame


def _symbols(value: Any) -> List[str]:
    if isinstance(value, str):
        result = [item.strip().upper() for item in value.split(",") if item.strip()]
    elif isinstance(value, (list, tuple, set)):
        result = [str(item).strip().upper() for item in value if str(item).strip()]
    else:
        result = []
    return list(dict.fromkeys(result or QVIX_APIS.keys()))


def _valid_provider_ohlc(values: Dict[str, float | None]) -> bool:
    if any(value is None for value in values.values()):
        return False
    open_value = float(values["open"])
    high_value = float(values["high"])
    low_value = float(values["low"])
    close_value = float(values["close"])
    return high_value >= max(open_value, close_value, low_value) and low_value <= min(
        open_value, close_value, high_value,
    )


class IndexZhAOptionQVIXChild(WorkerUnit):
    """All supported AKShare daily QVIX series with per-symbol watermarks."""

    def load_dynamic_parameters(self, ctx: TaskContext) -> None:
        symbols = _symbols(ctx.params.get("symbols"))
        unsupported = [symbol for symbol in symbols if symbol not in QVIX_APIS]
        if unsupported:
            ctx.fail(f"unsupported QVIX symbols: {unsupported}", phase="load_dynamic_parameters")
            return
        phoenix = cast(PhoenixAClient, ctx.dept_http[DeptServices.PHOENIXA])
        last_updates = phoenix.get_qvix_last_updates(symbols)
        ctx.params["symbols"] = symbols
        ctx.params["effective_start_dates"] = {
            symbol: incremental_start_date(
                ctx.params.get("start_date"),
                last_updates.get(symbol),
                "2015-01-01",
            )
            for symbol in symbols
        }

    def execute(self, ctx: TaskContext):
        end_date = date_string(ctx.params.get("end_date") or pd.Timestamp.now())
        result = {}
        grace_days = max(int(ctx.params.get("empty_result_grace_days", 5)), 0)
        for symbol in ctx.params["symbols"]:
            start_date = ctx.params["effective_start_dates"][symbol]
            if start_date > end_date:
                continue
            api_name, downloader = QVIX_APIS[symbol]
            frame = rate_limited_call(
                ctx,
                api_name,
                lambda symbol=symbol, downloader=downloader, start_date=start_date: (
                    _validated_qvix_frame(
                        symbol, downloader, start_date, end_date, grace_days,
                    )
                ),
            )
            if frame is None:
                ctx.fail(
                    f"QVIX {symbol} exhausted retries for {start_date}..{end_date}",
                    phase="execute",
                )
                return result
            result[symbol] = frame
        return result

    def post_process(self, ctx: TaskContext, result: Any) -> List[Dict[str, Any]]:
        if not isinstance(result, dict):
            return []
        end_date = date_string(ctx.params.get("end_date") or pd.Timestamp.now())
        rows: List[Dict[str, Any]] = []
        degraded: List[Dict[str, str]] = []
        for symbol, frame in result.items():
            if not isinstance(frame, pd.DataFrame):
                continue
            start_date = ctx.params["effective_start_dates"][symbol]
            for record in frame.to_dict("records"):
                trade_date = date_string(record.get("date"))
                if not trade_date or trade_date < start_date or trade_date > end_date:
                    continue
                values = {
                    field: optional_number(record.get(field))
                    for field in ("open", "high", "low", "close")
                }
                if values["close"] is None or any(
                    values[field] is None for field in ("open", "high", "low")
                ):
                    continue
                methodology = "PROVIDER_OHLC"
                if not _valid_provider_ohlc(values):
                    degraded.append({"symbol": symbol, "trade_date": trade_date})
                    values.update({"open": None, "high": None, "low": None})
                    methodology = "PROVIDER_CLOSE_ONLY_INVALID_OHLC"
                rows.append({
                    "symbol": symbol,
                    "trade_date": trade_date,
                    "source": "OPTBBS",
                    "methodology": methodology,
                    **values,
                })
        if degraded and ctx.logger:
            ctx.logger.warning({
                "event": "qvix_provider_ohlc_degraded",
                "count": len(degraded),
                "samples": degraded[:20],
                "sample_truncated": len(degraded) > 20,
                "run_id": ctx.run_id,
            })
        grace_days = max(int(ctx.params.get("empty_result_grace_days", 5)), 0)
        row_symbols = {row["symbol"] for row in rows}
        missing = [
            symbol for symbol in ctx.params["symbols"]
            if symbol in result
            and symbol not in row_symbols
            and _materially_overdue(
                ctx.params["effective_start_dates"][symbol],
                end_date,
                grace_days,
            )
        ]
        if missing:
            ctx.fail(
                f"QVIX overdue symbols produced zero valid OHLC rows: {missing}",
                phase="post_process",
            )
        rows.sort(key=lambda row: (row["symbol"], row["trade_date"]))
        ctx.logger.info({
            "event": "index_zh_a_option_qvix_post_process",
            "row_count": len(rows),
            "symbols": ctx.params["symbols"],
            "run_id": ctx.run_id,
        })
        return rows

    def sink(self, ctx: TaskContext, rows: List[Dict[str, Any]]) -> None:
        if not rows:
            return
        phoenix = cast(PhoenixAClient, ctx.dept_http[DeptServices.PHOENIXA])
        if not phoenix.upsert_qvix_daily(rows=rows, run_id=ctx.run_id):
            ctx.fail("failed to sink QVIX daily data", phase="sink")


class IndexZhAOptionQVIX(FanoutOrchestratorUnit):
    worker_cls = IndexZhAOptionQVIXChild
    child_task_code = TaskCode.INDEX_ZH_A_OPTION_QVIX_CHILD
    fanout_param = 'symbols'
