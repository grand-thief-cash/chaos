from datetime import date,datetime,timezone
import json
import requests
from artemis.services.us_risk_sources import tencent_rows,curve_rows,brent_rows,daily_csv
from artemis.services.cpi_release_sources import CaptureState,fetch

NOW=datetime(2026,10,18,6,0,tzinfo=timezone.utc)


def quote(code,identity,value,previous):
    fields=['']*40
    fields[1]='source name';fields[2]=identity;fields[3]=str(value);fields[4]=str(previous)
    fields[30]='2026-10-16 16:00:00'
    return 'v_'+code+'="'+'~'.join(fields)+'";'


def test_stocks_keep_identity_unit_source_clock_and_partial_success():
    rows,errors=tencent_rows(quote('usINX','.INX',7659.44,7744.05)+quote('usSOXX','SOXX.OQ',493.39,514.71)+quote('usNDX','.SOX',29000,29100),NOW)
    assert {r['metric'] for r in rows}=={'SPX','SOXX'} and 'NDX' in errors
    assert rows[0]['source_at']=='2026-10-16T20:00:00+00:00'
    assert rows[0]['unit']=='index_points' and rows[1]['unit']=='usd_per_share'
    assert all('received_at' not in r for r in rows)


def test_missing_previous_close_keeps_actual_stock_price():
    rows,_=tencent_rows(quote('usINX','.INX',7659.44,0),NOW)
    assert rows[0]['value']==7659.44 and rows[0]['baseline_value'] is None


def test_three_tenors_and_signed_zero_values_have_date_precision_and_same_source_baselines():
    rows,errors=curve_rows({'result':{'data':[
        {'SOLAR_DATE':'2026-10-16 00:00:00','EMG00001306':0,'EMG00001310':5.09,'EMG00001312':5.43},
        {'SOLAR_DATE':'2026-10-15 00:00:00','EMG00001306':-.1,'EMG00001310':5.1,'EMG00001312':5.43}]}},NOW)
    assert len(rows)==6 and not errors
    row=next(r for r in rows if r['metric']=='US2Y' and r['observation_date']=='2026-10-16')
    assert row['value']==0 and row['baseline_value']==-.1 and row['baseline_date']=='2026-10-15'
    assert all(r['source_at'] is None for r in rows)


def test_brent_is_b00y_and_baseline_is_settlement():
    row=brent_rows({'list':[{'dm':'B00Y','sc':112,'name':'布伦特原油当月连续','p':109.95,'zjsj':105.92,'utime':1792188000}]},NOW)[0]
    assert row['provider_identity']=='112.B00Y' and row['baseline_kind']=='previous_settlement'
    assert row['baseline_value']==105.92


def test_daily_holes_remain_holes_and_cboe_is_daily_csv_only():
    fred=daily_csv('observation_date,DGS2\n2026-10-14,.\n2026-10-15,-0.1\n2026-10-16,0\n',NOW,metric='US2Y',series='DGS2')
    assert len(fred)==2 and fred[1]['baseline_date']=='2026-10-15'
    vix=daily_csv('DATE,OPEN,HIGH,LOW,CLOSE\n10/16/2026,20,21,19,20.16\n',NOW,metric='VIX',cboe=True)
    assert vix[0]['frequency']=='daily' and vix[0]['source']=='cboe' and vix[0]['source_at'] is None


def test_transient_failure_does_not_pause_another_endpoint_of_same_publisher():
    state=CaptureState();calls=[]
    class Response:
        status_code=200;headers={};content=b'{"ok":true}'
        def raise_for_status(self):pass
        def json(self):return {'ok':True}
    def get(url,**kwargs):
        calls.append(url)
        if url.endswith('/broken'):raise requests.ConnectionError('temporary')
        return Response()
    try:fetch('same','https://publisher/broken',None,state,get,lambda:NOW,15)
    except requests.ConnectionError:pass
    first=fetch('same','https://publisher/working',None,state,get,lambda:NOW,15)
    assert first['payload']=={'ok':True} and len(calls)==2
    again=fetch('same','https://publisher/other',None,state,get,lambda:NOW,15)
    assert again['payload']=={'ok':True} and len(calls)==3
