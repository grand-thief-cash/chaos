"""Offline FOMC numerical-fact study, with source clocks and no fitted thresholds."""
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from email.utils import parsedate_to_datetime
from fractions import Fraction
import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
import re
from urllib.parse import urljoin, urlsplit
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
from experiment_macro_event_ledger import sorted_points, stock_reactions

CALENDAR = 'https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm'
FEED = 'https://www.federalreserve.gov/feeds/press_monetary.xml'
NY = ZoneInfo('America/New_York')
NUMBER = r'(?:\d+\s*[- ]\s*\d+/\d+|\d+/\d+|\d+(?:\.\d+)?)'
NUMERIC_DASHES = str.maketrans({'\u2010': '-', '\u2011': '-', '\u2012': '-', '\u2013': '-', '\u2212': '-'})
DECISION = re.compile(
    r'\bCommittee decided to (?P<action>raise|increase|lower|reduce|decrease|maintain|keep) '
    r'the target range for the federal funds rate '
    r'(?:(?:by (?P<amount>' + NUMBER + r') percentage points? to)|at|to) '
    r'(?P<lower>' + NUMBER + r') to (?P<upper>' + NUMBER + r') percent\b', re.I)


def canonical_statement(url):
    parsed = urlsplit(url)
    match = re.fullmatch(r'/newsevents/pressreleases/monetary(\d{8})a\.htm', parsed.path)
    if parsed.scheme != 'https' or parsed.hostname != 'www.federalreserve.gov' or parsed.query or parsed.fragment or not match:
        raise ValueError('Not a canonical Fed statement URL')
    return datetime.strptime(match[1], '%Y%m%d').date()


def fraction(text):
    text = text.strip().translate(NUMERIC_DASHES)
    mixed = re.fullmatch(r'(\d+)\s*[- ]\s*(\d+)/(\d+)', text)
    try:
        value = Fraction(int(mixed[1])) + Fraction(int(mixed[2]), int(mixed[3])) if mixed else Fraction(text)
    except (ValueError, ZeroDivisionError) as error:
        raise ValueError('Invalid policy percentage') from error
    if not 0 <= value <= 100:
        raise ValueError('Policy percentage outside percentage units')
    return value


def calendar_statements(html, start, end):
    soup = BeautifulSoup(html, 'html.parser')
    found = {}
    for link in soup.select('a[href]'):
        if link.get_text(' ', strip=True).upper() != 'HTML':
            continue
        # Keep the visible Statement: field separate from Minutes: and notes.
        parent = link.parent
        label = ' '.join(str(t).strip() for t in parent.find_all(string=True, recursive=False))
        label += ' ' + ' '.join(t.get_text(' ', strip=True) for t in parent.find_all('strong', recursive=False))
        if not re.search(r'\bStatement\s*:', label):
            continue
        url = urljoin(CALENDAR, link['href'])
        day = canonical_statement(url)
        if day in found and found[day] != url:
            raise ValueError('Ambiguous official statement date')
        found[day] = url
    if not found:
        raise ValueError('No official statement links found')
    selected = {day: url for day, url in found.items() if start <= day <= end}
    earlier = [day for day in found if day < start]
    if earlier:
        prior = max(earlier)
        selected[prior] = found[prior]
    return [{'date': str(day), 'url': selected[day], 'context_only': day < start} for day in sorted(selected)]


def rss_statements(xml):
    result = {}
    for item in ET.fromstring(xml).findall('./channel/item'):
        if item.findtext('title') != 'Federal Reserve issues FOMC statement':
            continue
        url = item.findtext('link')
        day = canonical_statement(url)
        at = parsedate_to_datetime(item.findtext('pubDate'))
        if at.tzinfo is None or at.astimezone(NY).date() != day:
            raise ValueError('RSS statement date/time mismatch')
        result[url] = at.astimezone(timezone.utc).isoformat()
    return result


def parse_statement(html, url, captured_at, rss_at=None):
    day = canonical_statement(url)
    captured = datetime.fromisoformat(captured_at.replace('Z', '+00:00'))
    if captured.tzinfo is None:
        raise ValueError('Capture needs an explicit timezone')
    soup = BeautifulSoup(html, 'html.parser')
    article = soup.select_one('#article')
    if article is None:
        raise ValueError('Fed article missing')
    title = article.select_one('h3.title')
    dates = article.select('.article__time')
    clocks = article.select('.releaseTime')
    if not title or title.get_text(' ', strip=True) != 'Federal Reserve issues FOMC statement' or len(dates) != 1 or len(clocks) != 1:
        raise ValueError('Not an unambiguous FOMC statement')
    if datetime.strptime(dates[0].get_text(' ', strip=True), '%B %d, %Y').date() != day:
        raise ValueError('Statement URL and publisher date differ')
    clock = re.match(r'For release at (\d{1,2}):(\d{2}) ([ap])\.m\. (EDT|EST)\b', clocks[0].get_text(' ', strip=True))
    if not clock:
        raise ValueError('No explicit publisher release clock')
    hour, minute, half, zone = clock.groups()
    if not 1 <= int(hour) <= 12 or not 0 <= int(minute) <= 59:
        raise ValueError('Invalid publisher release clock')
    announced = datetime(day.year, day.month, day.day, int(hour) % 12 + (12 if half == 'p' else 0), int(minute), tzinfo=NY)
    if announced.tzname() != zone:
        raise ValueError('Publisher timezone conflicts with its date')
    at = announced.astimezone(timezone.utc)
    if at > captured:
        raise ValueError('Policy announcement is in the future of capture')
    if rss_at is not None and at != datetime.fromisoformat(rss_at.replace('Z', '+00:00')):
        raise ValueError('RSS and statement release clocks differ')
    text = ' '.join(article.get_text(' ', strip=True).split()).translate(NUMERIC_DASHES)
    decisions = list(DECISION.finditer(text))
    if len(decisions) != 1:
        raise ValueError('Target range decision missing or ambiguous')
    match = decisions[0]
    lower, upper = fraction(match['lower']), fraction(match['upper'])
    if lower >= upper:
        raise ValueError('Invalid target range order')
    action = match['action'].lower()
    direction = 1 if action in ('raise', 'increase') else -1 if action in ('lower', 'reduce', 'decrease') else 0
    amount = fraction(match['amount']) if match['amount'] else None
    if direction and (amount is None or amount <= 0):
        raise ValueError('Changed policy has no explicit positive adjustment')
    if not direction and amount is not None:
        raise ValueError('Hold statement has a contradictory adjustment')
    return {'announcement_date_ny': str(day), 'announced_at': at.isoformat(),
            'first_captured_at': captured.astimezone(timezone.utc).isoformat(),
            'historical_capture_after_publication': captured > at,
            'target_lower_percent': float(lower), 'target_upper_percent': float(upper),
            'announced_change_bp': float((amount or 0) * 100 * direction),
            'action': 'HIKE' if direction > 0 else 'CUT' if direction < 0 else 'HOLD',
            'source': 'federalreserve', 'provider_url': url, 'rss_clock_crosscheck': rss_at is not None,
            'decoded_text_sha256': hashlib.sha256(html.encode()).hexdigest()}


def target_curve(csv_text):
    rows = []
    seen = set()
    for row in csv.DictReader(io.StringIO(csv_text)):
        day = date.fromisoformat(row['observation_date'])
        if day in seen:
            raise ValueError('Duplicate FRED policy date')
        seen.add(day)
        if row['DFEDTARL'] in ('', '.') or row['DFEDTARU'] in ('', '.'):
            continue
        lower, upper = Decimal(row['DFEDTARL']), Decimal(row['DFEDTARU'])
        if not lower.is_finite() or not upper.is_finite() or lower >= upper:
            raise ValueError('Invalid FRED target range')
        rows.append((day, lower, upper))
    return sorted(rows)


def analyze(events, curve, markets, start, end):
    events = sorted(events, key=lambda row: row['announced_at'])
    if len({e['announced_at'] for e in events}) != len(events):
        raise ValueError('Duplicate policy announcement')
    ledger, previous = [], None
    for original in events:
        event = dict(original)
        day = date.fromisoformat(event['announcement_date_ny'])
        lower, upper = Decimal(str(event['target_lower_percent'])), Decimal(str(event['target_upper_percent']))
        event['prior_statement_date'] = previous['announcement_date_ny'] if previous else None
        event['range_change_check'] = None if previous is None else all(
            (Decimal(str(event['target_' + key + '_percent'])) - Decimal(str(previous['target_' + key + '_percent']))) * 100
            == Decimal(str(event['announced_change_bp'])) for key in ('lower', 'upper'))
        matches = [str(d) for d, lo, hi in curve if day <= d <= min(day + timedelta(days=3), end) and lo == lower and hi == upper]
        event['fred_matching_dates_within_3_calendar_days'] = matches
        event['fred_range_crosscheck'] = bool(matches)
        event['market_reactions'] = {name: stock_reactions(points, day) for name, points in markets.items()}
        previous = event
        if start <= day <= end:
            event['chronological_block'] = 1 + int(day >= start.replace(year=start.year + 1)) + int(day >= start.replace(year=start.year + 2))
            ledger.append(event)
    if not ledger:
        raise ValueError('No policy statements inside the study window')
    groups = []
    for action in ('HIKE', 'CUT', 'HOLD'):
        rows = [event for event in ledger if event['action'] == action]
        group = {'action': action, 'events': len(rows), 'by_chronological_block': dict(sorted(Counter(e['chronological_block'] for e in rows).items()))}
        for name, limit in (('SPX', -1.), ('NDX', -1.5)):
            reactions = [event['market_reactions'][name] for event in rows if name in event['market_reactions']]
            values = [row['same_day_close_return_pct'] for row in reactions if row['same_day_close_return_pct'] is not None]
            group[name] = {'same_day_available': len(values), 'same_day_declines': sum(value < 0 for value in values),
                           'same_day_at_or_below_fixed_existing_band': sum(value <= limit for value in values), 'band_pct': limit,
                           'next5_complete': sum(row['complete_next5'] for row in reactions)}
        groups.append(group)
    return {'scope': 'Official calendar-linked FOMC statement numerical facts; current captures of archives, descriptive equity co-movement only',
            'start': str(start), 'end': str(end), 'events': ledger, 'groups': groups,
            'checks': {'all_statement_range_changes_match_announced_adjustments': all(e['range_change_check'] is True for e in ledger),
                       'all_targets_match_fred_within_3_days': all(e['fred_range_crosscheck'] for e in ledger)},
            'no_fitted_thresholds': True, 'no_downside_probability_estimate': True,
            'timing_limit': 'Daily stock returns contain pre-14:00 moves. This study cannot attribute a whole day to FOMC or measure intraday warning lead time.'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--market-input', type=Path, required=True)
    parser.add_argument('--spx-series', choices=['SPX', 'SP500'], default='SPX',
                        help='Explicit whole-series selection: legacy database SPX or captured FRED SP500; no pointwise mixing')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    plan = json.loads((args.input / 'plan.json').read_text())
    manifest = json.loads((args.input / 'manifest.json').read_text())
    assert manifest['capture_complete'] and not manifest['errors']
    for item in manifest['requests']:
        assert item['status'] == 200
        assert hashlib.sha256((args.input / item['filename']).read_bytes()).hexdigest() == item['sha256']
    rss = rss_statements((args.input / 'monetary_feed.xml').read_bytes())
    events = []
    for item in manifest['statements']:
        body = (args.input / item['filename']).read_bytes()
        assert hashlib.sha256(body).hexdigest() == item['sha256']
        event = parse_statement(body.decode('utf-8-sig'), item['url'], item['captured_at'], rss.get(item['url']))
        event['response_sha256'] = item['sha256']
        events.append(event)
    start, end = date.fromisoformat(plan['start']), date.fromisoformat(plan['end'])
    curve = target_curve((args.input / 'fed_target.csv').read_text(encoding='utf-8-sig'))
    expected = calendar_statements((args.input / 'calendar.html').read_text(encoding='utf-8-sig'), start, end)
    assert {row['url'] for row in expected} == {row['url'] for row in manifest['statements']}
    markets, input_hashes, sources = {}, {}, {}
    for name, filename in [('SPX', args.spx_series + '.json'), ('NDX', 'NASDAQ100.json')]:
        path = args.market_input / filename
        data = json.loads(path.read_text())
        markets[name] = sorted_points(data['rows'], end)
        sources[name] = {key: data[key] for key in ('series', 'source', 'url', 'retrieved_at', 'sha256') if key in data}
        input_hashes[str(path)] = hashlib.sha256(path.read_bytes()).hexdigest()
    result = analyze(events, curve, markets, start, end)
    result['market_sources'] = sources
    result['input_hashes'] = input_hashes | {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in args.input.iterdir() if p.is_file()}
    result['tool_sha256'] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    args.output.mkdir(mode=0o700, exist_ok=False)
    (args.output / 'results.json').write_text(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'events': len(result['events']), 'groups': result['groups'], 'checks': result['checks']}, indent=2))


if __name__ == '__main__':
    main()
