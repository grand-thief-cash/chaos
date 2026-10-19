"""Independent Decimal arithmetic audit for R66; does not import experiment/accounting code."""
from bisect import bisect_left, bisect_right
from datetime import date, timedelta
from decimal import Decimal, getcontext
from pathlib import Path
from statistics import mean, variance
import csv
import hashlib
import json
import math
from aegis.domain.us_cash_calendar import is_cash_session

getcontext().prec=34
D=Decimal
root=Path('.')
cache=root/'logs/macro-market-research-20261018'
out=root/'logs/macro-market-r66-20261019'
spec_path=root/'docs/research/2026-10-19_R66_MACRO_PROTECTION_SPEC.json'
spec=json.loads(spec_path.read_text())
result=json.loads((out/'results.json').read_text())
raw={name:{date.fromisoformat(r['date']):D(str(r['value'])) for r in json.loads((cache/(name+'.json')).read_text())['rows']} for name in spec['input_hashes']}
for name,digest in spec['input_hashes'].items():
 assert hashlib.sha256((cache/(name+'.json')).read_bytes()).hexdigest()==digest,name
cal=[]
day=date.fromisoformat(spec['history_start']);last=date.fromisoformat(spec['evaluation'][1])
while day<=last:
 if is_cash_session(day):cal.append(day)
 day+=timedelta(days=1)
selected=[i for i,d in enumerate(cal) if d>=date.fromisoformat(spec['evaluation'][0])]
assert len(selected)==result['common_cash_sessions']==1958
checks=0;largest_error=0.
def check(a,b,context,tolerance=2e-10):
 global checks,largest_error
 delta=abs(float(a)-float(b));largest_error=max(largest_error,delta);checks+=1
 assert delta<tolerance,(context,float(a),float(b),delta)

def stats(nets,held,turn,cash):
 wealth=peak=D(1);worst=D(0)
 for net in nets:
  wealth*=1+net;peak=max(peak,wealth);worst=min(worst,wealth/peak-1)
 excess=[float(n-c) for n,c in zip(nets,cash)]
 return {'cagr':math.pow(float(wealth),252/len(nets))-1,'max_drawdown':float(worst),
  'mean_exposure':float(sum(held)/len(held)),'annual_turnover':float(sum(turn)*252/len(turn)),
  'ce_gamma3_annual':252*(mean(excess)-1.5*variance(excess))}

cash=[];bill_dates=sorted(raw['DTB3'])
for i,day in enumerate(cal):
 if not i:cash.append(None);continue
 prevday=cal[i-1];pos=bisect_right(bill_dates,prevday)-1
 cash.append(raw['DTB3'][bill_dates[pos]]/100/252 if pos>=0 and (prevday-bill_dates[pos]).days<=3 else None)
paths={(r['asset'],date.fromisoformat(r['date'])):r for r in csv.DictReader((out/'primary_daily_paths.csv').open())}
ledger_rows=0;methods=['BUY_HOLD','MACRO_ALL_HALF','MACRO_ALL_HALF_PRIOR_MEAN','MACRO_NO_OIL_HALF']
for lag in spec['availability_lags']:
 events={name:[False]*len(cal) for name in spec['macro_sources']}
 expected={}
 for metric,source in spec['macro_sources'].items():
  band=spec['bands'][metric];previous=None
  for day,value in sorted(raw[source].items()):
   if day>last:break
   change=None;gap=None;level=None;prior_value=None
   if previous:
    prior_day,prior_value=previous;gap=(day-prior_day).days
    if 0<gap<=7:
     if band['unit']=='bp':change=(value-prior_value)*100
     elif value>0 and prior_value>0:change=(value/prior_value-1)*100
     if change is not None:level=2 if abs(change)+D('1e-9')>=D(str(band['high'])) else 1 if abs(change)+D('1e-9')>=D(str(band['low'])) else 0
   previous=(day,value)
   if day<cal[0]:continue
   pos=bisect_left(cal,day)+lag;arrival=cal[pos] if pos<len(cal) else None
   expected[(metric,day)]=(arrival,change,gap,level)
   if arrival and level:events[metric][pos]=True
 for line in (out/('macro_arrivals_lag'+str(lag)+'.jsonl')).read_text().splitlines():
  row=json.loads(line);key=(row['metric'],date.fromisoformat(row['source_date']))
  arrival,change,gap,level=expected.pop(key)
  assert row['assumed_available_session']==(arrival.isoformat() if arrival else None)
  assert (row['elapsed_calendar_days'],row['level'])==(gap,level)
  if change is None:assert row['change'] is None
  else:check(change,row['change'],('source',key),1e-8)
  ledger_rows+=1
 assert not expected
 weights={m:[] for m in methods};total=D(0)
 for i in range(len(cal)):
  active=any(any(events[m][max(0,i-4):i+1]) for m in events)
  no_oil=any(any(events[m][max(0,i-4):i+1]) for m in events if m!='BRENT_SPOT')
  weights['BUY_HOLD'].append(D(1));weights['MACRO_ALL_HALF'].append(D('.5') if active else D(1))
  weights['MACRO_NO_OIL_HALF'].append(D('.5') if no_oil else D(1))
  weights['MACRO_ALL_HALF_PRIOR_MEAN'].append(total/i if i else D(1));total+=weights['MACRO_ALL_HALF'][-1]
 for asset,source in spec['assets'].items():
  prices=raw[source]
  returns=[None]+[prices[cal[i]]/prices[cal[i-1]]-1 for i in range(1,len(cal))]
  for cost in spec['cost_bps']:
   factor=D(cost)/10000;table=result['summary'][f'cost{cost}_lag{lag}'][asset]
   for method in methods:
    nets=[];helds=[];turns=[]
    for i in selected:
     held=weights[method][i-2];prev_held=weights[method][i-3]
     prior_gross=prev_held*returns[i-1]+(1-prev_held)*cash[i-1]
     drift=prev_held*(1+returns[i-1])/(1+prior_gross)
     turn=abs(held-drift);gross=held*returns[i]+(1-held)*cash[i]
     net=(1-factor*turn)*(1+gross)-1
     nets.append(net);helds.append(held);turns.append(turn)
     if cost==10 and lag==1:
      row=paths[(asset,cal[i])]
      for name,value in [('r',returns[i]),('cash',cash[i]),(method+'_held',held),(method+'_turnover',turn),(method+'_net',net)]:check(value,row[name],('path',asset,cal[i],name))
    computed=stats(nets,helds,turns,[cash[i] for i in selected])
    for name,value in computed.items():check(value,table[method][name],('summary',lag,cost,asset,method,name))
   for method in ['MACRO_ALL_HALF','MACRO_NO_OIL_HALF']:
    constant=sum(weights[method][i-2] for i in selected)/len(selected)
    nets=[];turns=[]
    for i in selected:
     drift=constant*(1+returns[i-1])/(1+constant*returns[i-1]+(1-constant)*cash[i-1])
     turn=abs(constant-drift)
     nets.append((1-factor*turn)*(1+constant*returns[i]+(1-constant)*cash[i])-1);turns.append(turn)
    computed=stats(nets,[constant]*len(selected),turns,[cash[i] for i in selected])
    for name,value in computed.items():check(value,table[method+'_ORACLE_MEAN'][name],('matched',lag,cost,asset,method,name))
report={'passed':True,'arithmetic':'Decimal34, direct raw observations and separately implemented wealth/drawdown/cost equations; no imports from experiment/simulate/performance/inference',
 'shared_calendar_only':'aegis.domain.us_cash_calendar.is_cash_session; calendar correctness is not independently revalidated here',
 'common_cash_sessions':len(selected),'source_arrival_rows_checked':ledger_rows,'numerical_checks':checks,'max_abs_numerical_error':largest_error,
 'scope':'All primary daily path values and all eight cost/lag grid summary CAGR, drawdown, exposure, turnover and mean-variance CE values for three assets/six methods. Bootstrap statistics require deterministic replay, not this arithmetic audit.',
 'spec_sha256':hashlib.sha256(spec_path.read_bytes()).hexdigest(),'results_sha256':hashlib.sha256((out/'results.json').read_bytes()).hexdigest(),
 'verifier_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
(root/'logs/macro-r66-independent-arithmetic.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps(report,indent=2))
