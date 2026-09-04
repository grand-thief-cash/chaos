import math
import os
from typing import Any, Dict, List

import AmazingData as ad
import pandas as pd

from artemis import consts
from artemis.consts import DeptServices, Taxonomy
from artemis.core import TaskContext
from artemis.engines.task_engine.worker_unit import WorkerUnit
from artemis.engines.task_engine.download.zh.utils import get_sdk_date_kwargs


def _safe_float(val):
    """Convert to float while preserving unavailable source values as NULL."""
    try:
        f = float(val)
        if not math.isfinite(f):
            return None
        return f
    except (ValueError, TypeError):
        return None


class StockZHAIndustryDailySWHYChild(WorkerUnit):
    """下载单个申万行业指数的日行情数据（OHLCV、PE、PB、市值等）。"""

    def before_execute(self, ctx: TaskContext) -> None:
        from artemis.core.sdk.manager import sdk_mgr
        from artemis.consts import SDK_NAME

        try:
            sdk_mgr.get_sdk(SDK_NAME.AMAZING_DATA)
        except Exception as e:
            ctx.fail(f"failed to acquire AmazingData SDK: {e}", phase='before_execute')
            return

        self._info_data = ad.InfoData()

    def execute(self, ctx):
        from artemis.core.config_manager import cfg_mgr

        params = ctx.params or {}
        index_code = params.get("index_code")
        if not index_code:
            ctx.fail("missing index_code", phase='execute')
            return {}

        task_engine_cfg = cfg_mgr.task_engine_config()
        # AmazingData concatenates local_path with its own subdirectories and
        # requires the path prefix to end in a separator.
        cache_dir = os.path.join(os.path.abspath(task_engine_cfg.amazing_data_cache_dir), "")
        os.makedirs(cache_dir, exist_ok=True)

        sdk_date_kwargs = get_sdk_date_kwargs(ctx)

        try:
            result = self._info_data.get_industry_daily(
                [index_code], local_path=cache_dir, is_local=False, **sdk_date_kwargs
            )
            return result
        except Exception as e:
            ctx.fail(f"fetch SWHY industry daily for {index_code} failed: {e}", phase='execute')
            return {}

    def post_process(self, ctx: TaskContext, result: Dict[str, Any]) -> List[Dict[str, Any]]:
        seen = {}
        dup_count = 0
        for code, df in result.items():
            if not isinstance(df, pd.DataFrame) or df.empty:
                continue
            trade_date_in_index = "TRADE_DATE" in df.index.names
            for idx, row in df.iterrows():
                index_code = str(row.get("INDEX_CODE", code))
                if trade_date_in_index:
                    ts = idx
                    trade_date = ts.strftime("%Y-%m-%d") if hasattr(ts, "strftime") else str(ts)[:10]
                else:
                    trade_date = str(row.get("TRADE_DATE", ""))
                required = {
                    "open": _safe_float(row.get("OPEN")),
                    "high": _safe_float(row.get("HIGH")),
                    "close": _safe_float(row.get("CLOSE")),
                    "low": _safe_float(row.get("LOW")),
                }
                if not index_code or not trade_date or any(v is None for v in required.values()):
                    continue
                key = (index_code, trade_date)
                if key in seen:
                    dup_count += 1
                seen[key] = {
                    "index_code": index_code,
                    "trade_date": trade_date,
                    **required,
                    "pre_close": _safe_float(row.get("PRE_CLOSE")),
                    "amount": _safe_float(row.get("AMOUNT")),
                    "volume": _safe_float(row.get("VOLUME")),
                    "pb": _safe_float(row.get("PB")),
                    "pe": _safe_float(row.get("PE")),
                    "total_cap": _safe_float(row.get("TOTAL_CAP")),
                    "a_float_cap": _safe_float(row.get("A_FLOAT_CAP")),
                }
        if dup_count > 0:
            ctx.logger.info({
                'event': 'swhy_daily_dedup',
                'duplicates_dropped': dup_count,
                'kept': len(seen),
                'run_id': ctx.run_id,
            })
        return list(seen.values())

    def sink(self, ctx, processed: List[Dict[str, Any]]):
        if not processed:
            ctx.logger.info({'event': 'swhy_daily_child_sink_skip', 'reason': 'empty', 'run_id': ctx.run_id})
            return

        from artemis.consts import Taxonomy

        phoenixA_client = ctx.dept_http.get(DeptServices.PHOENIXA)
        raw_batch_size = (ctx.params or {}).get("sink_batch_size")
        try:
            batch_size = int(raw_batch_size) if raw_batch_size is not None else 5000
            if batch_size <= 0:
                raise ValueError("must be positive")
        except (TypeError, ValueError) as exc:
            ctx.fail(f"invalid sink_batch_size: {raw_batch_size!r} ({exc})", phase="sink")
            return

        for start in range(0, len(processed), batch_size):
            batch = processed[start:start + batch_size]
            ok = phoenixA_client.upsert_industry_daily(
                batch,
                consts.DataSource.DS_AMAZING_DATA.value,
                taxonomy=Taxonomy.SWHY.value,
                market="zh_a",
                run_id=ctx.run_id,
            )
            if ok is False:
                ctx.fail(
                    f"failed to sink SWHY industry daily batch {start // batch_size} to phoenixA",
                    phase="sink",
                )
                return

        ctx.logger.info({
            "event": "swhy_daily_sink_done",
            "total_records": len(processed),
            "batch_size": batch_size,
            "run_id": ctx.run_id,
        })
