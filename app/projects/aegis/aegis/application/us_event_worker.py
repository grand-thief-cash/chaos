"""Lightweight fact-event evaluation, independent of daily recovery."""
import asyncio
from datetime import datetime, timedelta, timezone
import logging
import httpx
from aegis.application.us_risk_service import USRiskService
from aegis.domain.event_candidates import candidates
from aegis.domain.macro_release import utc_time

log=logging.getLogger(__name__)


class USFactEventWorker:
    def __init__(self,url,*,interval=15,transport=None):
        self.url=url.rstrip('/');self.interval=interval;self.transport=transport
        self.last_success=None;self.errors={};self._submitted=set()

    async def tick(self,as_of=None):
        at=utc_time(as_of) if as_of else datetime.now(timezone.utc)
        if at>datetime.now(timezone.utc):raise ValueError('Future event evaluation')
        helper=USRiskService(self.url,transport=self.transport)
        self.errors={};observations=[];releases=[];inserted=0
        async with httpx.AsyncClient(base_url=self.url,timeout=20,transport=self.transport) as client:
            requests=[('/api/v2/us-risk/observations/latest',{'as_of':at.isoformat()}),
                ('/api/v2/macro-risk/releases',{'as_of':at.isoformat(),'start_date':(at-timedelta(days=550)).date().isoformat(),'limit':5000})]
            results=await asyncio.gather(*(helper._pages(client,path,args) for path,args in requests),return_exceptions=True)
            for name,result in zip(('observations','cpi_releases'),results):
                if isinstance(result,Exception):self.errors[name]=type(result).__name__
                elif name=='observations':observations=result
                else:releases=result
            for row in candidates(observations,releases,at):
                signature=(row['kind'],row['observation_id'],row.get('consensus_observation_id'))
                if signature in self._submitted:continue
                try:
                    response=await client.post('/api/v2/us-risk/events',json=[row]);response.raise_for_status()
                    inserted+=response.json()['inserted'];self._submitted.add(signature)
                except Exception as e:self.errors[row['kind']]=type(e).__name__
        # Bounded optimization only; persisted semantic keys remain authoritative.
        if len(self._submitted)>2000:self._submitted.clear()
        if not self.errors:self.last_success=datetime.now(timezone.utc).isoformat()
        return {'inserted':inserted,'errors':dict(self.errors)}

    async def run(self):
        while True:
            try:await self.tick()
            except asyncio.CancelledError:raise
            except Exception as e:log.warning('US event evaluation failed: %s',type(e).__name__)
            await asyncio.sleep(self.interval)
