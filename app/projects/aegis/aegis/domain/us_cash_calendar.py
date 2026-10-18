"""NYSE cash-session clocks; not a futures or Treasury trading calendar.

Verified against NYSE2026-2028 schedule and the2025 Carter closure notice.
Exceptional closure announcements must be added as exchange notices arrive.
"""
from datetime import date, datetime, time, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

NY = ZoneInfo('America/New_York')
CALENDAR_VERSION = 'NYSE_RULES_20261018'
CALENDAR_SOURCE = 'https://www.nyse.com/trade/hours-calendars'
EXCEPTIONAL_CLOSURES = {date(2012, 10, 29), date(2012, 10, 30), date(2018, 12, 5), date(2025, 1, 9)}


def _weekday(year, month, weekday, n):
    first = date(year, month, 1)
    return first + timedelta(days=(weekday-first.weekday()) % 7 + 7*(n-1))


def _easter(year):
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b-f+1) // 3
    h = (19*a+b-d-g+15) % 30
    i, k = c // 4, c % 4
    value = (32+2*e+2*i-h-k) % 7
    m = (a+11*h+22*value) // 451
    total = h+value-7*m+114
    return date(year, total // 31, total % 31 + 1)


def _observed(day):
    return day + timedelta(days=-1 if day.weekday() == 5 else 1 if day.weekday() == 6 else 0)


@lru_cache(maxsize=16)
def holidays(year):
    new_year = date(year, 1, 1)
    # NYSE's year-end exception: a Saturday New Year is not moved to Friday.
    result = {new_year if new_year.weekday() == 5 else _observed(new_year),
              _weekday(year, 1, 0, 3), _weekday(year, 2, 0, 3), _easter(year)-timedelta(days=2),
              _weekday(year, 9, 0, 1), _weekday(year, 11, 3, 4),
              _observed(date(year, 7, 4)), _observed(date(year, 12, 25))}
    result.add(max(date(year, 5, day) for day in range(25, 32) if date(year, 5, day).weekday() == 0))
    if year >= 2022:
        result.add(_observed(date(year, 6, 19)))
    return frozenset(result | {d for d in EXCEPTIONAL_CLOSURES if d.year == year})


def is_cash_session(day):
    return day.weekday() < 5 and day not in holidays(day.year)


def close_hour(day):
    after_thanksgiving = _weekday(day.year, 11, 3, 4)+timedelta(days=1)
    early = day == after_thanksgiving or (day.month == 12 and day.day == 24) or (day.month == 7 and day.day == 3)
    return 13 if early and is_cash_session(day) else 16


def previous_cash_session(day):
    day -= timedelta(days=1)
    while not is_cash_session(day):
        day -= timedelta(days=1)
    return day


def cash_clock(as_of):
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError('cash clock requires timezone')
    local = as_of.astimezone(NY)
    day = local.date()
    trading = is_cash_session(day)
    quote_day = day if trading and local.time() >= time(9, 30) else previous_cash_session(day)
    completed = day if trading and local.time() >= time(close_hour(day)) else previous_cash_session(day)
    return {'quote_session': quote_day.isoformat(), 'completed_session': completed.isoformat(),
            'stage': 'CLOSED' if not trading or local.time() >= time(close_hour(day)) else
                     'PRE_OPEN' if local.time() < time(9, 30) else 'OPEN',
            'calendar_version': CALENDAR_VERSION, 'calendar_source': CALENDAR_SOURCE}
