#!/usr/bin/env python3
"""GET-only official market history extensions; no business database writes."""
import argparse
import concurrent.futures as cf
import csv
import io
import hashlib
import json
import shutil
from datetime import datetime,timezone
from pathlib import Path
from fetch_us_macro_history import get,save

def run(cache,base_cache,start,end,with_vxn=False,with_mechanisms=False,with_cpi_archive=False):
    cache.mkdir(parents=True,exist_ok=True)
    for old in base_cache.glob('*.json'):
        if not (cache/old.name).exists():shutil.copyfile(old,cache/old.name)
    def fetch(code):
        if (cache/(code+'.json')).exists():return
        if code in ['VIX','VXN']:
            r=get(f'https://cdn.cboe.com/api/global/us_indices/daily_prices/{code}_History.csv')
            rows=[{'date':datetime.strptime(x['DATE'],'%m/%d/%Y').date().isoformat(),'value':float(x['CLOSE'])} for x in csv.DictReader(io.StringIO(r.text))]
            rows=[x for x in rows if start<=x['date']<=end]
            source='Cboe official daily close'
        else:
            r=get('https://fred.stlouisfed.org/graph/fredgraph.csv',params={'id':code,'cosd':start,'coed':end})
            rows=[{'date':x['observation_date'],'value':float(x[code])} for x in csv.DictReader(io.StringIO(r.text)) if x.get(code) not in ('','.',None)]
            source='FRED / original publisher'
        if not rows:raise ValueError('empty '+code)
        save(cache,code,source,rows,r)
    codes=['VIX','NASDAQSOX','BAMLH0A0HYM2','DTB3']+(['VXN'] if with_vxn else [])
    if with_mechanisms:codes+=['BAA10Y','DFII10','T10YIE']
    with cf.ThreadPoolExecutor(max_workers=3) as pool:list(pool.map(fetch,codes))
    if with_cpi_archive:
        target=cache/'nowcast_month.json'
        if not target.exists():
            url='https://www.clevelandfed.org/-/media/files/webcharts/inflationnowcasting/nowcast_month.json?sc_lang=en'
            r=get(url)
            obj=r.json()
            if not isinstance(obj,list) or not obj or any('chart' not in x or 'dataset' not in x for x in obj):
                raise ValueError('Invalid Cleveland Fed monthly chart archive')
            target.write_bytes(r.content)
            (cache/'nowcast_month.metadata.json').write_text(json.dumps({
                'source_url':url,'resolved_url':r.url,'received_at':datetime.now(timezone.utc).isoformat(),
                'sha256':hashlib.sha256(r.content).hexdigest(),'charts':len(obj),
                'semantics':'Daily MoM model estimates and first published actuals; not survey consensus; chart is not a complete revision-vintage archive',
            },indent=2))

def main():
    p=argparse.ArgumentParser();p.add_argument('--cache',type=Path,required=True);p.add_argument('--base-cache',type=Path,required=True)
    p.add_argument('--start',default='1990-01-01');p.add_argument('--end',default='2026-10-16')
    p.add_argument('--with-vxn',action='store_true')
    p.add_argument('--with-mechanisms',action='store_true')
    p.add_argument('--with-cpi-archive',action='store_true')
    a=p.parse_args();run(a.cache,a.base_cache,a.start,a.end,a.with_vxn,a.with_mechanisms,a.with_cpi_archive)
if __name__=='__main__':main()
