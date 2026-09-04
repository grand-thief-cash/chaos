from __future__ import annotations

import math
import os
from typing import Any, Dict, List

import AmazingData as ad
import pandas as pd

from artemis import consts
from artemis.consts import DeptServices, Taxonomy
from artemis.core import TaskContext
from artemis.engines.task_engine.download.zh._amazing_data_industry_batch import (
    fetch_industry_frames,
)
from artemis.engines.task_engine.download.zh.stock_zh_a_industry_weight_swhy_child import (
    _batch_codes,
    _trade_date_text,
)
from artemis.engines.task_engine.download.zh.utils import get_sdk_date_kwargs
from artemis.engines.task_engine.worker_unit import WorkerUnit


def _safe_float(val):
    try:
        value = float(val)
        return value if math.isfinite(value) else None
    except (ValueError, TypeError):
        return None


class StockZHAIndustryDailySWHYChild(WorkerUnit):
    """Download one incremental multi-industry daily-bar batch."""

    def before_execute(self, ctx: TaskContext) -> None:
        from artemis.consts import SDK_NAME
        from artemis.core.sdk.manager import sdk_mgr

        try:
            sdk_mgr.get_sdk(SDK_NAME.AMAZING_DATA)
        except Exception as exc:
            ctx.fail(
                f"failed to acquire AmazingData SDK: {exc}",
                phase="before_execute",
            )
            return
        self._info_data = ad.InfoData()

    def execute(self, ctx: TaskContext):
        from artemis.core.config_manager import cfg_mgr

        codes = _batch_codes(ctx.params or {})
        if not codes:
            ctx.fail("missing index_codes", phase="execute")
            return {}
        task_engine_cfg = cfg_mgr.task_engine_config()
        cache_dir = os.path.join(
            os.path.abspath(task_engine_cfg.amazing_data_cache_dir), "",
        )
        os.makedirs(cache_dir, exist_ok=True)
        frames, failures = fetch_industry_frames(
            ctx,
            self._info_data.get_industry_daily,
            dataset="industry_daily",
            codes=codes,
            cache_dir=cache_dir,
            date_kwargs=get_sdk_date_kwargs(ctx),
        )
        ctx.params["_source_failures"] = failures
        return frames

    def post_process(
        self,
        ctx: TaskContext,
        result: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        params = ctx.params or {}
        effective_starts = params.get("effective_start_dates", {})
        end_date = str(params.get("end_date") or "")
        seen: Dict[tuple[str, str], Dict[str, Any]] = {}
        dup_count = 0
        for code, frame in result.items():
            if not isinstance(frame, pd.DataFrame) or frame.empty:
                continue
            start_date = str(
                effective_starts.get(code) or params.get("start_date") or ""
            )
            trade_date_in_index = "TRADE_DATE" in frame.index.names
            for index, record in frame.iterrows():
                index_code = str(record.get("INDEX_CODE", code))
                trade_date = _trade_date_text(
                    index if trade_date_in_index else record.get("TRADE_DATE")
                )
                required = {
                    "open": _safe_float(record.get("OPEN")),
                    "high": _safe_float(record.get("HIGH")),
                    "close": _safe_float(record.get("CLOSE")),
                    "low": _safe_float(record.get("LOW")),
                }
                if (
                    not index_code
                    or not trade_date
                    or any(value is None for value in required.values())
                    or (start_date and trade_date < start_date)
                    or (end_date and trade_date > end_date)
                ):
                    continue
                key = (index_code, trade_date)
                if key in seen:
                    dup_count += 1
                seen[key] = {
                    "index_code": index_code,
                    "trade_date": trade_date,
                    **required,
                    "pre_close": _safe_float(record.get("PRE_CLOSE")),
                    "amount": _safe_float(record.get("AMOUNT")),
                    "volume": _safe_float(record.get("VOLUME")),
                    "pb": _safe_float(record.get("PB")),
                    "pe": _safe_float(record.get("PE")),
                    "total_cap": _safe_float(record.get("TOTAL_CAP")),
                    "a_float_cap": _safe_float(record.get("A_FLOAT_CAP")),
                }
        if dup_count > 0 and ctx.logger:
            ctx.logger.info({
                "event": "swhy_daily_dedup",
                "duplicates_dropped": dup_count,
                "kept": len(seen),
                "run_id": ctx.run_id,
            })
        return list(seen.values())

    def sink(self, ctx: TaskContext, processed: List[Dict[str, Any]]) -> None:
        failures = list((ctx.params or {}).get("_source_failures") or [])
        if processed:
            phoenix = ctx.dept_http.get(DeptServices.PHOENIXA)
            raw_batch_size = (ctx.params or {}).get("sink_batch_size")
            try:
                batch_size = int(raw_batch_size) if raw_batch_size is not None else 5000
                if batch_size <= 0:
                    raise ValueError("must be positive")
            except (TypeError, ValueError) as exc:
                ctx.fail(
                    f"invalid sink_batch_size: {raw_batch_size!r} ({exc})",
                    phase="sink",
                )
                return
            for start in range(0, len(processed), batch_size):
                batch = processed[start:start + batch_size]
                ok = phoenix.upsert_industry_daily(
                    batch,
                    consts.DataSource.DS_AMAZING_DATA.value,
                    taxonomy=Taxonomy.SWHY.value,
                    market="zh_a",
                    run_id=ctx.run_id,
                )
                if ok is False:
                    ctx.fail(
                        "failed to sink SWHY industry daily batch "
                        f"{start // batch_size} to phoenixA",
                        phase="sink",
                    )
                    return
            if ctx.logger:
                ctx.logger.info({
                    "event": "swhy_daily_sink_done",
                    "total_records": len(processed),
                    "batch_size": batch_size,
                    "run_id": ctx.run_id,
                })
        elif ctx.logger:
            ctx.logger.info({
                "event": "swhy_daily_child_sink_skip",
                "reason": "empty",
                "run_id": ctx.run_id,
            })
        if failures:
            ctx.fail(
                "isolated SWHY industry daily failures: "
                f"{[item['code'] for item in failures]}",
                phase="execute",
            )
