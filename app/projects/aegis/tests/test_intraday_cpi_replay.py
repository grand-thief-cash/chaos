"""Source identity, fixed-offset timestamps and genuinely available alert timing."""
import sys
from pathlib import Path
import zipfile
import pytest
pd=pytest.importorskip('pandas')
pytest.importorskip('numpy')
pytest.importorskip('bs4')
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from fetch_histdata_research import download_form
from experiment_intraday_cpi_replay import load_histdata,price_asof,replay,interpret_clock


def test_public_market_download_form_never_submits_donation_or_other_forms():
    fields=''.join(f'<input name="{k}" value="{v}">' for k,v in {
        'tk':'publictoken','date':'2022','datemonth':'','platform':'ASCII','timeframe':'M1','fxpair':'NSXUSD'}.items())
    html='<form action="https://www.paypal.com/cgi-bin/webscr"><input name="tk" value="x"></form>'
    html+='<form action="/get.php">'+fields+'</form>'
    action,data=download_form(html,'https://www.histdata.com/example')
    assert action=='https://www.histdata.com/get.php' and data['datemonth']==''
    with pytest.raises(ValueError):download_form('<form action="https://elsewhere/get.php">'+fields+'</form>','https://www.histdata.com/example')


def test_fixed_est_source_clock_is_not_localized_as_dst_new_york(tmp_path):
    path=tmp_path/'sample.zip'
    with zipfile.ZipFile(path,'w') as z:
        z.writestr('sample.csv','20220713 072900;100;100;100;100;0\n20221110 082900;100;100;100;100;0\n')
    data,audit=load_histdata(path)
    assert data.index[0]==pd.Timestamp('2022-07-13T12:29:00Z')
    assert data.index[1]==pd.Timestamp('2022-11-10T13:29:00Z')
    assert data.index.tz_convert('America/New_York').hour.tolist()==[8,8]
    assert audit['bad_ohlc_rows']==0


def make_path():
    release=pd.Timestamp('2022-09-13 08:30',tz='America/New_York').tz_convert('UTC')
    index=pd.date_range(release-pd.Timedelta(minutes=5),release+pd.Timedelta(minutes=90),freq='min')
    data=pd.DataFrame({'close':100.},index=index)
    data.loc[release:,'close']=99.5
    data.loc[release+pd.Timedelta(minutes=5):,'close']=98.
    return data,release


def test_reference_does_not_include_unfinished_release_minute():
    data,release=make_path()
    assert price_asof(data,release)==100.
    assert price_asof(data,release+pd.Timedelta(minutes=1))==99.5


def test_delay_cannot_capture_a_loss_before_notification_arrives():
    data,release=make_path()
    fast=replay(data,release,.3,1.,0)
    slow=replay(data,release,.3,1.,15)
    assert fast['notification_ny']=='2022-09-13 08:32:00-04:00'
    assert fast['before_deep_breach'] and fast['lead_minutes']==4.
    assert not slow['before_deep_breach'] and slow['lead_minutes']==-11.
    assert fast['remaining_min_close_return_after_notification_pct']<0
    assert slow['remaining_min_close_return_after_notification_pct']==0


def test_future_price_path_cannot_rewrite_first_notification():
    data,release=make_path();changed=data.copy()
    changed.loc[release+pd.Timedelta(minutes=40):,'close']=50.
    a=replay(data,release,.3,1.,0);b=replay(changed,release,.3,1.,0)
    assert a['notification_ny']==b['notification_ny']
    assert a['remaining_min_close_return_after_notification_pct']!=b['remaining_min_close_return_after_notification_pct']


def test_missing_pre_release_prices_are_not_forward_or_backward_filled():
    data,release=make_path();data=data.loc[release:]
    assert not replay(data,release,.3,1.)['complete']


def test_duplicate_rows_do_not_choose_the_most_convenient_market_price(tmp_path):
    path=tmp_path/'sample.zip'
    with zipfile.ZipFile(path,'w') as z:
        z.writestr('sample.csv','20220913 072800;100;100;100;100;0\n'*2+
                   '20220913 072900;100;100;100;100;0\n20220913 072900;99;99;99;99;0\n')
    data,audit=load_histdata(path)
    assert len(data)==1 and data.close.iloc[0]==100.
    assert audit['exact_duplicate_rows']==1 and audit['conflicting_minute_rows_excluded']==2


def test_european_clock_handles_us_europe_dst_mismatch_independently_of_returns():
    # Raw clock13:00 on Mar16 maps to the independently dated14:00EDT FOMC.
    raw=pd.DataFrame({'close':[100.,100.,100.]},index=pd.to_datetime([
        '2022-03-16T18:00:00Z','2022-09-13T13:30:00Z','2022-11-10T13:30:00Z']))
    fixed=interpret_clock(raw,'DOCUMENTED_FIXED_EST')
    corrected=interpret_clock(raw,'EU_DST_OFFSET')
    assert corrected.index.tz_convert('America/New_York').strftime('%H:%M').tolist()==['14:00','08:30','08:30']
    assert fixed.index[0]==corrected.index[0] and fixed.index[1]!=corrected.index[1]
