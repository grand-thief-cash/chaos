"""US risk source facts, with explicit instrument/clock/baseline identities."""
from datetime import date, datetime, timedelta, timezone
import csv
import io
import math
import re
from zoneinfo import ZoneInfo

import requests
from artemis.services.cpi_release_sources import CaptureState, fetch, timestamp, utc_now
from artemis.services.macro_sources import BRENT_URL, YIELD_URL

NY=ZoneInfo('America/New_York')
TENCENT_URL='https://qt.gtimg.cn/q=usSPY,usQQQ,usSOXX,usINX,usNDX'
CATALOG={'usINX':('SPX','.INX'),'usNDX':('NDX','.NDX'),
         'usSPY':('SPY','SPY.AM'),'usQQQ':('QQQ','QQQ.OQ'),'usSOXX':('SOXX','SOXX.OQ')}
CURVE={'US2Y':'EMG00001306','US10Y':'EMG00001310','US30Y':'EMG00001312'}
FRED={'SPX':'SP500','NDX':'NASDAQ100','SOX':'NASDAQSOX','US2Y':'DGS2','US10Y':'DGS10','US30Y':'DGS30'}


def finite(value, positive=False):
    value=float(value)
    if not math.isfinite(value) or (positive and value<=0):
        raise ValueError('invalid finite source value')
    return value


def record(metric,source,identity,frequency,day,captured,value,unit,*,source_at=None,
           baseline=None,baseline_kind='',baseline_date=None,title='',raw=None,metadata=None):
    return dict(metric=metric,source=source,provider_identity=identity,frequency=frequency,
                observation_date=day,source_at=timestamp(source_at).isoformat() if source_at else None,
                first_seen_at=timestamp(captured).isoformat(),value=finite(value),unit=unit,
                baseline_value=baseline,baseline_kind=baseline_kind,baseline_date=baseline_date,
                source_title=title,raw_payload={'source_row':raw or {},**(metadata or {})})


def tencent_rows(text,captured,metadata=None):
    rows,errors=[],{}
    for code,body in re.findall(r'v_([A-Za-z0-9_.]+)="([^"]*)";',text):
        if code not in CATALOG:continue
        metric,identity=CATALOG[code];fields=body.split('~')
        try:
            if len(fields)<36 or fields[2]!=identity:raise ValueError('Tencent quote identity changed')
            value=finite(fields[3],True)
            baseline=finite(fields[4]) if fields[4] else None
            if baseline is not None and baseline<=0:baseline=None
            raw_time=fields[30]
            source_at=(datetime.strptime(raw_time,'%Y%m%d%H%M%S') if re.fullmatch(r'\d{14}',raw_time)
                       else datetime.fromisoformat(raw_time))
            if source_at.tzinfo is not None:raise ValueError('Tencent source clock format changed')
            source_at=source_at.replace(tzinfo=NY)
            rows.append(record(metric,'tencent',identity,'quote',source_at.date().isoformat(),captured,value,
                               'usd_per_share' if metric in ('SPY','QQQ','SOXX') else 'index_points',
                               source_at=source_at,baseline=baseline,baseline_kind='previous_close' if baseline is not None else '',
                               title=fields[1],raw={'code':code,'fields':fields},metadata=metadata))
        except (ValueError,IndexError) as error:errors[metric]=str(error)
    for code,(metric,_) in CATALOG.items():
        if not any(r['metric']==metric for r in rows):errors.setdefault(metric,'missing Tencent quote')
    return rows,errors


def brent_rows(payload,captured,metadata=None):
    row=next(r for r in payload.get('list',[]) if r.get('dm')=='B00Y')
    if str(row.get('sc'))!='112' or '布伦特' not in row.get('name',''):raise ValueError('wrong Brent continuous future')
    at=datetime.fromtimestamp(int(row['utime']),timezone.utc)
    prior=finite(row['zjsj'],True) if row.get('zjsj') not in (None,'','-') and float(row['zjsj'])>0 else None
    return [record('BRENT','eastmoney','112.B00Y','quote',at.astimezone(NY).date().isoformat(),captured,finite(row['p'],True),
                   'usd_per_barrel',source_at=at,baseline=prior,baseline_kind='previous_settlement' if prior is not None else '',
                   title=row['name'],raw=row,metadata=metadata)]


def curve_rows(payload,captured,metadata=None):
    values=(payload.get('result') or {}).get('data') or []
    if not values:raise ValueError('empty US Treasury curve')
    rows,errors,prior=[],{},{}
    for source in sorted(values,key=lambda r:r['SOLAR_DATE']):
        day=source['SOLAR_DATE'][:10]
        for metric,field in CURVE.items():
            if source.get(field) is None:continue
            try:
                value=finite(source[field]);before=prior.get(metric)
                rows.append(record(metric,'eastmoney',field,'daily',day,captured,value,'percent',
                                   baseline=before[1] if before else None,
                                   baseline_kind='previous_source_observation' if before else '',
                                   baseline_date=before[0] if before else None,
                                   title='美国'+metric[2:-1]+'年国债收益率',raw=source,metadata=metadata))
                prior[metric]=(day,value)
            except ValueError as error:errors[metric]=str(error)
    for metric in CURVE:
        if metric not in prior:errors.setdefault(metric,'missing yield tenor')
    return rows,errors


def daily_csv(text,captured,*,metric,series=None,cboe=False,metadata=None):
    if not cboe and FRED.get(metric)!=series:raise ValueError('wrong FRED instrument')
    if cboe and metric!='VIX':raise ValueError('Cboe adapter only reads published daily VIX history')
    points=[]
    for source in csv.DictReader(io.StringIO(text)):
        raw=source.get('CLOSE' if cboe else series)
        if raw in (None,'','.'):continue
        day=(datetime.strptime(source['DATE'],'%m/%d/%Y').date().isoformat() if cboe else source['observation_date'])
        value=finite(raw,positive=not metric.startswith('US') and metric!='VIX')
        if metric=='VIX' and value<0:raise ValueError('negative VIX')
        points.append((day,value,source))
    rows=[];prior=None
    for day,value,raw in sorted(points):
        rows.append(record(metric,'cboe' if cboe else 'fred','VIX' if cboe else series,'daily',day,captured,value,
                           'percent' if metric.startswith('US') else 'index_points',baseline=prior[1] if prior else None,
                           baseline_kind='previous_source_observation' if prior else '',baseline_date=prior[0] if prior else None,
                           title=metric,raw=raw,metadata=metadata))
        prior=(day,value)
    if not rows:raise ValueError('empty daily source')
    return rows


def collect(scope='quotes',*,state=None,get=requests.get,clock=utc_now,start_date=None):
    if scope not in ('quotes','daily','history','recent','rate_quotes'):raise ValueError('US risk scope must be quotes, daily, history, recent or rate_quotes')
    today=timestamp(clock()).date()
    start=(date.fromisoformat(start_date) if isinstance(start_date,str) else start_date) if start_date else (today-timedelta(days=550) if scope=='recent' else date(2010,1,1))
    if not isinstance(start,date) or start>today:raise ValueError('Invalid daily history start date')
    def history_rows(body,captured,meta,metric,series=None,cboe=False):
        values=daily_csv(body,captured,metric=metric,series=series,cboe=cboe,metadata=meta)
        return [row for row in values if start.isoformat()<=row['observation_date']<=today.isoformat()] if scope=='recent' else values
    state=state if state is not None else CaptureState()
    rows,errors=[],{}
    def source(name,publisher,url,parser,ttl=15,decode=None):
        try:
            item=fetch(publisher,url,None,state,get,clock,ttl,decode=decode)
            result=parser(item['payload'],item['captured_at'],item['metadata'])
            if isinstance(result,tuple):
                part,detail=result;errors.update({name+':'+k:v for k,v in detail.items()});rows.extend(part)
            else:rows.extend(result)
        except Exception as error:errors[name]=type(error).__name__+': '+str(error)
    if scope=='rate_quotes':
        # Cache only short retries; a five-minute TTL can skip the next poll.
        from artemis.services.ft_rates import FT_SYMBOLS, FT_URL, ft_rate_rows
        for symbol in FT_SYMBOLS:
            source('ft:'+symbol,'ft',FT_URL+symbol,
                lambda body,captured,meta,s=symbol:ft_rate_rows(body,captured,s,meta),60,
                decode=lambda response:response.content.decode('utf-8'))
    elif scope=='quotes':
        source('tencent','tencent',TENCENT_URL,tencent_rows,decode=lambda r:r.content.decode('gb18030'))
        source('brent','eastmoney',BRENT_URL,brent_rows)
        from artemis.services.cfi_dollar import CFI_URL,cfi_dollar_rows
        source('cfi:DXY','cfi',CFI_URL,cfi_dollar_rows,15,decode=lambda r:r.content.decode('utf-8'))
    elif scope=='daily':
        source('treasury_curve','eastmoney',YIELD_URL,curve_rows,3600)
    else:
        for metric,series in FRED.items():
            source(metric,'fred','https://fred.stlouisfed.org/graph/fredgraph.csv?id='+series+'&cosd='+(start-timedelta(days=7) if scope=='recent' else start).isoformat(),
                   lambda body,captured,meta,m=metric,s=series:history_rows(body,captured,meta,m,s),3600 if scope=='recent' else 21600,
                   decode=lambda r:r.content.decode('utf-8-sig'))
        source('VIX','cboe','https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv',
               lambda body,captured,meta:history_rows(body,captured,meta,'VIX',cboe=True),3600 if scope=='recent' else 21600,
               decode=lambda r:r.content.decode('utf-8-sig'))
    return rows,{'source_errors':errors,'capture_count':len(rows),'cache_errors':state.cache_errors}
