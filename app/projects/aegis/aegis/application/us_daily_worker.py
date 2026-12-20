"""Daily state writer; input acquisition stays read-only, derived output is explicit."""
import asyncio
from datetime import datetime, timedelta, timezone
import logging
import os

import httpx

from aegis.application.us_risk_service import USRiskService
from aegis.domain.daily_pressure import advance, canonical_daily, vix_input, RULE_VERSION
from aegis.domain.macro_release import utc_time
from aegis.domain.processed_daily_inputs import validate_processed_inputs
from aegis.domain.us_cash_calendar import cash_clock

log=logging.getLogger(__name__)


class USDailyWorker:
    def __init__(self, url, *, interval=300, transport=None):
        self.url=url.rstrip('/');self.interval=interval;self.transport=transport
        self.last_success=None;self.errors={}

    async def tick(self, as_of=None):
        at=utc_time(as_of) if as_of else datetime.now(timezone.utc)
        if at>datetime.now(timezone.utc):raise ValueError('Future evaluation')
        completed=cash_clock(at)['completed_session']
        helper=USRiskService(self.url,transport=self.transport)
        async with httpx.AsyncClient(base_url=self.url,timeout=30,transport=self.transport) as client:
            response=await client.get('/api/v2/us-risk/daily-states/latest',params={'as_of':at.isoformat()})
            response.raise_for_status()
            states={r['asset']:r for r in response.json()['data'] if r['rule_version']==RULE_VERSION}
            self.errors={}
            results={}
            async def history(metric,start):
                return await helper._pages(client,'/api/v2/us-risk/observations',
                    {'metric':metric,'frequency':'daily','start_date':start,'as_of':at.isoformat(),'limit':5000})
            # Each market is independent; missing VIX does not hide NDX price pressure.
            for asset in ('SPX','NDX','SOX'):
                prior=states.get(asset)
                start=(utc_time(prior['source_session']+'T00:00:00Z')-timedelta(days=18)).date().isoformat() if prior else '2010-01-01'
                try:
                    rows=await history(asset,start)
                    vix=[];vix_rows=[]
                    if asset=='NDX':
                        try:
                            vix_rows=await history('VIX',start)
                            vix=canonical_daily(vix_rows, 'VIX', completed_session=completed,as_of=at)
                        except Exception as e:self.errors['VIX']=type(e).__name__
                    bars=canonical_daily(rows,asset,completed_session=completed,as_of=at)
                    checkpoint=prior['payload'] if prior else None
                    parent=prior['state_id'] if prior else None
                    if checkpoint:
                        validate_processed_inputs(checkpoint,bars,rows,
                            vix_bars=vix if asset=='NDX' and 'VIX' not in self.errors else None,
                            vix_observations=vix_rows)
                    pending=[r for r in bars if not prior or r['observation_date']>prior['source_session']]
                    produced=[]
                    for bar in pending:
                        previous_session=checkpoint['session'] if checkpoint else None
                        checkpoint,events=advance(checkpoint,bar,asset=asset,
                            vix=vix_input(vix,previous_session) if asset=='NDX' else None)
                        if prior:produced.append((checkpoint,events,bar))
                    if not prior and pending:
                        produced=[(checkpoint,[],pending[-1])]
                    written=0
                    for payload,events,bar in produced:
                        body={'state':{'parent_state_id':parent,'asset':asset,'rule_version':RULE_VERSION,
                            'source_session':payload['session'],'observation_id':bar['observation_id'],
                            'evaluated_at':datetime.now(timezone.utc).isoformat(), 'bootstrap':parent is None,'payload':payload},
                            'events':[{'event_key':e['event_id'],'transition':e['transition'],'evidence':e['evidence']} for e in events]}
                        saved=await client.post('/api/v2/us-risk/daily-states',json=body)
                        saved.raise_for_status();result=saved.json();parent=result['state_id']
                        written+=int(result['inserted'])
                    results[asset]={'new_states':written,'session':checkpoint['session'] if checkpoint else None,
                                    'status':'AVAILABLE' if checkpoint else 'NO_DAILY_CLOSES'}
                except Exception as e:
                    self.errors[asset]=f'{type(e).__name__}: {e}'
                    results[asset]={'new_states':0,'status':'INPUT_OR_WRITE_ERROR'}
        self.last_success=datetime.now(timezone.utc).isoformat()
        return {'channels':results,'errors':dict(self.errors)}

    async def _report(self):
        try:
            from aegis.application.us_trial import capture
            await capture(USRiskService(self.url, transport=self.transport), datetime.now(timezone.utc))
        except Exception as error:
            log.warning("US local trial unavailable: %s", type(error).__name__)
        if config := os.getenv("US_REPORT_STORE"):
            try:
                from aegis.application.us_delivery import sync
                from aegis.application.us_trial import home
                result = await asyncio.to_thread(sync, home(), config)
                if result["uploaded"] or result["failed"]:
                    log.info("Research report delivery %s", result)
            except Exception as error:
                log.warning("US delivery unavailable (%s)", type(error).__name__)

    async def _wait_for_tick(self, last_capture):
        from aegis.application.us_trial import report_deadlines
        wake = datetime.now(timezone.utc) + timedelta(seconds=self.interval)
        for deadline in report_deadlines(last_capture, wake):
            await asyncio.sleep(max(0, (deadline-datetime.now(timezone.utc)).total_seconds()))
            await self._report()
        await asyncio.sleep(max(0, (wake-datetime.now(timezone.utc)).total_seconds()))

    async def run(self):
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception as error:
                log.warning('US daily evaluation failed: %s', type(error).__name__)
            last_capture = datetime.now(timezone.utc)
            await self._report()
            await self._wait_for_tick(last_capture)
