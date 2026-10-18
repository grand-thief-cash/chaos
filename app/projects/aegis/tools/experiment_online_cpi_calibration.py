#!/usr/bin/env python3
"""R27: sequential event calibration, preserving R23 targets and baseline."""
from __future__ import annotations
import argparse
import hashlib
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd
from evaluate_us_macro_signals import bh_adjust
from experiment_credit_real_rates import paired_inference
from experiment_pre_cpi_protection import exposure, sleeve_outcome, summary

MODELS = ['ANNUAL_EWMA', 'ONLINE_EXPANDING', 'ONLINE_LAST24', 'ACI_EXPANDING']


def event_inference(delta, block):
    result = paired_inference(delta, block)
    result['block_events'] = result.pop('block_sessions')
    return result


def aci_bound(prior_scores, sigma, alpha):
    """One-sided loss scores; -100% is a counted uninformative natural bound."""
    scores = np.sort(np.asarray(prior_scores, dtype=float))
    if len(scores) == 0 or not np.isfinite(scores).all() or sigma <= 0:
        raise ValueError('Finite prior scores and positive sigma required')
    rank = math.ceil((len(scores) + 1) * (1 - alpha))
    if rank > len(scores):
        return -1., True
    if rank < 1:
        raise ValueError('An empty upper prediction set is not a finite downside range')
    return max(-1., -float(scores[rank - 1]) * sigma), False


def forecast(frame, start='2020-01-01', end='2025-12-31'):
    frame = frame.sort_index().copy()
    if frame.index.has_duplicates:
        raise ValueError('Duplicate CPI event date')
    if (frame.sigma <= 0).any() or not np.isfinite(frame[['sigma', 'minimum_return']]).all().all():
        raise ValueError('Invalid pre-event scale or outcome')
    if (frame.minimum_return < -1).any():
        raise ValueError('Long-index minimum return below natural -100% bound')
    alpha = .05
    records = []
    for date, row in frame.loc[start:end].iterrows():
        past = frame.loc[frame.index < date]
        annual = past.loc[past.index.year < date.year]
        if len(annual) < 8:
            raise ValueError('Insufficient original annual initialization')
        ratios = past.minimum_return / past.sigma
        bounds = {
            'ANNUAL_EWMA': float((annual.minimum_return / annual.sigma).quantile(.05) * row.sigma),
            'ONLINE_EXPANDING': float(ratios.quantile(.05) * row.sigma),
            'ONLINE_LAST24': float(ratios.tail(24).quantile(.05) * row.sigma),
        }
        aci, backstop = aci_bound(-ratios, float(row.sigma), alpha)
        bounds['ACI_EXPANDING'] = aci
        for model, q in bounds.items():
            y = float(row.minimum_return)
            records.append({'date': str(date.date()), 'model': model, 'quantile05': q,
                'actual_minimum': y, 'pinball': (.05 - float(y < q)) * (y - q),
                'exceeded': y < q, 'training_last': str(past.index.max().date()),
                'training_n': len(annual) if model == 'ANNUAL_EWMA' else min(24, len(past)) if model == 'ONLINE_LAST24' else len(past),
                'alpha': alpha if model == 'ACI_EXPANDING' else .05,
                'natural_backstop': backstop if model == 'ACI_EXPANDING' else False})
        # The current outcome can update the NEXT event, never the current one.
        alpha += .005 * (.05 - float(row.minimum_return < aci))
    return pd.DataFrame(records)


def protection(frame, forecasts, original):
    trades = original[(original.model == 'UNHEDGED') & (original.cost_bps_per_side == 0)].copy()
    if trades.date.duplicated().any():
        raise ValueError('Duplicate original executable window')
    dates = forecasts.date.unique()
    by_date = forecasts.pivot(index='date', columns='model', values='quantile05')
    # Initialization-year prequential forecasts make the first2020 control
    # available without dropping its event. ACI initializes afresh at2020 as
    # preregistered; these2019 projections only seed the prior exposure control.
    initialization = forecast(frame, start='2019-01-01', end='2019-12-31')
    prior_forecasts = pd.concat([initialization, forecasts])
    all_weights = {}
    for model in MODELS:
        rows = []
        # Strictly earlier outcomes are available at next CPI; never future weights.
        for d, row in frame.iterrows():
            year = d.year
            past = frame.loc[frame.index < d]
            annual = past.loc[past.index.year < year]
            if len(annual) >= 8:
                # Prior mean weights use genuinely prequential past predictions,
                # not refits with the current year's later outcomes.
                existing = prior_forecasts[(prior_forecasts.model == model) & (prior_forecasts.date < str(d.date()))]
                rows.append((str(d.date()), float(exposure(existing.quantile05).mean()) if len(existing) else None))
        all_weights[model] = dict(rows)
    trades = trades[trades.date.isin(dates)]
    oracle = {m: float(exposure(by_date.loc[trades.date, m]).mean()) for m in MODELS}
    records = []
    for _, row in trades.iterrows():
        weights = {'UNHEDGED': 1., 'STATIC_HALF': .5}
        for model in MODELS:
            weights[model] = float(exposure([by_date.at[row.date, model]])[0])
            prior = all_weights[model].get(row.date)
            if prior is not None:
                weights[model + '_PRIOR_MEAN'] = prior
            weights[model + '_ORACLE_MEAN_DIAGNOSTIC'] = oracle[model]
        for cost in [0, 5, 10, 25]:
            for model, w in weights.items():
                records.append({'date': row.date, 'model': model, 'cost_bps_per_side': cost,
                    **sleeve_outcome(row.raw_return, row.minimum_return, w, cost)})
    results = pd.DataFrame(records)
    return {str(cost): {m: summary(v) for m, v in part.groupby('model')}
            for cost, part in results.groupby('cost_bps_per_side')}, results


def run(r23, registration, output):
    output.mkdir(parents=True, exist_ok=False)
    spec = json.loads(registration.read_text())
    spec['registration_sha256'] = hashlib.sha256(registration.read_bytes()).hexdigest()
    spec['input_hashes'] = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in [r23/'SPXUSD_windows.csv', r23/'NSXUSD_windows.csv', r23/'forecasts.csv',
                  r23/'event_sleeves.csv', r23/'specification.json']}
    (output/'specification.json').write_text(json.dumps(spec, indent=2))
    old = pd.read_csv(r23/'forecasts.csv')
    sleeves = pd.read_csv(r23/'event_sleeves.csv')
    result = {}; family = []; all_forecasts = []; all_protection = []
    for symbol in ['SPXUSD', 'NSXUSD']:
        frame = pd.read_csv(r23/(symbol+'_windows.csv'), index_col='date', parse_dates=True)
        f = forecast(frame); f['symbol'] = symbol
        base = f[f.model == 'ANNUAL_EWMA'].set_index('date')
        original = old[(old.symbol == symbol) & (old.lag == 1) & (old.model == 'EWMA_EVENT')].set_index('date')
        assert base.index.equals(original.index), 'Changed original event dates'
        assert np.allclose(base.quantile05, original.quantile05, rtol=1e-12, atol=1e-14), 'Changed annual baseline'
        summaries = {}; comparisons = {}; annual = []
        for model, v in f.groupby('model', sort=False):
            summaries[model] = {'n': len(v), 'pinball': float(v.pinball.mean()),
                'exceedances': int(v.exceeded.sum()), 'exceedance': float(v.exceeded.mean()),
                'mean_quantile_pct': float(v.quantile05.mean()*100),
                'widest_quantile_pct': float(v.quantile05.min()*100),
                'natural_backstops': int(v.natural_backstop.sum())}
            for year, part in v.groupby(v.date.str[:4]):
                annual.append({'year': int(year), 'model': model, 'n': len(part),
                    'pinball': float(part.pinball.mean()), 'exceedances': int(part.exceeded.sum())})
            if model == 'ANNUAL_EWMA':
                continue
            paired = v.set_index('date').loc[base.index]
            delta = paired.pinball.to_numpy() - base.pinball.to_numpy()
            compare = event_inference(delta, 6)
            compare['block_sensitivity'] = {str(b): event_inference(delta, b) for b in [3, 12]}
            compare['annual_wins'] = sum(x['pinball'] < next(a['pinball'] for a in annual if a['year'] == x['year'] and a['model'] == 'ANNUAL_EWMA')
                for x in annual if x['model'] == model)
            # Groupby iterates in insertion order, baseline is constructed first.
            compare['improves_2022'] = bool(paired.loc['2022-01-01':'2022-12-31'].pinball.mean()
                < base.loc['2022-01-01':'2022-12-31'].pinball.mean())
            comparisons[model] = compare
            family.append((symbol, model, compare['one_sided_improvement_p']))
        protective, paths = protection(frame, f, sleeves[sleeves.symbol == symbol])
        paths['symbol'] = symbol; all_protection.append(paths); all_forecasts.append(f)
        result[symbol] = {'summary': summaries, 'comparisons': comparisons, 'annual': annual,
                          'original_baseline_matches': True, 'protection': protective}
        print(symbol, json.dumps({'summary': summaries, 'comparisons': comparisons}), flush=True)
    for (symbol, model, _), q in zip(family, bh_adjust([p for _, _, p in family])):
        result[symbol]['comparisons'][model]['bh_q6'] = q
    passed = []
    for model in MODELS[1:]:
        checks = []
        for symbol, r in result.items():
            c = r['comparisons'][model]; s = r['summary'][model]
            checks += [c['block95'][1] < 0, c['bh_q6'] < .1, c['annual_wins'] >= 4,
                       s['exceedance'] <= .1, c['improves_2022'], s['natural_backstops'] == 0]
            checks += [c['block_sensitivity'][str(b)]['block95'][1] < 0 for b in [3, 12]]
        if all(checks):
            passed.append(model)
    report = {'specification': spec, 'assets': result, 'passing_candidates': passed,
              'declared_calibration_criteria_met': bool(passed),
              'interpretation': 'Sequential calibration on reused complete CPI windows. Protective diagnostics are separate; no short-sample conditional or trading guarantee.'}
    (output/'results.json').write_text(json.dumps(report, indent=2, allow_nan=False))
    pd.concat(all_forecasts).to_csv(output/'forecasts.csv', index=False)
    pd.concat(all_protection).to_csv(output/'event_sleeves.csv', index=False)


def main():
    p = argparse.ArgumentParser()
    for name in ['r23', 'registration', 'output']:
        p.add_argument('--'+name, type=Path, required=True)
    a = p.parse_args(); run(a.r23, a.registration, a.output)


if __name__ == '__main__':
    main()
