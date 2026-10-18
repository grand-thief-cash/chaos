from artemis.consts import DeptServices
from artemis.core.clients.redis_json_cache import RedisJSONCache
from artemis.engines.task_engine.worker_unit import WorkerUnit
from artemis.services.cpi_release_sources import shared_capture_state
from artemis.services.us_risk_sources import collect

SOURCE_STATE=shared_capture_state(RedisJSONCache)


class USRiskRefresh(WorkerUnit):
    def execute(self,ctx):
        rows,stats=collect((ctx.params or {}).get('scope','quotes'),state=SOURCE_STATE)
        ctx.stats.update(stats)
        if not rows:raise RuntimeError('No US risk observations: '+str(stats['source_errors']))
        return rows

    def sink(self,ctx,rows):
        inserted=0
        for offset in range(0,len(rows),1000):
            response=ctx.dept_http[DeptServices.PHOENIXA].post('/api/v2/us-risk/observations/upsert',rows[offset:offset+1000])
            response.raise_for_status();inserted+=response.json()['inserted']
        ctx.stats['inserted_count']=inserted
