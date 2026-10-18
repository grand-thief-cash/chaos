import json
from pathlib import Path
from reportlab.graphics.shapes import Drawing,String,Line,Circle,Rect
from reportlab.graphics.charts.barcharts import HorizontalBarChart
from reportlab.graphics.charts.legends import Legend
from reportlab.graphics import renderSVG
from reportlab.lib import colors

import argparse

def main():
    parser=argparse.ArgumentParser(description="Plot derived macro research metrics as standalone SVG files.")
    parser.add_argument('--metrics',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    out=args.output
    out.mkdir(parents=True,exist_ok=True)
    d=json.loads(args.metrics.read_text())
    rules=['DGS2_1d_ge_10','DGS10_1d_ge_10','DGS30_1d_ge_10','DCOILBRENTEU_1d_ge_3','DXY_1d_ge_1','TWO_OF_THREE','V1_DAILY_OIL_OR_10Y','PRICE_5D_LE_MINUS2']
    names=['2Y +10 bp/day','10Y +10 bp/day','30Y +10 bp/day','Brent spot +3%/day','DXY +1%/day','Two macro groups','V1 daily proxy','Equity -2%/5 days']
    metrics=[next(x['splits']['test'] for x in d['thresholds']['results'] if x['rule']==rule) for rule in rules]
    chart=Drawing(800,390)
    chart.add(Rect(0,0,800,390,fillColor=colors.white,strokeColor=None))
    chart.add(String(18,364,'Macro alert precision versus baseline',fontSize=18,fontName='Helvetica-Bold',fillColor=colors.HexColor('#172B4D')))
    chart.add(String(18,344,'2023–2026 · Five-session minimum close return <= -3%',fontSize=11,fillColor=colors.HexColor('#667085')))
    bc=HorizontalBarChart();bc.x=192;bc.y=62;bc.width=540;bc.height=264
    bc.data=[list(reversed([100*m['precision'] for m in metrics])),list(reversed([100*m['baseline'] for m in metrics]))]
    bc.categoryAxis.categoryNames=list(reversed([f"{name} ({m['hits']}/{m['alert_days']})" for name,m in zip(names,metrics)]))
    bc.categoryAxis.labels.fontSize=10;bc.valueAxis.valueMin=0;bc.valueAxis.valueMax=25;bc.valueAxis.valueStep=5
    bc.categoryAxis.labels.boxAnchor='e';bc.categoryAxis.labels.dx=-48
    bc.valueAxis.labels.fontSize=10;bc.bars[0].fillColor=colors.HexColor('#4564A5');bc.bars[1].fillColor=colors.HexColor('#B9C4D6')
    bc.bars.strokeColor=None;bc.groupSpacing=10;bc.barSpacing=2;chart.add(bc)
    legend=Legend();legend.x=194;legend.y=36;legend.fontSize=10;legend.columnMaximum=1;legend.alignment='right'
    legend.colorNamePairs=[(colors.HexColor('#4564A5'),'Alert precision (%)'),(colors.HexColor('#B9C4D6'),'Baseline on available dates (%)')];chart.add(legend)
    chart.add(String(18,12,'Parentheses show hits / alert days. Consecutive alert days are dependent observations.',fontSize=9,fillColor=colors.HexColor('#667085')))

    model=Drawing(800,350)
    model.add(Rect(0,0,800,350,fillColor=colors.white,strokeColor=None))
    model.add(String(18,324,'Do macro inputs improve the price baseline?',fontSize=18,fontName='Helvetica-Bold',fillColor=colors.HexColor('#172B4D')))
    model.add(String(18,304,'Expanding-year tests 2019–2026 · paired 20-session block intervals',fontSize=11,fillColor=colors.HexColor('#667085')))
    summary=d['model_comparison']['summary'];keys=[k for k in summary if k!='PRICE']
    labels={'BASE_RATE':'Historical base rate','PRICE_PLUS_10Y':'Price + 10Y','PRICE_PLUS_MACRO':'Price + core macro','PRICE_PLUS_ALL_TENORS':'Price + all tenors','MACRO_ONLY':'Macro only'}
    left=208;right=750;low=-.012;high=.014
    def x(v):return left+(v-low)/(high-low)*(right-left)
    for tick in [-.01,-.005,0,.005,.01]:
     model.add(Line(x(tick),58,x(tick),279,strokeColor=colors.HexColor('#DDE3EB'),strokeWidth=1))
     model.add(String(x(tick),40,f'{tick:+.3f}',fontSize=10,textAnchor='middle',fillColor=colors.HexColor('#667085')))
    model.add(Line(x(0),58,x(0),279,strokeColor=colors.HexColor('#667085'),strokeDashArray=[3,3]))
    for i,k in enumerate(keys):
     y=258-i*42;m=summary[k];a,b=m['delta_block95'];v=m['paired_brier_delta_vs_price'];blue=colors.HexColor('#4564A5')
     model.add(String(194,y-3,labels[k],fontSize=11,textAnchor='end',fillColor=colors.HexColor('#172B4D')))
     model.add(Line(x(a),y,x(b),y,strokeColor=blue,strokeWidth=2))
     for q in [a,b]:model.add(Line(x(q),y-5,x(q),y+5,strokeColor=blue,strokeWidth=1.5))
     model.add(Circle(x(v),y,4,fillColor=blue,strokeColor=blue))
    model.add(String(480,18,'Brier error difference versus price only · lower is better',fontSize=10,textAnchor='middle',fillColor=colors.HexColor('#667085')))
    for stem,drawing in [('threshold_precision',chart),('model_comparison',model)]:
     renderSVG.drawToFile(drawing,str(out/(stem+'.svg')))

if __name__=='__main__':
    main()
