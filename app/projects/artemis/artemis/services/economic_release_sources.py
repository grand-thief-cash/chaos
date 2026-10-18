"""Independent CPI/jobs captures: Eastmoney values, FRED schedules/core NSA.

Publication dates are dates, planned times are schedules, and capture times
are receipts. None is represented as the publisher's actual update time.
"""
from copy import deepcopy
import csv
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
import html
import io
import re
from zoneinfo import ZoneInfo

import requests

from artemis.services import cpi_release_sources as common
from artemis.services.employment_release_sources import employment_weekly_rows, source_number

CALENDAR_URL = 'https://fred.stlouisfed.org/releases/calendar'
CORE_URL = 'https://fred.stlouisfed.org/graph/fredgraph.csv'
SERIES = {
    'CPI_HEADLINE_MOM_SA': ('EMG00000770', '美国:CPI:季调:环比', 'percent'),
    'CPI_HEADLINE_YOY_NSA': ('EMG00000733', '美国:CPI:非季调:当月同比', 'percent'),
    'CPI_CORE_MOM_SA': ('EMG00000771', '美国:核心CPI:季调:环比', 'percent'),
    # EMG00000746 is labelled seasonally adjusted YoY. It must not be
    # relabelled CPI_CORE_YOY_NSA. That metric is computed from CPILFENS.
    'NFP_PAYROLL_CHANGE_SA': ('EMG00152118', '美国:新增非农就业人数:当月值:季调', 'thousand_persons'),
    'UNEMPLOYMENT_RATE_SA': ('EMG00001039', '美国:失业率:季调', 'percent'),
}
FAMILIES = {'cpi': (10, frozenset(common.METRICS.values()), common.weekly_rows),
            'employment': (50, frozenset(('NFP_PAYROLL_CHANGE_SA', 'UNEMPLOYMENT_RATE_SA')), employment_weekly_rows)}


def month_shift(day, months):
    value = day.year * 12 + day.month - 1 + months
    return date(value // 12, value % 12 + 1, 1)


def fred_schedule_rows(body, release_id):
    """Read the documented US Central time from the release calendar table."""
    if 'All times are US Central Time' not in body:
        raise ValueError('FRED release calendar timezone missing')
    marker = '<div id="release-dates-pager">'
    if marker not in body:
        raise ValueError('FRED release calendar table missing')
    table = body.split(marker, 1)[1].split('</table>', 1)[0]
    planned, day = {}, None
    for block in re.findall(r'<tr\b[^>]*>(.*?)</tr>', table, re.S):
        text = html.unescape(re.sub('<[^>]+>', ' ', block))
        match = re.search(r'(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)\s+([A-Za-z]+\s+\d{2},\s+\d{4})', text)
        if match:
            day = datetime.strptime(match[1], '%B %d, %Y').date()
        if not re.search(r'href=["\']/release\?rid=' + str(release_id) + r'["\']', block):
            continue
        clock = re.search(r'\b(\d{1,2}:\d{2}\s+[ap]m)\b', text)
        if day is None or clock is None:
            raise ValueError('FRED release date/time missing')
        at = datetime.combine(day, datetime.strptime(clock[1], '%I:%M %p').time(), ZoneInfo('America/Chicago'))
        planned[day] = common.timestamp(at)
    if not planned:
        raise ValueError('FRED calendar contains no matching release times')
    return planned


def planned_time(day, schedules):
    if day in schedules:
        return schedules[day], 'fred_calendar'
    # The official CPI/Employment schedule is 08:30 ET. Keep this fallback
    # explicitly labelled a planned rule, never an observed publication time.
    return common.timestamp(datetime.combine(day, datetime.min.time().replace(hour=8, minute=30),
                                             ZoneInfo('America/New_York'))), 'bls_0830_et_rule'


def eastmoney_rows(metric, item, schedules, lower, upper, schedule_metadata=None):
    identity, name, unit = SERIES[metric]
    payload = item['payload']
    if payload.get('success') is False:
        raise ValueError('Eastmoney rejected economic-series request')
    data = (payload.get('result') or {}).get('data') or []
    if not data:
        raise ValueError('Eastmoney economic series is empty')
    rows = []
    for raw in data:
        if (raw.get('COUNTRY'), raw.get('INDICATOR_ID'), raw.get('INDICATOR_NAME')) != ('美国', identity, name):
            raise ValueError('Eastmoney economic series identity/unit changed')
        day = date.fromisoformat(raw['PUBLISH_DATE'][:10])
        if not lower <= day <= upper:
            continue
        planned, basis = planned_time(day, schedules)
        rows.append({'metric': metric, 'unit': unit, 'source': 'eastmoney',
                     'reference_period': date.fromisoformat(raw['REPORT_DATE'][:10]).strftime('%Y-%m'),
                     'scheduled_at': planned.isoformat(), 'first_seen_at': item['captured_at'],
                     'source_actual_updated_at': None, 'consensus': None,
                     # API payroll VALUE is already thousands; page zoom=-1
                     # is a display conversion to 万, not an API multiplier.
                     'actual': source_number(raw.get('VALUE')), 'previous': source_number(raw.get('PRE_VALUE')),
                     'source_title': name,
                     'raw_payload': {**deepcopy(item['metadata']), 'source_row': deepcopy(raw),
                                     'publication_date_precision': 'date_only', 'schedule_basis': basis,
                                     'schedule_metadata': deepcopy(schedule_metadata or {}),
                                     'source_numeric_multiplier': '1'}})
    return rows


def core_nsa_rows(item, anchors):
    reader = csv.DictReader(io.StringIO(item['payload']))
    if reader.fieldnames != ['observation_date', 'CPILFENS']:
        raise ValueError('FRED core NSA CSV series identity changed')
    values = {}
    for raw in reader:
        key = date.fromisoformat(raw['observation_date'])
        number = source_number(raw['CPILFENS'])
        if number is not None:
            if number <= 0:
                raise ValueError('CPI index must be positive')
            values[key] = Decimal(raw['CPILFENS'])

    def yoy(day):
        base, current = values.get(month_shift(day, -12)), values.get(day)
        return float(((current / base - 1) * 100).quantize(Decimal('.1'), rounding=ROUND_HALF_UP)) if base and current else None

    rows = []
    for anchor in anchors:
        day = date.fromisoformat(anchor['reference_period'] + '-01')
        raw = {'series_id': 'CPILFENS', 'reference_period': anchor['reference_period'],
               'current_index': str(values[day]) if day in values else None,
               'year_ago_index': str(values[month_shift(day, -12)]) if month_shift(day, -12) in values else None,
               'previous_index': str(values[month_shift(day, -1)]) if month_shift(day, -1) in values else None,
               'previous_year_ago_index': str(values[month_shift(day, -13)]) if month_shift(day, -13) in values else None}
        rows.append({**anchor, 'metric': 'CPI_CORE_YOY_NSA', 'source': 'fred',
                     'first_seen_at': item['captured_at'], 'actual': yoy(day), 'previous': yoy(month_shift(day, -1)),
                     'source_title': 'CPILFENS: core CPI, not seasonally adjusted; twelve-month change',
                     'raw_payload': {**deepcopy(item['metadata']), 'source_row': raw,
                                     'formula': '(index / index_12_months_ago - 1) * 100; ROUND_HALF_UP(0.1)',
                                     'schedule_basis': anchor['raw_payload']['schedule_basis'],
                                     'schedule_metadata': deepcopy(anchor['raw_payload']['schedule_metadata']),
                                     'publication_date_precision': 'date_only'}})
    return rows


def collect(family, start, end, *, state=None, include_weekly=True, fast=False,
            get=requests.get, clock=common.utc_now):
    release_id, metrics, weekly_parser = FAMILIES[family]
    state = state if state is not None else common.CaptureState()
    rows, errors, schedules, metadata = [], {}, {}, {}
    for year in range(start.year, end.year + 1):
        try:
            params = {'rid': str(release_id), 'vs': f'{year}-01-01', 've': f'{year}-12-31',
                      'ob': 'n', 'od': 'asc', 'm': '', 'y': ''}
            item = common.fetch('fred', CALENDAR_URL, params, state, get, clock, 3600, decode=lambda r:r.text)
            schedules.update(fred_schedule_rows(item['payload'], release_id))
            metadata[str(year)] = item['metadata']
        except Exception as error:
            errors['fred_calendar_' + str(year)] = type(error).__name__ + ': ' + str(error)
    anchors = []
    for metric in sorted(metrics & SERIES.keys()):
        try:
            params = {**common.DATE_PARAMS, 'filter': '(INDICATOR_ID="' + SERIES[metric][0] + '")'}
            item = common.fetch('eastmoney', common.DATE_URL, params, state, get, clock, 10 if fast else 3600)
            part = eastmoney_rows(metric, item, schedules, start, end, metadata)
            rows.extend(part)
            if metric == 'CPI_HEADLINE_YOY_NSA':
                anchors = part
        except Exception as error:
            errors[metric] = type(error).__name__ + ': ' + str(error)
    if family == 'cpi' and anchors:
        try:
            earliest = min(date.fromisoformat(r['reference_period'] + '-01') for r in anchors)
            item = common.fetch('fred', CORE_URL, {'id': 'CPILFENS', 'cosd': month_shift(earliest, -13).isoformat()},
                                state, get, clock, 10 if fast else 3600, decode=lambda r:r.text)
            rows.extend(core_nsa_rows(item, anchors))
        except Exception as error:
            errors['CPI_CORE_YOY_NSA'] = type(error).__name__ + ': ' + str(error)
    if include_weekly:
        try:
            item = common.fetch('forexfactory', common.WEEKLY_URL, None, state, get, clock, 3600)
            rows.extend(r for r in weekly_parser(item['payload'], item['captured_at'], item['metadata'])
                        if start <= common.timestamp(r['scheduled_at']).date() <= end)
        except Exception as error:
            errors['forexfactory'] = type(error).__name__ + ': ' + str(error)
    return rows, {'source_errors': errors, 'cache_errors': state.cache_errors,
                  'actual_sources': ['eastmoney'] + (['fred'] if family == 'cpi' else []),
                  'metric_count': len({r['metric'] for r in rows}),
                  'source_schedule_count': len(schedules)}


def collect_calendar(family, today, **kwargs):
    # Six actual CPI months plus the next publication; jobs keep their small
    # release window. Existing date-series pages already contain eight rows.
    lookback = 210 if family == 'cpi' else 40
    return collect(family, today - timedelta(days=lookback), today + timedelta(days=40), **kwargs)
