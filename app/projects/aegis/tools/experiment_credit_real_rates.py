#!/usr/bin/env python3
"""R12: independent credit/real-rate mechanisms, frozen horizons and ablations."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from compare_us_macro_models import fit_predict, metrics
from evaluate_us_macro_signals import (
    bh_adjust, delayed, episode_stats, forward_labels, load,
)
from experiment_market_transmission import own_features

TARGETS = {
    'SPX_5': ('SPX', 5, -3), 'NDX_5': ('NDX', 5, -4),
    'SOX_5': ('SOX', 5, -8), 'SPX_20': ('SPX', 20, -6),
    'NDX_20': ('NDX', 20, -8), 'SOX_20': ('SOX', 20, -16),
}


def mechanism_features(cache, calendar, lag=2):
    frame = pd.DataFrame(index=calendar)
    for code in ['BAA10Y', 'DFII10']:
        source = load(cache, code)
        frame[code + '_level'] = delayed(source, calendar, lag)
        frame[code + '_change5_bp'] = delayed(
            (source.diff(5) * 100).round(8), calendar, lag)
    source = load(cache, 'T10YIE')
    frame['T10YIE_change5_bp'] = delayed(
        (source.diff(5) * 100).round(8), calendar, lag)
    return frame


def split_frames(prices, features, year, horizon, cutoff):
    train_p = prices.loc[:str(year - 1)]
    test_p = prices.loc[str(year)]
    train = features.reindex(train_p.index).join(
        forward_labels(train_p, horizon, cutoff).rename('y')).dropna()
    test = features.reindex(test_p.index).join(
        forward_labels(test_p, horizon, cutoff).rename('y')).dropna()
    return train, test


def paired_inference(delta, block, iterations=1000, seed=18122026):
    values = np.asarray(delta, dtype=float)
    mean = float(values.mean())
    rng = np.random.default_rng(seed)
    samples = []
    for _ in range(iterations):
        starts = rng.integers(0, len(values), (len(values) + block - 1) // block)
        index = np.concatenate([
            (s + np.arange(block)) % len(values) for s in starts])[:len(values)]
        samples.append(float(values[index].mean()))
    # Centered block bootstrap tests null mean zero; lower loss is favorable.
    centered = np.asarray(samples) - mean
    p = (1 + int(np.sum(centered <= mean))) / (iterations + 1)
    return {
        'mean_delta': mean,
        'block95': [float(x) for x in np.quantile(samples, [.025, .975])],
        'one_sided_improvement_p': p,
        'block_sessions': block,
    }


def run(cache, output):
    output.mkdir(parents=True, exist_ok=True)
    spec = {
        'round': 'R12', 'targets': TARGETS,
        'purpose': 'Test independent mechanisms, not another pressure-threshold search.',
        'sources': {
            'BAA10Y': 'Moody seasoned Baa yield minus 10Y Treasury; not OAS, EBP or AI issuer credit',
            'DFII10': '10Y inflation-indexed Treasury constant-maturity yield; can be negative',
            'T10YIE': '10Y breakeven inflation compensation; includes premia, not a CPI forecast',
        },
        'availability': 'new daily mechanisms lag2 cash sessions; VIX lag1; own prices at origin close',
        'fit': 'ridge1 logistic, annual expanding2010-2018 then2019-2026, training-only scaling',
        'comparability': 'identical complete-case dates for all six models in each asset/horizon',
        'label': 'minimum of next horizon closes relative to origin close; purge horizon labels at every annual boundary',
        'twenty_day_targets': 'twice five-day loss thresholds, fixed sqrt(20/5) amplitude scaling; separate exploratory question',
        'models': ['BASE_RATE', 'PRICE', 'MARKET_CORE', 'CORE_CREDIT', 'CORE_REAL_RATES', 'CORE_ALL_MECHANISMS'],
        'inference': 'paired20-session bootstrap for5-day;60 for20-day; one-sided centered bootstrap p, BH across18 new-mechanism comparisons',
        'success': 'At least one predeclared mechanism addition improves vs MARKET_CORE with upper95<0 and BHq<.10 in at least2 assets including NDX/SOX, majority annual wins; report all failures and both horizons.',
        'note': 'Exploratory historical research after prior rounds, not pristine holdout or production probabilities.',
        'input_hashes': {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                         for p in cache.glob('*.json')},
    }
    (output / 'specification.json').write_text(json.dumps(spec, indent=2))
    spx = load(cache, 'SP500').combine_first(load(cache, 'SPX')).sort_index().loc['2010':]
    prices = pd.DataFrame({
        'SPX': spx, 'NDX': load(cache, 'NASDAQ100').reindex(spx.index),
        'SOX': load(cache, 'NASDAQSOX').reindex(spx.index),
    })
    market = pd.DataFrame(index=spx.index)
    vix = load(cache, 'VIX')
    market['vix_level'] = delayed(vix, spx.index, 1)
    for k in [1, 5]:
        market[f'vix_change{k}'] = delayed(vix.diff(k), spx.index, 1)
    for asset in ['NDX', 'SOX']:
        market[asset + '_relative5'] = (
            prices[asset].pct_change(5, fill_method=None) -
            spx.pct_change(5, fill_method=None)) * 100
    mechanisms = mechanism_features(cache, spx.index)
    credit_cols = [c for c in mechanisms if c.startswith('BAA10Y')]
    real_cols = [c for c in mechanisms if c not in credit_cols]
    results = {}
    all_predictions = []
    family = []
    for target, (asset, horizon, cutoff) in TARGETS.items():
        p = prices[asset].dropna()
        own = own_features(p)
        x = own.join(market).join(mechanisms)
        core = list(own) + list(market)
        models = {
            'BASE_RATE': [], 'PRICE': list(own), 'MARKET_CORE': core,
            'CORE_CREDIT': core + credit_cols,
            'CORE_REAL_RATES': core + real_cols,
            'CORE_ALL_MECHANISMS': list(x),
        }
        predictions = {name: [] for name in models}
        signals = {name: [] for name in models}
        annual = []
        outcomes, dates = [], []
        for year in range(2019, 2027):
            train, test = split_frames(p, x, year, horizon, cutoff)
            if len(train) < 500 or len(test) < 20:
                raise ValueError((target, year, len(train), len(test)))
            outcomes.extend(test.y.tolist())
            dates.extend(str(d.date()) for d in test.index)
            for name, columns in models.items():
                fitted = bool(columns and train.y.nunique() == 2)
                if fitted:
                    pt, pv = fit_predict(train[columns].to_numpy(),
                                         train.y.to_numpy(), test[columns].to_numpy())
                    threshold = float(np.quantile(pt, .95))
                    alarm = pv >= threshold
                else:
                    pv = np.full(len(test), train.y.mean())
                    threshold = None
                    alarm = np.zeros(len(test), dtype=bool)
                pv = np.clip(pv, 1e-9, 1 - 1e-9)
                annual.append({
                    'year': year, 'model': name, 'train_days': len(train),
                    'fitted': fitted, 'threshold': threshold,
                    **metrics(test.y.to_numpy(), pv, alarm),
                })
                predictions[name].extend(pv.tolist())
                signals[name].extend(alarm.astype(float).tolist())
        y = np.asarray(outcomes)
        base = np.asarray(predictions['MARKET_CORE'])
        summary = {}
        for name, values in predictions.items():
            pv = np.asarray(values)
            delta = (pv - y) ** 2 - (base - y) ** 2
            infer = paired_inference(delta, 20 if horizon == 5 else 60)
            summary[name] = {
                'brier': float(np.mean((pv - y) ** 2)),
                'vs_market_core': infer,
                'annual_wins_vs_core': sum(
                    row['brier'] < next(a['brier'] for a in annual if
                        a['year'] == row['year'] and a['model'] == 'MARKET_CORE')
                    for row in annual if row['model'] == name),
                'episodes': episode_stats(pd.Series(signals[name]), pd.Series(y), gap=horizon),
            }
            if name.startswith('CORE_'):
                family.append((target, name, infer['one_sided_improvement_p']))
            all_predictions.extend({
                'target': target, 'model': name, 'date': d,
                'y': int(yy), 'probability': float(pp), 'signal': int(ss),
            } for d, yy, pp, ss in zip(dates, y, pv, signals[name]))
        results[target] = {
            'asset': asset, 'horizon': horizon, 'cutoff': cutoff,
            'period': [dates[0], dates[-1]], 'n': len(y),
            'target_days': int(y.sum()), 'features': models,
            'summary': summary, 'annual': annual,
        }
        print(json.dumps({'target': target, 'n': len(y), 'summary': {
            n: {'brier': m['brier'], 'delta': m['vs_market_core'],
                'annual_wins': m['annual_wins_vs_core']} for n, m in summary.items()
        }}, indent=2), flush=True)
    adjusted = bh_adjust([item[2] for item in family])
    for (target, name, _), q in zip(family, adjusted):
        results[target]['summary'][name]['vs_market_core']['bh_q18'] = q
    (output / 'results.json').write_text(json.dumps(
        {'specification': spec, 'targets': results}, indent=2, allow_nan=False))
    pd.DataFrame(all_predictions).to_csv(output / 'predictions.csv', index=False)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--cache', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    run(args.cache, args.output)


if __name__ == '__main__':
    main()
