from copy import deepcopy
from aegis.application.us_risk_overview import compose_overview
from aegis.domain.macro_release import observation, append_vintages

ASOF='2026-10-18T03:00:00+00:00'


def quote(symbol='SPX', value=98., previous=100., received=ASOF):
    return {'symbol':symbol,'value':value,'previous_close':previous,'source':'tencent',
            'source_at':'2026-10-16T20:00:01+00:00','received_at':received,'unit':'usd_per_share' if symbol=='SOXX' else 'index_points'}


def macro(code,value,day='2026-10-16',source='eastmoney',identity=None,frequency='daily'):
    return {'metric':code,'value':value,'observation_date':day,'source':source,
        'provider_identity':identity or code,'frequency':frequency,'received_at':ASOF}


def view(**kwargs):
    return compose_overview(as_of=ASOF,expected_session='2026-10-16',
        release_journal=kwargs.pop('release_journal',[]),quotes=kwargs.pop('quotes',{}),
        daily_states=kwargs.pop('daily_states',[]),macro_observations=kwargs.pop('macro_observations',[]),**kwargs)


def test_missing_cpi_and_stale_dxy_do_not_hide_independent_equity_pressure():
    result=view(quotes={'SPX':quote()},macro_observations=[macro('DXY',99.051,'2026-09-03')])
    assert result['market_pressure_scope']=='BROAD_INDEX_PRESSURE'
    assert result['current_price_pressure_channels']==['SPX']
    assert len(result['macro_factors'])==6 and not result['all_six_macro_current']
    dxy=next(x for x in result['macro_factors'] if x['code']=='DXY')
    assert dxy['status']=='OLDER_OBSERVATION' and dxy['latest']['observation_date']=='2026-09-03'


def test_jobs_card_selects_latest_month_while_combined_history_retains_both():
    rows=[]
    for period,actual in [('2026-09',64),('2026-08',-105)]:
        row=observation('NFP_PAYROLL_CHANGE_SA','2026-10-02T12:30:00+00:00',ASOF,'eastmoney',actual,None,None,period)
        row['unit']='thousand_persons';rows.append(row)
    rows.append(observation('UNEMPLOYMENT_RATE_SA','2026-10-02T12:30:00+00:00',ASOF,'eastmoney',4.2,None,4.1,'2026-09'))
    jobs=view(release_journal=append_vintages([],rows))['employment']
    assert jobs['status']=='AVAILABLE' and len(jobs['history'])==3
    assert {r['metric']:r['actual'] for r in jobs['releases']}=={'NFP_PAYROLL_CHANGE_SA':64,'UNEMPLOYMENT_RATE_SA':4.2}


def test_quote_does_not_finalize_older_daily_state_or_change_recovery_counter():
    state={'asset':'NDX','session':'2026-10-15','quiet_sessions':1,'phase':'RECOVERING','received_at':ASOF}
    saved=deepcopy(state)
    result=view(quotes={'NDX':quote('NDX',97.,100.)},daily_states=[state])
    channel=result['market_channels'][1]
    assert state==saved and channel['daily_state']==state
    assert channel['quote']['source_session']=='2026-10-16'
    assert channel['daily_state']['quiet_sessions']==1


def test_soxx_etf_remains_separate_from_sox_cash_index_threshold():
    result=view(quotes={'SOXX':quote('SOXX',90.,100.)})
    channel=result['market_channels'][2]
    assert channel['quote']['symbol']=='SOXX' and not channel['quote_is_same_cash_index']
    assert channel['quote_daily_pressure'] is None


def test_rates_use_bp_and_spot_is_not_joined_to_futures_baseline():
    rows=[macro('US2Y',4.77,'2026-10-15'),macro('US2Y',4.74),
          macro('BRENT',126.55,'2026-10-14','fred','EIA_SPOT'),
          macro('BRENT',109.95,identity='B00Y',frequency='quote')]
    result=view(macro_observations=rows)
    assert next(x for x in result['macro_factors'] if x['code']=='US2Y')['change']['value']==-3.
    assert next(x for x in result['macro_factors'] if x['code']=='BRENT')['change'] is None
    rows[-1]['previous_settlement']=105.92
    changed=view(macro_observations=rows)
    assert next(x for x in changed['macro_factors'] if x['code']=='BRENT')['change']['baseline_kind']=='previous_settlement'


def test_post_release_consensus_remains_visible_but_not_certified_prior():
    row=observation('CPI_CORE_MOM_SA','2026-10-14T12:30:00+00:00',ASOF,'baidu',.3,.2,.3,'2026-09')
    result=view(release_journal=append_vintages([],[row]))
    cpi=result['macro_factors'][0]['releases'][0]
    assert cpi['published_consensus']==.2 and cpi['pre_release_consensus'] is None
    assert result['macro_factors'][0]['status']=='PARTIAL'


def test_future_receipt_and_wrong_instrument_cannot_replace_valid_channels():
    result=view(quotes={'SPX':quote(received='2026-10-19T00:00:00+00:00'),
                        'NDX':quote('SOXX'), 'SOXX':quote('SOXX')})
    assert result['market_channels'][0]['quote'] is None
    assert result['market_channels'][1]['quote'] is None
    assert result['market_channels'][2]['quote'] is not None
    assert 'quote:NDX' in result['source_errors']


def test_mixed_months_cannot_look_like_a_complete_current_cpi_release():
    rows=[]
    for metric in ['CPI_HEADLINE_MOM_SA','CPI_CORE_MOM_SA','CPI_HEADLINE_YOY_NSA','CPI_CORE_YOY_NSA']:
        older=metric=='CPI_CORE_YOY_NSA'
        rows.append(observation(metric,'2026-09-11T12:30:00+00:00' if older else '2026-10-14T12:30:00+00:00',
            ASOF,'baidu',.3,.2,.3,'2026-08' if older else '2026-09'))
    result=view(release_journal=append_vintages([],rows))
    assert len(result['macro_factors'][0]['releases'])==3
    assert result['macro_factors'][0]['status']=='PARTIAL'
    assert not result['current_macro_coverage']['CPI']


def test_due_unpublished_cpi_does_not_erase_previous_actual_release():
    rows=[]
    for metric in ['CPI_HEADLINE_MOM_SA','CPI_CORE_MOM_SA','CPI_HEADLINE_YOY_NSA','CPI_CORE_YOY_NSA']:
        rows.append(observation(metric,'2026-09-11T12:30:00+00:00',ASOF,'baidu',.3,.2,.3,'2026-08'))
        rows.append(observation(metric,'2026-10-14T12:30:00+00:00',ASOF,'baidu',None,.2,.3,'2026-09'))
    result=view(release_journal=append_vintages([],rows))
    assert result['macro_factors'][0]['status']=='AVAILABLE'
    assert all(r['reference_period']=='2026-08' for r in result['macro_factors'][0]['releases'])
    assert len(result['pending_releases'])==4 and len(result['cpi_release_history'])==8
    assert not result['current_macro_coverage']['CPI']


def test_first_new_actual_zero_selects_its_own_partial_event_not_other_months():
    rows=[]
    for metric in ['CPI_HEADLINE_MOM_SA','CPI_CORE_MOM_SA','CPI_HEADLINE_YOY_NSA','CPI_CORE_YOY_NSA']:
        rows.append(observation(metric,'2026-09-11T12:30:00+00:00',ASOF,'baidu',.3,.2,.3,'2026-08'))
        rows.append(observation(metric,'2026-10-14T12:30:00+00:00',ASOF,'baidu',0 if metric=='CPI_CORE_MOM_SA' else None,.2,.3,'2026-09'))
    result=view(release_journal=append_vintages([],rows))
    assert result['macro_factors'][0]['status']=='PARTIAL'
    assert all(r['reference_period']=='2026-09' for r in result['macro_factors'][0]['releases'])
    assert len(result['pending_releases'])==3


def test_new_macro_quote_before_cash_open_is_not_labelled_older():
    row={'metric':'BRENT','value':103.,'observation_date':'2026-10-12','source':'eastmoney',
         'provider_identity':'112.B00Y','frequency':'quote','received_at':'2026-10-12T12:00:00+00:00',
         'source_at':'2026-10-12T11:00:00+00:00','baseline_value':100.,'baseline_kind':'previous_settlement'}
    result=compose_overview(as_of='2026-10-12T12:00:00+00:00',expected_session='2026-10-09',
        expected_daily_session='2026-10-09',release_journal=[],quotes={},daily_states=[],macro_observations=[row])
    oil=next(x for x in result['macro_factors'] if x['code']=='BRENT')
    assert oil['status']=='AFTER_CASH_REFERENCE' and oil['change']['value']==3.
    assert result['current_macro_coverage']['BRENT']
