#!/usr/bin/env python3
"""Compare score, width and breaches without implying short-sample certainty."""
import argparse
import json
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt


def run(results, output):
    data=json.loads(results.read_text())['assets']
    models=['ANNUAL_EWMA','ONLINE_EXPANDING','ONLINE_LAST24','ACI_EXPANDING']
    labels=['Annual','Every event','Last 24 events','Adaptive rank']
    colors=['#2171b5','#dd8452'];x=np.arange(4)
    fig,axes=plt.subplots(1,3,figsize=(13.2,5.1))
    fig.subplots_adjust(left=.06,right=.99,bottom=.24,top=.75,wspace=.3)
    for i,(symbol,rows) in enumerate(data.items()):
        s=rows['summary'];base=s['ANNUAL_EWMA']['pinball']
        values=[[s[m]['pinball']/base for m in models],
                [-s[m]['mean_quantile_pct'] for m in models],
                [s[m]['exceedance']*100 for m in models]]
        for ax,v in zip(axes,values):
            ax.bar(x+(i-.5)*.36,v,.34,label=symbol,color=colors[i])
    for ax,title,ylabel in zip(axes,
        ['Quantile error / annual baseline','Average downside bound magnitude','Observed lower-bound breaches'],
        ['Relative pinball loss (lower is better)','Percent price loss','Percent of 65 complete CPI windows']):
        ax.set_title(title,fontsize=11);ax.set_ylabel(ylabel,fontsize=9)
        ax.set_xticks(x,labels,rotation=22,ha='right');ax.tick_params(labelsize=9)
        ax.spines[['top','right']].set_visible(False);ax.grid(axis='y',alpha=.15);ax.set_axisbelow(True)
    axes[0].axhline(1,color='#777',lw=1,ls='--')
    line=axes[2].axhline(5,color='#aa3344',lw=1,ls='--',label='Nominal 5%')
    handles,legend_labels=axes[0].get_legend_handles_labels()
    fig.legend(handles+[line],legend_labels+['Nominal 5%'],ncol=3,
               loc='upper center',bbox_to_anchor=(.5,.87),frameon=False,fontsize=9)
    fig.suptitle('R27: better point estimates require wider bounds; validation still fails\n'
                 '65 events per index | 2020–2025 | prior-event calibration only',fontsize=12,y=.98)
    output.parent.mkdir(parents=True,exist_ok=True);fig.savefig(output,dpi=165);plt.close(fig)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--results',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();run(a.results,a.output)
