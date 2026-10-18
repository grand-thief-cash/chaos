from datetime import date, datetime
from aegis.domain.us_cash_calendar import is_cash_session, cash_clock, close_hour


def test_official_2026_2028_holiday_examples_and_year_end_exception():
    closed = ['2026-01-01','2026-01-19','2026-02-16','2026-04-03','2026-05-25',
              '2026-06-19','2026-07-03','2026-09-07','2026-11-26','2026-12-25',
              '2027-03-26','2027-06-18','2027-07-05','2027-12-24',
              '2028-04-14','2028-06-19','2028-07-04','2028-12-25','2025-01-09']
    assert all(not is_cash_session(date.fromisoformat(d)) for d in closed)
    assert is_cash_session(date(2027,12,31))
    assert is_cash_session(date(2026,10,12))  # Stock market open on Columbus Day.
    for d in ['2026-11-27','2026-12-24','2027-11-26','2028-07-03','2028-11-24']:
        assert close_hour(date.fromisoformat(d)) == 13
    assert close_hour(date(2026,7,2)) == 16


def test_live_quote_session_and_completed_session_differ_during_cash_hours():
    value = cash_clock(datetime.fromisoformat('2026-10-19T14:00:00+00:00'))
    assert value['quote_session']=='2026-10-19' and value['completed_session']=='2026-10-16'
    assert value['stage']=='OPEN'
    before = cash_clock(datetime.fromisoformat('2026-11-10T13:30:00+00:00'))
    assert before['quote_session']=='2026-11-09' and before['stage']=='PRE_OPEN'
    early = cash_clock(datetime.fromisoformat('2026-11-27T18:00:00+00:00'))
    assert early['stage']=='CLOSED' and early['completed_session']=='2026-11-27'
    holiday = cash_clock(datetime.fromisoformat('2026-04-03T18:00:00+00:00'))
    assert holiday['quote_session']=='2026-04-02'
