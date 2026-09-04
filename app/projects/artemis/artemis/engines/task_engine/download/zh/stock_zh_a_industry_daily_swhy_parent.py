from __future__ import annotations

from typing import Any, Dict, List

from artemis.consts import DeptServices, TaskCode
from artemis.core import TaskContext
from artemis.engines.task_engine.download.zh.stock_zh_a_industry_weight_swhy_parent import (
    _build_industry_plan,
    _resolve_index_codes,
)
from artemis.engines.task_engine.orchestrator_unit import OrchestratorUnit


class StockZHAIndustryDailySWHY(OrchestratorUnit):
    """Plan incremental multi-industry daily-bar batches from one watermark query."""

    def parameter_check(self, ctx: TaskContext):
        params = ctx.incoming_params or {}
        index_codes = params.get("index_codes")
        if index_codes is not None and not isinstance(index_codes, list):
            ctx.fail(
                "index_codes must be a list of index codes "
                f"(e.g. ['851426.SI']), got {type(index_codes).__name__}",
                phase="parameter_check",
            )

    def before_execute(self, ctx: TaskContext) -> None:
        return None

    def plan(self, ctx: TaskContext) -> List[Dict[str, Any]]:
        phoenix = (getattr(ctx, "dept_http", {}) or {}).get(DeptServices.PHOENIXA)
        loader = (
            phoenix.get_industry_daily_last_updates
            if phoenix is not None
            else lambda *_args, **_kwargs: {}
        )
        return _build_industry_plan(
            ctx,
            child_task_code=TaskCode.STOCK_ZH_A_INDUSTRY_DAILY_SWHY_CHILD,
            watermark_loader=loader,
            include_current_only=False,
        )


__all__ = ["StockZHAIndustryDailySWHY", "_resolve_index_codes"]
