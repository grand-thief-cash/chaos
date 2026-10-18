#!/usr/bin/env python3
"""R24: lossless event transport audit; no messages are sent."""
from __future__ import annotations
import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import pandas as pd
from evaluate_us_macro_signals import load,delayed
from experiment_cumulative_pressure import states
from experiment_price_recovery import recovery_states
from experiment_pressure_states import PARAMS


def bundle_events(events):
    seen={};groups={}
    for event in events:
        event_id=event['event_id'];evaluation_id=event['evaluation_id']
        if event_id in seen:
            if seen[event_id]!=event:raise ValueError('Conflicting event payload: '+event_id)
            continue
        snapshot=deepcopy(event)
        seen[event_id]=snapshot
        groups.setdefault(evaluation_id,[]).append(snapshot)
    return [{'evaluation_id':key,'events':sorted(value,key=lambda x:x['event_id'])}
            for key,value in sorted(groups.items())]


def payload_hash(events):
    ordered=sorted(events,key=lambda x:x['event_id'])
    return hashlib.sha256(json.dumps(ordered,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def run(cache,registration,output):
    output.mkdir(parents=True,exist_ok=False)
    spec=json.loads(registration.read_text());spec['registration_sha256']=hashlib.sha256(registration.read_bytes()).hexdigest()
    spec['input_hashes']={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in cache.glob('*.json')}
    (output/'specification.json').write_text(json.dumps(spec,indent=2))
    spx=load(cache,'SP500').combine_first(load(cache,'SPX')).sort_index().loc['2010':]
    prices={'SPX':spx,'NDX':load(cache,'NASDAQ100').loc['2010':],'SOX':load(cache,'NASDAQSOX').loc['2010':]}
    events=[];asset_counts={};vix=load(cache,'VIX')
    for asset,p in prices.items():
        prm=PARAMS[asset];raw=states(p,2.,prm['daily'],True).raw
        if asset=='NDX':
            c=delayed(vix.diff(),p.index,1)
            raw|=(c>=c.loc[:'2018'].quantile(.95))&(p.pct_change(5,fill_method=None)<0)
        st=recovery_states(p,raw,.5).loc['2019':]
        for date,row in st[st.opened|st.upgraded].iterrows():
            kind='OPEN' if row.opened else 'UPGRADE'
            key=str(date.date())
            events.append({'event_id':asset+':'+key+':'+kind+':R11',
                'evaluation_id':'DAILY_CLOSE:'+key,'asset':asset,'source_session':key,
                'transition':kind,'price':float(p.loc[date]),'rule_version':'R11_HYBRID_HALF'})
        asset_counts[asset]={'events':int((st.opened|st.upgraded).sum()),'active_days_pct':float((st.level>0).mean()*100),
            'policy':'State/detection performance unchanged; oldR11criteria not redefined.'}
    bundles=bundle_events(events);flat=[v for bundle in bundles for v in bundle['events']]
    same=payload_hash(flat)==payload_hash(events)
    annual=[]
    for year in range(2019,2027):
        source=[v for v in events if v['source_session'].startswith(str(year))]
        grouped=[v for v in bundles if v['evaluation_id'].split(':')[-1].startswith(str(year))]
        days=len(spx.loc[str(year)])
        annual.append({'year':year,'cash_sessions':days,'asset_events':len(source),'messages':len(grouped),
            'messages_per_21_sessions':len(grouped)/(days/21) if days else None,
            'reduction_pct':(1-len(grouped)/len(source))*100 if source else 0.})
    n_days=len(spx.loc['2019':]);reduction=1-len(bundles)/len(events)
    result={'specification':spec,'assets':asset_counts,'source_events':len(events),'bundled_messages':len(bundles),
        'reduction_pct':reduction*100,'source_events_per_21_sessions':len(events)/(n_days/21),
        'messages_per_21_sessions':len(bundles)/(n_days/21),'annual':annual,
        'exact_payloads_preserved':same,'idempotent_replay':bundle_events(events+events)==bundles,
        'evaluation_delay_added':0,'event_payload_sha256':payload_hash(events),
        'declared_component_criteria_met':bool(same and bundle_events(events+events)==bundles and reduction>=.2),
        'scope':'Daily same-evaluation bundling only. Not a live latency measurement, not fewer false forecasts, not a fix forR11active-time/coverage tradeoffs.'}
    (output/'results.json').write_text(json.dumps(result,indent=2,allow_nan=False))
    (output/'bundles.json').write_text(json.dumps(bundles,indent=2))
    print(json.dumps({k:v for k,v in result.items() if k not in ['specification','annual']},indent=2),flush=True)


def main():
    p=argparse.ArgumentParser()
    for name in ['cache','registration','output']:p.add_argument('--'+name,type=Path,required=True)
    a=p.parse_args();run(a.cache,a.registration,a.output)


if __name__=='__main__':main()
