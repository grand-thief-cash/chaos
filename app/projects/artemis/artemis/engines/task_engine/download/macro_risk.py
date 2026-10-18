from artemis.consts import DeptServices
from artemis.engines.task_engine.worker_unit import WorkerUnit
from artemis.services.macro_sources import collect


class MacroRiskRefresh(WorkerUnit):
    def execute(self, ctx):
        scope = (ctx.params or {}).get("scope", "quotes")
        if scope not in ("full", "quotes"):
            raise ValueError("scope must be full or quotes")
        rows, errors = collect(scope)
        ctx.stats["source_errors"] = errors
        ctx.stats["observation_count"] = len(rows)
        return rows

    def sink(self, ctx, rows):
        response = ctx.dept_http[DeptServices.PHOENIXA].post(
            "/api/v2/macro-risk/observations/upsert", rows
        )
        if response.status_code != 200:
            raise RuntimeError(
                "macro observation persistence failed: " + str(response.status_code)
            )
