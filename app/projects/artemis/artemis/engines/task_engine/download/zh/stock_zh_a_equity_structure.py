from __future__ import annotations

import os
from typing import Any, Dict, Iterable, List

import AmazingData as ad
import pandas as pd

from artemis import consts
from artemis.consts import DeptServices, TaskCode
from artemis.core import TaskContext
from artemis.engines.task_engine.download.zh.utils import (
    get_sdk_date_kwargs,
    get_security_map_for_task,
    normalize_date_yyyymmdd,
)
from artemis.engines.task_engine.orchestrator_unit import OrchestratorUnit
from artemis.engines.task_engine.worker_unit import WorkerUnit
from artemis.engines.task_engine.download.zh.amazing_data_query_retry import (
    call_amazing_data_with_retry,
    forwarded_amazing_data_retry_params,
)


_TOP_LEVEL_FIELDS = {
    "MARKET_CODE", "SECURITY_NAME", "ANN_DATE", "CHANGE_DATE",
    "CURRENT_SIGN", "IS_VALID",
}

# 2010 起的全历史每只证券行数不少，块比财务报表小一档。
DEFAULT_CODES_PER_CHILD = 50
DEFAULT_CHILD_TIMEOUT_SEC = 900


class StockZHAEquityStructure(OrchestratorUnit):
    """股权结构全市场编排：按 codes_per_child 分块，每块一个 CHILD。

    ctx.params:
      - codes_per_child: int (default 50)
      - child_timeout_seconds: number (default 900)
      - start_date / end_date: 传给 CHILD；未配置时 CHILD 默认 2010 起全历史
      - symbols/exchanges: 显式子集（语义同其它下载任务）
    """

    CHILD_TASK_CODE = TaskCode.STOCK_ZH_A_EQUITY_STRUCTURE_CHILD

    def before_execute(self, ctx: TaskContext) -> None:
        from artemis.consts import SDK_NAME
        from artemis.core.sdk.manager import sdk_mgr

        try:
            sdk_mgr.get_sdk(SDK_NAME.AMAZING_DATA)
        except Exception as exc:
            ctx.fail(f"failed to acquire AmazingData SDK: {exc}", phase="before_execute")

    def plan(self, ctx: TaskContext) -> List[Dict[str, Any]]:
        security_map = get_security_map_for_task(ctx)
        if not security_map:
            ctx.fail("empty security_map for equity structure (check PhoenixA /api/v2/securities)", phase="plan")
            return []

        params = ctx.params or {}
        try:
            raw_chunk = params.get("codes_per_child")
            codes_per_child = min(max(int(raw_chunk if raw_chunk is not None else DEFAULT_CODES_PER_CHILD), 1), 2000)
            raw_timeout = params.get("child_timeout_seconds")
            child_timeout = float(raw_timeout) if raw_timeout is not None else DEFAULT_CHILD_TIMEOUT_SEC
        except (TypeError, ValueError) as exc:
            ctx.fail(f"invalid chunk configuration for equity structure: {exc}", phase="plan")
            return []
        if child_timeout <= 0:
            ctx.fail("child_timeout_seconds must be positive", phase="plan")
            return []

        codes = list(security_map.keys())
        child_specs = []
        for start in range(0, len(codes), codes_per_child):
            chunk = codes[start:start + codes_per_child]
            child_specs.append({
                "key": self.CHILD_TASK_CODE,
                "params": {
                    "code_list": chunk,
                    "security_map": {code: security_map[code] for code in chunk},
                    "start_date": params.get("start_date"),
                    "end_date": params.get("end_date"),
                    **forwarded_amazing_data_retry_params(params),
                },
                "timeout_seconds": child_timeout,
            })

        ctx.logger.info({
            "event": "equity_structure_plan_complete",
            "total_codes": len(codes),
            "codes_per_child": codes_per_child,
            "children": len(child_specs),
            "child_timeout_seconds": child_timeout,
            "run_id": ctx.run_id,
        })
        return child_specs


class StockZHAEquityStructureChild(WorkerUnit):
    """Bounded AmazingData equity-structure history for one code chunk.

    ctx.params:
      - code_list + security_map: 父任务规划的分块（注册表已在父级解析）
      - start_date/end_date: 未配置时默认 2010 起全历史
      - symbol_offset/max_symbols_per_run: 单独运行时的遗留自切片参数，
        供未走父任务的手动运行继续使用
    """

    def before_execute(self, ctx: TaskContext) -> None:
        from artemis.consts import SDK_NAME
        from artemis.core.sdk.manager import sdk_mgr

        try:
            sdk_mgr.get_sdk(SDK_NAME.AMAZING_DATA)
            self._info_data = ad.InfoData()
        except Exception as exc:
            ctx.fail(
                f"failed to acquire AmazingData SDK: {exc}",
                phase="before_execute",
            )

    def execute(self, ctx: TaskContext):
        from artemis.core.config_manager import cfg_mgr

        params = ctx.params or {}
        code_list = params.get("code_list")
        security_map = params.get("security_map")
        if code_list and isinstance(security_map, dict) and security_map:
            codes = [str(code) for code in code_list]
            self._security_map = {code: security_map[code] for code in codes}
        else:
            full_map = get_security_map_for_task(ctx)
            all_codes = sorted(full_map)
            offset = max(int(params.get("symbol_offset", 0)), 0)
            max_symbols = min(max(int(params.get("max_symbols_per_run", 20)), 1), 500)
            codes = all_codes[offset:offset + max_symbols]
            self._security_map = {code: full_map[code] for code in codes}

        if not codes:
            ctx.fail("no registered securities selected", phase="execute")
            return None

        cache_dir = os.path.abspath(
            cfg_mgr.task_engine_config().amazing_data_cache_dir,
        )
        os.makedirs(cache_dir, exist_ok=True)
        date_kwargs = get_sdk_date_kwargs(ctx)
        date_kwargs.setdefault("begin_date", 20100101)
        ctx.logger.info({
            "event": "equity_structure_execute_start",
            "code_count": len(codes),
            "chunked_by_parent": bool(params.get("security_map")),
            "date_kwargs": date_kwargs,
            "run_id": ctx.run_id,
        })
        try:
            return call_amazing_data_with_retry(
                ctx, "equity_structure",
                lambda: self._info_data.get_equity_structure(
                    codes, local_path=cache_dir, is_local=False, **date_kwargs,
                ),
            )
        except Exception as exc:
            ctx.fail(f"fetch equity structure failed: {exc}", phase="execute")
            return None

    @staticmethod
    def _frames(result: Any) -> Iterable[pd.DataFrame]:
        if isinstance(result, pd.DataFrame):
            return [result]
        if isinstance(result, dict):
            return [frame for frame in result.values() if isinstance(frame, pd.DataFrame)]
        return []

    @staticmethod
    def _flag(value: Any, default: int) -> int:
        parsed = pd.to_numeric(value, errors="coerce")
        return default if pd.isna(parsed) else int(parsed)

    def post_process(self, ctx: TaskContext, result: Any) -> List[Dict[str, Any]]:
        rows: Dict[tuple, Dict[str, Any]] = {}
        for frame in self._frames(result):
            for record in frame.to_dict("records"):
                market_code = str(record.get("MARKET_CODE") or "").strip()
                security = getattr(self, "_security_map", {}).get(market_code)
                change_date = normalize_date_yyyymmdd(
                    str(record.get("CHANGE_DATE") or ""),
                )
                if not security or not change_date:
                    continue
                ann_date = normalize_date_yyyymmdd(
                    str(record.get("ANN_DATE") or ""),
                )
                data_json: Dict[str, Any] = {}
                for key, value in record.items():
                    if key in _TOP_LEVEL_FIELDS or pd.isna(value):
                        continue
                    if hasattr(value, "item"):
                        value = value.item()
                    data_json[str(key)] = value
                row = {
                    "security_id": int(security["security_id"]),
                    "ann_date": ann_date,
                    "change_date": change_date,
                    "current_sign": self._flag(record.get("CURRENT_SIGN"), 0),
                    "is_valid": self._flag(record.get("IS_VALID"), 1),
                    "data_json": data_json,
                }
                key = (row["security_id"], change_date, ann_date)
                rows[key] = row
        result_rows = sorted(
            rows.values(), key=lambda row: (row["security_id"], row["change_date"]),
        )
        ctx.logger.info({
            "event": "equity_structure_post_process_done",
            "row_count": len(result_rows),
            "run_id": ctx.run_id,
        })
        return result_rows

    def sink(self, ctx, rows: List[Dict[str, Any]]) -> None:
        if not rows:
            return
        source = consts.DataSource.DS_AMAZING_DATA.value
        phoenix = ctx.dept_http[DeptServices.PHOENIXA]
        for start in range(0, len(rows), 500):
            if not phoenix.upsert_equity_structures(
                source=source,
                rows=rows[start:start + 500],
                run_id=ctx.run_id,
            ):
                ctx.fail("failed to sink equity structure", phase="sink")
                return
