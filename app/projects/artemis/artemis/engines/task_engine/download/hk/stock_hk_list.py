from __future__ import annotations

from typing import Any, Dict, List

import akshare as ak
import pandas as pd

from artemis.consts import DeptServices
from artemis.core import TaskContext
from artemis.engines.task_engine.download.risk_download_utils import (
    rate_limited_call,
)
from artemis.engines.task_engine.worker_unit import WorkerUnit


class StockHKList(WorkerUnit):
    """Refresh the complete Sina Hong Kong stock identity snapshot."""

    def execute(self, ctx: TaskContext):
        result = rate_limited_call(
            ctx,
            "stock_hk_spot",
            ak.stock_hk_spot,
        )
        if not isinstance(result, pd.DataFrame) or result.empty:
            ctx.fail("Hong Kong security source returned no rows", phase="execute")
        return result

    def post_process(
        self,
        ctx: TaskContext,
        result: Any,
    ) -> List[Dict[str, Any]]:
        if not isinstance(result, pd.DataFrame):
            return []
        rows: List[Dict[str, Any]] = []
        for record in result.to_dict("records"):
            symbol = str(record.get("代码") or "").strip().zfill(5)
            name = str(record.get("中文名称") or "").strip()
            if not symbol or not name:
                continue
            rows.append({
                "symbol": symbol,
                "name": name,
                "full_name": str(record.get("英文名称") or "").strip() or None,
                "exchange": "HK",
                "asset_type": "stock",
                "market": "hk",
                "status": "active",
            })
        return list({row["symbol"]: row for row in rows}.values())

    @staticmethod
    def _changed_rows(
        downloaded: List[Dict[str, Any]],
        existing: Dict[str, Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        changed: List[Dict[str, Any]] = []
        for row in downloaded:
            current = existing.get(row["symbol"])
            if current is None or any(
                str(current.get(field) or "") != str(row.get(field) or "")
                for field in ("name", "full_name", "status")
            ):
                changed.append(row)
        return changed

    def sink(self, ctx: TaskContext, rows: List[Dict[str, Any]]) -> None:
        phoenix = ctx.dept_http[DeptServices.PHOENIXA]
        registry = phoenix.get_securities(
            asset_type="stock",
            market="hk",
            limit=20000,
        )
        existing = {row["symbol"]: row for row in registry.values()}
        changed = self._changed_rows(rows, existing)
        ctx.stats["downloaded_identity_count"] = len(rows)
        ctx.stats["changed_identity_count"] = len(changed)
        if changed and not phoenix.upsert_securities(changed, run_id=ctx.run_id):
            ctx.fail(
                "failed to incrementally update Hong Kong security registry",
                phase="sink",
            )
