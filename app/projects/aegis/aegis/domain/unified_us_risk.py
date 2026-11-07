"""Versioned pressure summary, independent from forecasts and notification dismissal."""
import math
from aegis.domain.macro_release import utc_time

VERSION = 'US_PRESSURE_SUMMARY_V1'
ASSETS = ('SPX', 'NDX', 'SOX')

def volatility(rows, at, session):
    valid=[]
    for r in rows:
        if r.get('metric')!='VIX' or r.get('frequency')!='daily' or r.get('unit')!='index_points':continue
        if (r.get('source'),r.get('provider_identity')) not in {('cboe','VIX'),('fred','VIXCLS')}:continue
        if r['observation_date']>session or max(utc_time(r['received_at']),utc_time(r['first_seen_at']))>at:continue
        if not math.isfinite(float(r['value'])) or float(r['value'])<=0:continue
        valid.append(r)
    # Prefer the freshest date; prefer Cboe only on matching dates. Never mix baselines.
    if not valid:return {'status':'MISSING','latest':None,'change_points':None,'change_pct':None}
    latest=max(valid,key=lambda r:(r['observation_date'],r['source']=='cboe',utc_time(r['first_seen_at'])))
    prior=[r for r in valid if r['source']==latest['source'] and r['provider_identity']==latest['provider_identity'] and r['observation_date']<latest['observation_date']]
    baseline=max(prior,key=lambda r:(r['observation_date'],utc_time(r['first_seen_at']))) if prior else None
    change=float(latest['value'])-float(baseline['value']) if baseline else None
    signal='RISING_SHARPLY' if change is not None and change>=2.39 else 'FALLING_SHARPLY' if change is not None and change<=-2.39 else 'STABLE'
    return {'status':'CURRENT' if latest['observation_date']==session else 'STALE','latest':{k:latest.get(k) for k in ('observation_id','value','source','provider_identity','observation_date','received_at')},
            'signal':signal,'baseline_date':baseline['observation_date'] if baseline else None,'change_points':change,
            'change_pct':change/float(baseline['value'])*100 if baseline else None}

def summarize(channels, calendar, at, *, vix_rows=(), events=(), source_errors=None):
    at=utc_time(at);completed=calendar['completed_session'];quote_session=calendar['quote_session']
    evidence=[];missing=[];stale=[];current=[];live=calendar['stage']=='OPEN'
    for asset in ASSETS:
        channel=next((c for c in channels if c['asset']==asset),{})
        state=channel.get('daily_state');quote=channel.get('quote')
        if state and state['session']<=completed and not state.get('warmup'):
            (current if state['session']==completed else stale).append(asset)
            if state.get('active') and not state.get('warmup'):
                evidence.append({'asset':asset,'kind':'DAILY_STATE','level':state['level'],'phase':state['phase'],'session':state['session'],'episode_id':state.get('episode_id'),'reference_id':state.get('state_id'),'change_pct':state.get('daily_return_pct'), 'drawdown_pct':(state['close']/state['anchor']-1)*100 if state.get('anchor') and state.get('close') else None})
        else:missing.append(asset)
        fresh=False
        if quote and channel.get('has_current_session_quote') and quote.get('source_at'):
            age=(at-utc_time(quote['source_at'])).total_seconds()
            fresh=0<=age<=900 and utc_time(quote['received_at'])<=at and utc_time(quote['first_seen_at'])<=at
            # Final-session quotes remain useful references after the market closes.
            comparable=fresh or (calendar['stage']=='CLOSED' and quote['observation_date']==completed)
            if comparable and channel.get('quote_daily_pressure'):
                evidence.append({'asset':asset,'kind':'QUOTE_PRESSURE','level':2 if channel.get('quote_acute_pressure') else 1,'phase':'PRESSURE','session':quote['observation_date'],'change_pct':quote.get('change_pct'),'reference_id':quote.get('observation_id')})
        if live and asset in ('SPX','NDX') and not fresh:stale.append(asset+':QUOTE')
        # A bounce never erases an already recorded shock within that cash session.
        for event in events:
            if event.get('kind')!='INTRADAY' or event['asset']!=asset or event['source_session']!=quote_session:continue
            if state and state['session']>=event['source_session']:continue
            if utc_time(event['received_at'])>at:continue
            e=event.get('evidence',{})
            evidence.append({'asset':asset,'kind':'SESSION_SHOCK','level':e.get('level',1),'phase':'PRESSURE','session':event['source_session'],'reference_id':event['notice_id']})
    vix=volatility(vix_rows,at,completed)
    degraded=bool(missing or stale or source_errors or vix['status']!='CURRENT')
    if evidence:
        recovering=all(e['phase']=='RECOVERING' for e in evidence)
        level='RECOVERING' if recovering else 'HIGH' if any(e['level']>=2 for e in evidence) else 'WATCH'
    else:level='UNKNOWN' if degraded else 'NORMAL'
    return {'version':VERSION,'as_of':at.isoformat(),'level':level,'assessment':'OBSERVED_PRESSURE',
            'data_status':'DEGRADED' if degraded else 'CURRENT','expected_daily_session':completed,
            'current_daily_assets':current,'stale_assets':stale,'missing_assets':missing,
            'affected_assets':[a for a in ASSETS if any(e['asset']==a for e in evidence)],
            'evidence':evidence,'volatility':vix,'forecast_probability':None}
