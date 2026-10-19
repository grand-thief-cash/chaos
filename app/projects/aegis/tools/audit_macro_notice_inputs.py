"""Read-only receipt audit: distinguish absence of a move from notification eligibility.

No database client or feed request. Row counts are not alert counts; first possible
receipt eligibility is an upper bound, not a replay of worker/cursor scheduling.
"""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path
import statistics
from zoneinfo import ZoneInfo

NY = ZoneInfo('America/New_York')
METRICS = {'US2Y', 'US10Y', 'US30Y', 'BRENT', 'DXY'}
RATE_METRICS = {'US2Y', 'US10Y', 'US30Y'}

def stamp(value):
    at = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if at.utcoffset() is None:
        raise ValueError('Clock needs timezone')
    return at.astimezone(timezone.utc)

def number(value):
    if value is None:
        return None
    try:
        result = Decimal(str(value))
    except InvalidOperation as error:
        raise ValueError('Invalid numeric input') from error
    if not result.is_finite():
        raise ValueError('Non-finite numeric input')
    return result

def movement(row):
    metric, unit = row['metric'], row['unit']
    value = number(row['value'])
    baseline = number(row.get('baseline_value'))
    published = number(row.get('published_day_change_pp'))
    change = None
    if metric in RATE_METRICS and unit == 'percent':
        change = published * 100 if published is not None else (value-baseline)*100 if baseline is not None else None
        low, high, change_unit = Decimal(10), Decimal(20), 'bp'
    elif (metric == 'BRENT' and unit == 'usd_per_barrel') or (metric == 'DXY' and unit == 'index_points'):
        if baseline is not None and baseline > 0 and value > 0:
            change = (value/baseline-1)*100
        low, high, change_unit = (Decimal(3), Decimal(5), 'percent') if metric == 'BRENT' else (Decimal(1), Decimal('1.5'), 'percent')
    else:
        return {'available': False, 'reason': 'unsupported_unit_or_metric', 'level': None, 'change': None}
    level = None if change is None else 2 if abs(change)+Decimal('1e-9') >= high else 1 if abs(change)+Decimal('1e-9') >= low else 0
    return {'available': change is not None, 'reason': 'available' if change is not None else 'missing_valid_comparison',
            'level': level, 'change': float(change) if change is not None else None, 'change_unit': change_unit}

def eligibility(row):
    first, received = stamp(row['first_seen_at']), stamp(row['received_at'])
    at = max(first, received)
    source = stamp(row['source_at']) if row.get('source_at') else None
    local = at.astimezone(NY)
    day = datetime.strptime(row['observation_date'], '%Y-%m-%d').date()
    age = (at-source).total_seconds() if source else None
    if source and source > at:
        reason = 'source_clock_after_receipt'
    elif row['frequency'] == 'quote':
        reason = 'missing_source_clock' if source is None else 'other_source_date' if day != local.date() else 'source_age_over_90min' if age > 5400 else 'clock_eligible'
    else:
        reason = 'weekend_receipt' if local.weekday() >= 5 else 'daily_older_than_5_calendar_days' if day < local.date()-timedelta(days=5) else 'clock_eligible'
    return {'first_possible_evaluation': at.isoformat(), 'receipt_local_date': local.date().isoformat(),
            'source_age_seconds_at_receipt': age, 'clock_eligible': reason == 'clock_eligible', 'clock_reason': reason}

def distribution(values):
    values = sorted(values)
    return {'count': len(values), 'min': min(values), 'median': statistics.median(values), 'max': max(values)} if values else {'count': 0, 'min': None, 'median': None, 'max': None}

def audit(payload):
    if payload['transaction_read_only'] != 'on':
        raise ValueError('Capture was not verified read-only')
    at = stamp(payload['captured_at'])
    today = at.astimezone(NY).date().isoformat()
    rows = payload['observations']
    if len({row['observation_id'] for row in rows}) != len(rows):
        raise ValueError('Duplicate observation identity')
    groups, facts = defaultdict(list), []
    for row in rows:
        if row['metric'] not in METRICS:
            raise ValueError('Unexpected metric')
        clock = eligibility(row)
        if stamp(clock['first_possible_evaluation']) > at:
            raise ValueError('Receipt after snapshot')
        fact = {key: row.get(key) for key in ['observation_id','metric','source','provider_identity','frequency','observation_date','source_at','first_seen_at','received_at']}
        fact.update(clock)
        fact['movement'] = movement(row)
        groups[(row['metric'], str(row['source']), row['provider_identity'], row['frequency'])].append(fact)
        facts.append(fact)
    streams = []
    for key, part in sorted(groups.items()):
        current = [row for row in part if row['observation_date'] == today]
        band = [row for row in part if (row['movement']['level'] or 0) > 0]
        current_band = [row for row in current if (row['movement']['level'] or 0) > 0]
        # Follow current source-date/clock ordering, not whichever old capture arrived last.
        latest = max(part, key=lambda row: (row['observation_date'], stamp(row['source_at']) if row['source_at'] else datetime.min.replace(tzinfo=timezone.utc), stamp(row['first_seen_at'])))
        changes = [row['movement']['change'] for row in current if row['movement']['available']]
        source_times = [stamp(row['source_at']) for row in current if row['source_at']]
        streams.append({'metric': key[0], 'source': key[1], 'provider_identity': key[2], 'frequency': key[3],
            'observation_rows': len(part), 'source_date_today_rows': len(current),
            'clock_reason_counts': dict(Counter(row['clock_reason'] for row in part)),
            'source_date_today_clock_reason_counts': dict(Counter(row['clock_reason'] for row in current)),
            'band_qualified_rows': len(band), 'band_qualified_clock_reason_counts': dict(Counter(row['clock_reason'] for row in band)),
            'source_date_today_band_qualified_rows': len(current_band),
            'source_date_today_band_qualified_clock_eligible_rows': sum(row['clock_eligible'] for row in current_band),
            'first_receipt_age_seconds_today': distribution([row['source_age_seconds_at_receipt'] for row in current if row['source_age_seconds_at_receipt'] is not None]),
            'source_date_today_change_range': [min(changes), max(changes)] if changes else None,
            'source_date_today_source_clock_range': [min(source_times).isoformat(), max(source_times).isoformat()] if source_times else None,
            'latest_observation_id': latest['observation_id'], 'latest_source_date': latest['observation_date'], 'latest_source_at': latest['source_at'],
            'latest_source_age_seconds_at_snapshot': (at-stamp(latest['source_at'])).total_seconds() if latest['source_at'] else None})
    notices = payload['notices']
    return {'captured_at': at.isoformat(), 'window_start': payload['window_start'], 'transaction_read_only': True,
        'ny_source_date': today, 'observation_count': len(rows), 'streams': streams,
        'actual_macro_notice_count_in_capture_window': len(notices),
        'band_qualified_rows': sum((r['movement']['level'] or 0) > 0 for r in facts),
        'band_qualified_clock_eligible_rows_at_first_receipt': sum((r['movement']['level'] or 0) > 0 and r['clock_eligible'] for r in facts),
        'source_date_today_band_qualified_rows': sum(r['observation_date'] == today and (r['movement']['level'] or 0) > 0 for r in facts),
        'source_date_today_band_qualified_clock_eligible_rows': sum(r['observation_date'] == today and (r['movement']['level'] or 0) > 0 and r['clock_eligible'] for r in facts),
        'limits': 'Observed receipt and band facts only. First-possible receipt eligibility is an upper bound; not exact worker call times, initialization/cursor replay, an equity forecasting test, or measured false-negative/false-positive rates.',
        'production_rules_changed': False}, facts

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capture', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result, facts = audit(json.loads(args.capture.read_text()))
    args.output.mkdir(mode=0o700, exist_ok=False)
    result['capture_sha256'] = hashlib.sha256(args.capture.read_bytes()).hexdigest()
    result['tool_sha256'] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    (args.output/'results.json').write_text(json.dumps(result, indent=2, allow_nan=False)+'\n')
    with (args.output/'observation_audit.jsonl').open('w') as stream:
        for fact in facts:
            stream.write(json.dumps(fact, sort_keys=True, allow_nan=False)+'\n')
    print(json.dumps({key: value for key, value in result.items() if key != 'streams'}, indent=2))

if __name__ == '__main__':
    main()
