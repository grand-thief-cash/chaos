"""Predeclared checks: yearly out-of-sample, availability lag and market regimes."""
import argparse,json
from pathlib import Path
import numpy as np
import pandas as pd
from evaluate_us_macro_signals import load,period_change,delayed,stats,forward_labels,block_lift_ci

def run(cache,output):
 output.mkdir(parents=True,exist_ok=True)
 spx=load(cache,'SP500').combine_first(load(cache,'SPX')).sort_index()
 raws={c:load(cache,c) for c in ['DGS2','DGS10','DGS30','DCOILBRENTEU','DXY']}
 checks=[]
 for code,threshold in [('DGS2',10),('DGS10',10),('DGS30',10),('DCOILBRENTEU',3),('DXY',1)]:
  change=period_change(raws[code],1,code.startswith('DGS'))
  for lag in ([0,1,5,7] if code=='DCOILBRENTEU' else [0,1,2]):
   f=delayed(change,spx.index,lag);s=(f>=threshold).astype(float).where(f.notna())
   for year in range(2010,2027):
    p=spx.loc[str(year)]; y=forward_labels(p)
    m=stats(s.reindex(p.index),y)
    checks.append(dict(series=code,threshold=threshold,lag=lag,year=year,**m))
 # True walk-forward selection: thresholds/windows selected from each expanding
 # training set, then applied to the next untouched calendar year.
 from evaluate_us_macro_signals import GRID,episode_stats
 forward=[]
 for year in range(2019,2027):
  train_prices=spx.loc[:str(year-1)]; test_prices=spx.loc[str(year)]
  train_y=forward_labels(train_prices); test_y=forward_labels(test_prices)
  candidates=[]
  for code,windows in GRID.items():
   for window,thresholds in windows.items():
    lag=7 if code=='DCOILBRENTEU' else 1
    f=delayed(period_change(raws[code],window,code.startswith('DGS')),spx.index,lag)
    for threshold in thresholds:
     s=(f>=threshold).astype(float).where(f.notna());ts=s.reindex(train_y.index)
     m=stats(ts,train_y)
     if episode_stats(ts,train_y)['alert_days']>=20:
      candidates.append((m['lift'] or 0,code,window,threshold,s))
  _,code,window,t,s=max(candidates,key=lambda x:x[0])
  test=stats(s.reindex(test_y.index),test_y)
  forward.append(dict(year=year,selected=f'{code}_{window}d_ge_{t:g}',**test))
 # Attribution describes coincidence, never the fraction causally explained.
 same=(spx.pct_change(fill_method=None)*100<=-1).astype(float);same.iloc[0]=np.nan
 attribution=[]
 for code,threshold in [('DGS2',10),('DGS10',10),('DGS30',10),('DCOILBRENTEU',3),('DXY',1)]:
  f=delayed(period_change(raws[code],1,code.startswith('DGS')),spx.index,0)
  s=(f>=threshold).astype(float).where(f.notna())
  attribution.append(dict(series=code,threshold=threshold,**stats(s,same)))
 # Long-history correlations are repeated on NASDAQ100, not mislabeled S&P data.
 ndx=load(cache,'NASDAQ100');regimes={}
 for label,start,end in [('1990s','1990','1999'),('2000s','2000','2009'),('2010s','2010','2019'),('2020_2026','2020','2026')]:
  frame=pd.DataFrame({'NASDAQ100':ndx.pct_change(fill_method=None)*100})
  for c,raw in raws.items():frame[c]=delayed(period_change(raw,1,c.startswith('DGS')),ndx.index,0)
  corr=frame.loc[start:end].corr().round(4)['NASDAQ100']
  regimes[label]=dict(n=int(frame.loc[start:end,'NASDAQ100'].count()),correlation={k:None if pd.isna(v) else float(v) for k,v in corr.items()},pair_count={c:int(frame.loc[start:end,['NASDAQ100',c]].dropna().shape[0]) for c in raws})
 # A percent-change threshold's rarity is derived only from the original training
 # years. The other years remain tests, including when the result disappoints.
 quantiles={}
 for code,raw in raws.items():
  for w in [1,5,20]:
   v=period_change(raw,w,code.startswith('DGS')).loc['2010':'2018'].dropna()
   quantiles[f'{code}_{w}d']=dict(n=len(v),q90=float(v.quantile(.90)),q95=float(v.quantile(.95)),q99=float(v.quantile(.99)))
 result=dict(yearly_checks=checks,walk_forward=forward,contemporaneous=attribution,nasdaq_regimes=regimes,training_quantiles=quantiles)
 (output/'robustness.json').write_text(json.dumps(result,indent=2,allow_nan=False))
 print('walk_forward',json.dumps(forward));print('contemporaneous',json.dumps(attribution));print('regimes',json.dumps(regimes));print('quantiles',json.dumps(quantiles))

if __name__=='__main__':
 parser=argparse.ArgumentParser();parser.add_argument('--cache',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
 args=parser.parse_args();run(args.cache,args.output)
