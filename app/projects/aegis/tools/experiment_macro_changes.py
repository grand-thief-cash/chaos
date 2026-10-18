#!/usr/bin/env python3
"""Macro magnitude/frequency audit, with no stock outcomes or model fitting."""
from __future__ import annotations
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd


def changes(series, observations, unit):
    if observations not in (1, 5) or unit not in ('bp', 'percent'):
        raise ValueError('unsupported macro window/unit')
    if not series.index.is_unique or not series.index.is_monotonic_increasing:
        raise ValueError('source dates must be sorted and unique')
    previous = series.shift(observations)
    elapsed = pd.Series(series.index, index=series.index).diff(observations).dt.days
    if unit == 'bp':
        value = (series - previous) * 100
    else:
        value = (series / previous - 1) * 100
        value = value.where((previous > 0) & (series > 0))
    valid = np.isfinite(series) & np.isfinite(previous) & (elapsed <= (7 if observations == 1 else 14))
    return pd.DataFrame({'change': value.where(valid), 'elapsed_calendar_days': elapsed,
                         'gap_excluded': (elapsed > (7 if observations == 1 else 14))})


def magnitude_levels(values, low, high):
    if not 0 < low < high:
        raise ValueError('magnitude bands must be positive and increasing')
    magnitude = values.abs()
    levels = pd.Series(0, index=values.index, dtype='int64')
    levels.loc[magnitude + 1e-9 >= low] = 1
    levels.loc[magnitude + 1e-9 >= high] = 2
    return levels.where(values.notna())


def episode_events(values, levels):
    """One opening/upgrade per persistent five-observation directional move."""
    events, episodes = [], []
    active = None
    for day in values.index:
        value, level = values.loc[day], levels.loc[day]
        direction = 1 if value > 0 else -1 if value < 0 else 0
        if pd.isna(level) or level == 0 or (active and direction != active['direction']):
            if active:
                active['end_reason'] = 'DATA_GAP' if pd.isna(level) else 'BELOW_BAND' if level == 0 else 'REVERSED'
                episodes.append(active)
                active = None
        if pd.isna(level) or level == 0:
            continue
        if active is None:
            active = {'start': day.date().isoformat(), 'last': day.date().isoformat(),
                      'direction': direction, 'max_level': int(level), 'observations': 1}
            events.append({'date': day.date().isoformat(), 'direction': direction, 'transition': 'OPEN', 'level': int(level), 'change': float(value)})
        else:
            active['last'] = day.date().isoformat()
            active['observations'] += 1
            if level > active['max_level']:
                active['max_level'] = int(level)
                events.append({'date': day.date().isoformat(), 'direction': direction, 'transition': 'UPGRADE', 'level': int(level), 'change': float(value)})
    if active:
        episodes.append({**active, 'end_reason': 'END_OF_SAMPLE'})
    return events, episodes


def prior_percentile(values):
    """Percentile context only; the current observation cannot set its scale."""
    past = values.abs().shift(1).rolling(252, min_periods=126)
    return pd.DataFrame({'prior_abs_q95': past.quantile(.95), 'prior_abs_q99': past.quantile(.99)})


def window_summary(frame, events, episodes):
    valid = frame['change'].dropna()
    triggered = frame.loc[frame['level'] > 0]
    n = len(valid)
    event_dates = pd.to_datetime([e['date'] for e in events])
    return {'observations': n, 'gap_excluded': int(frame['gap_excluded'].sum()),
            'threshold_days': len(triggered), 'threshold_day_fraction': len(triggered) / n if n else None,
            'large_days': int((frame['level'] == 2).sum()),
            'up_days': int((triggered['change'] > 0).sum()), 'down_days': int((triggered['change'] < 0).sum()),
            'absolute_quantiles': {str(q): float(valid.abs().quantile(q)) for q in (.5, .9, .95, .99)} if n else {},
            'episode_events': len(events), 'episodes': len(episodes),
            'max_episode_observations': max((e['observations'] for e in episodes), default=0),
            'event_within7calendar_days_of_prior': int(((event_dates[1:] - event_dates[:-1]).days <= 7).sum()) if len(event_dates) > 1 else 0}


def run(cache, registration, output):
    output.mkdir(parents=True, exist_ok=False)
    spec = json.loads(registration.read_text())
    records, daily_frames = {}, []
    for metric, code in spec['sources'].items():
        path = cache / (code + '.json')
        if not path.exists():
            records[metric] = {'available': False, 'reason': 'retained source missing'}
            continue
        body = json.loads(path.read_text())
        source = pd.DataFrame(body['rows'])
        source['date'] = pd.to_datetime(source['date'])
        source = source.sort_values('date')
        if source['date'].duplicated().any():
            raise ValueError('source has duplicate dates: ' + code)
        series = source.set_index('date')['value'].astype(float)
        if spec.get('analysis_start'):
            series = series.loc[spec['analysis_start']:]
        if series.empty:
            records[metric] = {'available': False, 'reason': 'no source observations in declared analysis period'}
            continue
        config = spec['fixed_candidates'][metric]
        windows = {}
        for window, label in ((1, 'daily'), (5, 'five_observations')):
            frame = changes(series, window, config['unit'])
            frame['level'] = magnitude_levels(frame['change'], *config[label])
            frame = frame.join(prior_percentile(frame['change']))
            events, episodes = episode_events(frame['change'], frame['level'])
            annual = {}
            for year in range(2019, 2027):
                annual_frame = frame.loc[frame.index.year == year]
                selected = [e for e in events if e['date'].startswith(str(year))]
                selected_episodes = [e for e in episodes if e['start'].startswith(str(year))]
                annual[str(year)] = window_summary(annual_frame, selected, selected_episodes)
            windows[label] = {'bands': config[label], 'unit': config['unit'],
                              'full': window_summary(frame, events, episodes), 'annual': annual}
            (output / f'{metric}-{label}-events.json').write_text(json.dumps({'events': events, 'episodes': episodes}, indent=2) + '\n')
            csv_frame = frame.reset_index().assign(metric=metric, window_source_observations=window)
            daily_frames.append(csv_frame)
        records[metric] = {'available': True, 'series': code, 'source': body.get('source'), 'url': body.get('url'),
                           'input_sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
                           'first': series.index[0].date().isoformat(), 'last': series.index[-1].date().isoformat(),
                           'windows': windows}
        print(json.dumps({'metric': metric, 'daily': windows['daily']['full'], 'five_observations': windows['five_observations']['full']}), flush=True)
    pd.concat(daily_frames, ignore_index=True).to_csv(output / 'changes.csv', index=False)
    result = {'at': datetime.now(timezone.utc).isoformat(), 'registration': spec,
              'registration_sha256': hashlib.sha256(registration.read_bytes()).hexdigest(),
              'metrics': records, 'equity_outcomes_used': False, 'production_rule_changed': False}
    (output / 'results.json').write_text(json.dumps(result, indent=2, allow_nan=False) + '\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('cache', 'registration', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    args = parser.parse_args()
    run(args.cache, args.registration, args.output)
