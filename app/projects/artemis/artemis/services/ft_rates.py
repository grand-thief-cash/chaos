"""Public delayed FT benchmark-yield facts, not constant-maturity daily data."""
from datetime import datetime
import re
from zoneinfo import ZoneInfo
from bs4 import BeautifulSoup
from artemis.services.us_risk_sources import record,finite

FT_SYMBOLS={'US2YT':'US2Y','US10YT':'US10Y'}
FT_URL='https://markets.ft.markitdigital.com/data/bonds/tearsheet/summary?s='

def ft_rate_rows(text,captured,symbol,metadata=None):
    if symbol not in FT_SYMBOLS:raise ValueError('Unconfirmed FT Treasury identity')
    soup=BeautifulSoup(text,'html.parser')
    header=soup.select_one('.mod-tearsheet-overview__header')
    quote=soup.select_one('.mod-tearsheet-overview__quote')
    if not header or symbol not in header.get_text(' ',strip=True).split() or not quote:
        raise ValueError('FT page is not the requested benchmark yield')
    fields={}
    for item in quote.select('li'):
        label=item.select_one('.mod-ui-data-list__label');value=item.select_one('.mod-ui-data-list__value')
        if label and value:fields[label.get_text(' ',strip=True).replace('’',"'")]=value.get_text(' ',strip=True)
    value=finite(fields['Yield'].replace(',','').replace('−','-'))
    disclaimer=quote.select_one('.mod-disclaimer')
    match=re.fullmatch(r'Data delayed at least (\d+) minutes, as of ([A-Za-z]{3} \d{1,2} \d{4} \d{2}:\d{2}) (BST|GMT)\.',disclaimer.get_text(' ',strip=True) if disclaimer else '')
    if not match:raise ValueError('FT quote has no confirmed publisher clock/delay')
    delay,clock,zone=match.groups()
    at=datetime.strptime(clock,'%b %d %Y %H:%M').replace(tzinfo=ZoneInfo('Europe/London'))
    if at.tzname()!=zone:raise ValueError('FT source timezone label conflicts with its date')
    raw_change=fields.get("Today's Change")
    change=None
    if raw_change and raw_change not in ('—','--','-'):
        change=finite(raw_change.split('/')[0].strip().replace('−','-').replace(',',''))
    row=record(FT_SYMBOLS[symbol],'ft',symbol,'quote',at.astimezone(ZoneInfo('America/New_York')).date().isoformat(),captured,value,'percent',source_at=at,
        title=header.get_text(' ',strip=True),raw={'symbol':symbol,'yield_text':fields['Yield'],'day_change_text':raw_change,'as_of_text':clock+' '+zone},
        metadata={**(metadata or {}),'declared_delay_minutes':int(delay),'source_time_precision':'minute','benchmark_kind':'publisher_benchmark_yield'})
    row['published_day_change_pp']=change
    return [row]
