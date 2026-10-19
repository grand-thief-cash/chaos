"""Official FOMC numerical decisions with publisher clocks and paired bounds.

The pure grammar is verified against the R63 official-statement corpus. Capture
receipts remain distinct from the formal announcement timestamp.
"""
from datetime import datetime, timezone
from decimal import Decimal
from email.utils import parsedate_to_datetime
from fractions import Fraction
import hashlib
import re
from urllib.parse import urlsplit
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
import requests
from artemis.services import cpi_release_sources as common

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


POLICY_METRICS = ('FED_POLICY_TARGET_LOWER', 'FED_POLICY_TARGET_UPPER')


def policy_rows(body, captured, url, rss_at, metadata=None):
    captured = common.timestamp(captured).isoformat()
    fact = parse_statement(body, url, captured, rss_at)
    rows = []
    for metric, key in zip(POLICY_METRICS, ('target_lower_percent', 'target_upper_percent')):
        value = fact[key]
        previous = float(Decimal(str(value)) - Decimal(str(fact['announced_change_bp'])) / 100)
        rows.append({'metric': metric, 'unit': 'percent', 'source': 'federalreserve',
                     'reference_period': None, 'scheduled_at': fact['announced_at'],
                     'source_actual_updated_at': fact['announced_at'], 'first_seen_at': captured,
                     'actual': value, 'previous': previous, 'consensus': None,
                     'source_title': 'Federal Reserve FOMC target ' + ('lower' if key.endswith('lower_percent') else 'upper'),
                     'raw_payload': {**(metadata or {}), 'source_row': dict(fact),
                                     'publication_time_basis': 'official_statement_and_rss',
                                     'previous_basis': 'actual_minus_official_announced_adjustment'}})
    return rows


def collect(*, state=None, get=requests.get, clock=common.utc_now):
    state = state if state is not None else common.CaptureState()
    rows, errors = [], {}
    try:
        feed = common.fetch('federalreserve', FEED, None, state, get, clock, 45,
                            decode=lambda response: response.content.decode('utf-8-sig'))
        published = rss_statements(feed['payload'])
        choices = [(common.timestamp(at), url) for url, at in published.items()
                   if common.timestamp(at) <= common.timestamp(clock())]
        if not choices:
            raise ValueError('Official RSS has no published FOMC statement')
        _, url = max(choices)
        item = common.fetch('federalreserve', url, None, state, get, clock, 45,
                            decode=lambda response: response.content.decode('utf-8-sig'))
        rows = policy_rows(item['payload'], item['captured_at'], url, published[url], item['metadata'])
    except Exception as error:
        errors['federalreserve'] = type(error).__name__ + ': ' + str(error)
    return rows, {'source_errors': errors, 'capture_count': len(rows), 'cache_errors': state.cache_errors}
