#!/usr/bin/env python3
"""Render the frozen CPI validation paths; not used for model selection."""
import argparse
import json
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import pandas as pd
from experiment_cpi_event_timing import parse_nowcast_archive


def run(forecasts,nowcast,output):
    f=pd.read_csv(forecasts,parse_dates=['date'])
    events,_=parse_nowcast_archive(json.loads(nowcast.read_text()))
    dates=events.index[(events.index.year>=2020)&(events.index.year<=2025)]
    fig,axes=plt.subplots(2,1,figsize=(12,7.4),sharex=True,layout='constrained')
    for ax,symbol,label in zip(axes,['SPXUSD','NSXUSD'],['SPX provider instrument','Nasdaq-100 provider instrument']):
        t=f[(f.symbol==symbol)&(f.lag==1)]
        q=t.pivot(index='date',columns='model',values='quantile05').reindex(dates)*100
        actual=t.groupby('date').actual_minimum.first().reindex(dates)*100
        ax.axvspan(pd.Timestamp('2022-01-01'),pd.Timestamp('2023-01-01'),color='#edf0f4',zorder=0)
        ax.axhline(0,color='#bbbbbb',lw=.7)
        ax.plot(q.index,q.EWMA_EVENT,color='#6269a4',lw=1.5,label='Prior EWMA event q05')
        ax.plot(q.index,q.VIX30_EVENT,color='#167488',lw=1.6,label='Prior VIX30 event q05')
        ax.scatter(actual.index,actual,color='#344054',s=15,zorder=3,label='Observed 90-minute minimum')
        breach=actual<q.VIX30_EVENT
        ax.scatter(actual.index[breach],actual[breach],color='#b42318',s=38,marker='x',lw=1.6,zorder=4,label='Below VIX30 estimate')
        ax.set_title(label,loc='left',fontsize=11,fontweight='bold')
        ax.set_ylabel('Return (%)');ax.grid(axis='y',alpha=.22)
        ax.spines[['top','right']].set_visible(False)
        n=int(actual.notna().sum());k=int(breach.sum())
        ax.text(.01,.03,f'{n} complete events; VIX30 exceedances: {k}/{n}',transform=ax.transAxes,fontsize=9)
    axes[0].legend(loc='lower left',bbox_to_anchor=(0,1.10),ncol=2,frameon=False,fontsize=8.6)
    axes[1].set_xlabel('CPI release date; annual fits use earlier calendar years only')
    fig.suptitle('Pre-CPI loss estimates across market regimes',fontsize=14,fontweight='bold')
    fig.supxlabel('08:30-10:00 New York; completed-minute closes. Gaps remain missing. Nominal q05 is not a guaranteed loss limit.',fontsize=9)
    output.parent.mkdir(parents=True,exist_ok=True);fig.savefig(output,dpi=170);plt.close(fig)


if __name__=='__main__':
    p=argparse.ArgumentParser()
    for n in ['forecasts','nowcast','output']:p.add_argument('--'+n,type=Path,required=True)
    a=p.parse_args();run(a.forecasts,a.nowcast,a.output)
