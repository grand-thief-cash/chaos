from datetime import timedelta
from artemis.consts import DeptServices
from artemis.core.clients.redis_json_cache import RedisJSONCache
from artemis.engines.task_engine.worker_unit import WorkerUnit
from artemis.services.cpi_release_sources import shared_capture_state, utc_now
from artemis.services.us_risk_sources import collect

SOURCE_STATE=shared_capture_state(RedisJSONCache)


class USRiskRefresh(WorkerUnit):
    def execute(self,ctx):
        scope=(ctx.params or {}).get('scope','quotes')
        options={}
        if scope=='recent':
            now=utc_now().date()
            response=ctx.dept_http[DeptServices.PHOENIXA].get('/api/v2/us-risk/daily-states/latest')
            response.raise_for_status()
            states={row['asset']:row for row in response.json()['data'] if row['rule_version']=='R33_DAILY_R26_V1'}
            if all(asset in states for asset in ('SPX','NDX','SOX')):
                from datetime import date
                earliest=min(date.fromisoformat(states[asset]['source_session']) for asset in ('SPX','NDX','SOX'))
                # Include the processed evidence window and any actual outage.
                start=min(now-timedelta(days=30),earliest-timedelta(days=18))
            else:
                start=now-timedelta(days=550)
            options['start_date']=start.isoformat()
            ctx.stats['history_start_date']=start.isoformat()
        rows,stats=collect(scope,state=SOURCE_STATE,**options)
        ctx.stats.update(stats)
        if not rows:raise RuntimeError('No US risk observations: '+str(stats['source_errors']))
        return rows

    def sink(self,ctx,rows):
        inserted=0
        for offset in range(0,len(rows),1000):
            response=ctx.dept_http[DeptServices.PHOENIXA].post('/api/v2/us-risk/observations/upsert',rows[offset:offset+1000])
            response.raise_for_status();inserted+=response.json()['inserted']
        ctx.stats['inserted_count']=inserted
