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


class StockZHAIndustryWeightSWHYChild(WorkerUnit):
    """下载单个申万行业指数的成分股日权重数据。

    ctx.params:
      - index_code: str - 行业指数代码（SDK格式如 "801010.SI"）
      - current_only: 只保留 PhoenixA 注册表内的在市证券，过滤退市股，
        否则整批 upsert 会因 unknown security 400 失败（run 898）。
    """

    @staticmethod
    def _as_bool(value: Any) -> bool:
        if isinstance(value, bool):
            return value
        return str(value or "").strip().lower() in {"1", "true", "yes", "on"}

    def load_dynamic_parameters(self, ctx: TaskContext) -> None:
        if not self._as_bool((ctx.params or {}).get("current_only")):
            return
        phoenix = ctx.dept_http.get(DeptServices.PHOENIXA)
        securities = phoenix.get_securities(
            asset_type="stock",
            market="zh_a",
            status="active",
            limit=20000,
        )
        ctx.params["known_security_keys"] = [
            [str(info.get("symbol", "")), str(info.get("exchange", "")).upper()]
            for info in securities.values()
            if str(info.get("symbol", ""))
            and str(info.get("exchange", "")).upper() in {"SH", "SZ", "BJ"}
        ]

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
        # AmazingData treats local_path as a string prefix, not a directory
        # argument, and therefore requires the trailing separator.
        cache_dir = os.path.join(os.path.abspath(task_engine_cfg.amazing_data_cache_dir), "")
        os.makedirs(cache_dir, exist_ok=True)

        sdk_date_kwargs = get_sdk_date_kwargs(ctx)

        try:
            result = self._info_data.get_industry_weight(
                [index_code], local_path=cache_dir, is_local=False, **sdk_date_kwargs
            )
            return result
        except Exception as e:
            ctx.fail(f"fetch SWHY industry weight for {index_code} failed: {e}", phase='execute')
            return {}

    def post_process(self, ctx: TaskContext, result: Dict[str, Any]) -> List[Dict[str, Any]]:
        current_only = self._as_bool((ctx.params or {}).get("current_only"))
        known_security_keys = {
            (str(item[0]), str(item[1]).upper())
            for item in (ctx.params or {}).get("known_security_keys", [])
            if isinstance(item, (list, tuple)) and len(item) == 2
        }
        filtered_unknown = 0
        processed = []
        for code, df in result.items():
            if not isinstance(df, pd.DataFrame) or df.empty:
                ctx.logger.info({
                    'event': 'swhy_weight_post_process_skip',
                    'code': code,
                    'type': type(df).__name__,
                    'empty': getattr(df, 'empty', True),
                    'run_id': ctx.run_id,
                })
                continue
            for _, row in df.iterrows():
                con_code = str(row.get("CON_CODE", "")).strip()
                symbol = con_code.split(".")[0] if "." in con_code else con_code
                exchange = con_code.rsplit(".", 1)[-1].upper() if "." in con_code else ""
                if current_only and (symbol, exchange) not in known_security_keys:
                    filtered_unknown += 1
                    continue
                raw_td = str(row.get("TRADE_DATE", ""))
                if len(raw_td) == 8 and raw_td.isdigit():
                    trade_date = f"{raw_td[:4]}-{raw_td[4:6]}-{raw_td[6:8]}"
                else:
                    trade_date = raw_td
                weight = _safe_float(row.get("WEIGHT"))
                if not con_code or not trade_date or weight is None:
                    continue
                processed.append({
                    "index_code": str(row.get("INDEX_CODE", code)),
                    "con_code": con_code,
                    "symbol": symbol,
                    "trade_date": trade_date,
                    "weight": weight,
                })
        if current_only:
            ctx.logger.info({
                'event': 'swhy_weight_current_filter',
                'filtered_unknown': filtered_unknown,
                'kept': len(processed),
                'run_id': ctx.run_id,
            })
        ctx.logger.info({
            'event': 'swhy_weight_post_process_result',
            'processed_count': len(processed),
            'run_id': ctx.run_id,
        })
        return processed

    def sink(self, ctx, processed: List[Dict[str, Any]]):
        if not processed:
            ctx.logger.info({'event': 'swhy_weight_child_sink_skip', 'reason': 'empty', 'run_id': ctx.run_id})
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
            ok = phoenixA_client.upsert_industry_weights(
                batch,
                consts.DataSource.DS_AMAZING_DATA.value,
                taxonomy=Taxonomy.SWHY.value,
                market="zh_a",
                run_id=ctx.run_id,
            )
            if ok is False:
                ctx.fail(
                    f"failed to sink SWHY industry weights batch {start // batch_size} to phoenixA",
                    phase="sink",
                )
                return

        ctx.logger.info({
            "event": "swhy_weight_sink_done",
            "total_records": len(processed),
            "batch_size": batch_size,
            "run_id": ctx.run_id,
        })
