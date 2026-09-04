from __future__ import annotations

import json
from collections import defaultdict
from typing import Any, Callable, Dict, List, Optional

import pandas as pd

from artemis import consts
from artemis.consts import DeptServices, TaskCode
from artemis.core import TaskContext
from artemis.engines.task_engine.download.risk_download_utils import (
    date_string,
    incremental_start_date,
)
from artemis.engines.task_engine.orchestrator_unit import OrchestratorUnit


def _as_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _category_is_active(category: Dict[str, Any]) -> bool:
    attrs = category.get("attrs")
    if isinstance(attrs, str):
        try:
            attrs = json.loads(attrs)
        except (TypeError, ValueError):
            attrs = {}
    if not isinstance(attrs, dict):
        attrs = {}
    try:
        return int(attrs.get("is_pub", 0)) == 1
    except (TypeError, ValueError):
        return False


def _resolve_industry_categories(ctx: TaskContext) -> Optional[List[Dict[str, Any]]]:
    params = ctx.params or {}
    if not isinstance(getattr(ctx, "stats", None), dict):
        ctx.stats = {}
    raw = params.get("index_codes")
    if raw:
        if isinstance(raw, str):
            raw = [item.strip() for item in raw.split(",") if item.strip()]
        if isinstance(raw, list):
            codes = list(dict.fromkeys(
                str(item).strip() for item in raw if str(item).strip()
            ))
            # Explicit codes are a repair/debug scope and intentionally bypass
            # the automatic active-only lifecycle filter.
            return [{"index_code": code, "explicit": True} for code in codes]

    phoenix = (getattr(ctx, "dept_http", {}) or {}).get(DeptServices.PHOENIXA)
    if phoenix is None:
        ctx.fail("PhoenixA client is required to resolve SWHY industries", phase="plan")
        return None
    payload = phoenix.query_industry_categories(
        source=consts.DataSource.DS_AMAZING_DATA.value,
        taxonomy=consts.Taxonomy.SWHY.value,
        market="zh_a",
        page_size=9999,
    )
    categories = [
        item for item in payload.get("list", [])
        if isinstance(item, dict) and item.get("index_code")
    ]
    if _as_bool(params.get("active_industries_only"), default=True):
        active = [item for item in categories if _category_is_active(item)]
        ctx.stats["inactive_industries_skipped"] = len(categories) - len(active)
        return active
    return categories


def _resolve_index_codes(ctx: TaskContext) -> Optional[List[str]]:
    categories = _resolve_industry_categories(ctx)
    if categories is None:
        return None
    return [str(item["index_code"]) for item in categories]


def _latest_market_target(
    ctx: TaskContext,
    phoenix: Any,
    watermarks: Dict[str, str],
) -> str:
    params = ctx.params or {}
    explicit_end = date_string(params.get("end_date"))
    if explicit_end:
        return explicit_end

    latest_market = ""
    try:
        registry = phoenix.get_securities(
            symbols=["000001"],
            asset_type="index",
            market="zh_a",
            exchanges=["SH"],
            limit=10,
        )
        ids = [
            int(item["security_id"])
            for item in registry.values()
            if str(item.get("symbol")) == "000001"
            and str(item.get("exchange", "")).upper() == "SH"
        ]
        if ids:
            market_updates = phoenix.get_bars_last_update(
                asset_type="index",
                market="zh_a",
                period="daily",
                adjust="nf",
                security_ids=ids,
            )
            latest_market = max(
                (date_string(value) for value in market_updates.values()),
                default="",
            )
    except Exception as exc:
        if ctx.logger:
            ctx.logger.warning({
                "event": "swhy_market_target_lookup_failed",
                "error": str(exc),
                "run_id": ctx.run_id,
            })

    market_base = pd.Timestamp(latest_market or pd.Timestamp.now()).normalize()
    lag = max(int(params.get("source_lag_business_days", 1)), 0)
    lagged_market = (market_base - pd.offsets.BDay(lag)).strftime("%Y-%m-%d")
    known = [date_string(value) for value in watermarks.values() if date_string(value)]
    return max([lagged_market, *known])


def _known_active_security_keys(phoenix: Any) -> List[List[str]]:
    securities = phoenix.get_securities(
        asset_type="stock",
        market="zh_a",
        status="active",
        limit=20000,
    )
    return [
        [str(info.get("symbol", "")), str(info.get("exchange", "")).upper()]
        for info in securities.values()
        if str(info.get("symbol", ""))
        and str(info.get("exchange", "")).upper() in {"SH", "SZ", "BJ"}
    ]


def _build_industry_plan(
    ctx: TaskContext,
    *,
    child_task_code: TaskCode,
    watermark_loader: Callable[..., Dict[str, str]],
    include_current_only: bool,
) -> List[Dict[str, Any]]:
    categories = _resolve_industry_categories(ctx)
    if not categories:
        if categories is not None:
            ctx.fail("no valid industry index codes resolved", phase="plan")
        return []
    codes = [str(item["index_code"]) for item in categories]
    params = ctx.params or {}
    phoenix = (getattr(ctx, "dept_http", {}) or {}).get(DeptServices.PHOENIXA)
    if phoenix is None:
        # Explicit-code unit/manual plans may omit clients. Production always
        # has PhoenixA and therefore always takes the bulk-watermark path.
        watermarks: Dict[str, str] = {}
        target_date = date_string(params.get("end_date") or pd.Timestamp.now())
    else:
        watermarks = watermark_loader(
            codes,
            source=consts.DataSource.DS_AMAZING_DATA.value,
            taxonomy=consts.Taxonomy.SWHY.value,
            market="zh_a",
        )
        target_date = _latest_market_target(ctx, phoenix, watermarks)

    start_default = str(params.get("start_date") or "2010-01-01")
    by_start: Dict[str, List[str]] = defaultdict(list)
    completed = 0
    for code in codes:
        start = incremental_start_date(
            params.get("start_date"), watermarks.get(code), start_default,
        )
        if start > target_date:
            completed += 1
            continue
        by_start[start].append(code)

    try:
        codes_per_child = int(params.get("codes_per_child", 10))
    except (TypeError, ValueError) as exc:
        ctx.fail(f"invalid codes_per_child: {exc}", phase="plan")
        return []
    if codes_per_child <= 0 or codes_per_child > 100:
        ctx.fail("codes_per_child must be between 1 and 100", phase="plan")
        return []

    known_security_keys: List[List[str]] = []
    if (
        include_current_only
        and _as_bool(params.get("current_only"))
        and phoenix is not None
    ):
        known_security_keys = _known_active_security_keys(phoenix)

    specs: List[Dict[str, Any]] = []
    child_timeout = params.get("child_timeout_seconds")
    forwarded = (
        "sdk_retry_attempts",
        "sdk_retry_initial_backoff_seconds",
        "sdk_retry_max_backoff_seconds",
        "sink_batch_size",
    )
    for start_date, start_codes in sorted(by_start.items()):
        for offset in range(0, len(start_codes), codes_per_child):
            batch = start_codes[offset:offset + codes_per_child]
            child_params: Dict[str, Any] = {
                "index_codes": batch,
                "effective_start_dates": {
                    code: start_date for code in batch
                },
                "start_date": start_date,
                "end_date": target_date,
            }
            for key in forwarded:
                if params.get(key) is not None:
                    child_params[key] = params[key]
            if include_current_only:
                child_params["current_only"] = params.get("current_only")
                if known_security_keys:
                    child_params["known_security_keys"] = known_security_keys
            spec: Dict[str, Any] = {
                "key": child_task_code.value,
                "params": child_params,
            }
            if child_timeout is not None:
                spec["timeout_seconds"] = child_timeout
            specs.append(spec)

    if specs:
        ctx.params["continue_on_child_failure"] = True
        ctx.params["fail_after_child_failures"] = True
        ctx.params["max_child_failures"] = len(specs) + 1
        ctx.params["max_consecutive_child_failures"] = len(specs) + 1
    ctx.stats.update({
        "industry_codes_total": len(codes),
        "industry_codes_caught_up": completed,
        "industry_codes_pending": sum(len(value) for value in by_start.values()),
        "industry_target_date": target_date,
        "industry_batches": len(specs),
    })
    if ctx.logger:
        ctx.logger.info({
            "event": "swhy_industry_plan_complete",
            **ctx.stats,
            "run_id": ctx.run_id,
        })
    return specs


class StockZHAIndustryWeightSWHY(OrchestratorUnit):
    """Plan incremental multi-industry weight batches from one watermark query."""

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
            phoenix.get_industry_weight_last_updates
            if phoenix is not None
            else lambda *_args, **_kwargs: {}
        )
        return _build_industry_plan(
            ctx,
            child_task_code=TaskCode.STOCK_ZH_A_INDUSTRY_WEIGHT_SWHY_CHILD,
            watermark_loader=loader,
            include_current_only=True,
        )
