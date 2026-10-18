#!/usr/bin/env python3
"""Download small, explicit HistData M1 research files via its published form."""
from __future__ import annotations
import argparse
from datetime import datetime,timezone
import hashlib
import io
import json
from pathlib import Path
from urllib.parse import urljoin,urlparse
import zipfile
import requests
from bs4 import BeautifulSoup


def download_form(html,page_url):
    soup=BeautifulSoup(html,'html.parser')
    for form in soup.select('form[action]'):
        action=urljoin(page_url,form['action'])
        parsed=urlparse(action)
        if parsed.hostname=='www.histdata.com' and parsed.path=='/get.php':
            fields={tag['name']:tag.get('value','') for tag in form.select('input[name]')}
            if all(fields.get(k) for k in ['tk','date','platform','timeframe','fxpair']) and 'datemonth' in fields:
                return action,fields
    raise ValueError('No complete public download form; do not submit unrelated forms')


def fetch(cache,symbol,year,month=None):
    cache.mkdir(parents=True,exist_ok=True)
    period=f'{year}{month:02d}' if month is not None else str(year)
    key=f'{symbol}_{period}'
    target=cache/(key+'.zip');meta=cache/(key+'.metadata.json')
    if target.exists() and meta.exists():
        print(key,'cached',flush=True);return
    page=f'https://www.histdata.com/download-free-forex-historical-data/?/ascii/1-minute-bar-quotes/{symbol.lower()}/{year}'
    if month is not None:page+=f'/{month}'
    with requests.Session() as session:
        p=session.get(page,timeout=(10,30));p.raise_for_status()
        action,fields=download_form(p.text,p.url)
        with session.post(action,data=fields,headers={'Referer':p.url},timeout=(10,30),stream=True) as r:
            r.raise_for_status();chunks=[];size=0
            for chunk in r.iter_content(65536):
                size+=len(chunk)
                if size>10000000:raise ValueError('Unexpectedly large POC file')
                chunks.append(chunk)
            raw=b''.join(chunks)
            z=zipfile.ZipFile(io.BytesIO(raw));members=z.namelist()
            if not any(name.lower().endswith('.csv') for name in members):
                raise ValueError('Download is not a market CSV archive')
            if not any(symbol in name and period in name for name in members):
                raise ValueError('Downloaded instrument or period does not match request')
            target.write_bytes(raw)
            result={'symbol':symbol,'year':year,'month':month,'page_url':p.url,'download_url':r.url,
                    'received_at':datetime.now(timezone.utc).isoformat(),'sha256':hashlib.sha256(raw).hexdigest(),
                    'bytes':len(raw),'members':members,'source':'HistData M1 bid OHLC research feed',
                    'source_timestamp_claim':'FAQ says fixed EST UTC-05 without DST; downloaded index files require independent clock audit before event matching',
                    'identity':'Provider index/commodity feed; not silently spliced into official cash-index or exchange-futures history'}
            meta.write_text(json.dumps(result,indent=2))
            print(json.dumps(result),flush=True)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--cache',type=Path,required=True)
    parser.add_argument('--symbols',nargs='+',choices=['SPXUSD','NSXUSD','BCOUSD','UDXUSD'],required=True)
    parser.add_argument('--periods',nargs='+',required=True,help='Explicit YYYY-MM files, or YYYY for the public annual download')
    args=parser.parse_args()
    for period in args.periods:
        parts=list(map(int,period.split('-')));year=parts[0];mo=parts[1] if len(parts)==2 else None
        for symbol in args.symbols:
            fetch(args.cache,symbol,year,mo)


if __name__=='__main__':main()
