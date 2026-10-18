#!/usr/bin/env python3
"""GET-only research data download. Writes files, never business observations."""
import argparse
import concurrent.futures as cf
import csv
import hashlib
import io
import json
import time
from datetime import date,datetime,timedelta,timezone
from pathlib import Path
import requests

SERIES=['SP500','NASDAQ100','DGS2','DGS10','DGS30','DCOILBRENTEU',
        'CPIAUCSL','CPILFESL','CPIAUCNS','CPILFENS']

def get(url,**kwargs):
    for attempt in range(3):
        try:
            response=requests.get(url,timeout=(5,30),**kwargs)
            response.raise_for_status();return response
        except requests.RequestException:
            if attempt==2:raise
            time.sleep(attempt+1)

def save(cache,name,source,rows,response=None):
    data=dict(series=name,source=source,retrieved_at=datetime.now(timezone.utc).isoformat(),rows=rows)
    if response is not None:data.update(url=response.url,sha256=hashlib.sha256(response.content).hexdigest())
    (cache/(name+'.json')).write_text(json.dumps(data))
    print(name,len(rows),flush=True)

def fetch(a):
    a.cache.mkdir(parents=True,exist_ok=True)
    def fred(series):
        if (a.cache/(series+'.json')).exists() and not a.refresh:return
        r=get('https://fred.stlouisfed.org/graph/fredgraph.csv',params={'id':series,'cosd':a.start,'coed':a.end})
        rows=[dict(date=x['observation_date'],value=float(x[series])) for x in csv.DictReader(io.StringIO(r.text)) if x.get(series) not in ('','.',None)]
        if not rows:raise ValueError('Empty FRED '+series)
        save(a.cache,series,'FRED',rows,r)
    with cf.ThreadPoolExecutor(max_workers=4) as pool:list(pool.map(fred,SERIES))
    if a.phoenixa_url:
        for name,sid in [('SPX',a.spx_id),('DXY',a.dxy_id)]:
            if sid is None:raise ValueError('Resolve and pass the global-index security id for '+name)
            if (a.cache/(name+'.json')).exists() and not a.refresh:continue
            rows=[];offset=0
            while True:
                r=get(a.phoenixa_url.rstrip('/')+'/api/v2/bars/index/global/',params=dict(security_id=sid,period='daily',adjust='nf',start_date='2010-01-01',end_date=a.end,limit=5000,offset=offset,fields='trade_date,close'))
                body=r.json();items=body['data']
                if isinstance(items,dict):items=items['bars']
                if not items:break
                rows.extend(dict(date=x['trade_date'][:10],value=float(x['close'])) for x in items)
                if len(items)<5000:break
                offset+=len(items)
            if not rows:raise ValueError('Empty internal '+name)
            save(a.cache,name,'PhoenixA existing global-index bars',sorted(rows,key=lambda x:x['date']),r)
    if a.with_cpi:
        # Public client headers are obtained from the already installed adapter.
        # No browser session, user credential or private account is reused.
        import ast,inspect
        from akshare.economic import macro_usa
        tree=ast.parse(inspect.getsource(macro_usa.__macro_usa_base_func))
        headers=next(ast.literal_eval(n.value) for n in ast.walk(tree) if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='headers' for t in n.targets))
        for name,attr in [('CPI_RELEASE',9),('CORE_CPI_RELEASE',6)]:
            dest=name+'_HISTORY'
            if (a.cache/(dest+'.json')).exists() and not a.refresh:continue
            rows=[];max_date='';seen=set()
            for page in range(13):
                r=get('https://datacenter-api.jin10.com/reports/list_v2',params=dict(category='ec',attr_id=attr,max_date=max_date),headers=headers)
                body=r.json();values=body['data']['values']
                fresh=[x for x in values if x[0] not in seen]
                if not fresh:break
                seen.update(x[0] for x in fresh);rows.extend(dict(date=x[0],actual=x[1],forecast=x[2],previous=x[3]) for x in fresh)
                if min(x[0] for x in values)<'2010-01-01':break
                max_date=(date.fromisoformat(min(x[0] for x in values))-timedelta(days=1)).isoformat()
                time.sleep(.3)
            save(a.cache,dest,'jin10 public reports/list_v2 retrospective release history',sorted(rows,key=lambda x:x['date']),r)

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--cache',type=Path,required=True)
    p.add_argument('--start',default='1990-01-01');p.add_argument('--end',default=date.today().isoformat())
    p.add_argument('--phoenixa-url');p.add_argument('--spx-id',type=int);p.add_argument('--dxy-id',type=int)
    p.add_argument('--with-cpi',action='store_true');p.add_argument('--refresh',action='store_true')
    fetch(p.parse_args())
if __name__=='__main__':main()
