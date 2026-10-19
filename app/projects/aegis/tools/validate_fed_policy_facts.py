"""Independent source/Decimal checks of the saved FOMC numerical ledger."""
from bisect import bisect_left
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from html import unescape
import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
import re


def numeric(text):
    text = text.strip().replace('‑', '-').replace('–', '-')
    if '-' in text:
        whole, part = text.split('-')
        numerator, denominator = part.split('/')
        return Decimal(whole) + Decimal(numerator) / Decimal(denominator)
    if '/' in text:
        numerator, denominator = text.split('/')
        return Decimal(numerator) / Decimal(denominator)
    return Decimal(text)


def source_numbers(body):
    plain = ' '.join(unescape(re.sub('<[^>]*>', ' ', body)).split())
    clause = re.search(r'target range for the federal funds rate (.{0,150}?) percent\b', plain)[1]
    parts = clause.split(' to ')
    lower = numeric(parts[-2].removeprefix('at '))
    upper = numeric(parts[-1])
    amount = numeric(clause.removeprefix('by ').split(' percentage point')[0]) * 100 if clause.startswith('by ') else Decimal(0)
    before = plain[:plain.index('target range for the federal funds rate')]
    verb = before.rsplit('Committee decided to ', 1)[-1].strip().removesuffix(' the')
    direction = 1 if verb in ('raise', 'increase') else -1 if verb in ('lower', 'reduce', 'decrease') else 0
    return lower, upper, amount * direction


def market_points(path, end):
    result = []
    for row in json.loads(path.read_text())['rows']:
        if row.get('value') is not None and row['date'] <= end:
            result.append((row['date'], Decimal(str(row['value']))))
    return sorted(result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--result', type=Path, required=True)
    parser.add_argument('--market-input', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = json.loads(args.result.read_text())
    manifest = json.loads((args.input / 'manifest.json').read_text())
    facts = {}
    for item in manifest['statements']:
        body = (args.input / item['filename']).read_bytes()
        assert hashlib.sha256(body).hexdigest() == item['sha256']
        facts[item['url']] = source_numbers(body.decode('utf-8-sig'))
    curve = list(csv.DictReader(io.StringIO((args.input / 'fed_target.csv').read_text(encoding='utf-8-sig'))))
    markets = {name: market_points(args.market_input / filename, result['end'])
               for name, filename in [('SPX', 'SP500.json'), ('NDX', 'NASDAQ100.json')]}
    count = 0
    source_clock_checks = 0
    for event in result['events']:
        lo, hi, change = facts[event['provider_url']]
        assert [lo, hi, change] == [Decimal(str(event[key])) for key in ('target_lower_percent', 'target_upper_percent', 'announced_change_bp')]
        at = datetime.fromisoformat(event['announced_at'])
        raw = (args.input / ('statement-' + event['announcement_date_ny'] + '.html')).read_text(encoding='utf-8-sig')
        clock = re.search(r'For release at (\d+):(\d+) ([ap])\.m\. (EDT|EST)', raw)
        assert clock
        hour, minute, half, zone = clock.groups()
        offset = timezone(timedelta(hours=-4 if zone == 'EDT' else -5))
        day = date.fromisoformat(event['announcement_date_ny'])
        reference = datetime(day.year, day.month, day.day, int(hour) % 12 + (12 if half == 'p' else 0), int(minute), tzinfo=offset)
        assert reference == at
        source_clock_checks += 1
        expected = [row['observation_date'] for row in curve
                    if str(day) <= row['observation_date'] <= str(min(day + timedelta(days=3), date.fromisoformat(result['end'])))
                    and row['DFEDTARL'] not in ('', '.') and row['DFEDTARU'] not in ('', '.')
                    and Decimal(row['DFEDTARL']) == lo and Decimal(row['DFEDTARU']) == hi]
        assert expected and event['fred_matching_dates_within_3_calendar_days'] == expected
        for name, points in markets.items():
            days = [row[0] for row in points]
            index = bisect_left(days, str(day))
            actual = event['market_reactions'][name]
            assert index < len(points) and days[index] == str(day), name + ' statement day missing'
            current, prior = points[index][1], points[index - 1][1]
            expected_returns = {'same_day_close_return_pct': (current / prior - 1) * 100}
            future = [value for _, value in points[index + 1:index + 6]]
            assert len(future) == 5
            expected_returns.update(next_observed_session_close_return_pct=(future[0] / current - 1) * 100,
                                    next5_observed_sessions_close_return_pct=(future[-1] / current - 1) * 100,
                                    minimum_close_next5_return_pct=(min(future) / current - 1) * 100)
            for key, value in expected_returns.items():
                assert abs(Decimal(str(actual[key])) - value) < Decimal('1e-9')
                count += 1
    counts = Counter(event['action'] for event in result['events'])
    assert len(result['events']) == 24 and len(facts) == 25
    assert all(group['events'] == counts[group['action']] for group in result['groups'])
    proof = {'passed': True, 'statement_facts_independently_checked': len(result['events']),
             'prior_context_statements': len(facts) - len(result['events']), 'publisher_clocks_checked': source_clock_checks,
             'decimal_stock_returns_checked': count, 'action_counts': dict(counts),
             'result_sha256': hashlib.sha256(args.result.read_bytes()).hexdigest(),
             'validator_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
             'checks': result['checks'], 'scope': 'Independent raw-HTML range extraction, fixed-offset clocks, CSV bounds and Decimal close arithmetic; no forecast or live latency claim'}
    with args.output.open('x') as handle:
        handle.write(json.dumps(proof, indent=2, sort_keys=True) + '\n')
    print(json.dumps(proof, indent=2))


if __name__ == '__main__':
    main()
