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
        if scope == "recent":
            from artemis.services.us_credit import high_yield
            extra, status = high_yield(state=SOURCE_STATE)
            ctx.stats["hy_status"] = status
            from artemis.services import us_etf
            bars, ctx.stats["etf_status"] = us_etf.collect(SOURCE_STATE)
            rows = [*rows, *extra, *bars]
            from artemis.services import us_filings
            ctx.stats["sec_watch_status"] = us_filings.collect()
            from artemis.services import us_halts
            ctx.stats["nasdaq_halt_status"] = us_halts.collect()
        if not rows:
            raise RuntimeError('No US risk observations: '+str(stats['source_errors']))
        return rows

    def sink(self,ctx,rows):
        from artemis.services.observation_sink import OBSERVATION_SINK
        from artemis.services import us_etf
        path = '/api/v2/us-risk/observations/upsert'
        client = ctx.dept_http[DeptServices.PHOENIXA]
        optional = {"HY_OAS": "hy", "ETF_CLOSE": "etf"}
        primary = [r for r in rows if r["metric"] not in optional]
        inserted, submitted = OBSERVATION_SINK.write(client, path, primary)
        ctx.stats.update(inserted_count=inserted, submitted_count=submitted)
        for metric, key in optional.items():
            batch = [r for r in rows if r["metric"] == metric]
            if not batch:
                continue
            try:
                added, sent = OBSERVATION_SINK.write(client, path, batch)
                ctx.stats[key+"_inserted"] = added
                ctx.stats[key+"_submitted"] = sent
                if metric == "ETF_CLOSE":
                    us_etf.checkpoint(SOURCE_STATE, batch)
            except Exception as exc:
                ctx.stats[key+"_status"] = "SINK_FAILED"
                ctx.stats[key+"_error"] = type(exc).__name__
