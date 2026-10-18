from datetime import datetime, timezone
import pytest
from artemis.services.ft_rates import ft_rate_rows
from artemis.services.us_risk_sources import collect
from artemis.services.cpi_release_sources import CaptureState

NOW=datetime(2026,10,18,12,tzinfo=timezone.utc)

def page(symbol='US10YT',value='5.08',change='-0.017 / -0.33%',clock='Oct 16 2026 22:05 BST'):
    return f"""<div class="mod-tearsheet-overview__header">US Treasury {symbol}</div>
    <div class="mod-tearsheet-overview__quote"><ul>
    <li><span class="mod-ui-data-list__label">Yield</span><span class="mod-ui-data-list__value">{value}</span></li>
    <li><span class="mod-ui-data-list__label">Today's Change</span><span class="mod-ui-data-list__value">{change}</span></li></ul>
    <div class="mod-disclaimer">Data delayed at least 20 minutes, as of {clock}.</div></div>"""

@pytest.mark.parametrize('symbol,metric',[('US2YT','US2Y'),('US10YT','US10Y')])
def test_benchmark_identity_source_clock_and_published_pp_are_preserved(symbol,metric):
    row=ft_rate_rows(page(symbol),NOW,symbol)[0]
    assert row['metric']==metric and row['source']=='ft' and row['unit']=='percent'
    assert row['value']==5.08 and row['published_day_change_pp']==-.017
    assert row['baseline_value'] is None and row['baseline_kind']==''
    assert row['source_at']=='2026-10-16T21:05:00+00:00'
    assert row['observation_date']=='2026-10-16'
    assert row['raw_payload']['declared_delay_minutes']==20
    assert row['raw_payload']['source_time_precision']=='minute'

@pytest.mark.parametrize('value,change,expected',[('0','0 / 0%',0),('-0.10','−0.021 / -0.45%',-.021),('5.08','—',None)])
def test_zero_negative_yield_and_absent_change_keep_usable_quotes(value,change,expected):
    row=ft_rate_rows(page(value=value,change=change),NOW,'US10YT')[0]
    assert row['value']==float(value) and row['published_day_change_pp']==expected

def test_winter_clock_is_gmt_and_wrong_benchmark_or_clock_is_rejected():
    assert ft_rate_rows(page(clock='Jan 16 2026 22:05 GMT'),NOW,'US10YT')[0]['source_at']=='2026-01-16T22:05:00+00:00'
    for text,symbol in [(page(),'US30YT'),(page('US2YT'),'US10YT'),('<html>Search results</html>','US10YT'),(page(clock='Oct 16 2026 22:05 GMT'),'US10YT')]:
        with pytest.raises(ValueError):ft_rate_rows(text,NOW,symbol)

def test_one_failed_tenor_does_not_hide_another_quote():
    calls=[]
    class Response:
        status_code=200;headers={}
        content=page().encode()
        def raise_for_status(self):pass
    def get(url,**kwargs):
        calls.append(url)
        if url.endswith('US2YT'):raise ValueError('temporary failure')
        return Response()
    rows,detail=collect('rate_quotes',state=CaptureState(),get=get,clock=lambda:NOW)
    assert [r['metric'] for r in rows]==['US10Y'] and len(calls)==2
    assert 'ft:US2YT' in detail['source_errors']


def test_schedule_jitter_does_not_turn_five_minute_checks_into_ten_minute_fetches():
    from datetime import timedelta
    clock=[NOW];calls=[];state=CaptureState()
    class Response:
        status_code=200;headers={}
        def __init__(self,symbol):self.content=page(symbol).encode()
        def raise_for_status(self):pass
    def get(url,**kwargs):
        calls.append(url);return Response(url.rsplit('=',1)[1])
    first,_=collect('rate_quotes',state=state,get=get,clock=lambda:clock[0])
    clock[0]=NOW+timedelta(seconds=10)
    retry,_=collect('rate_quotes',state=state,get=get,clock=lambda:clock[0])
    assert len(calls)==2 and retry[0]['first_seen_at']==first[0]['first_seen_at']
    # A first run delayed45s followed by an on-time run has a255s interval.
    clock[0]=NOW+timedelta(seconds=255)
    next_rows,_=collect('rate_quotes',state=state,get=get,clock=lambda:clock[0])
    assert len(calls)==4
    assert all(r['first_seen_at']==clock[0].isoformat() for r in next_rows)
