"""Public CFI dollar-index quote with its displayed clock and own baseline."""
from datetime import datetime,timedelta
from decimal import Decimal,InvalidOperation
import re
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup,Comment

from artemis.services.cpi_release_sources import timestamp
from artemis.services.us_risk_sources import finite,record

CFI_URL='https://quote.cfi.cn/quote.aspx?client=pc&lm=outline&stockid=14007'
CFI_IDENTITY='14007:UDI'


def cfi_dollar_rows(body,captured,metadata=None):
    soup=BeautifulSoup(body,'html.parser')
    tables=soup.select('#quotetab')
    if len(tables)!=1:raise ValueError('CFI dollar quote table missing or ambiguous')
    table=tables[0]
    name=table.select_one('.ind_code')
    if not name or name.get_text('',strip=True).lower()!='美元指数(udi)':
        raise ValueError('CFI quote is not dollar index UDI')
    value_node,change_node=table.select_one('.ind_pclose'),table.select_one('.ind_zd')
    if value_node is None:raise ValueError('CFI quote value missing')
    value_text=value_node.get_text('',strip=True).replace(',','').replace('−','-')
    change_text=change_node.get_text('',strip=True).replace(',','').replace('−','-') if change_node else None
    value=finite(value_text,True)
    # CFI publishes price and point change; their difference recovers its own
    # reference close. Do not import another source's different session close.
    percents=re.findall(r'\(([+−-]?\d+(?:\.\d+)?)%\)',table.get_text('',strip=True))
    baseline=None;baseline_issue=None
    try:
        if change_text is None or len(percents)!=1:raise ValueError('CFI dollar change incomplete')
        finite(change_text)
        baseline=Decimal(value_text)-Decimal(change_text)
        if baseline<=0:raise ValueError('CFI dollar reference close is not positive')
        published=Decimal(percents[0].replace('−','-'))
        rounding=Decimal(1).scaleb(published.as_tuple().exponent)/2
        calculated=(Decimal(value_text)/baseline-1)*100
        if abs(calculated-published)>rounding+Decimal('1e-10'):
            raise ValueError('CFI point and percentage changes disagree')
    except (ValueError,InvalidOperation) as error:
        baseline=None;baseline_issue=str(error)
    stamps=[re.fullmatch(r'ptime=(\d{14})',str(n).strip()) for n in table.find_all(string=lambda x:isinstance(x,Comment))]
    stamps=[m[1] for m in stamps if m]
    visible=re.findall(r'\b\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\b',table.get_text(' ',strip=True))
    if len(stamps)>1 or len(visible)!=1:raise ValueError('CFI source clock missing or ambiguous')
    local=datetime.strptime(visible[0],'%Y-%m-%d %H:%M:%S')
    if stamps and local.strftime('%Y%m%d%H%M%S')!=stamps[0]:raise ValueError('CFI source clocks disagree')
    # The Beijing display was independently matched to the same point's
    # Eastmoney Unix timestamp. Keep the source clock distinct from receipt.
    at=local.replace(tzinfo=ZoneInfo('Asia/Shanghai'))
    if timestamp(at)>timestamp(captured)+timedelta(minutes=5):raise ValueError('CFI source clock is in the future')
    return [record('DXY','cfi',CFI_IDENTITY,'quote',at.astimezone(ZoneInfo('America/New_York')).date().isoformat(),
                   captured,value,'index_points',source_at=at,baseline=float(baseline) if baseline is not None else None,baseline_kind='previous_close' if baseline is not None else '',
                   title='中财网美元指数(UDI)',
                   raw={'stockid':'14007','symbol':'UDI','price_text':value_text,'point_change_text':change_text,
                        'percent_change_text':percents[0] if len(percents)==1 else None,'display_time':visible[0],'ptime':stamps[0] if stamps else None,
                        'source_timezone':'Asia/Shanghai','reference_close_formula':'price - published_point_change',
                        'reference_close':str(baseline) if baseline is not None else None,'baseline_issue':baseline_issue},metadata=metadata)]
