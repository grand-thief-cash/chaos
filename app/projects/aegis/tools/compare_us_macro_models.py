#!/usr/bin/env python3
"""Expanding-year ablations: does macro add information beyond equity prices?"""
import argparse
import json
from pathlib import Path
import numpy as np
import pandas as pd
from scipy.optimize import minimize
from scipy.special import expit
from scipy.stats import rankdata
from evaluate_us_macro_signals import load,delayed,period_change,forward_labels,stats

def fit_predict(train_x,train_y,test_x):
    # All scaling parameters are fitted on training observations only.
    mean=train_x.mean(axis=0);sd=train_x.std(axis=0);sd=np.where(sd>1e-10,sd,1.)
    x=np.column_stack([np.ones(len(train_x)),(train_x-mean)/sd])
    z=np.column_stack([np.ones(len(test_x)),(test_x-mean)/sd])
    n=len(train_y)
    def objective(b):
        pred=x@b
        loss=np.logaddexp(0,pred).sum()-train_y@pred+.5*(b[1:]@b[1:])
        grad=x.T@(expit(pred)-train_y);grad[1:]+=b[1:]
        return loss/n,grad/n
    result=minimize(objective,np.zeros(x.shape[1]),jac=True,method='L-BFGS-B')
    if not result.success:raise RuntimeError(result.message)
    return expit(x@result.x),expit(z@result.x)

def metrics(y,p,signal):
    n1=int(y.sum());n0=len(y)-n1
    auc=((rankdata(p)[y==1].sum()-n1*(n1+1)/2)/(n1*n0)) if n1 and n0 else None
    return dict(n=len(y),events=n1,brier=float(np.mean((p-y)**2)),
       log_loss=float(np.mean(np.logaddexp(0,np.log(p/(1-p)))-y*np.log(p/(1-p)))),
       auc=float(auc) if auc is not None else None,mean_probability=float(p.mean()),
       alerts=stats(pd.Series(signal,dtype=float),pd.Series(y)))

def run(cache,output):
    output.mkdir(parents=True,exist_ok=True)
    prices=load(cache,'SP500').combine_first(load(cache,'SPX')).sort_index()
    x=pd.DataFrame(index=prices.index)
    for days in [1,5,20]:x[f'price_{days}d']=prices.pct_change(days,fill_method=None)*100
    x['vol20']=prices.pct_change(fill_method=None).rolling(20).std()*100
    for code in ['DGS2','DGS10','DGS30','DCOILBRENTEU','DXY']:
        s=load(cache,code)
        for days in [1,5]:
            x[f'{code}_{days}d']=delayed(period_change(s,days,code.startswith('DGS')),prices.index,7 if code=='DCOILBRENTEU' else 1)
    pricecols=[c for c in x if c.startswith('price_') or c=='vol20']
    macrocore=[c for c in x if c.startswith(('DGS2_','DGS10_','DCOILBRENTEU_','DXY_'))]
    allmacro=[c for c in x if c.startswith(('DGS','DCOIL','DXY'))]
    models={'BASE_RATE':[],'PRICE':pricecols,'PRICE_PLUS_10Y':[ *pricecols,'DGS10_1d','DGS10_5d'],
            'PRICE_PLUS_MACRO':pricecols+macrocore,'PRICE_PLUS_ALL_TENORS':pricecols+allmacro,
            'MACRO_ONLY':macrocore}
    folds=[]; predictions={k:[] for k in models}; outcomes=[];dates=[]
    for year in range(2019,2027):
        ytrain=forward_labels(prices.loc[:str(year-1)])
        ytest=forward_labels(prices.loc[str(year)])
        train=x.reindex(ytrain.index).join(ytrain.rename('y')).dropna()
        test=x.reindex(ytest.index).join(ytest.rename('y')).dropna()
        outcomes.extend(test.y.tolist());dates.extend([str(d.date()) for d in test.index])
        for name,cols in models.items():
            if cols:
                ptrain,p=fit_predict(train[cols].to_numpy(),train.y.to_numpy(),test[cols].to_numpy())
                # Alert budget threshold is fixed from training, never test quantiles.
                threshold=float(np.quantile(ptrain,.95));signal=p>=threshold
            else:
                p=np.full(len(test),train.y.mean());threshold=None;signal=np.zeros(len(test),dtype=bool)
            p=np.clip(p,1e-9,1-1e-9)
            folds.append(dict(year=year,model=name,threshold=threshold,**metrics(test.y.to_numpy(),p,signal)))
            predictions[name].extend(p.tolist())
    y=np.array(outcomes);base=np.array(predictions['PRICE']);summary={}
    rng=np.random.default_rng(70861017);N=len(y)
    blocks=[np.concatenate([(np.arange(i,i+20)%N) for i in rng.integers(0,N,size=(N+19)//20)])[:N] for _ in range(1000)]
    for name,values in predictions.items():
        p=np.array(values);delta=(p-y)**2-(base-y)**2
        estimates=[float(delta[idx].mean()) for idx in blocks]
        summary[name]=dict(n=N,events=int(y.sum()),brier=float(np.mean((p-y)**2)),
            paired_brier_delta_vs_price=float(delta.mean()),delta_block95=list(np.quantile(estimates,[.025,.975])),
            annual_brier_wins_vs_price=sum(m['brier']<next(f['brier'] for f in folds if f['year']==m['year'] and f['model']=='PRICE') for m in folds if m['model']==name))
    result=dict(method='Fixed ridge logistic, training-only standardization, expanding years, five-session purged labels, identical complete-case dates for every model',
       feature_sets=models,folds=folds,summary=summary,period=dict(start=dates[0],end=dates[-1]),
       note='Negative Brier delta is better; crossing zero does not establish added predictive value. Research forecasts are not production alert probabilities.')
    (output/'model_comparison.json').write_text(json.dumps(result,indent=2,allow_nan=False))
    print(json.dumps(summary,indent=2))

def main():
    p=argparse.ArgumentParser();p.add_argument('--cache',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();run(a.cache,a.output)
if __name__=='__main__':main()
