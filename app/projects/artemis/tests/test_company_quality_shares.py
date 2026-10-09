import math

from artemis.services.bi.company_quality_shares import reconstruct_eps


def fixture():
    periods = [f'{y}-12-31' for y in range(2020, 2026)]
    income = {p: {'NET_PRO_AFTER_DED_NR_GL': 10 * 1.1 ** i} for i,p in enumerate(periods)}
    balance = {p: {'TOT_SHARE': 10000} for p in periods}
    rows = [{'ann_date': '2019-01-01', 'change_date': '2019-01-01',
             'EX_CHANGE_DATE': '20190101', 'is_valid': 1, 'TOT_SHARE': 1, 'SHARE_CHANGE_REASON': 'SS'}]
    return periods, income, balance, rows


def test_flat_share_history_matches_profit_growth():
    p,i,b,e = fixture()
    value, proof = reconstruct_eps(p,i,b,e,[],'2026-10-09')
    assert math.isclose(value,.1)
    assert len(proof['annual']) == 6
    assert proof['equity_share_unit_scale'] == 10000


def test_bonus_does_not_create_artificial_eps_decline():
    p,i,b,e = fixture()
    e += [{'ann_date':'2023-05-01','change_date':'2023-06-01','EX_CHANGE_DATE':'20230601',
           'is_valid':1,'TOT_SHARE':2,'SHARE_CHANGE_REASON':'F2'}]
    for period in p[3:]:
        b[period]['TOT_SHARE'] = 20000
    div = [{'ann_date':'2023-05-01','progress_code':'3','DATE_EX':'20230601','DVD_PER_SHARE_STK':1}]
    value, proof = reconstruct_eps(p,i,b,e,div,'2026-10-09')
    assert math.isclose(value,.1)
    assert all(r['weighted_shares_bonus_restated']==20000 for r in proof['annual'])
    value, proof = reconstruct_eps(p,i,b,e,[],'2026-10-09')
    assert value is None and proof['reason_code']=='bonus_event_not_reconciled'


def test_new_issuance_is_weighted_but_not_bonus_adjusted():
    p,i,b,e = fixture()
    e += [{'ann_date':'2023-05-01','change_date':'2023-06-01','EX_CHANGE_DATE':'20230601',
           'is_valid':1,'TOT_SHARE':2,'SHARE_CHANGE_REASON':'ZF'}]
    for period in p[3:]:
        b[period]['TOT_SHARE'] = 20000
    value, proof = reconstruct_eps(p,i,b,e,[],'2026-10-09')
    assert value < .1
    assert proof['annual'][0]['weighted_shares_bonus_restated']==10000
    assert 10000 < proof['annual'][3]['weighted_shares_bonus_restated'] < 20000


def test_missing_opening_or_mismatched_financial_shares_withheld():
    p,i,b,e = fixture()
    b[p[1]]['TOT_SHARE']=100000000
    value,proof = reconstruct_eps(p,i,b,e,[],'2026-10-09')
    assert value is None and proof['reason_code']=='share_financial_reconciliation_failed'
    value,proof = reconstruct_eps(p,i,b,[],[],'2026-10-09')
    assert value is None and proof['reason_code']=='share_history_missing'


def test_invalid_and_future_events_are_not_used():
    p,i,b,e = fixture()
    e += [{'ann_date':'2027-01-01','change_date':'2025-01-01','is_valid':1,'TOT_SHARE':9},
          {'ann_date':'2025-01-01','change_date':'2025-01-01','is_valid':0,'TOT_SHARE':9}]
    value,proof = reconstruct_eps(p,i,b,e,[],'2026-10-09')
    assert math.isclose(value,.1)


def test_missing_bonus_amount_and_conflicting_revision_are_rejected():
    p,i,b,e = fixture()
    div=[{'ann_date':'2023-05-01','progress_code':'3','DATE_EX':'20230601'}]
    assert reconstruct_eps(p,i,b,e,div,'2026-10-09')[1]['reason_code']=='bonus_ratio_unknown'
    e += [{**e[0],'TOT_SHARE':2}]
    assert reconstruct_eps(p,i,b,e,[],'2026-10-09')[1]['reason_code']=='conflicting_share_revisions'


def test_gapped_annual_periods_are_not_a_five_year_cagr():
    p,i,b,e = fixture()
    p[-1]='2027-12-31'
    assert reconstruct_eps(p,i,b,e,[],'2026-10-09')[0] is None
