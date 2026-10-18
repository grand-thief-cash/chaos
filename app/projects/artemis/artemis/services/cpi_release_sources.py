"""Plain-HTTP CPI adapters with capture vintages and publisher-scoped backoff."""
from __future__ import annotations

from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from email.utils import parsedate_to_datetime
from functools import lru_cache
import hashlib
import json
import math
import re
import threading
from zoneinfo import ZoneInfo

import requests

UTC = timezone.utc
BAIDU_URL = 'https://finance.pae.baidu.com/sapi/v1/financecalendar'
WEEKLY_URL = 'https://nfs.faireconomy.media/ff_calendar_thisweek.json'
DATE_URL = 'https://datacenter-web.eastmoney.com/api/data/v1/get'
DATE_PARAMS = {'reportName': 'RPT_ECONOMICVALUE_USA', 'columns': 'ALL',
               'filter': '(INDICATOR_ID="EMG00000733")', 'sortColumns': 'REPORT_DATE',
               'sortTypes': '-1', 'source': 'WEB', 'client': 'WEB', 'pageSize': '8', 'pageNumber': '1'}
METRICS = {('', '月率季调后'): 'CPI_HEADLINE_MOM_SA',
           ('核心', '月率季调后'): 'CPI_CORE_MOM_SA',
           ('', '年率未季调'): 'CPI_HEADLINE_YOY_NSA',
           ('核心', '年率未季调'): 'CPI_CORE_YOY_NSA'}
FF_METRICS = {'CPI m/m': 'CPI_HEADLINE_MOM_SA', 'Core CPI m/m': 'CPI_CORE_MOM_SA',
              'CPI y/y': 'CPI_HEADLINE_YOY_NSA', 'Core CPI y/y': 'CPI_CORE_YOY_NSA'}


def utc_now():
    return datetime.now(UTC)


def timestamp(value):
    at = datetime.fromisoformat(value.replace('Z', '+00:00')) if isinstance(value, str) else value
    if at.tzinfo is None or at.utcoffset() is None:
        raise ValueError('CPI timestamp requires timezone')
    return at.astimezone(UTC)


def percent(value):
    if value is None or str(value).strip() in ('', '-', '--', '---', '待公布', '未公布'):
        return None
    try:
        result = float(Decimal(str(value).strip().removesuffix('%')))
    except (InvalidOperation, ValueError) as error:
        raise ValueError('Invalid CPI percentage') from error
    if not math.isfinite(result):
        raise ValueError('CPI percentage must be finite')
    return result


def release(metric, planned, captured, source, row, reference=None, actual=None,
            consensus=None, previous=None, response_meta=None):
    return {'metric': metric, 'source': source, 'unit': 'percent',
            'scheduled_at': timestamp(planned).isoformat(),
            'first_seen_at': timestamp(captured).isoformat(),
            'source_actual_updated_at': None, 'reference_period': reference,
            'actual': percent(actual), 'consensus': percent(consensus),
            'previous': percent(previous), 'source_title': row['title'],
            'raw_payload': {'source_row': deepcopy(row), **(response_meta or {})}}


def baidu_rows(payload, captured, metadata=None, record_errors=None):
    if payload.get('ResultCode') != 0:
        raise ValueError('Baidu calendar rejected request')
    records = []
    for day in (payload.get('Result') or {}).get('calendarInfo') or []:
        for row in day.get('list') or []:
            if row.get('region') != '美国':
                continue
            match = re.fullmatch(r'美国(1[0-2]|[1-9])月(核心)?CPI(月率季调后|年率未季调)\(%\)', row.get('title', ''))
            if not match:
                continue
            try:
                month, core, basis = match.groups()
                planned = datetime.fromisoformat(row['date'] + 'T' + row['time']).replace(tzinfo=ZoneInfo('Asia/Shanghai'))
                ny = planned.astimezone(ZoneInfo('America/New_York'))
                year = ny.year - int(int(month) > ny.month)
                records.append(release(METRICS[(core or '', basis)], planned, captured, 'baidu', row,
                                       f'{year:04d}-{int(month):02d}', row.get('pubVal'),
                                       row.get('indicateVal'), row.get('formerVal'), metadata))
            except (ValueError, KeyError, TypeError) as error:
                if record_errors is None:
                    raise
                record_errors.append({'title': row.get('title'), 'error': str(error)})
    return records


def weekly_rows(payload, captured, metadata=None):
    records = []
    for row in payload:
        if row.get('country') != 'USD' or row.get('title') not in FF_METRICS:
            continue
        records.append(release(FF_METRICS[row['title']], row['date'], captured, 'forexfactory', row,
                               consensus=row.get('forecast'), previous=row.get('previous'),
                               response_meta=metadata))
    return records


class CaptureState:
    """Shared Redis when configured; memory preserves policy during cache errors.

    Permission stops have no expiry and require explicit operator clearing. A
    disabled/unavailable Redis does not suppress successful other publishers.
    """
    def __init__(self, backend=None):
        self.backend = backend
        self.local = {}
        self.lock = threading.RLock()
        self.cache_errors = 0

    def get(self, key, now):
        name = 'artemis:cpi:v1:' + key
        with self.lock:
            item = self.local.get(name)
            if item is None and self.backend is not None:
                try:
                    item, _ = self.backend.get_json(name)
                except Exception:
                    self.cache_errors += 1
            if item is None:
                return None
            expiry = item.get('expires_at')
            if expiry and timestamp(expiry) <= now:
                self.local.pop(name, None)
                return None
            self.local[name] = item
            return deepcopy(item['value'])

    def put(self, key, value, now, ttl):
        name = 'artemis:cpi:v1:' + key
        item = {'value': deepcopy(value),
                'expires_at': (now + timedelta(seconds=ttl)).isoformat() if ttl else None}
        with self.lock:
            self.local[name] = item
            if self.backend is not None:
                try:
                    self.backend.set_json(name, item, ttl)
                except Exception:
                    self.cache_errors += 1


@lru_cache(maxsize=1)
def shared_capture_state(backend):
    # TaskRegistry reloads task modules for every run. The service module is
    # stable, so local backoff and cache survive when Redis is unavailable.
    return CaptureState(backend)


def fetch(publisher, url, params, state, get, clock, ttl, decode=None):
    now = timestamp(clock())
    key = 'response:' + publisher + ':' + hashlib.sha256(
        json.dumps({'url': url, 'params': params, 'cadence_seconds': ttl}, sort_keys=True).encode()).hexdigest()
    cached = state.get(key, now)
    if cached:
        return cached
    pause_key = 'pause:' + publisher + ':' + hashlib.sha256(url.encode()).hexdigest()
    stopped = state.get('stop:' + publisher, now) or state.get(pause_key, now)
    if stopped:
        raise RuntimeError('source paused: ' + stopped['reason'])
    try:
        response = get(url, params=params, timeout=(4, 10))
        captured = timestamp(clock())
        if response.status_code in (401, 403, 429):
            delay = None
            if response.status_code == 429:
                delay = 3600
                retry = response.headers.get('Retry-After')
                if retry:
                    try:
                        delay = max(1, int(retry))
                    except ValueError:
                        try:
                            delay = max(1, math.ceil((parsedate_to_datetime(retry).astimezone(UTC) - captured).total_seconds()))
                        except (ValueError, TypeError):
                            pass
            state.put('stop:' + publisher, {'reason': 'HTTP ' + str(response.status_code),
                                           'captured_at': captured.isoformat()}, captured, delay)
            raise PermissionError('HTTP ' + str(response.status_code))
        response.raise_for_status()
        body = decode(response) if decode else response.json()
        result = {'payload': body, 'captured_at': captured.isoformat(),
                  'metadata': {'provider_url': url, 'params': params,
                               'http_status': response.status_code,
                               'response_sha256': hashlib.sha256(response.content).hexdigest(),
                               'http_date': response.headers.get('Date')}}
        state.put(key, result, captured, ttl)
        return result
    except PermissionError:
        raise
    except Exception as error:
        state.put(pause_key, {'reason': type(error).__name__}, timestamp(clock()), 60)
        raise


def collect(start: date, end: date, *, state=None, include_weekly=True,
            fast=False, get=requests.get, clock=utc_now, max_pages=20,
            baidu_parser=None, export_parser=None, family='CPI'):
    if start > end or (end - start).days > 62 or max_pages < 1:
        raise ValueError('CPI calendar range must be ordered and at most62 days')
    state = state if state is not None else CaptureState()
    baidu_parser = baidu_parser or baidu_rows
    export_parser = export_parser or weekly_rows
    rows, errors, pages = [], {}, []
    expected, counts, hashes = {}, {}, set()
    complete = False
    for page in range(max_pages):
        params = dict(start_date=start.isoformat(), end_date=end.isoformat(), pn=str(page),
                      rn='100', cate='economic_data', finClientType='pc')
        try:
            # Leave margin below the15-second scheduler tick; equal TTL would
            # otherwise reuse the previous response on every other fast tick.
            item = fetch('baidu', BAIDU_URL, params, state, get, clock, 10 if fast else 3600)
            payload = item['payload']
            digest = item['metadata']['response_sha256']
            if digest in hashes:
                raise ValueError('repeated calendar page')
            hashes.add(digest)
            record_errors = []
            parsed = baidu_parser(payload, item['captured_at'], item['metadata'], record_errors)
            if record_errors:
                errors.setdefault('baidu_records', []).extend(record_errors)
            rows.extend(parsed)
            days = (payload.get('Result') or {}).get('calendarInfo') or []
            has_more = False
            for day in days:
                key = day['date']
                count = len(day.get('list') or [])
                counts[key] = counts.get(key, 0) + count
                if day.get('total') is not None:
                    expected[key] = max(expected.get(key, 0), int(day['total']))
                has_more |= counts[key] < expected.get(key, counts[key])
                if key not in expected:
                    has_more |= str(day.get('hasMore', '0')) == '1'
            pages.append({'pn': page, 'captured_at': item['captured_at'],
                          'sha256': digest, family.lower() + '_records': len(parsed)})
            if not days or not has_more:
                complete = True
                break
        except Exception as error:
            errors['baidu'] = type(error).__name__ + ': ' + str(error)
            break
    if not complete and 'baidu' not in errors:
        errors['baidu'] = 'calendar page limit reached; retain successfully captured facts'
    if include_weekly:
        try:
            item = fetch('forexfactory', WEEKLY_URL, None, state, get, clock, 3600)
            rows.extend(export_parser(item['payload'], item['captured_at'], item['metadata']))
        except Exception as error:
            errors['forexfactory'] = type(error).__name__ + ': ' + str(error)
    return rows, {'source_errors': errors, 'baidu_complete': complete, 'pages': pages,
                  'cache_errors': state.cache_errors}


def collect_calendar(today: date, *, state=None, get=requests.get, clock=utc_now):
    """Discover release dates, then request supported single-day calendars.

    Eastmoney's midnight PUBLISH_DATE is a date hint only. The final planned
    timestamp and all four release facts still come from Baidu/weekly export.
    """
    state = state if state is not None else CaptureState()
    lower, upper = today - timedelta(days=7), today + timedelta(days=40)
    rows, errors, dates, discovery = [], {}, set(), []
    try:
        item = fetch('forexfactory', WEEKLY_URL, None, state, get, clock, 3600)
        weekly = weekly_rows(item['payload'], item['captured_at'], item['metadata'])
        rows.extend(weekly)
        dates.update(timestamp(r['scheduled_at']).astimezone(ZoneInfo('Asia/Shanghai')).date() for r in weekly)
    except Exception as error:
        errors['forexfactory'] = type(error).__name__ + ': ' + str(error)
    try:
        item = fetch('eastmoney', DATE_URL, DATE_PARAMS, state, get, clock, 3600)
        hints = (item['payload'].get('result') or {}).get('data') or []
        if not hints:
            raise ValueError('empty CPI publication-date hints')
        for row in hints:
            if row.get('COUNTRY') != '美国' or row.get('INDICATOR_ID') != 'EMG00000733':
                raise ValueError('CPI publication-date identity changed')
            day = date.fromisoformat(row['PUBLISH_DATE'][:10])
            if lower <= day <= upper:
                dates.add(day)
                discovery.append({'date': day.isoformat(), 'precision': 'date_only',
                                  'response_sha256': item['metadata']['response_sha256']})
    except Exception as error:
        errors['eastmoney_dates'] = type(error).__name__ + ': ' + str(error)
    dates = {day for day in dates if lower <= day <= upper}
    known_cpi_dates = bool(dates)
    dates = dates or {today}
    details = {}
    complete = True
    for day in sorted(dates):
        part, detail = collect(day, day, state=state, get=get, clock=clock, include_weekly=False)
        if known_cpi_dates:
            missing = sorted(set(METRICS.values()) - {r['metric'] for r in part})
            if missing:
                detail['source_errors']['baidu_missing_metrics'] = missing
        rows.extend(part)
        details[day.isoformat()] = detail
        errors.update(detail['source_errors'])
        complete &= detail['baidu_complete']
    return rows, {'source_errors': errors, 'baidu_complete': complete,
                  'target_dates': sorted(map(str, dates)), 'date_hints': discovery,
                  'days': details, 'cache_errors': state.cache_errors}
