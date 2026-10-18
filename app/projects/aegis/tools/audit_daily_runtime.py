"""Freeze-rule raw parity and corrected cash-calendar sensitivity, not refitting."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import pandas as pd
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from aegis.domain.daily_pressure import advance,vix_input
from aegis.domain.us_cash_calendar import is_cash_session
from evaluate_us_macro_signals import load,delayed
from experiment_cumulative_pressure import states
from validate_pressure_upgrades import replay
from experiment_pressure_states import PARAMS,summarize
from audit_pressure_state_lifecycle import audit
from validate_tail_risk import episode_report


def run(cache,output):
    output.mkdir(parents=True,exist_ok=False)
    registration=Path(__file__).resolve().parents[4]/'docs/research/2026-10-18_market_experiments/r33_integration_specification.json'
    spec=json.loads(registration.read_text());vix=load(cache,'VIX')
    prices={'SPX':load(cache,'SP500').combine_first(load(cache,'SPX')).sort_index().loc['2010':],
        'NDX':load(cache,'NASDAQ100').loc['2010':],'SOX':load(cache,'NASDAQSOX').loc['2010':]}
    result={}
    for asset,p in prices.items():
        raw=states(p,2.,PARAMS[asset]['daily'],True).raw
        if asset=='NDX':raw|=(delayed(vix.diff(),p.index,1)>=delayed(vix.diff(),p.index,1).loc[:'2018'].quantile(.95)) & (p.pct_change(5,fill_method=None)<0)
        baseline,base_events=replay(p,raw,asset,PARAMS[asset]['daily'])
        variants={}
        for cleaned in (False,True):
            selected=p[[is_cash_session(t.date()) for t in p.index]] if cleaned else p
            v=vix[[is_cash_session(t.date()) for t in vix.index]] if cleaned else vix
            # VIX.diff is on its full source sequence; select prior-session delta later.
            vr=[{'observation_date':str(t.date()),'observation_id':str(t.date()),'value':float(value)} for t,value in v.items()]
            state=None;rows=[];events=[]
            for i,(t,value) in enumerate(selected.items()):
                bar=dict(metric=asset,frequency='daily',source='fred',provider_identity={'SPX':'SP500','NDX':'NASDAQ100','SOX':'NASDAQSOX'}[asset],unit='index_points',
                    observation_id=str(t.date()),observation_date=str(t.date()),value=float(value))
                prior=state['session'] if state else None
                state,new=advance(state,bar,asset=asset,vix=vix_input(vr,prior) if asset=='NDX' else None,enforce_calendar=cleaned)
                kinds={e['transition'] for e in new}
                rows.append({**state['lifecycle'],'opened':'OPEN' in kinds,'upgraded':'UPGRADE' in kinds,'resolved':'RESOLVE' in kinds})
                events+=new
                # A new process sees only JSON checkpoint state.
                if i%251==0:state=json.loads(json.dumps(state,allow_nan=False))
            frame=pd.DataFrame(rows,index=selected.index)
            common=frame.index.intersection(baseline.index)
            fields=['raw','active','level','phase','opened','upgraded','resolved']
            different={k:int((frame.loc[common,k]!=baseline.loc[common,k]).sum()) for k in fields}
            main=frame.loc['2019':];prm=PARAMS[asset]
            m=summarize(selected.loc[main.index],main,prm['deep'])
            labels=episode_report(selected.loc[main.index],main.raw,-prm['deep']/100)['details']
            m['lifecycle']=audit(labels,frame)
            variants['cash_calendar' if cleaned else 'raw_parity']={'differing_sessions_vs_R26':different,
                'excluded_index_rows':len(p)-len(selected),'excluded_vix_rows':len(vix)-len(v),
                'main':m,'last_state':state,'state_events':len(events)}
            frame.to_csv(output/f'{asset}_{"cash" if cleaned else "raw"}.csv',index_label='date')
        result[asset]=variants
        print(json.dumps({'asset':asset,'parity':variants['raw_parity']['differing_sessions_vs_R26'],
            'calendar_differences':variants['cash_calendar']['differing_sessions_vs_R26'],
            'calendar_main':{k:variants['cash_calendar']['main'][k] for k in ('opens','upgrades','new_notifications_per_month','active_days_pct')}}),flush=True)
    body={'specification':spec,'assets':result,
        'registration_sha256':hashlib.sha256(registration.read_bytes()).hexdigest(),
        'implementation_sha256':{name:hashlib.sha256((Path(__file__).resolve().parents[1]/name).read_bytes()).hexdigest() for name in ('aegis/domain/daily_pressure.py','aegis/domain/pressure_lifecycle.py','aegis/domain/us_cash_calendar.py','tools/audit_daily_runtime.py')},
        'raw_parity_all':all(not any(x['raw_parity']['differing_sessions_vs_R26'].values()) for x in result.values()),
        'input_hashes':{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in cache.glob('*.json')},
        'scope':'Synthetic IDs used only for calculation parity; input dataset is retained history, not a new holdout or received-time replay. No alerts sent.'}
    (output/'results.json').write_text(json.dumps(body,indent=2,allow_nan=False))

if __name__=='__main__':
    p=argparse.ArgumentParser()
    for name in ('cache','output'):p.add_argument('--'+name,type=Path,required=True)
    a=p.parse_args();run(a.cache,a.output)
