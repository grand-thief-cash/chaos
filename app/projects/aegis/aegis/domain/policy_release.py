"""Paired official policy facts, independent from CPI and market movements."""
from collections import defaultdict
from copy import deepcopy
import math

from aegis.domain.macro_release import utc_time

LOWER = 'FED_POLICY_TARGET_LOWER'
UPPER = 'FED_POLICY_TARGET_UPPER'


def policy_view(journal, as_of):
    at = utc_time(as_of)
    grouped = defaultdict(list)
    for row in journal:
        if row['metric'] not in (LOWER, UPPER) or row['source'] != 'federalreserve' or row.get('actual') is None:
            continue
        if row.get('unit') != 'percent' or not math.isfinite(float(row['actual'])):
            continue
        if utc_time(row['scheduled_at']) > at or max(utc_time(row['first_seen_at']), utc_time(row['received_at'])) > at:
            continue
        grouped[utc_time(row['scheduled_at']).isoformat()].append(row)
    history = []
    for published, rows in sorted(grouped.items()):
        latest = {}
        for metric in (LOWER, UPPER):
            members = [row for row in rows if row['metric'] == metric]
            if members:
                latest[metric] = max(members, key=lambda row: (utc_time(row['first_seen_at']), utc_time(row['received_at']), row['observation_id']))
        newest = max(latest.values(), key=lambda row: (utc_time(row['first_seen_at']), utc_time(row['received_at'])))
        fact = (newest.get('raw_payload') or {}).get('source_row') or {}
        lower, upper = latest.get(LOWER), latest.get(UPPER)
        paired = bool(lower and upper and utc_time(lower['first_seen_at']) == utc_time(upper['first_seen_at'])
                      and all(((lower.get('raw_payload') or {}).get('source_row') or {}).get(key)
                              == ((upper.get('raw_payload') or {}).get('source_row') or {}).get(key)
                              for key in ('target_lower_percent', 'target_upper_percent', 'announced_change_bp', 'action', 'announced_at', 'provider_url')))
        # Preserve the newest stored bound; do not combine different revisions.
        if not paired:
            lower = newest if newest['metric'] == LOWER else None
            upper = newest if newest['metric'] == UPPER else None
        versions = {(utc_time(r['first_seen_at']).isoformat(),
                     r['raw_payload']['source_row'].get('target_lower_percent'),
                     r['raw_payload']['source_row'].get('target_upper_percent'),
                     r['raw_payload']['source_row'].get('announced_change_bp'),
                     r['raw_payload']['source_row'].get('action'))
                    for r in rows if isinstance((r.get('raw_payload') or {}).get('source_row'), dict)}
        history.append({'status': 'AVAILABLE' if paired else 'PARTIAL', 'announced_at': published,
                        'target_lower_percent': lower['actual'] if lower else None,
                        'target_upper_percent': upper['actual'] if upper else None,
                        'announced_change_bp': fact.get('announced_change_bp'), 'action': fact.get('action'),
                        'statement_url': fact.get('provider_url'), 'source': 'federalreserve',
                        'first_seen_at': newest['first_seen_at'],
                        'available_at': max(utc_time(r['received_at']) for r in latest.values()).isoformat(),
                        'lower_observation_id': lower['observation_id'] if lower else None,
                        'upper_observation_id': upper['observation_id'] if upper else None,
                        'revision_count': max(0, len(versions) - 1)})
    latest = deepcopy(history[-1]) if history else None
    return {'status': latest['status'] if latest else 'MISSING', 'latest': latest, 'history': history}
