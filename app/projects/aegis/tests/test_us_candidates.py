from copy import deepcopy
import pytest

from aegis.domain.us_candidates import observations, track
from aegis.domain.us_opportunity import opportunities


def data():
    day = '2026-12-18'
    row = dict(symbol='XLK', medium='UP', count=100, status='VERIFIED_ACTIONS', daily_pct=1,
               breakout=dict(events=[dict(price_date=day)]))
    etf = dict(mode='OBSERVED', session=day, status='AVAILABLE', sec50=8, leaders=['XLK'],
               evidence=dict(XLK="id"), rows=[row, dict(row,symbol='RSP',rs20=-1.9)])
    view = dict(medium='UP', evidence=dict(sec50=8), turns=dict(B=None,T=None), market='UP')
    cycle = dict(latest=view, stale=False, history=[view])
    return day, etf, cycle


def test_price_and_etf_do_not_substitute_for_constituents():
    day, etf, cycle = data()
    channel = opportunities(cycle, dict(etf=etf,hy={}), [], None, day)[0]
    assert next(r for r in channel['decisions'] if r['strategy']=='TREND')['state']=='UNKNOWN'
    assert all(r['etf'] for r in channel['layers'] if r['strategy'] in ('SECTOR','BREAKOUT','TREND'))
    etf['rows'][1]['rs20'] = -2
    assert not opportunities(cycle, dict(etf=etf,hy={}), [], None, day)[0]['layers'][0]['etf']
    cycle['stale'] = True
    channel = opportunities(cycle, dict(etf=etf), [], None, day)[0]
    assert not channel['decisions'] and channel['layers'][0]['price'] is None
    assert channel['layers'][0]['etf'] is None
    assert next(r for r in channel['layers'] if r['strategy']=='SECTOR')['etf']


def test_restricted_event_retains_own_returns_and_unmatured_windows():
    day, etf, cycle = data()
    targets = opportunities(cycle, dict(etf=etf,hy={}), [], None, day)
    targets[0]['decisions'] = [dict(state='MET',strategy='TREND',fresh='RESTRICTED',
                                   risk=['CREDIT_FROZEN'],account=[])]
    report = dict(session=day, context=dict(etf=etf), opportunities=targets)
    returns, states = observations(report)
    rows = [dict(session=str(i), rules='r1', snapshot='ref', returns=dict(returns),
                 candidates=deepcopy(states)) for i in range(6)]
    event = next(e for e in track(rows,0) if e['layer']=='C')
    assert event['blockers']==['CREDIT_FROZEN'] and event['change']=='INITIALIZED'
    assert event['windows']['5']['return_pct']==pytest.approx(100*(1.01**5-1))
    assert event['windows']['20']['status']=='PENDING'
    assert not track(rows,1)
    rows[3]['returns']={}
    assert track(rows,0)[0]['windows']['5']['status']=='INSUFFICIENT'
    rows[3]['rules']='new'
    assert track(rows,3)[0]['change']=='INITIALIZED'
    etf['mode']='PREVIEW_ONLY'
    assert observations(report)==({}, {})
