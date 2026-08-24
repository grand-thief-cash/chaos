from __future__ import annotations

from typing import Any, Dict, List

from artemis.consts import DeptServices
from artemis.core import TaskContext
from artemis.engines.task_engine.worker_unit import WorkerUnit


class OpportunityZhFuturesList(WorkerUnit):
    """Register the explicitly configured mainland futures whitelist."""

    def execute(self, ctx: TaskContext) -> List[Dict[str, Any]]:
        configured = (ctx.params or {}).get("contracts") or []
        rows: List[Dict[str, Any]] = []
        for item in configured:
            if not isinstance(item, dict):
                continue
            symbol = str(item.get("symbol") or "").strip().upper()
            name = str(item.get("name") or "").strip()
            exchange = str(item.get("exchange") or "").strip().upper()
            if symbol and name and exchange:
                rows.append({
                    "symbol": symbol,
                    "name": name,
                    "exchange": exchange,
                    "asset_type": "futures",
                    "market": "zh",
                    "status": "active",
                })
        if not rows:
            ctx.fail("OPPORTUNITY_ZH_FUTURES_LIST requires contracts", phase="execute")
        return rows

    def sink(self, ctx: TaskContext, rows: List[Dict[str, Any]]) -> None:
        phoenix = ctx.dept_http[DeptServices.PHOENIXA]
        existing = phoenix.get_securities(asset_type="futures", market="zh", limit=20000)
        by_key = {(row["exchange"], row["symbol"]): row for row in existing.values()}
        changed = [
            row for row in rows
            if (row["exchange"], row["symbol"]) not in by_key
            or any(str(by_key[(row["exchange"], row["symbol"])].get(field, "")) != str(row[field]) for field in ("name", "status"))
        ]
        if changed and not phoenix.upsert_securities(changed, run_id=ctx.run_id):
            ctx.fail("failed to upsert mainland futures identities", phase="sink")
        ctx.stats["configured"] = len(rows)
        ctx.stats["changed"] = len(changed)
