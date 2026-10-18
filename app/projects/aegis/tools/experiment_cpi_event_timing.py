#!/usr/bin/env python3
"""R13: CPI first-release surprises, announcement association vs future risk."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import numpy as np
import pandas as pd
from compare_us_macro_models import fit_predict
from evaluate_us_macro_signals import bh_adjust, forward_labels, load
from experiment_market_transmission import own_features
from experiment_credit_real_rates import paired_inference


def chart_dates(chart):
    """Restore year from the target month; chart date labels omit years."""
    target = pd.Period(chart['chart']['subcaption'], freq='M')
    labels = [x['label'] for x in chart['categories'][0]['category']
              if str(x.get('vline', '')).lower() != 'true']
    result = []
    for label in labels:
        month, day = map(int, label.split('/'))
        if result:
            year = result[-1].year + (month < result[-1].month)
        else:
            candidates = [pd.Timestamp(year=y, month=month, day=day)
                          for y in [target.year-1, target.year, target.year+1]]
            year = min(candidates, key=lambda d: abs((d-target.start_time).days)).year
        date = pd.Timestamp(year=year, month=month, day=day)
        if result and date <= result[-1]:
            raise ValueError('Nonmonotonic chart dates')
        result.append(date)
    return pd.DatetimeIndex(result)


def parse_nowcast_archive(charts):
    rows, excluded = [], []
    for chart in charts:
        month = chart['chart']['subcaption']
        dates = chart_dates(chart)
        series = {}
        for ds in chart['dataset']:
            if len(ds['data']) != len(dates):
                raise ValueError(('Chart shape mismatch', month, ds['seriesname']))
            series[ds['seriesname']] = pd.Series([
                np.nan if x.get('value') in ['', None] else float(x['value'])
                for x in ds['data']], index=dates)
        pair = []
        for key, label in [('headline', 'CPI Inflation'), ('core', 'Core CPI Inflation')]:
            actual = series['Actual '+label].dropna()
            if len(actual) != 1:
                pair = []
                excluded.append({'month': month, 'reason': key+' initial actual count !=1', 'count': len(actual)})
                break
            release = actual.index[0]
            # CPI is released before the nowcast's ~10:00ET daily update.
            # Never use a forecast dated on the release day, even if present.
            forecast = series[label].loc[lambda s: s.index < release].dropna()
            if forecast.empty:
                pair = []
                excluded.append({'month': month, 'reason': key+' no strictly earlier forecast'})
                break
            pair.append((key, release, forecast.index[-1], actual.iloc[0], forecast.iloc[-1]))
        if not pair:
            continue
        if pair[0][1] != pair[1][1]:
            raise ValueError(('Headline/core release mismatch', month))
        row = {'target_month': month, 'release_date': pair[0][1]}
        for key, release, asof, actual, forecast in pair:
            row[key+'_forecast_asof'] = str(asof.date())
            row[key+'_actual'] = float(actual)
            row[key+'_forecast'] = float(forecast)
            row[key+'_surprise'] = round(float(actual-forecast), 8)
        rows.append(row)
    if not rows:
        return pd.DataFrame(index=pd.DatetimeIndex([],name='release_date')), excluded
    frame = pd.DataFrame(rows).set_index('release_date').sort_index()
    if frame.index.duplicated().any():
        raise ValueError('Duplicate CPI release dates')
    return frame, excluded


def consensus_events(cache):
    frame = None
    for code, key in [('CPI_RELEASE_HISTORY', 'headline'), ('CORE_CPI_RELEASE_HISTORY', 'core')]:
        obj = json.loads((cache/(code+'.json')).read_text())
        part = pd.DataFrame(obj['rows'])
        part['date'] = pd.to_datetime(part.date)
        part = part.set_index('date')[['actual', 'forecast']].apply(pd.to_numeric, errors='coerce')
        part.columns = [key+'_'+x for x in part.columns]
        part[key+'_surprise'] = (part[key+'_actual']-part[key+'_forecast']).round(8)
        frame = part if frame is None else frame.join(part, how='inner')
    return frame.dropna().sort_index()


def event_outcomes(prices, events, cutoff):
    p = prices.dropna()
    base = own_features(p)[['return5', 'vol20', 'drawdown20']].copy()
    base['EVENT_DAY'] = p.pct_change(fill_method=None)*100
    base['THROUGH_5'] = (p.shift(-5)/p.shift(1)-1)*100
    base['POST_CLOSE_5'] = (p.shift(-5)/p-1)*100
    base['tail5'] = forward_labels(p, 5, cutoff)
    # Match exact cash-session date; never move a release to a different day.
    return events.join(base, how='inner')


def regression(frame, outcome, iterations=1000, block=6):
    f = frame[['headline_surprise', 'core_surprise', outcome]].dropna()
    x = np.column_stack([np.ones(len(f)), f[['headline_surprise', 'core_surprise']]])
    y = f[outcome].to_numpy()
    beta = np.linalg.lstsq(x, y, rcond=None)[0]
    rng = np.random.default_rng(18132026)
    boot = []
    for _ in range(iterations):
        starts = rng.integers(0, len(f), (len(f)+block-1)//block)
        ix = np.concatenate([(s+np.arange(block)) % len(f) for s in starts])[:len(f)]
        if np.linalg.matrix_rank(x[ix]) < 3:
            continue
        boot.append(np.linalg.lstsq(x[ix], y[ix], rcond=None)[0])
    samples = np.asarray(boot)
    result = {'n': len(f), 'mean_return_pct': float(y.mean()), 'coefficients': {}}
    for j, name in enumerate(['intercept', 'headline_surprise', 'core_surprise']):
        centered = samples[:, j]-beta[j]
        result['coefficients'][name] = {
            'return_pct_per_surprise_pp': float(beta[j]),
            'block95': [float(v) for v in np.quantile(samples[:, j], [.025, .975])],
            'negative_one_sided_p': (1+int(np.sum(centered <= beta[j])))/(len(samples)+1),
        }
    return result


def forward_models(frame):
    price_cols = ['return5', 'vol20', 'drawdown20']
    extra_cols = ['headline_surprise', 'core_surprise']
    f = frame[price_cols+extra_cols+['tail5']].dropna()
    rows, annual = [], []
    for year in range(2019, 2027):
        train = f.loc[:str(year-1)]
        test = f.loc[str(year):str(year)]
        if len(train)<50 or test.empty or train.tail5.nunique()<2:
            continue
        for name, cols in [('PRICE', price_cols), ('PRICE_SURPRISE', price_cols+extra_cols)]:
            _, pred = fit_predict(train[cols].to_numpy(), train.tail5.to_numpy(), test[cols].to_numpy())
            pred = np.clip(pred, 1e-9, 1-1e-9)
            annual.append({'year': year, 'model': name, 'n_train': len(train), 'n_test': len(test),
                           'brier': float(np.mean((pred-test.tail5.to_numpy())**2))})
            rows.extend({'date': str(d.date()), 'model': name, 'target': int(y), 'probability': float(v)}
                        for d, y, v in zip(test.index, test.tail5, pred))
    if not rows:
        return {'available': False}
    preds = pd.DataFrame(rows)
    table = preds.pivot(index='date', columns='model', values='probability')
    y = preds.drop_duplicates('date').set_index('date').target.reindex(table.index)
    delta = (table.PRICE_SURPRISE-y)**2-(table.PRICE-y)**2
    inference = paired_inference(delta, 6)
    return {'available': True, 'n': len(table), 'target_events': int(y.sum()),
            'brier': {m: float(((table[m]-y)**2).mean()) for m in table},
            'delta': inference, 'annual': annual,
            'wins': sum(a['brier'] < next(z['brier'] for z in annual if z['year']==a['year'] and z['model']=='PRICE')
                        for a in annual if a['model']=='PRICE_SURPRISE'), 'predictions': rows}


def run(cache, nowcast, output):
    output.mkdir(parents=True, exist_ok=True)
    spec = {
        'round': 'R13', 'freeze_before_run': True,
        'question': 'Separate announcement-day association from predicting declines after the same close.',
        'sources': {'MODEL': 'Cleveland Fed archived daily MoM model nowcasts and first actual; not market consensus',
                    'CONSENSUS': 'Existing Jin10 MoM actual/forecast history; retrospective archive, not independently frozen forecast vintages'},
        'forecast_time': 'last nonmissing chart forecast strictly before initial-release date; never release-day update',
        'units': 'MoM nonannualized percentage points; unrounded MODEL, published one-decimal CONSENSUS',
        'outcomes': 'EVENT_DAY close(t)/close(t-1); THROUGH_5 close(t+5)/close(t-1); POST_CLOSE_5 close(t+5)/close(t); future5-tail unchanged',
        'association': 'OLS joint headline/core surprise, six-event circular blocks1000; BH36 mechanism coefficients; no causal attribution',
        'forecast': 'ridge1 annual expanding to2018 then2019-2026; prices5,vol20,dd20 vs same plus two surprises; fit only prior years',
        'forecast_availability': 'Features at CPI-day close; tail labels crossing annual training boundary purged by calendar below',
        'decision': 'Announcement association cannot count as advance prediction. A predictive addition requires negative loss upper95 and BHq<.10 in2 assets includingtech, majorityannualwins; all6 comparisons retained.',
        'groups': 'fixed core surprise >=+.1pp, <=-.1pp, other; no threshold search',
        'archive_limit': 'Downloaded now; not a full independently stored history of publication vintages; forecast model and historical chart may revise.',
        'hashes': {'nowcast_month': hashlib.sha256(nowcast.read_bytes()).hexdigest()},
    }
    (output/'specification.json').write_text(json.dumps(spec, indent=2))
    model, excluded = parse_nowcast_archive(json.loads(nowcast.read_text()))
    consensus = consensus_events(cache)
    prices = {
        'SPX': load(cache, 'SP500').combine_first(load(cache, 'SPX')).sort_index().loc['2010':],
        'NDX': load(cache, 'NASDAQ100').loc['2010':], 'SOX': load(cache, 'NASDAQSOX').loc['2010':],
    }
    results, family, future_family = {}, [], []
    for source, events in [('MODEL', model), ('CONSENSUS', consensus)]:
        events = events.loc['2010':]
        results[source] = {'source_period': [str(events.index[0].date()), str(events.index[-1].date())],
                           'source_events': len(events), 'assets': {}}
        events.to_csv(output/(source.lower()+'_events.csv'))
        for asset, p in prices.items():
            frame = event_outcomes(p, events, {'SPX': -3, 'NDX': -4, 'SOX': -8}[asset])
            # Purge events whose five-session outcome ends in the next year.
            end_dates = pd.Series(p.index, index=p.index).shift(-5).reindex(frame.index)
            frame.loc[end_dates.dt.year != frame.index.year, 'tail5'] = np.nan
            reports = {}
            for outcome in ['EVENT_DAY', 'THROUGH_5', 'POST_CLOSE_5']:
                reports[outcome] = regression(frame, outcome)
                for name in ['headline_surprise', 'core_surprise']:
                    family.append((source, asset, outcome, name,
                                   reports[outcome]['coefficients'][name]['negative_one_sided_p']))
            groups = {}
            for name, mask in [('HOT_CORE', frame.core_surprise>=.1), ('COOL_CORE', frame.core_surprise<=-.1),
                               ('OTHER', frame.core_surprise.abs()<.1)]:
                g = frame[mask]
                groups[name] = {'n': len(g), 'same_day_negative_rate': float((g.EVENT_DAY.dropna()<0).mean()),
                                'mean_same_day_pct': float(g.EVENT_DAY.mean()),
                                'mean_postclose5_pct': float(g.POST_CLOSE_5.mean()),
                                'postclose5_tail_rate': float(g.tail5.mean())}
            periods = {}
            for start, end in [('2010','2019'), ('2020','2022'), ('2023','2026')]:
                sub = frame.loc[start:end]
                periods[start+'-'+end] = regression(sub, 'EVENT_DAY')
            forecast = forward_models(frame)
            results[source]['assets'][asset] = {'associations': reports, 'groups': groups, 'subperiods': periods,
                                                'postclose_forecast': forecast}
            if forecast.get('available'):
                future_family.append((source, asset, forecast['delta']['one_sided_improvement_p']))
            frame.to_csv(output/(source.lower()+'_'+asset+'_event_outcomes.csv'))
    for (source, asset, outcome, name, _), q in zip(family, bh_adjust([x[-1] for x in family])):
        results[source]['assets'][asset]['associations'][outcome]['coefficients'][name]['bh_q36'] = q
    for (source, asset, _), q in zip(future_family, bh_adjust([x[-1] for x in future_family])):
        results[source]['assets'][asset]['postclose_forecast']['delta']['bh_q6'] = q
    shared = model.join(consensus, how='inner', lsuffix='_model', rsuffix='_consensus')
    mismatch = shared[(shared.headline_actual_model.round(1) != shared.headline_actual_consensus) |
                      (shared.core_actual_model.round(1) != shared.core_actual_consensus)]
    out = {'specification': spec, 'excluded_charts': excluded, 'results': results,
           'actual_overlap_audit': {'shared_releases': len(shared), 'rounded_actual_disagreements': len(mismatch),
                                    'records': mismatch.reset_index().astype(str).to_dict('records')},
           'latest_model_event': model.tail(1).reset_index().astype(str).to_dict('records')}
    (output/'results.json').write_text(json.dumps(out, indent=2, allow_nan=False))
    print(json.dumps({'source_events': {s: x['source_events'] for s,x in results.items()},
                      'excluded_charts': excluded, 'actual_overlap_audit': out['actual_overlap_audit'],
                      'latest_model_event': out['latest_model_event']}, indent=2), flush=True)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--cache', type=Path, required=True)
    parser.add_argument('--nowcast', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args=parser.parse_args()
    run(args.cache, args.nowcast, args.output)


if __name__=='__main__':
    main()
