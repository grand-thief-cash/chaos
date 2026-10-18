"""Select actual quote/release inputs; ledger validates facts and deduplicates."""
from datetime import datetime, time, timedelta
import math
from zoneinfo import ZoneInfo
from aegis.domain.macro_release import release_view, utc_time
from aegis.domain.us_cash_calendar import is_cash_session, close_hour

RULE_VERSION='R35_EVENT_FACTS_V1'
MACRO_RULE_VERSION='MACRO_CHANGES_V1'
EMPLOYMENT_METRICS={'NFP_PAYROLL_CHANGE_SA','UNEMPLOYMENT_RATE_SA'}


def candidates(observations, releases, as_of):
    at=utc_time(as_of);ny=at.astimezone(ZoneInfo('America/New_York'))
    result=[]
    # Submit independent source streams, including below-band observations to
    # initialize a persisted baseline. The ledger owns all threshold/dedup work.
    for row in observations:
        if row['metric'] not in {'US2Y','US10Y','US30Y','BRENT','DXY'}:continue
        clocks=[utc_time(row['first_seen_at']),utc_time(row['received_at'])]
        if row.get('source_at'):clocks.append(utc_time(row['source_at']))
        if max(clocks)>at:continue
        result.append(dict(kind='MACRO_CHANGE',observation_id=row['observation_id'],evaluated_at=at.isoformat(),ruleset_version=MACRO_RULE_VERSION))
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
    result.extend(release_candidates(releases,at,employment=False))
    result.extend(release_candidates(releases,at,employment=True))
    return result


def release_candidates(releases,at,*,employment):
    releases=[r for r in releases if (r['metric'] in EMPLOYMENT_METRICS if employment else r['metric'].startswith('CPI_'))]
    prepare_kind,actual_kind,version=('ECON_PREPARE','ECON_ACTUAL','MACRO_RELEASES_V1') if employment else ('CPI_PREPARE','CPI_ACTUAL',RULE_VERSION)
    result=[]
    views=[release_view(releases,key,at) for key in sorted({r['event_key'] for r in releases})]
    views=[view for view in views if view]
    preparation=[v for v in views if at<utc_time(v['scheduled_at'])<=at+timedelta(minutes=30)]
    # One preparation notice per scheduled release, even with four metrics/sources.
    for scheduled in sorted({v['scheduled_at'] for v in preparation}):
        selected=next(v for v in preparation if v['scheduled_at']==scheduled)
        rows=[r for r in releases if r['event_key']==selected['event_key'] and max(utc_time(r['first_seen_at']),utc_time(r['received_at']))<=at]
        row=max(rows,key=lambda r:utc_time(r['first_seen_at']))
        result.append(dict(kind=prepare_kind,observation_id=row['observation_id'],evaluated_at=at.isoformat(),ruleset_version=version))
    actual=[v for v in views if v['actual'] is not None]
    latest=max((v['scheduled_at'] for v in actual),default=None)
    for view in actual:
        if view['scheduled_at']!=latest:continue
        eligible=[r for r in releases if r['event_key']==view['event_key'] and r['actual'] is not None
            and utc_time(r['first_seen_at'])>=utc_time(r['scheduled_at']) and max(utc_time(r['first_seen_at']),utc_time(r['received_at']))<=at]
        row=max(eligible,key=lambda r:utc_time(r['first_seen_at']))
        revised=view['actual_revision_count']>0 or view.get('previous_revision_count',0)>0
        if at-utc_time(row['scheduled_at'])>timedelta(days=1) and not (revised and at-utc_time(row['first_seen_at'])<=timedelta(days=1)):continue
        priors=[r for r in releases if r['event_key']==view['event_key'] and r['consensus'] is not None
            and max(utc_time(r['first_seen_at']),utc_time(r['received_at']))<utc_time(row['scheduled_at'])]
        same=[r for r in priors if r['source']==row['source']]
        prior=max(same or priors,key=lambda r:utc_time(r['first_seen_at'])) if priors else None
        result.append(dict(kind=actual_kind,observation_id=row['observation_id'],consensus_observation_id=prior['observation_id'] if prior else None,
            evaluated_at=at.isoformat(),ruleset_version=version))
    return result
