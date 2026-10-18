#!/usr/bin/env python3
"""R26: acute severity transitions over unchanged R11 continuous episodes."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import sys

import pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aegis.domain.pressure_lifecycle import advance_daily
from audit_notification_bundles import bundle_events, payload_hash
from audit_pressure_state_lifecycle import audit
from evaluate_us_macro_signals import load, delayed
from experiment_cumulative_pressure import states
from experiment_price_recovery import recovery_states
from experiment_pressure_states import PARAMS, summarize
from validate_tail_risk import episode_report


def replay(prices, raw, asset, daily):
    state = None
    rows = []
    events = []
    for i, (at, price) in enumerate(prices.items()):
        state, new = advance_daily(
            state, asset=asset, session=str(at.date()), close=float(price),
            previous_close=float(prices.iloc[max(0, i - 1)]),
            signal=bool(raw.loc[at]), daily_trigger=daily, finalized=True)
        kinds = {x['transition'] for x in new}
        rows.append({**state, 'opened': 'OPEN' in kinds,
                     'upgraded': 'UPGRADE' in kinds, 'resolved': 'RESOLVE' in kinds})
        events.extend(new)
    return pd.DataFrame(rows, index=prices.index), events


def annual_workload(state):
    return [{'year': int(year), 'cash_sessions': len(s),
             'opens': int(s.opened.sum()), 'upgrades': int(s.upgraded.sum()),
             'pushes_per_21_sessions': float((s.opened | s.upgraded).sum() / (len(s) / 21)),
             'status_events_per_21_sessions': float((s.opened | s.upgraded | s.resolved).sum() / (len(s) / 21)),
             'active_days_pct': float(s.active.mean() * 100),
             'pressure_days_pct': float((s.phase == 'PRESSURE').mean() * 100),
             'repair_days_pct': float((s.phase == 'RECOVERING').mean() * 100)}
            for year, s in state.groupby(state.index.year)]


def run(cache, registration, output):
    output.mkdir(parents=True, exist_ok=False)
    spec = json.loads(registration.read_text())
    spec['registration_sha256'] = hashlib.sha256(registration.read_bytes()).hexdigest()
    spec['input_hashes'] = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                            for p in cache.glob('*.json')}
    (output / 'specification.json').write_text(json.dumps(spec, indent=2))
    spx = load(cache, 'SP500').combine_first(load(cache, 'SPX')).sort_index().loc['2010':]
    prices = {'SPX': spx, 'NDX': load(cache, 'NASDAQ100').loc['2010':],
              'SOX': load(cache, 'NASDAQSOX').loc['2010':]}
    vix = load(cache, 'VIX')
    results = {}
    all_events = []
    for asset, p in prices.items():
        prm = PARAMS[asset]
        raw = states(p, 2., prm['daily'], True).raw
        if asset == 'NDX':
            change = delayed(vix.diff(), p.index, 1)
            raw |= (change >= change.loc[:'2018'].quantile(.95)) & (p.pct_change(5, fill_method=None) < 0)
        baseline = recovery_states(p, raw, .5)
        st, events = replay(p, raw, asset, prm['daily'])
        main = st.loc['2019':]
        base_main = baseline.loc[main.index]
        identical = bool(((main.level > 0) == (base_main.level > 0)).all()
                         and (main.opened == base_main.opened).all()
                         and (main.resolved == base_main.resolved).all())
        labels = episode_report(p.loc['2019':], raw, -prm['deep'] / 100)['details']
        lifecycle = audit(labels, st)
        m = summarize(p.loc[main.index], main, prm['deep'])
        m.update(lifecycle=lifecycle, unchanged_R11_dates=identical,
                 acute_days=int(main.acute_shock.sum()),
                 acute_days_visible_HIGH=int((main.acute_shock & (main.level == 2)).sum()),
                 pressure_days_pct=float((main.phase == 'PRESSURE').mean() * 100),
                 repair_days_pct=float((main.phase == 'RECOVERING').mean() * 100),
                 annual=annual_workload(main))
        future = []
        for i in range(len(main) - 10):
            if main.opened.iloc[i] or main.upgraded.iloc[i]:
                future.append(float(p.loc[main.index].iloc[i+1:i+11].min() /
                                    p.loc[main.index].iloc[i] - 1) <= -prm['deep']/100)
        m['notices_with_complete_future10'] = len(future)
        m['notices_followed_by_further_deep_loss_10d'] = sum(future)
        m['further_deep_loss_after_notice_rate'] = sum(future) / len(future) if future else None
        perf = spec['performance']
        m['performance_criteria_met'] = bool(
            lifecycle['active_at_breach'] / lifecycle['n'] >= perf['deep_crossing_active_coverage_min']
            and lifecycle['continuous_lead1'] / lifecycle['n'] >= perf['continuous_one_cash_session_lead_min']
            and m['new_notifications_per_month'] <= perf['open_plus_upgrade_per_21_sessions_per_asset_max'])
        m['original_R11_active_day_cap_met'] = m['active_days_pct'] <= 35.
        results[asset] = m
        main.to_csv(output / f'{asset}_states.csv', index_label='date')
        all_events.extend(x for x in events if x['source_session'] >= '2019-01-01')
    notices = [x for x in all_events if x['transition'] != 'RESOLVE']
    bundles = bundle_events(notices)
    flat = [x for b in bundles for x in b['events']]
    upgrades = [x for x in notices if x['transition'] == 'UPGRADE']
    unique = len({x['evidence']['episode_id'] for x in upgrades}) == len(upgrades)
    unchanged = all(x['unchanged_R11_dates'] for x in results.values())
    exact = payload_hash(notices) == payload_hash(flat)
    all_acute_visible = all(x['acute_days'] == x['acute_days_visible_HIGH'] for x in results.values())
    summary = {'specification': spec, 'assets': results,
               'source_push_events': len(notices), 'upgrades': len(upgrades),
               'source_status_events_including_resolve': len(all_events),
               'bundled_messages': len(bundles),
               'messages_per_21_sessions': len(bundles) / (len(spx.loc['2019':]) / 21),
               'reduction_pct': (1 - len(bundles) / len(notices)) * 100,
               'exact_payloads_preserved': exact, 'unique_upgrade_per_episode': unique,
               'unchanged_R11_dates_all': unchanged, 'all_acute_days_visible_HIGH': all_acute_visible,
               'component_criteria_met': bool(exact and unique and unchanged and all_acute_visible
                   and all(x['performance_criteria_met'] for x in results.values())),
               'original_R11_full_criteria_still_met': all(x['original_R11_active_day_cap_met'] for x in results.values()),
               'scope': 'Daily lifecycle implementation verification on reused history; factual acute loss, not unseen predictive improvement. No messages sent.'}
    (output / 'results.json').write_text(json.dumps(summary, indent=2, allow_nan=False))
    (output / 'bundles.json').write_text(json.dumps(bundles, indent=2, allow_nan=False))
    print(json.dumps({k: v for k, v in summary.items() if k not in ['specification', 'assets']}, indent=2))
    for asset, m in results.items():
        print(json.dumps({'asset': asset, 'opens': m['opens'], 'upgrades': m['upgrades'],
              'pushes_per_21_sessions': m['new_notifications_per_month'],
              'active_pct': m['active_days_pct'], 'pressure_pct': m['pressure_days_pct'],
              'repair_pct': m['repair_days_pct'], 'coverage': m['lifecycle']['active_at_breach']/m['lifecycle']['n'],
              'continuous_lead1': m['lifecycle']['continuous_lead1']/m['lifecycle']['n']}))


def main():
    parser = argparse.ArgumentParser()
    for name in ['cache', 'registration', 'output']:
        parser.add_argument('--' + name, type=Path, required=True)
    args = parser.parse_args()
    run(args.cache, args.registration, args.output)


if __name__ == '__main__':
    main()
