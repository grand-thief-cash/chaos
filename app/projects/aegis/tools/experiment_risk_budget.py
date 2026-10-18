#!/usr/bin/env python3
"""R2: fixed long-only risk budgets; costs and next-close execution, no trading."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import numpy as np
import pandas as pd
from evaluate_us_macro_signals import load, delayed
from experiment_market_transmission import own_features, binary_detector, paired_interval

STRATEGIES=['BUY_HOLD','STATIC_75','STATIC_TRAIN_VOL','VOL20','VOL60','TREND200','VOL20_TREND200','PRICE_ALERT','MARKET_ALERT']

def desired_weights(p,vix,train_end):
    r=p.pct_change(fill_method=None)
    vol20=r.rolling(20).std()*np.sqrt(252)
    vol60=r.rolling(60).std()*np.sqrt(252)
    train_vol=float(r.loc[:train_end].std()*np.sqrt(252))
    target=.15
    w=pd.DataFrame(index=p.index)
    w['BUY_HOLD']=1.;w['STATIC_75']=.75
    w['STATIC_TRAIN_VOL']=min(1.,target/train_vol)
    w['VOL20']=(target/vol20).clip(0,1)
    w['VOL60']=(target/vol60).clip(0,1)
    w['TREND200']=pd.Series(np.where(p<p.rolling(200).mean(),.5,1.),index=p.index)
    w['VOL20_TREND200']=w.VOL20*w.TREND200
    x=own_features(p)
    x['vix_level']=vix
    for k in [1,5]:x[f'vix_change_{k}']=vix.diff(k)
    train=x.loc[:train_end].dropna()
    for market in [False,True]:
        score,threshold=binary_detector(train,x,market)
        alert=(score>=threshold['0.95']).astype(float)
        # Fixed ten-session hold: rising/repeated alerts renew the hold causally.
        active=alert.rolling(10,min_periods=1).max()
        w['MARKET_ALERT' if market else 'PRICE_ALERT']=1.-.5*active
    return w

def simulate(returns,cash,desired,cost_bps=5,delay=2):
    # Desired after close t; execute at close t+1; first affected close return is t+2.
    held=desired.shift(delay)
    gross=held.mul(returns,axis=0)+(1-held).mul(cash,axis=0)
    # Even a constant target weight incurs rebalancing after relative asset/cash moves.
    previous=held.shift(1).mul(1+returns.shift(1),axis=0)/(1+gross.shift(1))
    turnover=(held-previous.fillna(0.)).abs()
    net=(1-turnover*cost_bps/10000)*(1+gross)-1
    return net,held,turnover

def performance(r,cash,held,turnover):
    wealth=(1+r).cumprod();dd=wealth/wealth.cummax().clip(lower=1)-1
    years=len(r)/252
    excess=r-cash.reindex(r.index)
    sd=float(excess.std())
    tail=r[r<=r.quantile(.05)]
    return {'days':len(r),'cagr':float(wealth.iloc[-1]**(1/years)-1),
        'annual_vol':float(r.std()*np.sqrt(252)),
        'sharpe_excess':float(excess.mean()/sd*np.sqrt(252)) if sd else None,
        'max_drawdown':float(dd.min()),'worst_day':float(r.min()),'expected_shortfall95':float(tail.mean()),
        'mean_exposure':float(held.mean()),'annual_turnover':float(turnover.sum()/years),
        'ce_gamma3_annual':float(252*(excess.mean()-1.5*excess.var())),
        'time_in_drawdown_pct':float((dd<0).mean()*100)}

def run(cache,output):
    output.mkdir(parents=True,exist_ok=True)
    spec={'round':'R2','strategies':STRATEGIES,'train':'2010-2018 initially; expanding annual through 2026',
        'start':'2019-01-01','end':'2026-10-15','annual_vol_target':.15,'exposure_bounds':[0,1],
        'trend':'below 200-session SMA => half exposure, otherwise full; vol+trend multiplies',
        'alert':'R1 score training95 threshold, half exposure for 10 sessions, renewed if repeated',
        'execution':'close signal -> next cash close execution -> following close-to-close return; shift2',
        'cash':'lagged DTB3 annual bank-discount rate /100/252 approximation, not exact Treasury total return',
        'costs_bps_one_way':[0,5,10,25],
        'data_limits':'Price indexes exclude dividends; no user portfolio or actual ETF fills. Same price series for comparators.',
        'checks':'Must compare static exposure and hindsight mean-exposure diagnostic; merely cutting exposure is insufficient.',
        'success':'At least NDX and SOX max drawdown improves >=20% vs buyhold, CAGR retains >=80%, beats static-train-vol CE, and positive paired CE block95 vs mean-exposure diagnostic. Check 25bp cost and delay3. If not, retain failure and continue.',
        'input_hashes':{x.name:hashlib.sha256(x.read_bytes()).hexdigest() for x in cache.glob('*.json')}}
    (output/'specification.json').write_text(json.dumps(spec,indent=2))
    spx=load(cache,'SP500').combine_first(load(cache,'SPX')).sort_index().loc['2010-01-01':]
    assets={'SPX':spx,'NDX':load(cache,'NASDAQ100').loc['2010-01-01':],'SOX':load(cache,'NASDAQSOX').loc['2010-01-01':]}
    vix=load(cache,'VIX');bill=load(cache,'DTB3')
    result={};curves=[]
    for name,p in assets.items():
        p=p.loc[:'2026-10-15']
        r=p.pct_change(fill_method=None)
        v=delayed(vix,p.index,1)
        cash=delayed(bill,p.index,1)/100/252
        desired=pd.DataFrame(index=p.index,columns=STRATEGIES,dtype=float)
        for year in range(2019,2027):
            # Annual recalibration changes desired exposure only inside this year.
            d=desired_weights(p.loc[:str(year)],v.loc[:str(year)],str(year-1))
            desired.loc[str(year)]=d.loc[str(year)]
        # Carry known 2018 signals through the first two 2019 return days.
        initial=desired_weights(p.loc[:'2018'],v.loc[:'2018'],'2017')
        desired.loc[:'2018']=initial
        summary={};annual=[];base_net=None
        for delay in [2,3]:
            for cost in [0,5,10,25]:
                net,held,turn=simulate(r,cash,desired,cost,delay)
                frame=net.loc['2019':].dropna()
                idx=frame.index
                for strat in STRATEGIES:
                    key=f'{strat}_cost{cost}_delay{delay}'
                    m=performance(frame[strat],cash,held.loc[idx,strat],turn.loc[idx,strat])
                    # Ex post matched exposure is a diagnostic, never a deployable chosen allocation.
                    avg=float(held.loc[idx,strat].mean())
                    static=avg*r.loc[idx]+(1-avg)*cash.loc[idx]
                    base=performance(static,cash,pd.Series(avg,index=idx),pd.Series(0.,index=idx))
                    e=frame[strat]-cash.loc[idx];b=static-cash.loc[idx]
                    # Paired mean-variance utility contributions, using each sample's own fixed mean.
                    delta=(e-b)-1.5*((e-e.mean())**2-(b-b.mean())**2)
                    m.update({'matched_mean_exposure_diagnostic':base,'ce_delta_block95_annual':[x*252 for x in paired_interval(delta)],
                        'ce_delta_annual':float(delta.mean()*252)})
                    summary[key]=m
                    if cost==5 and delay==2:
                        for year,sub in frame[strat].groupby(frame.index.year):
                            annual.append({'year':int(year),'strategy':strat,**performance(sub,cash,held.loc[sub.index,strat],turn.loc[sub.index,strat])})
                        curves.extend({'asset':name,'strategy':strat,'date':str(d.date()),'net_return':float(rr),'held_exposure':float(ww)} for d,rr,ww in zip(idx,frame[strat],held.loc[idx,strat]))
        result[name]={'period':[str(idx[0].date()),str(idx[-1].date())],'summary':summary,'annual':annual}
        print(json.dumps({'asset':name,'primary':{s:summary[f'{s}_cost5_delay2'] for s in STRATEGIES}},indent=2),flush=True)
    (output/'results.json').write_text(json.dumps({'specification':spec,'assets':result},indent=2,allow_nan=False))
    pd.DataFrame(curves).to_csv(output/'daily_returns.csv',index=False)

def main():
    a=argparse.ArgumentParser();a.add_argument('--cache',type=Path,required=True);a.add_argument('--output',type=Path,required=True)
    p=a.parse_args();run(p.cache,p.output)
if __name__=='__main__':main()
