from __future__ import annotations

from typing import Any, Dict, List

import pandas as pd

from artemis.consts import DeptServices, TaskCode
from artemis.core import TaskContext
from artemis.engines.task_engine.fanout_unit import FanoutOrchestratorUnit
from artemis.engines.task_engine.download.risk_download_utils import (
    date_string,
    rate_limited_call,
)
from artemis.engines.task_engine.worker_unit import WorkerUnit

from .common import (
    frame_rows,
    fred_frame,
    opportunity_start_date,
    registry_by_code,
)


FRED_SERIES = {
    "US_PCB_PPI": "PCU3344123344120",
    "US_SEMICONDUCTOR_PPI": "PCU334413334413",
}


class OpportunityIndustryIndicatorsChild(WorkerUnit):
    """Download raw PCB and semiconductor industry price indicators."""

    def load_dynamic_parameters(self, ctx: TaskContext) -> None:
        phoenix = ctx.dept_http[DeptServices.PHOENIXA]
        identities = registry_by_code(phoenix.list_industry_series(), "series_id")
        missing = sorted(set(FRED_SERIES) - identities.keys())
        if missing:
            ctx.fail(f"industry series missing from PhoenixA registry: {missing}", phase="load_dynamic_parameters")
            return
        ids = [identities[code]["series_id"] for code in FRED_SERIES]
        latest = phoenix.get_industry_indicator_last_updates(source="fred", series_ids=ids)
        ctx.params["series_registry"] = identities
        ctx.params["start_dates"] = {
            identity_id: opportunity_start_date(
                ctx.params, latest.get(identity_id), "2015-01-01"
            )
            for identity_id in ids
        }
        ctx.params["pending_series"] = list(FRED_SERIES)

    def execute(self, ctx: TaskContext) -> Dict[str, Any]:
        return {
            code: rate_limited_call(ctx, f"fred:{series_id}", lambda series_id=series_id: fred_frame(series_id))
            for code in (ctx.params or {}).get("pending_series", [])
            for series_id in [FRED_SERIES[code]]
        }

    def post_process(self, ctx: TaskContext, result: Any) -> List[Dict[str, Any]]:
        rows: List[Dict[str, Any]] = []
        end_date = date_string((ctx.params or {}).get("end_date") or pd.Timestamp.now())
        for code, frame in result.items() if isinstance(result, dict) else []:
            fred_series_id = FRED_SERIES[code]
            rows.extend(frame_rows(
                frame,
                date_field="observation_date",
                value_fields={code: fred_series_id},
                identities=ctx.params["series_registry"],
                id_field="series_id",
                date_output_field="observation_date",
                value_output_field="value",
                start_dates=ctx.params["start_dates"],
                end_date=end_date,
                extra={"fred_series_id": fred_series_id},
            ))
        return rows

    def sink(self, ctx: TaskContext, rows: List[Dict[str, Any]]) -> None:
        if rows and not ctx.dept_http[DeptServices.PHOENIXA].upsert_industry_indicators(
            source="fred", rows=rows, run_id=ctx.run_id,
        ):
            ctx.fail("failed to sink industry indicators", phase="sink")
        ctx.stats["rows"] = len(rows)


class OpportunityIndustryIndicators(FanoutOrchestratorUnit):
    worker_cls = OpportunityIndustryIndicatorsChild
    child_task_code = TaskCode.OPPORTUNITY_INDUSTRY_INDICATORS_CHILD
    fanout_param = 'pending_series'
