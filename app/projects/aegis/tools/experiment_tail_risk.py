#!/usr/bin/env python3
"""R3: filtered historical loss risk, quantile calibration and volatility scoring."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import numpy as np
import pandas as pd
from scipy.stats import binomtest, chi2
from evaluate_us_macro_signals import load, delayed, forward_labels
from experiment_market_transmission import paired_interval

MODELS=['ROLLING252','ROLLING20','EWMA94','VIX_CALIBRATED']

def independence_p(exceed):
    a=np.asarray(exceed,dtype=int)
    n=np.array([[np.sum((a[:-1]==i)&(a[1:]==j)) for j in [0,1]] for i in [0,1]])
    def ll(counts,p):
        p=np.clip(p,1e-12,1-1e-12)
        return counts[1]*np.log(p)+counts[0]*np.log(1-p)
    pooled=n[:,1].sum()/n.sum()
    independent=ll(n.sum(axis=0),pooled)
    conditional=sum(ll(row,row[1]/row.sum()) for row in n if row.sum())
    return float(chi2.sf(max(0.,2*(conditional-independent)),1))

def forecasts(p,vix):
    r=p.pct_change(fill_method=None)
    # Indexed by forecast origin close t, for returns t+1 onward.
    sig=pd.DataFrame(index=p.index)
    sig['ROLLING252']=r.rolling(252).std()
    sig['ROLLING20']=r.rolling(20).std()
    sig['EWMA94']=np.sqrt(r.pow(2).ewm(alpha=.06,adjust=False,min_periods=60).mean())
    sig['VIX_CALIBRATED']=delayed(vix,p.index,1)/100/np.sqrt(252)
    return r,sig.clip(lower=1e-6)

def run(cache,output):
    output.mkdir(parents=True,exist_ok=True)
    spec={'round':'R3','models':MODELS,'quantile':.05,'test_years':list(range(2019,2027)),
        'fit':'Annual expanding history. Each model training standardized innovations r[i]/sigma[i-1]. VIX extra lag1. VIX scale fitted by RMS ratio on training only.',
        'fhs':'Contiguous five-session blocks of historical standardized innovations, recentered using training mean. Scale by origin sigma and compound each path. Empirical chance of next-five-close minimum hitting threshold.',
        'evaluation':'Same dates per model/asset; final five origin dates purged per year. Quantile pinball, exceedance coverage, independence, QLIKE and paired20-session blocks.',
        'success':'EWMA or VIX has lower pinball loss than rolling252 with paired95 upper<0 for all 3 assets; no claim of five-day prediction if Brier improvement not established.',
        'input_hashes':{x.name:hashlib.sha256(x.read_bytes()).hexdigest() for x in cache.glob('*.json')}}
    (output/'specification.json').write_text(json.dumps(spec,indent=2))
    spx=load(cache,'SP500').combine_first(load(cache,'SPX')).sort_index().loc['2010':]
    prices={'SPX':spx,'NDX':load(cache,'NASDAQ100').loc['2010':],'SOX':load(cache,'NASDAQSOX').loc['2010':]}
    vix=load(cache,'VIX');all_results={};rows=[]
    for asset,p in prices.items():
        r,sig=forecasts(p,vix)
        thresholds=[-2,-3] if asset=='SPX' else [-4] if asset=='NDX' else [-8]
        cuts={c:forward_labels(p,5,c) for c in thresholds}
        collected={m:[] for m in MODELS};annual=[]
        for year in range(2019,2027):
            end=str(year-1)
            tr=sig.loc[:end].dropna()
            test=sig.loc[str(year)].dropna().iloc[:-5]
            actual=r.shift(-1).reindex(test.index).to_numpy()
            for model in MODELS:
                s=sig[model].copy()
                scale=1.
                if model=='VIX_CALIBRATED':
                    ratio=(r/s.shift(1)).loc[:end].dropna()
                    scale=float(np.sqrt(np.mean(ratio**2)));s*=scale
                z=(r/s.shift(1)).loc[:end].dropna()
                q=float(z.quantile(.05));es=float(z[z<=q].mean())
                # Block library never uses any observation from the evaluated year.
                centered=z.to_numpy()-z.mean()
                blocks=np.lib.stride_tricks.sliding_window_view(centered,5)
                o=s.reindex(test.index).to_numpy()
                var=q*o
                loss=(.05-(actual<var).astype(float))*(actual-var)
                qlike=actual**2/o**2-np.log(np.maximum(actual**2/o**2,1e-12))-1
                scenario=np.cumprod(1+o[:,None,None]*blocks[None,:,:],axis=2)-1
                minima=scenario.min(axis=2)*100
                probs={str(c):(minima<=c).mean(axis=1) for c in thresholds}
                base_rates={str(c):float(forward_labels(p.loc[:end],5,c).mean()) for c in thresholds}
                for j,d in enumerate(test.index):
                    row={'date':str(d.date()),'actual':float(actual[j]),'var05':float(var[j]),'es05':float(es*o[j]),
                         'sigma':float(o[j]),'loss':float(loss[j]),'qlike':float(qlike[j]),
                         'p5':{str(c):float(probs[str(c)][j]) for c in thresholds},
                         'y5':{str(c):int(cuts[c].loc[d]) for c in thresholds},'base':base_rates}
                    collected[model].append(row);rows.append({'asset':asset,'model':model,**row})
                annual.append({'year':year,'model':model,'n':len(test),'pinball':float(loss.mean()),'exceedance':float((actual<var).mean()),'scale':scale})
        base=collected['ROLLING252'];summary={}
        for model,rec in collected.items():
            loss=np.array([x['loss'] for x in rec]);baseline=np.array([x['loss'] for x in base]);a=np.array([x['actual'] for x in rec]);q=np.array([x['var05'] for x in rec]);e=a<q
            summary[model]={'n':len(rec),'pinball':float(loss.mean()),'pinball_delta':float((loss-baseline).mean()),'pinball_delta_block95':paired_interval(loss-baseline),
                'exceedance_rate':float(e.mean()),'coverage_binomial_p':float(binomtest(int(e.sum()),len(e),.05).pvalue),
                'independence_p':independence_p(e),'qlike':float(np.mean([x['qlike'] for x in rec])),
                'five_day':{}}
            for c in map(str,thresholds):
                y=np.array([x['y5'][c] for x in rec]);pr=np.array([x['p5'][c] for x in rec]);bp=np.array([x['base'][c] for x in rec])
                delta=(pr-y)**2-(bp-y)**2
                summary[model]['five_day'][c]={'brier':float(np.mean((pr-y)**2)),'baseline_brier':float(np.mean((bp-y)**2)),
                    'delta_vs_base':float(delta.mean()),'delta_block95':paired_interval(delta),'mean_probability':float(pr.mean()),'observed_rate':float(y.mean())}
        all_results[asset]={'summary':summary,'annual':annual,'period':[base[0]['date'],base[-1]['date']]}
        print(json.dumps({'asset':asset,'summary':summary},indent=2),flush=True)
    (output/'results.json').write_text(json.dumps({'specification':spec,'assets':all_results},indent=2,allow_nan=False))
    (output/'forecasts.json').write_text(json.dumps(rows,allow_nan=False))

def main():
    p=argparse.ArgumentParser();p.add_argument('--cache',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();run(a.cache,a.output)
if __name__=='__main__':main()
