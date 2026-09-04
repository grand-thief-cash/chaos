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
from artemis.engines.task_engine.download.zh.utils import get_sdk_date_kwargs
from artemis.engines.task_engine.worker_unit import WorkerUnit


def _safe_float(val):
    try:
        value = float(val)
        return value if math.isfinite(value) else None
    except (ValueError, TypeError):
        return None


def _batch_codes(params: Dict[str, Any]) -> List[str]:
    raw = params.get("index_codes")
    if isinstance(raw, str):
        raw = [item.strip() for item in raw.split(",") if item.strip()]
    if not isinstance(raw, (list, tuple)):
        raw = [params.get("index_code")] if params.get("index_code") else []
    return list(dict.fromkeys(str(item).strip() for item in raw if str(item).strip()))


def _trade_date_text(value: Any) -> str:
    if value is None or pd.isna(value):
        return ""
    raw = str(value).strip()
    if len(raw) == 8 and raw.isdigit():
        return f"{raw[:4]}-{raw[4:6]}-{raw[6:8]}"
    parsed = pd.to_datetime(value, errors="coerce")
    return "" if pd.isna(parsed) else parsed.strftime("%Y-%m-%d")


class StockZHAIndustryWeightSWHYChild(WorkerUnit):
    """Download one incremental multi-industry weight batch."""

    @staticmethod
    def _as_bool(value: Any) -> bool:
        if isinstance(value, bool):
            return value
        return str(value or "").strip().lower() in {"1", "true", "yes", "on"}

    def load_dynamic_parameters(self, ctx: TaskContext) -> None:
        params = ctx.params or {}
        if not self._as_bool(params.get("current_only")):
            return
        if params.get("known_security_keys"):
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
            self._info_data.get_industry_weight,
            dataset="industry_weight",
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
        current_only = self._as_bool(params.get("current_only"))
        known_security_keys = {
            (str(item[0]), str(item[1]).upper())
            for item in params.get("known_security_keys", [])
            if isinstance(item, (list, tuple)) and len(item) == 2
        }
        effective_starts = params.get("effective_start_dates", {})
        end_date = str(params.get("end_date") or "")
        filtered_unknown = 0
        processed: List[Dict[str, Any]] = []
        for code, frame in result.items():
            if not isinstance(frame, pd.DataFrame) or frame.empty:
                continue
            start_date = str(
                effective_starts.get(code) or params.get("start_date") or ""
            )
            for record in frame.to_dict("records"):
                con_code = str(record.get("CON_CODE", "")).strip()
                symbol = con_code.split(".")[0] if "." in con_code else con_code
                exchange = (
                    con_code.rsplit(".", 1)[-1].upper()
                    if "." in con_code else ""
                )
                if current_only and (symbol, exchange) not in known_security_keys:
                    filtered_unknown += 1
                    continue
                trade_date = _trade_date_text(record.get("TRADE_DATE"))
                weight = _safe_float(record.get("WEIGHT"))
                if (
                    not con_code
                    or not trade_date
                    or weight is None
                    or (start_date and trade_date < start_date)
                    or (end_date and trade_date > end_date)
                ):
                    continue
                processed.append({
                    "index_code": str(record.get("INDEX_CODE", code)),
                    "con_code": con_code,
                    "symbol": symbol,
                    "trade_date": trade_date,
                    "weight": weight,
                })
        if current_only and ctx.logger:
            ctx.logger.info({
                "event": "swhy_weight_current_filter",
                "filtered_unknown": filtered_unknown,
                "kept": len(processed),
                "run_id": ctx.run_id,
            })
        if ctx.logger:
            ctx.logger.info({
                "event": "swhy_weight_post_process_result",
                "processed_count": len(processed),
                "run_id": ctx.run_id,
            })
        return processed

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
                ok = phoenix.upsert_industry_weights(
                    batch,
                    consts.DataSource.DS_AMAZING_DATA.value,
                    taxonomy=Taxonomy.SWHY.value,
                    market="zh_a",
                    run_id=ctx.run_id,
                )
                if ok is False:
                    ctx.fail(
                        "failed to sink SWHY industry weights batch "
                        f"{start // batch_size} to phoenixA",
                        phase="sink",
                    )
                    return
            if ctx.logger:
                ctx.logger.info({
                    "event": "swhy_weight_sink_done",
                    "total_records": len(processed),
                    "batch_size": batch_size,
                    "run_id": ctx.run_id,
                })
        elif ctx.logger:
            ctx.logger.info({
                "event": "swhy_weight_child_sink_skip",
                "reason": "empty",
                "run_id": ctx.run_id,
            })
        if failures:
            ctx.fail(
                "isolated SWHY industry weight failures: "
                f"{[item['code'] for item in failures]}",
                phase="execute",
            )
