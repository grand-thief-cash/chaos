from datetime import date
from fractions import Fraction
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from study_fed_policy_facts import analyze, calendar_statements, fraction, parse_statement, rss_statements, target_curve

URL = 'https://www.federalreserve.gov/newsevents/pressreleases/monetary20260916a.htm'
CAPTURE = '2026-10-19T12:00:00+00:00'


def page(sentence=None, day='September 16, 2026', zone='EDT', title='Federal Reserve issues FOMC statement'):
    sentence = sentence or ('The Committee decided to raise the target range for the federal funds rate '
                            'by 1/4 percentage point<strong> </strong>to 3-3/4<strong> </strong>to 4 percent.')
    return '<div id="article"><h3 class="title">' + title + '</h3><p class="article__time">' + day + '</p><p class="releaseTime">For release at 2:00 p.m. ' + zone + '</p><p>' + sentence + '</p></div>'


@pytest.mark.parametrize('text,expected', [('3-3/4', Fraction(15, 4)), ('4 1/2', Fraction(9, 2)),
    ('1/4', Fraction(1, 4)), ('0', Fraction(0)), ('5.25', Fraction(21, 4))])
def test_policy_numbers_have_exact_percentage_units(text, expected):
    assert fraction(text) == expected


def test_actual_september_statement_preserves_publisher_clock_and_late_capture():
    result = parse_statement(page(), URL, CAPTURE, '2026-09-16T18:00:00+00:00')
    assert result['action'] == 'HIKE' and result['announced_change_bp'] == 25
    assert (result['target_lower_percent'], result['target_upper_percent']) == (3.75, 4)
    assert result['announced_at'] == '2026-09-16T18:00:00+00:00'
    assert result['first_captured_at'] == CAPTURE and result['historical_capture_after_publication']
    assert result['rss_clock_crosscheck']
    assert 'decoded_text_sha256' in result and 'response_sha256' not in result


def test_winter_cut_and_hold_are_distinct_quantitative_events():
    url = URL.replace('20260916', '20241218')
    cut = page('The Committee decided to lower the target range for the federal funds rate by 1/4 percentage point to 4-1/4 to 4-1/2 percent.', 'December 18, 2024', 'EST')
    result = parse_statement(cut, url, CAPTURE)
    assert result['action'] == 'CUT' and result['announced_change_bp'] == -25
    assert result['announced_at'] == '2024-12-18T19:00:00+00:00'
    hold = page('The Committee decided to maintain the target range for the federal funds rate at 3-3/4 to 4 percent.')
    assert parse_statement(hold, URL, CAPTURE)['announced_change_bp'] == 0


def test_native_nonbreaking_hyphens_and_dissent_do_not_replace_the_decision():
    body = page('In support of its goals, the Committee decided to maintain the target range for the federal funds rate '
                'at 3‑1/2 to 3‑3/4 percent. Stephen I. Miran preferred to lower the target range for the federal funds rate '
                'by 1/4 percentage point at this meeting.', 'January 28, 2026', 'EST')
    result = parse_statement(body, URL.replace('20260916', '20260128'), CAPTURE)
    assert result['action'] == 'HOLD' and result['announced_change_bp'] == 0
    assert (result['target_lower_percent'], result['target_upper_percent']) == (3.5, 3.75)


@pytest.mark.parametrize('body,url,rss', [(page(zone='EST'), URL, None),
    (page(day='September 17, 2026'), URL, None), (page(title='Minutes of the Federal Open Market Committee'), URL, None),
    (page(), URL, '2026-09-16T19:00:00+00:00'),
    (page(), URL.replace('www.federalreserve.gov', 'different.example'), None),
    (page('The Committee decided to maintain the target range for the federal funds rate at 4 to 3 percent.'), URL, None),
    (page('The Committee decided to raise the target range for the federal funds rate to 3-3/4 to 4 percent.'), URL, None)])
def test_wrong_document_clock_identity_or_adjustment_never_becomes_a_fact(body, url, rss):
    with pytest.raises(ValueError):
        parse_statement(body, url, CAPTURE, rss)


def test_calendar_excludes_minutes_future_meetings_and_keeps_one_prior_context():
    html = '<div>Minutes: <a href="/newsevents/pressreleases/monetary20261007a.htm">HTML</a></div>'
    for day in ('20260729', '20260916', '20261028'):
        html += '<div><strong>Statement:</strong><br><a href="/newsevents/pressreleases/monetary' + day + 'a.htm">HTML</a></div>'
    rows = calendar_statements(html, date(2026, 8, 1), date(2026, 10, 19))
    assert [row['date'] for row in rows] == ['2026-07-29', '2026-09-16']
    assert [row['context_only'] for row in rows] == [True, False]


def test_rss_filters_minutes_and_reads_explicit_offset():
    body = '<rss><channel><item><title>Minutes of the Federal Open Market Committee</title></item><item><title>Federal Reserve issues FOMC statement</title><link>' + URL + '</link><pubDate>Wed, 16 Sep 2026 18:00:00 GMT</pubDate></item></channel></rss>'
    assert rss_statements(body) == {URL: '2026-09-16T18:00:00+00:00'}


def test_crosscheck_retains_effective_date_lag_and_missing_equity_outcomes():
    previous = parse_statement(page('The Committee decided to maintain the target range for the federal funds rate at 3-1/2 to 3-3/4 percent.', 'July 29, 2026'), URL.replace('20260916', '20260729'), CAPTURE)
    current = parse_statement(page(), URL, CAPTURE)
    curve = target_curve('observation_date,DFEDTARL,DFEDTARU\n2026-09-16,3.50,3.75\n2026-09-17,3.75,4.00\n')
    result = analyze([previous, current], curve, {'SPX': [], 'NDX': []}, date(2026, 8, 1), date(2026, 10, 19))
    assert result['checks'] == {'all_statement_range_changes_match_announced_adjustments': True, 'all_targets_match_fred_within_3_days': True}
    assert result['events'][0]['fred_matching_dates_within_3_calendar_days'] == ['2026-09-17']
    assert result['groups'][0]['SPX']['same_day_available'] == 0


def test_a_missing_or_different_target_crosscheck_remains_a_failed_result():
    event = parse_statement(page(), URL, CAPTURE)
    result = analyze([event], [], {}, date(2026, 8, 1), date(2026, 10, 19))
    assert not any(result['checks'].values())


def test_duplicate_source_announcements_are_rejected_before_counting():
    event = parse_statement(page(), URL, CAPTURE)
    with pytest.raises(ValueError, match='Duplicate'):
        analyze([event, event], [], {}, date(2026, 8, 1), date(2026, 10, 19))


def test_empty_universe_cannot_pass_checks_vacuously():
    with pytest.raises(ValueError, match='No policy statements'):
        analyze([], [], {}, date(2026, 8, 1), date(2026, 10, 19))


def test_future_announcement_never_becomes_a_current_policy_fact():
    with pytest.raises(ValueError, match='future'):
        parse_statement(page(), URL, '2026-09-16T17:00:00+00:00')
