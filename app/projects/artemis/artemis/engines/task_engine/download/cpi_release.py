"""CPI has its own calendar and release-window jobs; no long-running poll loop."""
from datetime import timedelta
from zoneinfo import ZoneInfo

from artemis.consts import DeptServices
from artemis.core.clients.redis_json_cache import RedisJSONCache
from artemis.engines.task_engine.worker_unit import WorkerUnit
from artemis.services.cpi_release_sources import METRICS, shared_capture_state, timestamp, utc_now
from artemis.services import economic_release_sources as source

SOURCE_STATE = shared_capture_state(RedisJSONCache)


class CPIReleaseRefresh(WorkerUnit):
    label = 'CPI'
    metrics = frozenset(METRICS.values())

    def calendar_rows(self, today):
        return source.collect_calendar('cpi', today, state=SOURCE_STATE)

    def day_rows(self, day):
        return source.collect('cpi', day, day, state=SOURCE_STATE, include_weekly=False, fast=True)

    def execute(self, ctx):
        scope = (ctx.params or {}).get('scope', 'calendar')
        if scope not in ('calendar', 'window'):
            raise ValueError(self.label + ' scope must be calendar or window')
        now = utc_now()
        today = now.astimezone(ZoneInfo('Asia/Shanghai')).date()
        if scope == 'calendar':
            rows, stats = self.calendar_rows(today)
        else:
            # Small release journal, independent from the old full macro task.
            # Freeze pagination even if collectors are writing concurrently.
            client = ctx.dept_http[DeptServices.PHOENIXA]
            params = {'start_date': (today - timedelta(days=1)).isoformat(), 'limit': 1000}
            scheduled = set()
            for _ in range(20):
                response = client.get('/api/v2/macro-risk/releases', params=params)
                response.raise_for_status()
                body = response.json()
                for row in body['data']:
                    if row.get('metric') not in self.metrics:
                        continue
                    at = timestamp(row['scheduled_at'])
                    if now - timedelta(hours=2) <= at <= now + timedelta(minutes=30):
                        scheduled.add(at.astimezone(ZoneInfo('Asia/Shanghai')).date())
                if not body['has_more']:
                    break
                params.update(as_of=body['as_of'], offset=body['next_offset'])
            else:
                raise RuntimeError(self.label + ' schedule journal pagination exceeded20 pages')
            if not scheduled:
                ctx.skip('outside ' + self.label + ' release window')
                return []
            rows, stats = [], {'source_errors': {}, 'release_dates': sorted(map(str, scheduled))}
            for day in sorted(scheduled):
                part, detail = self.day_rows(day)
                rows.extend(part)
                stats['source_errors'].update(detail['source_errors'])
                stats[str(day)] = detail
        ctx.stats.update(stats)
        ctx.stats['capture_count'] = len(rows)
        if not rows and stats['source_errors']:
            raise RuntimeError(self.label + ' publishers unavailable: ' + str(stats['source_errors']))
        return rows

    def sink(self, ctx, rows):
        inserted = 0
        for offset in range(0, len(rows), 1000):
            response = ctx.dept_http[DeptServices.PHOENIXA].post(
                '/api/v2/macro-risk/releases/upsert', rows[offset:offset + 1000])
            response.raise_for_status()
            inserted += response.json()['inserted']
        ctx.stats['inserted_count'] = inserted
