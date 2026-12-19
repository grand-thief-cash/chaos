"""Same-stream weekly facts; these are context, never new alert thresholds."""
from datetime import date, timedelta
from decimal import Decimal
import math

from aegis.domain.macro_release import utc_time

RATE_METRICS = {'US2Y', 'US10Y', 'US30Y'}
UNITS = {**dict.fromkeys(RATE_METRICS, 'percent'),
         'BRENT': 'usd_per_barrel', 'DXY': 'index_points'}


def week_start(session):
    day = date.fromisoformat(session)
    return day - timedelta(days=day.weekday())


def weekly_context(latest, rows, *, as_of, session, complete=True):
    """Compare the latest value with the last observed source day before Monday.

    Quotes use the last *observed* quote on that source day, not a fabricated
    close/settlement. A holiday can move the anchor back to Thursday. The exact
    endpoints, original clocks and identities remain visible. Later received
    source revisions cannot change a historical as-of result.
    """
    if not latest or latest.get('metric') not in UNITS:
        return {'status': 'MISSING_CURRENT', 'weekly': None}
    metric = latest['metric']
    result = {'status': 'MISSING_BASELINE', 'weekly': None,
              'source': latest['source'], 'provider_identity': latest['provider_identity'],
              'frequency': latest['frequency'], 'as_of': utc_time(as_of).isoformat()}
    if not complete:
        return {**result, 'status': 'INCOMPLETE_HISTORY'}
    at = utc_time(as_of)
    monday = week_start(session)
    if latest['observation_date'] < monday.isoformat():
        return {**result, 'status': 'OLDER_OBSERVATION'}
    identity = tuple(latest.get(k) for k in ('metric', 'source', 'provider_identity', 'frequency', 'unit'))

    def valid(row):
        try:
            if tuple(row.get(k) for k in ('metric', 'source', 'provider_identity', 'frequency', 'unit')) != identity:
                return False
            if row['unit'] != UNITS[metric] or row['observation_date'] > session:
                return False
            if utc_time(row['received_at']) > at or utc_time(row.get('first_seen_at', row['received_at'])) > at:
                return False
            if row.get('source_at') and utc_time(row['source_at']) > at:
                return False
            if row['frequency'] == 'quote' and not row.get('source_at'):
                return False
            value = float(row['value'])
            return math.isfinite(value) and (metric in RATE_METRICS or value > 0)
        except (KeyError, TypeError, ValueError):
            return False

    if not valid(latest):
        return {**result, 'status': 'INVALID_CURRENT'}
    anchors = [r for r in rows if valid(r) and r['observation_date'] < monday.isoformat()
               and date.fromisoformat(r['observation_date']).weekday() < 5
               and (monday - date.fromisoformat(r['observation_date'])).days <= 4]
    if not anchors:
        return result
    baseline = max(anchors, key=lambda r: (r['observation_date'],
        utc_time(r['source_at']) if r.get('source_at') else utc_time(r['observation_date']+'T00:00:00Z'),
        utc_time(r['received_at']), r.get('observation_id', '')))
    a, b = Decimal(str(latest['value'])), Decimal(str(baseline['value']))
    value = (a-b)*100 if metric in RATE_METRICS else (a/b-1)*100
    return {**result, 'status': 'AVAILABLE', 'weekly': {
        'value': float(value), 'unit': 'bp' if metric in RATE_METRICS else 'percent',
        'start_date': baseline['observation_date'], 'end_date': latest['observation_date'],
        'baseline_value': float(b), 'current_value': float(a),
        'baseline_observation_id': baseline.get('observation_id'),
        'current_observation_id': latest.get('observation_id'),
        'baseline_source_at': baseline.get('source_at'), 'current_source_at': latest.get('source_at'),
        'baseline_received_at': baseline['received_at'], 'current_received_at': latest['received_at'],
        'basis': 'LAST_OBSERVED_QUOTE' if latest['frequency'] == 'quote' else 'DAILY_OBSERVATION',
    }}
