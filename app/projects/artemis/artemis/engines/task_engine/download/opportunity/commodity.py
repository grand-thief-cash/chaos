from __future__ import annotations

from typing import Any, Dict, List

import akshare as ak
import pandas as pd

from artemis.consts import DeptServices, TaskCode
from artemis.core import TaskContext
from artemis.engines.task_engine.fanout_unit import FanoutOrchestratorUnit
from artemis.engines.task_engine.download.risk_download_utils import (
    date_string,
    rate_limited_call,
)
from artemis.engines.task_engine.worker_unit import WorkerUnit

from .common import frame_rows, opportunity_start_date, registry_by_code


class OpportunityCommoditySpotsChild(WorkerUnit):
    """Download SGE gold/silver benchmarks and 99QH rebar spot prices."""

    def load_dynamic_parameters(self, ctx: TaskContext) -> None:
        phoenix = ctx.dept_http[DeptServices.PHOENIXA]
        identities = registry_by_code(phoenix.list_commodity_spots(), "spot_id")
        required = {
            "CN_REBAR_99QH", "CN_SGE_GOLD_AM", "CN_SGE_GOLD_PM",
            "CN_SGE_SILVER_AM", "CN_SGE_SILVER_PM",
        }
        missing = sorted(required - identities.keys())
        if missing:
            ctx.fail(f"commodity spots missing from PhoenixA registry: {missing}", phase="load_dynamic_parameters")
            return
        ids = [identities[code]["spot_id"] for code in required]
        latest = phoenix.get_commodity_spot_last_updates(source="akshare", spot_ids=ids)
        ctx.params["spot_registry"] = identities
        ctx.params["start_dates"] = {
            spot_id: opportunity_start_date(
                ctx.params, latest.get(spot_id), "2015-01-01"
            )
            for spot_id in ids
        }
        ctx.params["pending_sources"] = ["gold", "silver", "rebar"]

    def execute(self, ctx: TaskContext) -> Dict[str, Any]:
        downloaders = {
            "gold": (
                "spot_golden_benchmark_sge",
                ak.spot_golden_benchmark_sge,
            ),
            "silver": (
                "spot_silver_benchmark_sge",
                ak.spot_silver_benchmark_sge,
            ),
            "rebar": (
                "spot_price_qh:螺纹钢",
                lambda: ak.spot_price_qh(symbol="螺纹钢"),
            ),
        }
        return {
            source: rate_limited_call(ctx, *downloaders[source])
            for source in (ctx.params or {}).get("pending_sources", [])
        }

    def post_process(self, ctx: TaskContext, result: Any) -> List[Dict[str, Any]]:
        identities = ctx.params["spot_registry"]
        end_date = date_string((ctx.params or {}).get("end_date") or pd.Timestamp.now())
        rows: List[Dict[str, Any]] = []
        specs = [
            (result.get("gold"), "交易时间", {"CN_SGE_GOLD_AM": "早盘价", "CN_SGE_GOLD_PM": "晚盘价"}, "spot_golden_benchmark_sge"),
            (result.get("silver"), "交易时间", {"CN_SGE_SILVER_AM": "早盘价", "CN_SGE_SILVER_PM": "晚盘价"}, "spot_silver_benchmark_sge"),
            (result.get("rebar"), "日期", {"CN_REBAR_99QH": "现货价格"}, "spot_price_qh"),
        ]
        for frame, date_field, fields, source_api in specs:
            rows.extend(frame_rows(
                frame,
                date_field=date_field,
                value_fields=fields,
                identities=identities,
                id_field="spot_id",
                date_output_field="quote_date",
                value_output_field="price",
                start_dates=ctx.params["start_dates"],
                end_date=end_date,
                extra={"source_api": source_api},
            ))
        return rows

    def sink(self, ctx: TaskContext, rows: List[Dict[str, Any]]) -> None:
        if rows and not ctx.dept_http[DeptServices.PHOENIXA].upsert_commodity_spots(
            source="akshare", rows=rows, run_id=ctx.run_id,
        ):
            ctx.fail("failed to sink commodity spot prices", phase="sink")
        ctx.stats["rows"] = len(rows)


class OpportunityCommoditySpots(FanoutOrchestratorUnit):
    worker_cls = OpportunityCommoditySpotsChild
    child_task_code = TaskCode.OPPORTUNITY_COMMODITY_SPOTS_CHILD
    fanout_param = 'pending_sources'
