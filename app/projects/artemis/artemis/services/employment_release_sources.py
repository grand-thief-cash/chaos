"""Employment captures with explicit units and publisher-discovered schedules."""
from copy import deepcopy
from decimal import Decimal, InvalidOperation
from datetime import date, datetime, timedelta
import math
import re
from zoneinfo import ZoneInfo
import requests

from artemis.services import cpi_release_sources as common
from artemis.services.cpi_release_sources import timestamp, utc_now

EMPLOYMENT_FIELDS = {
    '非农就业人口变动季调后(万)': ('NFP_PAYROLL_CHANGE_SA', 'thousand_persons', Decimal(10)),
    '失业率(%)': ('UNEMPLOYMENT_RATE_SA', 'percent', Decimal(1)),
}
EMPLOYMENT_METRICS = frozenset(item[0] for item in EMPLOYMENT_FIELDS.values())
FF_FIELDS = {'Non-Farm Employment Change': ('NFP_PAYROLL_CHANGE_SA', 'thousand_persons'),
             'Unemployment Rate': ('UNEMPLOYMENT_RATE_SA', 'percent')}
DATE_INDICATOR = 'EMG00152118'
DATE_PARAMS = {**common.DATE_PARAMS, 'filter': '(INDICATOR_ID="' + DATE_INDICATOR + '")'}


def source_number(value, multiplier=Decimal(1)):
    if value is None or str(value).strip() in ('', '-', '--', '---', '未公布', '待公布'):
        return None
    text = str(value).strip().removesuffix('%').replace(',', '').replace('−', '-')
    try:
        number = float(Decimal(text) * multiplier)
    except (ValueError, InvalidOperation) as error:
        raise ValueError('invalid employment source number') from error
    if not math.isfinite(number):
        raise ValueError('non-finite employment source number')
    return number


def employment_baidu_rows(payload, captured, metadata=None, record_errors=None):
    if payload.get('ResultCode') != 0:
        raise ValueError('employment calendar request rejected')
    rows = []
    for day in (payload.get('Result') or {}).get('calendarInfo') or []:
        for raw in day.get('list') or []:
            if raw.get('region') != '美国':
                continue
            match = re.fullmatch(r'美国(1[0-2]|[1-9])月(.+)', raw.get('title', ''))
            if not match or match[2] not in EMPLOYMENT_FIELDS:
                continue
            try:
                month = int(match[1])
                metric, unit, multiplier = EMPLOYMENT_FIELDS[match[2]]
                planned = datetime.fromisoformat(raw['date'] + 'T' + raw['time']).replace(tzinfo=ZoneInfo('Asia/Shanghai'))
                ny = planned.astimezone(ZoneInfo('America/New_York'))
                year = ny.year - int(month > ny.month)
                rows.append({'metric': metric, 'source': 'baidu', 'unit': unit,
                             'reference_period': f'{year:04d}-{month:02d}',
                             'scheduled_at': timestamp(planned).isoformat(),
                             'first_seen_at': timestamp(captured).isoformat(),
                             'source_actual_updated_at': None,
                             'actual': source_number(raw.get('pubVal'), multiplier),
                             'consensus': source_number(raw.get('indicateVal'), multiplier),
                             'previous': source_number(raw.get('formerVal'), multiplier),
                             'source_title': raw['title'],
                             'raw_payload': {'source_row': deepcopy(raw), **deepcopy(metadata or {}),
                                             'source_numeric_multiplier': str(multiplier)}})
            except (ValueError, KeyError, TypeError) as error:
                if record_errors is None:
                    raise
                record_errors.append({'title': raw.get('title'), 'error': str(error)})
    return rows


def weekly_payroll_number(value):
    if value is None or str(value).strip() in ('', '-', '--', '---'):
        return None
    text = str(value).strip().replace(',', '').replace('−', '-')
    if text.upper().endswith('K'):
        return source_number(text[:-1])
    if text.upper().endswith('M'):
        return source_number(text[:-1], Decimal(1000))
    # Zero is unit-invariant. A nonzero count without the export's K/M suffix
    # must not silently be treated as either persons or thousands of persons.
    if source_number(text) == 0:
        return 0.
    raise ValueError('weekly payroll count requires K or M unit')


def employment_weekly_rows(payload, captured, metadata=None):
    rows = []
    for raw in payload:
        if raw.get('country') != 'USD' or raw.get('title') not in FF_FIELDS:
            continue
        metric, unit = FF_FIELDS[raw['title']]
        number = weekly_payroll_number if unit == 'thousand_persons' else source_number
        rows.append({'metric': metric, 'unit': unit, 'source': 'forexfactory',
                     'scheduled_at': timestamp(raw['date']).isoformat(),
                     'first_seen_at': timestamp(captured).isoformat(),
                     'source_actual_updated_at': None, 'reference_period': None,
                     'actual': None, 'consensus': number(raw.get('forecast')),
                     'previous': number(raw.get('previous')), 'source_title': raw['title'],
                     'raw_payload': {'source_row': deepcopy(raw), **deepcopy(metadata or {})}})
    return rows


def collect(start, end, *, state=None, include_weekly=True, fast=False,
            get=requests.get, clock=utc_now, max_pages=20):
    return common.collect(start, end, state=state, include_weekly=include_weekly,
                          fast=fast, get=get, clock=clock, max_pages=max_pages,
                          baidu_parser=employment_baidu_rows,
                          export_parser=employment_weekly_rows, family='employment')


def collect_calendar(today: date, *, state=None, get=requests.get, clock=utc_now):
    """Read the last and next releases; hints have date-only precision.

    Baidu's single-day calendar and the weekly export supply actual planned
    times. Eastmoney never supplies a fabricated midnight release timestamp.
    """
    state = state if state is not None else common.CaptureState()
    lower, upper = today - timedelta(days=40), today + timedelta(days=40)
    rows, errors, dates, discovery = [], {}, set(), []
    try:
        item = common.fetch('forexfactory', common.WEEKLY_URL, None, state, get, clock, 3600)
        weekly = employment_weekly_rows(item['payload'], item['captured_at'], item['metadata'])
        rows.extend(weekly)
        dates.update(timestamp(r['scheduled_at']).astimezone(ZoneInfo('Asia/Shanghai')).date() for r in weekly)
    except Exception as error:
        errors['forexfactory'] = type(error).__name__ + ': ' + str(error)
    try:
        item = common.fetch('eastmoney', common.DATE_URL, DATE_PARAMS, state, get, clock, 3600)
        hints = (item['payload'].get('result') or {}).get('data') or []
        if not hints:
            raise ValueError('empty employment publication-date hints')
        for raw in hints:
            if raw.get('COUNTRY') != '美国' or raw.get('INDICATOR_ID') != DATE_INDICATOR:
                raise ValueError('employment publication-date identity changed')
            day = date.fromisoformat(raw['PUBLISH_DATE'][:10])
            if lower <= day <= upper:
                dates.add(day)
                discovery.append({'date': day.isoformat(), 'precision': 'date_only',
                                  'response_sha256': item['metadata']['response_sha256']})
    except Exception as error:
        errors['eastmoney_dates'] = type(error).__name__ + ': ' + str(error)
    dates = {day for day in dates if lower <= day <= upper}
    known_dates = bool(dates)
    dates = dates or {today}
    details, complete = {}, True
    for day in sorted(dates):
        part, detail = collect(day, day, state=state, get=get, clock=clock, include_weekly=False)
        if known_dates:
            missing = sorted(EMPLOYMENT_METRICS - {r['metric'] for r in part})
            if missing:
                detail['source_errors']['baidu_missing_metrics'] = missing
        rows.extend(part)
        details[day.isoformat()] = detail
        errors.update(detail['source_errors'])
        complete &= detail['baidu_complete']
    return rows, {'source_errors': errors, 'baidu_complete': complete,
                  'target_dates': sorted(map(str, dates)), 'date_hints': discovery,
                  'days': details, 'cache_errors': state.cache_errors}
