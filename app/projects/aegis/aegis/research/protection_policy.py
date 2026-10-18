"""R38 experimental allocations; not imported by runtime risk workers."""
import numpy as np
import pandas as pd

CANDIDATES=('STAGED_R26','DOWNSIDE20_Q75')

def volatility_scales(prices):
    returns=prices.pct_change(fill_method=None)
    total=returns.rolling(20).std(ddof=0)*np.sqrt(252)
    downside=np.sqrt(returns.clip(upper=0).pow(2).rolling(20).mean()*2*252)
    return total,downside

def policy_weights(prices,phases,training_end='2018-12-31'):
    phases=phases.reindex(prices.index)
    if not phases.isin(('INACTIVE','PRESSURE','RECOVERING')).all():raise ValueError('Unknown or missing pressure phase')
    total,down=volatility_scales(prices)
    targets={'TOTAL20_Q75':float(total.loc[:training_end].quantile(.75)),
             'DOWNSIDE20_Q75':float(down.loc[:training_end].quantile(.75))}
    if not all(np.isfinite(value) and value>=0 for value in targets.values()):raise ValueError('Missing prior training volatility')
    weights=pd.DataFrame(index=prices.index)
    weights['BUY_HOLD']=1.
    weights['R26_HALF']=phases.map({'INACTIVE':1.,'PRESSURE':.5,'RECOVERING':.5})
    weights['STAGED_R26']=phases.map({'INACTIVE':1.,'PRESSURE':.5,'RECOVERING':.75})
    for name,scale in [('TOTAL20_Q75',total),('DOWNSIDE20_Q75',down)]:
        weights[name]=(targets[name]/scale).clip(0,1).mask(scale.eq(0),1.)
    for candidate in CANDIDATES:
        weights[candidate+'_PRIOR_MEAN']=weights[candidate].expanding(min_periods=60).mean().shift(1)
    return weights,targets

def ce(values):
    a=np.asarray(values,dtype=float)
    return float(252*(a.mean()-1.5*a.var(ddof=1)))

def conditional_static_net(frame,weight,cost):
    if not 0<=weight<=1 or cost<0:raise ValueError('Invalid exposure or cost')
    gross=weight*frame['r']+(1-weight)*frame['cash']
    prior_gross=weight*frame['r_prev']+(1-weight)*frame['cash_prev']
    drift=weight*(1+frame['r_prev'])/(1+prior_gross)
    turnover=np.abs(weight-drift)
    return (1-turnover*cost/10000)*(1+gross)-1,turnover

def comparison(samples,candidate,control,cost,index=None):
    """Equal average of separate asset CE changes on jointly sampled dates."""
    gains=[]
    for frame in samples:
        part={key:value if index is None else value[index] for key,value in frame.items()}
        candidate_net=part[candidate+'_net']
        if control=='ORACLE_MEAN':
            weight=float(part[candidate+'_held'].mean())
            baseline,_=conditional_static_net(part,weight,cost)
        else:
            name=candidate+'_PRIOR_MEAN' if control=='PRIOR_MEAN' else control
            baseline=part[name+'_net']
        gains.append(ce(candidate_net-part['cash'])-ce(baseline-part['cash']))
    return float(np.mean(gains))

def inference(samples,candidate,control,cost,block,iterations,seed):
    n=len(samples[0]['r'])
    if block>n or block<1 or any(len(frame['r'])!=n for frame in samples):raise ValueError('Unequal sample dates or invalid block')
    point=comparison(samples,candidate,control,cost)
    rng=np.random.default_rng(seed);values=[]
    for _ in range(iterations):
        starts=rng.integers(0,n,(n+block-1)//block)
        index=np.concatenate([(start+np.arange(block))%n for start in starts])[:n]
        values.append(comparison(samples,candidate,control,cost,index))
    values=np.asarray(values);centered=values-point
    return {'ce_gain_annual':point,'block_sessions':block,'iterations':iterations,'joint_dates':n,
            'ci95':[float(value) for value in np.quantile(values,[.025,.975])],
            'one_sided_p':1. if abs(point)<1e-12 else float((1+np.sum(centered>=point))/(iterations+1)),
            'oracle_mean_reestimated_per_draw':control=='ORACLE_MEAN',
            'scope':'conditional joint-calendar block resampling of frozen realized paths; not model-estimation uncertainty'}

def holm_adjust(values):
    p=np.asarray(values,dtype=float)
    if np.any(~np.isfinite(p)) or np.any((p<0)|(p>1)):raise ValueError('Invalid p value')
    order=np.argsort(p);out=np.empty(len(p));previous=0.
    for rank,index in enumerate(order):
        previous=max(previous,min(1.,float((len(p)-rank)*p[index])));out[index]=previous
    return out.tolist()
