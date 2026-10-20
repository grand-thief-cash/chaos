from artemis.consts import DeptServices
from artemis.services.observation_sink import OBSERVATION_SINK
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
        inserted, submitted = OBSERVATION_SINK.write(
            ctx.dept_http[DeptServices.PHOENIXA],
            "/api/v2/macro-risk/observations/upsert", rows,
        )
        ctx.stats.update(inserted_count=inserted, submitted_count=submitted)
