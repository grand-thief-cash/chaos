"""Select actual quote/release inputs; ledger validates facts and deduplicates."""
from datetime import datetime, time, timedelta
import math
from zoneinfo import ZoneInfo
from aegis.domain.macro_release import release_view, utc_time
from aegis.domain.us_cash_calendar import is_cash_session, close_hour

RULE_VERSION='R35_EVENT_FACTS_V1'


def candidates(observations, releases, as_of):
    at=utc_time(as_of);ny=at.astimezone(ZoneInfo('America/New_York'))
    result=[]
    market_window=is_cash_session(ny.date()) and time(9,30)<=ny.time()<=time(close_hour(ny.date())+1)
    if market_window:
        quotes={}
        for row in observations:
            if row['metric'] not in ('SPX','NDX') or row['frequency']!='quote':continue
            if row['observation_date']!=ny.date().isoformat() or not row.get('source_at'):continue
            if row.get('baseline_kind')!='previous_close' or row.get('baseline_value') is None:continue
            value,prior=float(row['value']),float(row['baseline_value'])
            if not math.isfinite(value) or not math.isfinite(prior) or prior<=0:continue
            if (value/prior-1)*100> -{'SPX':1.,'NDX':1.5}[row['metric']]+1e-12:continue
            if max(utc_time(row['first_seen_at']),utc_time(row['received_at']),utc_time(row['source_at']))>at:continue
            source=utc_time(row['source_at']).astimezone(ZoneInfo('America/New_York'))
            if source.date()!=ny.date() or source.time()<time(9,30):continue
            old=quotes.get(row['metric'])
            if old is None or (utc_time(row['source_at']),utc_time(row['first_seen_at']))>(utc_time(old['source_at']),utc_time(old['first_seen_at'])):quotes[row['metric']]=row
        result += [dict(kind='INTRADAY',observation_id=row['observation_id'],evaluated_at=at.isoformat(),ruleset_version=RULE_VERSION) for row in quotes.values()]
    views=[release_view(releases,key,at) for key in sorted({r['event_key'] for r in releases})]
    views=[view for view in views if view]
    preparation=[v for v in views if at<utc_time(v['scheduled_at'])<=at+timedelta(minutes=30)]
    # One preparation notice per scheduled release, even with four metrics/sources.
    for scheduled in sorted({v['scheduled_at'] for v in preparation}):
        selected=next(v for v in preparation if v['scheduled_at']==scheduled)
        rows=[r for r in releases if r['event_key']==selected['event_key'] and max(utc_time(r['first_seen_at']),utc_time(r['received_at']))<=at]
        row=max(rows,key=lambda r:utc_time(r['first_seen_at']))
        result.append(dict(kind='CPI_PREPARE',observation_id=row['observation_id'],evaluated_at=at.isoformat(),ruleset_version=RULE_VERSION))
    actual=[v for v in views if v['actual'] is not None]
    latest=max((v['scheduled_at'] for v in actual),default=None)
    for view in actual:
        if view['scheduled_at']!=latest:continue
        eligible=[r for r in releases if r['event_key']==view['event_key'] and r['actual'] is not None
            and utc_time(r['first_seen_at'])>=utc_time(r['scheduled_at']) and max(utc_time(r['first_seen_at']),utc_time(r['received_at']))<=at]
        row=max(eligible,key=lambda r:utc_time(r['first_seen_at']))
        if at-utc_time(row['scheduled_at'])>timedelta(days=1) and not (view['actual_revision_count']>0 and at-utc_time(row['first_seen_at'])<=timedelta(days=1)):continue
        priors=[r for r in releases if r['event_key']==view['event_key'] and r['consensus'] is not None
            and max(utc_time(r['first_seen_at']),utc_time(r['received_at']))<utc_time(row['scheduled_at'])]
        same=[r for r in priors if r['source']==row['source']]
        prior=max(same or priors,key=lambda r:utc_time(r['first_seen_at'])) if priors else None
        result.append(dict(kind='CPI_ACTUAL',observation_id=row['observation_id'],consensus_observation_id=prior['observation_id'] if prior else None,
            evaluated_at=at.isoformat(),ruleset_version=RULE_VERSION))
    return result
