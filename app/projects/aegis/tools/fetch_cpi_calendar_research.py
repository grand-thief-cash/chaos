#!/usr/bin/env python3
"""Explicit small Baidu calendar captures using ordinary requests only."""
import argparse
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import requests


def fetch(dates,output):
    output.mkdir(parents=True,exist_ok=False);manifest={};denied=False
    for date in dates:
        records=[];pages=[];page=0;expected=None;seen_pages=set();last_has_more=False;failed=False
        if denied:
            manifest[date]={'error':'Remaining requests stopped after publisher access/rate rejection'};continue
        while True:
            params={'start_date':date,'end_date':date,'pn':str(page),'rn':'100','cate':'economic_data','finClientType':'pc'}
            record={'page':page,'params':params,'started_at':datetime.now(timezone.utc).isoformat()}
            try:
                r=requests.get('https://finance.pae.baidu.com/sapi/v1/financecalendar',params=params,timeout=(10,25))
                record.update(status=r.status_code,received_at=datetime.now(timezone.utc).isoformat(),
                    bytes=len(r.content),sha256=hashlib.sha256(r.content).hexdigest())
                (output/(date+'_'+str(page)+'.raw')).write_bytes(r.content)
                if r.status_code in [401,403,429]:
                    record['retry_after']=r.headers.get('retry-after');denied=True
                r.raise_for_status();payload=r.json()
                if payload.get('ResultCode')!=0:raise ValueError('Calendar body status is not successful')
                days=(payload.get('Result') or {}).get('calendarInfo',[])
                day=next((x for x in days if x.get('date')==date),{})
                part=day.get('list',[])
                page_hash=hashlib.sha256(json.dumps(part,sort_keys=True).encode()).hexdigest()
                if page_hash in seen_pages and part:raise ValueError('Repeated page with no data progress')
                seen_pages.add(page_hash);records.extend(part)
                expected=int(day.get('total') or len(part));record.update(rows=len(part),expected=expected)
                last_has_more=str(day.get('hasMore','')).lower() in ['1','true','yes']
                record['has_more']=last_has_more
                pages.append(record)
                if (not last_has_more and len(records)>=expected) or not part:break
                page+=1
            except Exception as e:
                record['error']=type(e).__name__+': '+str(e);pages.append(record);failed=True;break
        manifest[date]={'pages':pages,'rows':len(records),'expected':expected,
            'complete':not failed and not last_has_more and expected is not None and len(records)>=expected,
            'cpi_rows':[x for x in records if x.get('region')=='美国' and 'CPI' in x.get('title','')]}
        print(date,json.dumps({'rows':len(records),'expected':expected,'pages':len(pages),'cpi_titles':
            [x['title'] for x in manifest[date]['cpi_rows']]},ensure_ascii=False),flush=True)
    (output/'manifest.json').write_text(json.dumps(manifest,indent=2,ensure_ascii=False))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--dates',nargs='+',required=True);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();fetch(a.dates,a.output)
