"""R38: preregistered phase reentry and downside-volatility protection."""
from pathlib import Path
from datetime import datetime,timezone
import argparse
import hashlib
import json
import sys
import numpy as np
import pandas as pd

from evaluate_us_macro_signals import load,delayed
from experiment_risk_budget import simulate,performance
from aegis.domain.daily_pressure import advance,vix_input
from aegis.domain.us_cash_calendar import is_cash_session
from aegis.research.protection_policy import CANDIDATES,policy_weights,conditional_static_net,comparison,inference,holm_adjust

def phase_path(prices,asset,vix):
    vix_rows=[dict(observation_date=str(day.date()),observation_id='VIX:'+str(day.date()),value=float(value)) for day,value in vix.items() if is_cash_session(day.date())]
    checkpoint=None;rows=[]
    for day,price in prices.items():
        v=vix_input(vix_rows,checkpoint['session'] if checkpoint else None) if asset=='NDX' else None
        bar=dict(metric=asset,source='fred',provider_identity={'SPX':'SP500','NDX':'NASDAQ100','SOX':'NASDAQSOX'}[asset],
            frequency='daily',unit='index_points',observation_date=str(day.date()),value=float(price),observation_id=asset+':'+str(day.date()))
        checkpoint,events=advance(checkpoint,bar,asset=asset,vix=v)
        state=checkpoint['lifecycle']
        rows.append(dict(date=day,phase=state['phase'],active=state['active'],raw=state['raw'],level=state['level'],notifications=len([e for e in events if e['transition']!='RESOLVE'])))
    return pd.DataFrame(rows).set_index('date')

def numpy_frame(frame):return {column:frame[column].to_numpy(dtype=float) for column in frame}
def metrics(frame,method,cost):
    if method.endswith('_ORACLE_MEAN'):
        name=method.removesuffix('_ORACLE_MEAN');weight=float(frame[name+'_held'].mean())
        values,turnover=conditional_static_net(numpy_frame(frame),weight,cost)
        held=pd.Series(weight,index=frame.index);values=pd.Series(values,index=frame.index);turnover=pd.Series(turnover,index=frame.index)
    else:values,held,turnover=(frame[method+suffix] for suffix in ('_net','_held','_turnover'))
    return performance(values,frame.cash,held,turnover)

def run(cache,registration,output):
    spec=json.loads(registration.read_text());assert spec['round']=='R38'
    for name,digest in spec['input_hashes'].items():assert hashlib.sha256((cache/(name+'.json')).read_bytes()).hexdigest()==digest
    if (output/'results.json').exists():raise ValueError('Results already exist; do not overwrite a failed run')
    output.mkdir(parents=True,exist_ok=True)
    spx=load(cache,'SP500').combine_first(load(cache,'SPX')).sort_index()
    prices={'SPX':spx,'NDX':load(cache,'NASDAQ100'),'SOX':load(cache,'NASDAQSOX')}
    vix=load(cache,'VIX');bill=load(cache,'DTB3');prepared={};states={};targets={};excluded={}
    for asset,p in prices.items():
        p=p.loc['2010-01-01':spec['evaluation'][1]]
        p=p[[is_cash_session(day.date()) for day in p.index]]
        state=phase_path(p,asset,vix);weights,target=policy_weights(p,state.phase)
        prepared[asset]={'prices':p,'weights':weights,'r':p.pct_change(fill_method=None),'cash':delayed(bill,p.index,1)/100/252}
        states[asset]=state;targets[asset]=target
        print('PREPARED',asset,len(p),'training_targets',target,flush=True)
    cases={};summaries={};daily=[];annual={};joint=None
    for cost in spec['robustness']['cost_bps']:
        for delay in spec['robustness']['delays']:
            key=f'cost{cost}_delay{delay}';cases[key]={};summaries[key]={};annual[key]={}
            for asset,item in prepared.items():
                net,held,turnover=simulate(item['r'],item['cash'],item['weights'],cost,delay)
                frame=pd.DataFrame({'r':item['r'],'cash':item['cash'],'r_prev':item['r'].shift(1),'cash_prev':item['cash'].shift(1)})
                for method in item['weights']:
                    for suffix,data in [('_net',net),('_held',held),('_turnover',turnover)]:frame[method+suffix]=data[method]
                frame=frame.loc[spec['evaluation'][0]:spec['evaluation'][1]]
                excluded.setdefault(asset,[str(day.date()) for day in frame.index[frame.isna().any(axis=1)]])
                cases[key][asset]=frame.dropna()
            common=cases[key]['NDX'].index.intersection(cases[key]['SOX'].index).intersection(cases[key]['SPX'].index)
            if joint is None:joint=common
            assert common.equals(joint),'Execution assumptions must keep identical evaluation dates'
            for asset,frame in cases[key].items():
                frame=frame.loc[common];cases[key][asset]=frame
                methods=list(prepared[asset]['weights'])+[name+'_ORACLE_MEAN' for name in CANDIDATES]
                summaries[key][asset]={method:metrics(frame,method,cost) for method in methods}
                annual[key][asset]={}
                for year,part in frame.groupby(frame.index.year):
                    annual[key][asset][str(year)]={method:metrics(part,method,cost) for method in methods}
                if cost==10 and delay==3:
                    for day,row in frame.iterrows():
                        daily.append({'asset':asset,'date':str(day.date()),'phase':states[asset].loc[day,'phase'],**{column:float(value) for column,value in row.items()}})
    primary=cases['cost10_delay3'];samples=[numpy_frame(primary[asset]) for asset in spec['primary_assets']]
    tests={};pvalues=[]
    for candidate,control in spec['primary_comparisons']:
        key=candidate+'__'+control;tests[key]={}
        for block in spec['robustness']['bootstrap_blocks']:
            tests[key][str(block)]=inference(samples,candidate,control,10,block,spec['robustness']['iterations'],spec['robustness']['seed']+block)
        pvalues.append(tests[key]['21']['one_sided_p'])
        print('INFERENCE',key,tests[key]['21'],flush=True)
    adjusted=holm_adjust(pvalues)
    for key,value in zip(tests,adjusted):tests[key]['21']['holm_p']=value
    verdicts={};primary_summary=summaries['cost10_delay3'];stress_summary=summaries['cost25_delay4']
    for candidate in CANDIDATES:
        comparisons=[control for name,control in spec['primary_comparisons'] if name==candidate]
        details={}
        for asset in spec['primary_assets']:
            current=primary_summary[asset][candidate];base=primary_summary[asset]['BUY_HOLD'];stress=stress_summary[asset][candidate];stress_base=stress_summary[asset]['BUY_HOLD']
            mechanism='R26_HALF' if candidate=='STAGED_R26' else 'TOTAL20_Q75'
            details[asset]={
              'drawdown_improvement':1-abs(current['max_drawdown'])/abs(base['max_drawdown']),
              'cagr_retention':current['cagr']/base['cagr'],
              'beats_causal_and_mechanism':all(current['ce_gamma3_annual']>primary_summary[asset][name]['ce_gamma3_annual'] for name in (candidate+'_PRIOR_MEAN',mechanism)),
              'stress_drawdown_improvement':1-abs(stress['max_drawdown'])/abs(stress_base['max_drawdown']),
              'stress_cagr_retention':stress['cagr']/stress_base['cagr']}
        annual_wins={};stress_gains={}
        for control in comparisons:
            wins=0
            for year in range(2019,2026):
                subset=[numpy_frame(primary[asset].loc[str(year)]) for asset in spec['primary_assets']]
                wins+=comparison(subset,candidate,control,10)>0
            annual_wins[control]=int(wins)
            stress_gains[control]=comparison([numpy_frame(cases['cost25_delay4'][asset]) for asset in spec['primary_assets']],candidate,control,25)
        controls=[tests[candidate+'__'+control] for control in comparisons]
        spx=primary_summary['SPX'];candidate_spx=spx[candidate];bh_spx=spx['BUY_HOLD']
        checks={
           'both_technology_assets_economic_gates':all(item['drawdown_improvement']>=.2 and item['cagr_retention']>=.8 and item['beats_causal_and_mechanism'] for item in details.values()),
           'all_primary_holm_gains':all(item['21']['ce_gain_annual']>0 and item['21']['holm_p']<.05 for item in controls),
           'longer_block_uncertainty':all(item[str(block)]['ci95'][0]>0 for item in controls for block in (63,126)),
           'stress_gates':all(item['stress_drawdown_improvement']>=.2 and item['stress_cagr_retention']>=.8 for item in details.values()) and all(gain>0 for gain in stress_gains.values()),
           'complete_year_wins':all(value>=4 for value in annual_wins.values()),
           'spx_no_material_harm':candidate_spx['cagr']>=.8*bh_spx['cagr'] and candidate_spx['max_drawdown']>=bh_spx['max_drawdown']}
        verdicts[candidate]={'component_passed':all(checks.values()),'checks':checks,'assets':details,'annual_wins':annual_wins,'stress_pooled_gains':stress_gains}
    burden={}
    for asset,state in states.items():
        selected=state.loc[spec['evaluation'][0]:spec['evaluation'][1]]
        burden[asset]={'observations':len(selected),'active_pct':float(selected.active.mean()*100),
            'phase_pct':{phase:float((selected.phase==phase).mean()*100) for phase in ('INACTIVE','PRESSURE','RECOVERING')},
            'open_upgrade_per21':float(selected.notifications.sum()/len(selected)*21),
            'original35pct_gate_passed':bool(selected.active.mean()<=.35)}
    result={'specification':spec,'registration_sha256':hashlib.sha256(registration.read_bytes()).hexdigest(),
      'targets_frozen_pre2019':targets,'joint_dates':len(joint),'common_period':[str(joint[0].date()),str(joint[-1].date())],
      'excluded_cash_alignment_dates':excluded,'summary':summaries,'annual':annual,'pooled_inference':tests,'verdicts':verdicts,
      'unchanged_warning_burden':burden,'overall_goal_passed':False,'overall_reason':'Numerical price-warning rules/burden unchanged; no untouched historical holdout or live-source latency established.',
      'completed_at':datetime.now(timezone.utc).isoformat()}
    (output/'results.json').write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False)+'\n')
    pd.DataFrame(daily).to_csv(output/'primary_daily_paths.csv',index=False)
    print(json.dumps({'verdicts':verdicts,'unchanged_warning_burden':burden,'joint_dates':len(joint)},indent=2),flush=True)

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--cache',type=Path,required=True);parser.add_argument('--registration',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();run(args.cache,args.registration,args.output)
