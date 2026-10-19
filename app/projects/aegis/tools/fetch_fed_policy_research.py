"""Bounded official Fed/FRED captures for an offline numerical policy study."""
from datetime import date, datetime, timedelta, timezone
import argparse
import hashlib
import json
from pathlib import Path
import time

import requests
from study_fed_policy_facts import CALENDAR, FEED, calendar_statements


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--start', type=date.fromisoformat, required=True)
    parser.add_argument('--end', type=date.fromisoformat, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.start >= args.end or args.end > date.today():
        raise ValueError('Require a completed historical date range')
    args.output.mkdir(mode=0o700, exist_ok=False)
    plan = {'start': str(args.start), 'end': str(args.end),
            'written_before_capture_at': datetime.now(timezone.utc).isoformat(),
            'universe': 'Every HTML statement linked from the official FOMC calendar in range, plus the nearest prior statement for context',
            'checks': ['publisher date/URL/DST and available RSS clocks', 'announced numerical change versus consecutive target ranges',
                       'same target bounds in FRED within 0-3 subsequent calendar days'],
            'equity_description': 'Existing fixed SPX -1% and NDX -1.5% daily bands; same-day and next5 closes, no parameter search',
            'chronological_blocks': 'Three consecutive years from start; describe counts only, do not fit or rank rules',
            'limits': 'Current captures may reflect later page edits; daily returns are not intraday event attribution or pre-release knowledge',
            'external_mode': 'Read-only public official endpoints, no header/cookie/proxy changes; stop a publisher on401/403/429'}
    (args.output / 'plan.json').write_text(json.dumps(plan, indent=2) + '\n')
    manifest = {'capture_complete': False, 'requests': [], 'statements': [], 'errors': []}
    stopped = set()

    def checkpoint():
        (args.output / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')

    def capture(publisher, url, filename):
        if publisher in stopped:
            return None
        row = {'publisher': publisher, 'url': url, 'filename': filename}
        manifest['requests'].append(row)
        try:
            response = requests.get(url, timeout=(4, 20))
            row.update(status=response.status_code, captured_at=datetime.now(timezone.utc).isoformat(),
                       bytes=len(response.content), sha256=hashlib.sha256(response.content).hexdigest())
            (args.output / filename).write_bytes(response.content)
            if response.status_code in (401, 403, 429):
                stopped.add(publisher)
            response.raise_for_status()
            checkpoint()
            return row
        except Exception as error:
            row['error'] = type(error).__name__ + ': ' + str(error)
            manifest['errors'].append({'filename': filename, 'error': row['error']})
            checkpoint()
            return None

    checkpoint()
    calendar = capture('federalreserve', CALENDAR, 'calendar.html')
    if calendar is None:
        raise RuntimeError('Official calendar unavailable; see preserved manifest')
    try:
        selected = calendar_statements((args.output / 'calendar.html').read_text(encoding='utf-8-sig'), args.start, args.end)
    except Exception as error:
        manifest['errors'].append({'filename': 'calendar.html', 'error': type(error).__name__ + ': ' + str(error)})
        checkpoint()
        raise
    (args.output / 'universe.json').write_text(json.dumps(selected, indent=2) + '\n')
    if capture('federalreserve', FEED, 'monetary_feed.xml') is None:
        raise RuntimeError('Official RSS unavailable; see preserved manifest')
    for item in selected:
        time.sleep(.3)
        captured = capture('federalreserve', item['url'], 'statement-' + item['date'] + '.html')
        if captured:
            manifest['statements'].append(captured | {'context_only': item['context_only']})
        checkpoint()
        print(json.dumps({'date': item['date'], 'status': (captured or {}).get('status'), 'captured': len(manifest['statements']), 'expected': len(selected)}), flush=True)
        if 'federalreserve' in stopped:
            break
    context_start = date.fromisoformat(selected[0]['date']) - timedelta(days=3)
    url = 'https://fred.stlouisfed.org/graph/fredgraph.csv?id=DFEDTARL,DFEDTARU&cosd=' + str(context_start) + '&coed=' + str(args.end)
    fred = capture('fred', url, 'fed_target.csv')
    manifest['capture_complete'] = bool(fred and len(manifest['statements']) == len(selected) and not manifest['errors'])
    checkpoint()
    print(json.dumps({'capture_complete': manifest['capture_complete'], 'statements': len(manifest['statements']), 'errors': manifest['errors']}), flush=True)


if __name__ == '__main__':
    main()
