import json
import sys
from pathlib import Path
import pytest
pd=pytest.importorskip('pandas');requests=pytest.importorskip('requests')
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from public_risk_market_poc import parse_tencent,parse_em,session_baselines,fetch_small,run


def quote(code='usQQQ',identity='QQQ.OQ',current=709.8,previous=728.,at='2026-10-16 16:00:02'):
    f=['']*39
    for i,v in {0:'200',1:'纳指ETF',2:identity,3:str(current),4:str(previous),6:'100',
                30:at,32:'-2.50',35:'USD',37:'71470'}.items():f[i]=v
    return 'v_'+code+'="'+'~'.join(f)+'";'


def payload():
    return {'data':{'code':'QQQ','market':105,'name':'QQQ','time':1792180800,'preClose':728.,'trends':[
        '2026-10-14 21:30,0,730,731,729,10,7300,735',
        '2026-10-15 21:30,0,728,729,727,10,7280,733',
        '2026-10-16 21:30,0,709.8,711,709,10,7100,714.7']}}


def test_quote_clock_and_units_do_not_treat_an_index_as_dollars():
    q=parse_tencent(quote('usINX','.INX',7659.44,7744.06),'received')['SPX']
    assert q['unit']=='index_points' and q['currency_raw']=='USD'
    assert q['source_at']=='2026-10-16T20:00:02+00:00'
    assert q['change_pct']==pytest.approx(-1.092708)


def test_minute_last_trade_is_close_not_the_sdk_mislabeled_auxiliary_price():
    f,meta=parse_em(payload(),'QQQ','received')
    assert f.close.iloc[-1]==709.8 and f.auxiliary_price_f58.iloc[-1]==714.7
    assert f.index[-1]==pd.Timestamp('2026-10-16T13:30:00Z')
    assert pd.isna(f.open.iloc[-1]) and f.close.notna().all()


def test_current_preclose_cannot_be_backcast_to_all_five_historical_sessions():
    f,_=parse_em(payload(),'QQQ','received');q=parse_tencent(quote(),'received')['QQQ']
    baseline=session_baselines(f,q)
    assert pd.isna(baseline.iloc[0]) and baseline.iloc[1]==730. and baseline.iloc[2]==728.


def test_wrong_instrument_response_does_not_silently_create_an_etf_history():
    data=payload();data['data']['code']='OTHER'
    with pytest.raises(ValueError):parse_em(data,'QQQ','received')


def test_missing_minute_source_preserves_good_independent_quotes(tmp_path):
    cache=tmp_path/'cache';cache.mkdir();(cache/'qq_quotes.raw').write_bytes(quote().encode('gb18030'))
    out=tmp_path/'out';run(cache,'2026-10-16',out)
    d=json.loads((out/'results.json').read_text())
    assert d['quotes']['QQQ']['value']==709.8 and 'QQQ' in d['source_errors']


def test_stale_vix_is_not_a_current_quote_or_a_global_blocker(tmp_path):
    cache=tmp_path/'cache';cache.mkdir()
    text=quote()+'\n'+quote('usVIX','.VIX',21.67,21.67,'2026-09-11 09:30:00')
    (cache/'qq_quotes.raw').write_bytes(text.encode('gb18030'))
    run(cache,'2026-10-16',tmp_path/'out');d=json.loads((tmp_path/'out/results.json').read_text())
    assert d['source_status']['QQQ']['matches_expected_session']
    assert not d['source_status']['VIX']['matches_expected_session']


class Response:
    def __init__(self,status=200):self.status_code=status;self.content=b'fixture';self.headers={'Retry-After':'60'}
    def raise_for_status(self):
        if self.status_code>=400:raise requests.HTTPError(str(self.status_code))


def test_transient_disconnect_retries_same_endpoint_without_discarding_success(monkeypatch,tmp_path):
    calls=[]
    def get(url,**kwargs):
        calls.append(url)
        if len(calls)==1:raise requests.ConnectionError('disconnect')
        return Response()
    monkeypatch.setattr(requests,'get',get);out=tmp_path/'fetch';fetch_small(out)
    manifest=json.loads((out/'manifest.json').read_text())
    assert calls[0]==calls[1] and manifest['qq_quotes']['attempts']==2
    assert 'error' not in manifest['qq_quotes'] and (out/'em_qqq.raw').exists()


def test_rate_limit_does_not_retry_or_switch_hosts(monkeypatch,tmp_path):
    calls=[]
    monkeypatch.setattr(requests,'get',lambda url,**kwargs:(calls.append(url) or Response(429)))
    fetch_small(tmp_path/'fetch');manifest=json.loads((tmp_path/'fetch/manifest.json').read_text())
    assert len(calls)==3 and all(v['attempts']==1 for v in manifest.values())
    assert manifest['qq_quotes']['retry_after']=='60'
