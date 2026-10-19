from copy import deepcopy
from decimal import Decimal

from aegis.application.us_risk_overview import compose_overview
from aegis.domain.macro_release import append_vintages, observation

ASOF = '2026-10-18T20:00:00+00:00'


def inputs(values=(.6, .5, -.4, .1, .4, .6), metric='CPI_HEADLINE_MOM_SA'):
    rows = []
    for month, value in enumerate(values, 4):
        planned = f'2026-{month+1:02d}-14T12:30:00+00:00'
        rows.append(observation(metric, planned, ASOF, 'eastmoney', value, None, None, f'2026-{month:02d}'))
    return append_vintages([], rows)


def view(rows, asof=ASOF):
    return compose_overview(as_of=asof, expected_session='2026-10-16',
                            release_journal=rows, quotes={}, daily_states=[], macro_observations=[])['macro_factors'][0]


def test_compounds_six_observed_months_and_preserves_negative_input_and_evidence():
    rows = inputs();saved = deepcopy(rows)
    pace = view(rows)['inflation_pace'][0]
    recent = Decimal('1.001') * Decimal('1.004') * Decimal('1.006')
    previous = Decimal('1.006') * Decimal('1.005') * Decimal('.996')
    assert pace['recent']['annualized_pct'] == float((recent**4-1)*100)
    assert pace['previous']['annualized_pct'] == float((previous**4-1)*100)
    assert pace['recent']['cumulative_pct'] == float((recent-1)*100)
    assert pace['months'][2]['actual'] == -.4 and pace['months'][0]['observation_id']
    assert pace['missing_periods'] == [] and rows == saved


def test_missing_month_leaves_only_its_window_empty_and_current_fact_visible():
    rows = inputs();rows = [r for r in rows if r['reference_period'] != '2026-05']
    cpi = view(rows);pace = cpi['inflation_pace'][0]
    assert cpi['releases'][0]['actual'] == .6
    assert pace['recent'] is not None and pace['previous'] is None
    assert pace['annualized_change_pp'] is None and pace['missing_periods'] == ['2026-05']
    rows = [r for r in rows if r['reference_period'] != '2026-08']
    assert view(rows)['inflation_pace'][0]['recent'] is None


def test_asof_and_source_consistency_do_not_fill_missing_month_from_another_publisher():
    rows = inputs();rows[4]['source'] = 'baidu'
    assert view(rows)['inflation_pace'][0]['recent'] is None
    rows = inputs();rows[4]['received_at'] = '2026-10-18T20:01:00+00:00'
    assert view(rows)['inflation_pace'][0]['recent'] is None
    assert view(rows, '2026-10-18T20:02:00+00:00')['inflation_pace'][0]['recent'] is not None


def test_zero_and_deflation_are_valid_and_revision_changes_only_later_view():
    rows = inputs((0, 0, 0, -.1, -.1, -.1));before = view(rows)
    assert before['inflation_pace'][0]['previous']['annualized_pct'] == 0
    assert before['inflation_pace'][0]['recent']['annualized_pct'] < 0
    revised = observation('CPI_HEADLINE_MOM_SA', '2026-10-14T12:30:00+00:00',
                          '2026-10-18T20:05:00+00:00', 'eastmoney', .6, None, None, '2026-09')
    newer = append_vintages(rows, [revised])
    assert view(newer) == before
    assert view(newer, '2026-10-18T20:06:00+00:00')['inflation_pace'][0]['recent']['annualized_pct'] > 0


def test_core_and_headline_are_separate_and_no_data_invents_no_trend():
    assert view([])['inflation_pace'] == []
    rows = inputs() + inputs((.4, .2, 0, .2, .3, .3), 'CPI_CORE_MOM_SA')
    pace = {r['metric']: r for r in view(rows)['inflation_pace']}
    assert round(pace['CPI_CORE_MOM_SA']['recent']['annualized_pct'], 2) == 3.25
    assert round(pace['CPI_HEADLINE_MOM_SA']['recent']['annualized_pct'], 2) == 4.49
