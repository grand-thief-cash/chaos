"""Frozen macro-magnitude allocation diagnostic, offline and never imported by workers."""
from datetime import date
from decimal import Decimal
from pathlib import Path
import argparse
import hashlib
import json

import numpy as np
import pandas as pd

from evaluate_us_macro_signals import load, delayed
from experiment_risk_budget import simulate, performance
from aegis.domain.us_cash_calendar import is_cash_session
from aegis.research.protection_policy import conditional_static_net, comparison, inference, holm_adjust

MAIN = 'MACRO_ALL_HALF'
NO_OIL = 'MACRO_NO_OIL_HALF'


def macro_arrivals(series, calendar, lag, bands):
    """Map each raw observation once to a conservative assumed availability close."""
    if lag < 0 or not calendar.is_monotonic_increasing or not calendar.is_unique:
        raise ValueError('Invalid lag or calendar')
    if not series.index.is_unique:
        raise ValueError('Duplicate source date')
    series = series.sort_index()
    events = pd.Series(False, index=calendar)
    available = pd.Series(False, index=calendar)
    rows = []
    previous = None
    for day, value in series.items():
        if not np.isfinite(value):
            raise ValueError('Non-finite source observation')
        if day > calendar[-1]:
            break
        change, gap, level = None, None, None
        if previous is not None:
            prior_day, prior_value = previous
            gap = (day - prior_day).days
            if 0 < gap <= 7:
                a, b = Decimal(str(value)), Decimal(str(prior_value))
                if bands['unit'] == 'bp':
                    change = float((a - b) * 100)
                elif a > 0 and b > 0:
                    change = float((a / b - 1) * 100)
                if change is not None:
                    level = 2 if abs(change) + 1e-9 >= bands['high'] else 1 if abs(change) + 1e-9 >= bands['low'] else 0
        previous = (day, value)
        if day < calendar[0]:
            continue
        position = calendar.searchsorted(day, side='left') + lag
        arrival = calendar[position] if position < len(calendar) else None
        row = {'source_date': str(day.date()), 'assumed_available_session': str(arrival.date()) if arrival is not None else None,
               'value': float(value), 'previous_value': float(prior_value) if gap is not None else None,
               'elapsed_calendar_days': gap, 'change': change, 'unit': bands['unit'], 'level': level}
        rows.append(row)
        if arrival is not None:
            available.loc[arrival] = True
            if level is not None and level > 0:
                events.loc[arrival] = True
    return events, available, rows


def desired_weights(events, hold=5):
    if hold < 1 or events.empty:
        raise ValueError('Positive holding window and source panel required')
    weights = pd.DataFrame(index=events.index)
    weights['BUY_HOLD'] = 1.
    active = events.any(axis=1).rolling(hold, min_periods=1).max()
    no_oil = events.drop(columns=['BRENT_SPOT']).any(axis=1).rolling(hold, min_periods=1).max()
    weights[MAIN] = 1 - .5 * active
    weights[MAIN + '_PRIOR_MEAN'] = weights[MAIN].expanding(min_periods=1).mean().shift(1).fillna(1.)
    weights[NO_OIL] = 1 - .5 * no_oil
    return weights


def numpy_frame(frame):
    return {column: frame[column].to_numpy(dtype=float) for column in frame}


def metric_table(frame, cost):
    result = {}
    for name in ('BUY_HOLD', MAIN, MAIN + '_PRIOR_MEAN', NO_OIL):
        result[name] = performance(frame[name + '_net'], frame['cash'], frame[name + '_held'], frame[name + '_turnover'])
    for name in (MAIN, NO_OIL):
        weight = float(frame[name + '_held'].mean())
        net, turn = conditional_static_net(numpy_frame(frame), weight, cost)
        result[name + '_ORACLE_MEAN'] = performance(pd.Series(net, index=frame.index), frame['cash'],
            pd.Series(weight, index=frame.index), pd.Series(turn, index=frame.index))
    return result


def run(cache, registration, output):
    spec = json.loads(registration.read_text())
    if spec['round'] != 'R66':
        raise ValueError('Wrong frozen specification')
    if spec['policy']['low_exposure'] != .5 or spec['policy']['normal_exposure'] != 1:
        raise ValueError('This experiment implements the frozen half-exposure policy')
    for name, digest in spec['input_hashes'].items():
        if hashlib.sha256((cache / (name + '.json')).read_bytes()).hexdigest() != digest:
            raise ValueError('Input changed: ' + name)
    output.mkdir(mode=0o700, exist_ok=False)
    calendar = pd.DatetimeIndex([day for day in pd.date_range(spec['history_start'], spec['evaluation'][1]) if is_cash_session(day.date())])
    evaluation = calendar[(calendar >= spec['evaluation'][0]) & (calendar <= spec['evaluation'][1])]
    prices, prepared, source_coverage = {}, {}, {}
    for asset, source in spec['assets'].items():
        prices[asset] = load(cache, source).reindex(calendar)
        if prices[asset].loc[evaluation].isna().any() or prices[asset].shift(1).loc[evaluation].isna().any():
            raise ValueError('Missing real cash-session price/baseline: ' + asset)
    cash = delayed(load(cache, 'DTB3'), calendar, 1) / 100 / 252
    if cash.loc[evaluation].isna().any():
        raise ValueError('Missing cash proxy on evaluation dates')
    ledgers, cases, summary, yearly, ledger_paths = {}, {}, {}, {}, []
    for lag in spec['availability_lags']:
        events = pd.DataFrame(index=calendar)
        known = pd.DataFrame(index=calendar)
        ledgers[str(lag)] = []
        for metric, source in spec['macro_sources'].items():
            series = load(cache, source)
            shock, available, rows = macro_arrivals(series, calendar, lag, spec['bands'][metric])
            events[metric], known[metric] = shock, available
            ledgers[str(lag)].extend({'metric': metric, 'source_series': source, **row} for row in rows)
            source_coverage[metric] = {'source_series': source, 'source_start': str(series.index.min().date()), 'source_end': str(series.index.max().date()),
                'direct_observations_in_evaluation': int(series.index.isin(evaluation).sum())}
        weights = desired_weights(events, spec['policy']['hold_cash_sessions'])
        prepared[str(lag)] = {'dates': len(evaluation), 'shock_sessions': int(events.loc[evaluation].any(axis=1).sum()),
            'shock_sessions_without_oil': int(events.drop(columns=['BRENT_SPOT']).loc[evaluation].any(axis=1).sum()),
            'available_source_count_histogram': {str(k): int(v) for k, v in known.loc[evaluation].sum(axis=1).value_counts().sort_index().items()},
            'desired_reduced_exposure_fraction': float(weights.loc[evaluation, MAIN].lt(1).mean()),
            'shock_sessions_by_metric': {key: int(value) for key, value in events.loc[evaluation].sum().items()}}
        for cost in spec['cost_bps']:
            key = f'cost{cost}_lag{lag}'
            cases[key], summary[key], yearly[key] = {}, {}, {}
            for asset, price in prices.items():
                returns = price.pct_change(fill_method=None)
                net, held, turnover = simulate(returns, cash, weights, cost, spec['execution_delay'])
                frame = pd.DataFrame({'r': returns, 'cash': cash, 'r_prev': returns.shift(1), 'cash_prev': cash.shift(1)})
                for method in weights:
                    for suffix, data in (('_net', net), ('_held', held), ('_turnover', turnover)):
                        frame[method + suffix] = data[method]
                frame = frame.loc[evaluation]
                if frame.isna().any().any():
                    raise ValueError('Incomplete common portfolio path: ' + asset)
                cases[key][asset] = frame
                summary[key][asset] = metric_table(frame, cost)
                yearly[key][asset] = {str(year): metric_table(part, cost) for year, part in frame.groupby(frame.index.year)}
                if cost == spec['primary_cost_bps'] and lag == spec['primary_availability_lag']:
                    for day, row in frame.iterrows():
                        ledger_paths.append({'asset': asset, 'date': str(day.date()), **{column: float(value) for column, value in row.items()}})
            print('CASE_COMPLETE', key, len(evaluation), flush=True)
    primary_key = f"cost{spec['primary_cost_bps']}_lag{spec['primary_availability_lag']}"
    stress_key = f"cost{spec['stress_cost_bps']}_lag{spec['stress_availability_lag']}"
    tests = {}
    for key in (primary_key, stress_key):
        frames = [numpy_frame(cases[key][asset]) for asset in spec['primary_assets']]
        cost = spec['primary_cost_bps'] if key == primary_key else spec['stress_cost_bps']
        tests[key] = {}
        for control in spec['inference']['comparisons']:
            tests[key][control] = {}
            for block in spec['inference']['blocks']:
                tests[key][control][str(block)] = inference(frames, MAIN, control, cost, block,
                    spec['inference']['iterations'], spec['inference']['seed'] + block)
            print('COMPARISON_COMPLETE', key, control, tests[key][control]['21'], flush=True)
    adjusted = holm_adjust([tests[primary_key][control]['21']['one_sided_p'] for control in spec['inference']['comparisons']])
    for control, value in zip(spec['inference']['comparisons'], adjusted):
        tests[primary_key][control]['21']['holm_p'] = value
    details = {}
    for key in (primary_key, stress_key):
        details[key] = {}
        for asset in spec['primary_assets']:
            table = summary[key][asset]
            current, base = table[MAIN], table['BUY_HOLD']
            details[key][asset] = {'cagr_retention': current['cagr'] / base['cagr'] if base['cagr'] > 0 else None,
                'relative_drawdown_reduction': 1 - abs(current['max_drawdown']) / abs(base['max_drawdown']),
                'ce_gain_vs_causal_prior_mean': current['ce_gamma3_annual'] - table[MAIN + '_PRIOR_MEAN']['ce_gamma3_annual'],
                'ce_gain_vs_oracle_mean': current['ce_gamma3_annual'] - table[MAIN + '_ORACLE_MEAN']['ce_gamma3_annual']}
    checks = {
        'both_primary_assets_economic_benchmarks': all(row['cagr_retention'] is not None and row['cagr_retention'] >= .8 and row['relative_drawdown_reduction'] >= .2 and row['ce_gain_vs_causal_prior_mean'] > 0 for row in details[primary_key].values()),
        'primary_joint_intervals_and_holm': all(tests[primary_key][control]['21']['holm_p'] < .05 and all(tests[primary_key][control][str(block)]['ci95'][0] > 0 for block in spec['inference']['blocks']) for control in spec['inference']['comparisons']),
        'stress_economic_benchmarks': all(row['cagr_retention'] is not None and row['cagr_retention'] >= .8 and row['relative_drawdown_reduction'] >= .2 and row['ce_gain_vs_causal_prior_mean'] > 0 for row in details[stress_key].values()),
        'stress_joint_intervals': all(tests[stress_key][control][str(block)]['ci95'][0] > 0 for control in spec['inference']['comparisons'] for block in spec['inference']['blocks']),
    }
    result = {'specification': spec, 'registration_sha256': hashlib.sha256(registration.read_bytes()).hexdigest(),
        'tool_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), 'common_cash_sessions': len(evaluation),
        'period': [str(evaluation[0].date()), str(evaluation[-1].date())], 'source_coverage': source_coverage,
        'policy_activity': prepared, 'summary': summary, 'annual': yearly, 'inference': tests, 'economic_details': details,
        'checks': checks, 'automatic_allocation_supported': all(checks.values()), 'production_rules_changed': False,
        'interpretation': 'Diagnostic of one fixed macro-magnitude exposure rule on historical proxies; not a live macro-dashboard strategy backtest or a validated future stock loss probability.'}
    (output / 'results.json').write_text(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + '\n')
    pd.DataFrame(ledger_paths).to_csv(output / 'primary_daily_paths.csv', index=False)
    for lag, rows in ledgers.items():
        with (output / ('macro_arrivals_lag' + lag + '.jsonl')).open('w') as stream:
            for row in rows:
                stream.write(json.dumps(row, sort_keys=True, allow_nan=False) + '\n')
    print(json.dumps({'automatic_allocation_supported': result['automatic_allocation_supported'], 'checks': checks,
        'economic_details': details, 'policy_activity': prepared}, indent=2), flush=True)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache', type=Path, required=True)
    parser.add_argument('--registration', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    run(args.cache, args.registration, args.output)
