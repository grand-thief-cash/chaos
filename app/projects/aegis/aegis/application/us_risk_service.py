"""Runtime GET composition from immutable US observations and CPI releases."""
import asyncio
from datetime import datetime, timedelta, timezone
import time
from zoneinfo import ZoneInfo

import httpx

from aegis.application.us_risk_overview import compose_overview
from aegis.domain.macro_release import utc_time
from aegis.domain.us_cash_calendar import cash_clock
from aegis.domain.unified_us_risk import summarize
from aegis.domain.macro_context import weekly_context, week_start


class USRiskService:
    def __init__(self, url, *, transport=None):
        self.url = url.rstrip('/')
        self.transport = transport
        self._pressure_cache={}
        self._pressure_lock=asyncio.Lock()
        self._macro_history_cache = {}
        self._macro_history_lock = asyncio.Lock()

    async def _macro_contexts(self, factors, at, session, *, cached):
        # Context is opt-in. Five-minute history caching does not freeze the
        # current endpoint: every overview still uses its latest observation.
        # Two pages per metric bound cost; truncation is explicit, never safe.
        semaphore = asyncio.Semaphore(4)

        async def one(client, factor):
            code, latest = factor['code'], factor.get('latest')
            if not latest:
                return {'code': code, 'status': 'MISSING_CURRENT', 'weekly': None}
            context_session = max(session, latest['observation_date'])
            monday = week_start(context_session)
            key = (code, latest['frequency'], monday.isoformat())
            saved = self._macro_history_cache.get(key) if cached else None
            try:
                if saved and saved[0] > time.monotonic():
                    rows, complete = saved[1:]
                else:
                    rows, complete = [], False
                    params = {'metric': code, 'frequency': latest['frequency'],
                              'start_date': (monday-timedelta(days=4)).isoformat(),
                              'as_of': at.isoformat(), 'limit': 5000}
                    async with semaphore:
                        for _ in range(2):
                            response = await client.get('/api/v2/us-risk/observations', params=params)
                            response.raise_for_status()
                            body = response.json()
                            rows.extend(body['data'])
                            if not body.get('has_more'):
                                complete = True
                                break
                            params.update(as_of=body['as_of'], offset=body['next_offset'])
                    if cached and complete:
                        self._macro_history_cache[key] = (time.monotonic()+300, rows, complete)
                return {'code': code, **weekly_context(latest, rows, as_of=at,
                                                      session=context_session, complete=complete)}
            except (httpx.HTTPError, KeyError, ValueError, RuntimeError) as error:
                return {'code': code, 'status': 'UNAVAILABLE', 'weekly': None,
                        'error': type(error).__name__}

        # Serialize cache fill across concurrent browser refreshes.
        async with self._macro_history_lock:
            if len(self._macro_history_cache) > 10:
                self._macro_history_cache.clear()
            async with httpx.AsyncClient(base_url=self.url, timeout=20, transport=self.transport) as client:
                return await asyncio.gather(*(one(client, f) for f in factors if f['code'] != 'CPI'))

    async def _pages(self, client, path, params):
        result = []
        for _ in range(200):
            response = await client.get(path, params=params)
            response.raise_for_status()
            body = response.json()
            result.extend(body['data'])
            if not body.get('has_more'):
                return result
            params = {**params, 'as_of': body['as_of'], 'offset': body['next_offset']}
        raise RuntimeError('US risk input pagination did not finish')


    async def signal(self, as_of=None):
        at=utc_time(as_of) if as_of else datetime.now(timezone.utc)
        if at>datetime.now(timezone.utc):raise ValueError('Future evaluation')
        params={'as_of':at.isoformat()}
        paths=[('/api/v2/us-risk/observations/latest',params),
               ('/api/v2/us-risk/daily-states/latest',params),
               ('/api/v2/us-risk/events',{**params,'limit':100}),
               ('/api/v2/us-risk/observations',{**params,'metric':'VIX','frequency':'daily','start_date':(at-timedelta(days=14)).date().isoformat(),'limit':100})]
        async with httpx.AsyncClient(base_url=self.url,timeout=20,transport=self.transport) as client:
            results=await asyncio.gather(*(self._pages(client,p,a) for p,a in paths),return_exceptions=True)
        errors={};values=[]
        for name,value in zip(('observations','daily_states','events','vix'),results):
            if isinstance(value,Exception):errors[name]=type(value).__name__;value=[]
            values.append(value)
        observations,persisted,events,vix=values
        calendar=cash_clock(at);quotes={}
        for r in observations:
            if r['metric'] not in ('SPX','NDX','SOXX') or r['frequency']!='quote':continue
            if not r.get('source_at') or utc_time(r['source_at'])>at:continue
            old=quotes.get(r['metric'])
            if old is None or utc_time(r['source_at'])>utc_time(old['source_at']):
                quotes[r['metric']]={**r,'symbol':r['metric'],'previous_close':r.get('baseline_value') if r.get('baseline_kind')=='previous_close' else None}
        states=[{**r['payload']['lifecycle'],'asset':r['asset'],'session':r['source_session'],'received_at':r['received_at'],'state_id':r['state_id'],'warmup':r['payload']['warmup']}
                for r in persisted if r['rule_version']=='R33_DAILY_R26_V1']
        view=compose_overview(as_of=at,expected_session=calendar['quote_session'],expected_daily_session=calendar['completed_session'],release_journal=[],quotes=quotes,daily_states=states,macro_observations=[],source_errors=errors)
        return summarize(view['market_channels'],calendar,at,vix_rows=vix,events=events,source_errors=errors)

    async def notice_feed(self, as_of=None, include_signal=False):
        now = datetime.now(timezone.utc)
        at = utc_time(as_of) if as_of is not None else now
        if at > now:
            raise ValueError('as_of cannot be in the future')
        params = {'as_of': at.isoformat(), 'limit': 100}
        paths = ('/api/v2/us-risk/notices', '/api/v2/us-risk/events')
        async with httpx.AsyncClient(base_url=self.url, timeout=20, transport=self.transport) as client:
            results = await asyncio.gather(*(self._pages(client, path, params) for path in paths), return_exceptions=True)
        notices, errors = [], {}
        for name, result in zip(('notices', 'event_notices'), results):
            if isinstance(result, Exception):
                errors[name] = type(result).__name__
            else:
                notices.extend(result)
        signal = await self.signal(at) if include_signal else None
        return {'as_of': at.isoformat(), **({'risk_signal':signal} if include_signal else {}),
                'notices': sorted(notices, key=lambda r: (utc_time(r['received_at']), r['notice_id']), reverse=True),
                'source_errors': errors, 'input_access_mode': 'READ_ONLY_GET'}

    async def overview(self, as_of=None, *, include_macro_context=False):
        now = datetime.now(timezone.utc)
        at = utc_time(as_of) if as_of is not None else now
        if at > now:
            raise ValueError('as_of cannot be in the future')
        params = {'as_of': at.isoformat()}
        requests = [('/api/v2/us-risk/observations/latest', params),
                    ('/api/v2/macro-risk/releases', {**params, 'start_date': (at-timedelta(days=550)).date().isoformat(), 'limit': 5000}),
                    ('/api/v2/us-risk/daily-states/latest', params),
                    ('/api/v2/us-risk/notices', {**params, 'limit':100}),
                    ('/api/v2/us-risk/events', {**params, 'limit':100}),
                    ('/api/v2/us-risk/observations',{**params,'metric':'VIX','frequency':'daily','start_date':(at-timedelta(days=14)).date().isoformat(),'limit':100})]
        async with httpx.AsyncClient(base_url=self.url, timeout=20, transport=self.transport) as client:
            results = await asyncio.gather(*(self._pages(client, path, args) for path, args in requests), return_exceptions=True)
        errors, observations, releases, persisted, notices, events, vix_history = {}, [], [], [], [], [], []
        for name, result in zip(('observations', 'cpi_releases', 'daily_states', 'notices', 'event_notices', 'vix_history'), results):
            if isinstance(result, Exception):
                errors[name] = type(result).__name__
            elif name == 'observations':
                observations = result
            elif name == 'cpi_releases':
                releases = result
            elif name == 'daily_states':
                persisted = result
            elif name == 'notices':
                notices = result
            elif name == 'vix_history':
                vix_history = result
            else:
                events = result
        quotes, macros, daily = {}, [], []
        for row in observations:
            item = dict(row)
            metric = item['metric']
            if metric in ('SPX', 'NDX', 'SOX', 'VIX', 'SPY', 'QQQ', 'SOXX'):
                if item['frequency'] == 'daily':
                    daily.append(item)
                    continue
                quote = {**item, 'symbol': metric, 'kind': 'etf' if metric in ('SPY', 'QQQ', 'SOXX') else 'index',
                         'previous_close': item['baseline_value'] if item['baseline_kind'] == 'previous_close' else None}
                old = quotes.get(metric)
                if old is None or (utc_time(quote['source_at']), utc_time(quote['first_seen_at'])) > (utc_time(old['source_at']), utc_time(old['first_seen_at'])):
                    quotes[metric] = quote
            else:
                macros.append(item)
        calendar = cash_clock(at)
        daily_states = [{**r['payload']['lifecycle'], 'asset':r['asset'], 'session':r['source_session'],
                         'received_at':r['received_at'], 'state_id':r['state_id'],
                         'warmup':r['payload']['warmup'], 'bootstrap':r['bootstrap'],
                         'prior_sigma':r['payload']['prior_sigma'], 'vix_input':r['payload']['vix_input']}
                        for r in persisted if r['rule_version']=='R33_DAILY_R26_V1']
        result = compose_overview(as_of=at, expected_session=calendar['quote_session'],
                                  expected_daily_session=calendar['completed_session'],
                                  release_journal=releases, quotes=quotes, daily_states=daily_states,
                                  macro_observations=macros, source_errors=errors)
        result.update(mode='RUNTIME_OBSERVATIONS', calendar=calendar,
                      macro_context_session=at.astimezone(ZoneInfo('America/New_York')).date().isoformat(),
                      market_quotes=list(quotes.values()),
                      completed_market_observations=[r for r in daily if r['observation_date'] <= calendar['completed_session']],
                      pending_daily_observations=[r for r in daily if r['observation_date'] > calendar['completed_session']],
                      lifecycle_status='PERSISTED_DAILY_STATE' if daily_states else 'UNAVAILABLE' if 'daily_states' in errors else 'NOT_INITIALIZED',
                      notices=sorted(notices+events,key=lambda r: (utc_time(r['received_at']),r['notice_id']),reverse=True),
                      input_access_mode='READ_ONLY_GET')
        result['risk_signal'] = summarize(result['market_channels'],calendar,at,vix_rows=vix_history,events=events,source_errors={k:v for k,v in errors.items() if k in ('observations','daily_states','event_notices','vix_history')})
        if include_macro_context:
            result['macro_contexts'] = await self._macro_contexts(
                result['macro_factors'], at, result['macro_context_session'], cached=as_of is None)
        return result
