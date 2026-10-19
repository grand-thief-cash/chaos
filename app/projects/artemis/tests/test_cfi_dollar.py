from datetime import datetime,timezone,timedelta
from decimal import Decimal
import pytest
import requests

from artemis.services.cfi_dollar import CFI_URL,cfi_dollar_rows
from artemis.services import us_risk_sources as sources
from artemis.services.cpi_release_sources import CaptureState

NOW=datetime(2026,10,18,21,10,tzinfo=timezone.utc)
HTML='''<title>美元指数(udi)_股票行情_中财网</title><table id="quotetab"><tr><td>
<span class="ind_code">美元指数(udi)</span><span class="ind_pclose green">101.7800</span>
<span class="ind_zd green">-0.2200</span><span>(-0.2157%)</span>
<span><!--ptime=20261017045846-->2026-10-17 04:58:46</span></td></tr></table>'''


def test_observed_source_units_clock_and_own_inferred_reference_close():
    r=cfi_dollar_rows(HTML,NOW,{'response_sha256':'evidence'})[0]
    assert (r['source'],r['provider_identity'],r['unit'])==('cfi','14007:UDI','index_points')
    assert r['value']==101.78 and r['baseline_value']==102 and r['baseline_kind']=='previous_close'
    assert r['source_at']=='2026-10-16T20:58:46+00:00' and r['observation_date']=='2026-10-16'
    assert r['first_seen_at']==NOW.isoformat() and r['raw_payload']['response_sha256']=='evidence'
    assert r['raw_payload']['source_row']['reference_close_formula']=='price - published_point_change'


@pytest.mark.parametrize('body',[HTML.replace('美元指数(udi)','欧元指数(eur)'),HTML.replace('101.7800','NaN'),
    HTML.replace('101.7800','0'),
    HTML.replace('2026-10-17 04:58:46','2026-10-17 05:58:46'),
    HTML.replace('id="quotetab"','id="other"'),HTML+HTML])
def test_wrong_identity_nonfinite_value_inconsistent_change_and_clock_are_not_silently_relabelled(body):
    with pytest.raises(ValueError):cfi_dollar_rows(body,NOW)


def test_unchanged_and_upward_values_and_winter_new_york_date():
    unchanged=HTML.replace('-0.2200','0.0000').replace('(-0.2157%)','(0.0000%)')
    row=cfi_dollar_rows(unchanged,NOW)[0]
    assert row['baseline_value']==row['value']
    upward=HTML.replace('-0.2200','0.2200').replace('(-0.2157%)','(0.2166%)')
    assert cfi_dollar_rows(upward,NOW)[0]['baseline_value']==101.56
    winter=HTML.replace('20261017045846','20261201045846').replace('2026-10-17 04:58:46','2026-12-01 04:58:46')
    row=cfi_dollar_rows(winter,datetime(2026,12,1,tzinfo=timezone.utc))[0]
    assert row['source_at']=='2026-11-30T20:58:46+00:00' and row['observation_date']=='2026-11-30'
    with pytest.raises(ValueError):cfi_dollar_rows(HTML,datetime(2026,10,15,tzinfo=timezone.utc))


@pytest.mark.parametrize('body',[HTML.replace('-0.2200','-99'),HTML.replace('(-0.2157%)','(0.2157%)'),HTML.replace('ind_zd','other'),HTML.replace('(-0.2157%)','--')])
def test_missing_or_inconsistent_change_keeps_observed_price_without_fabricated_baseline(body):
    row=cfi_dollar_rows(body,NOW)[0]
    assert row['value']==101.78 and row['baseline_value'] is None and row['baseline_kind']==''
    assert row['raw_payload']['source_row']['baseline_issue']


def test_visible_source_clock_still_works_without_redundant_comment():
    assert cfi_dollar_rows(HTML.replace('<!--ptime=20261017045846-->',''),NOW)[0]['source_at']=='2026-10-16T20:58:46+00:00'


def test_partial_cfi_failure_keeps_successful_brent_and_does_not_repeat_permission_denial():
    calls=[];state=CaptureState()
    class Response:
        headers={};content=b''
        def __init__(self,status=200):self.status_code=status
        def raise_for_status(self):
            if self.status_code!=200:raise requests.HTTPError('denied',response=self)
        def json(self):return {'list':[{'dm':'B00Y','sc':112,'name':'布伦特原油当月连续','p':109.95,'zjsj':105.92,'utime':1792188000}]}
    def get(url,**kwargs):
        calls.append(url)
        return Response(403 if url==CFI_URL else 200)
    rows,stats=sources.collect('quotes',state=state,get=get,clock=lambda:NOW)
    assert any(r['metric']=='BRENT' for r in rows) and 'cfi:DXY' in stats['source_errors']
    sources.collect('quotes',state=state,get=get,clock=lambda:NOW+timedelta(seconds=60))
    assert calls.count(CFI_URL)==1
