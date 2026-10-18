#!/usr/bin/env python3
"""R16: validate source timestamp interpretation against independent anchors."""
import argparse
import hashlib
import json
from pathlib import Path
import pandas as pd
from evaluate_us_macro_signals import load
from experiment_intraday_cpi_replay import load_histdata,close_alignment,EST,NY,interpret_clock


def run(cache,daily,output):
    output.mkdir(parents=True,exist_ok=True)
    profiles=['DOCUMENTED_FIXED_EST','NEW_YORK','EU_DST_OFFSET']
    spec={'round':'R16','purpose':'Resolve provider clock, not choose whichever alert backtest looks best',
          'profiles':profiles,'selection':'2022 mean absolute close-to-close return difference vs official series on common dates; equal-score profiles remain tied; no alert outcomes used',
          'validation':'Apply selected profile to2026 files unchanged; independently inspect2022-09-13/11-10 initial CPI jumps relative08:30NY',
          'known_events':'BLS CPI08:30America/New_York, regardlessUS daylight saving; sourceFAQclaimsconstantEST',
          'avoid':'Do not promote R15 lead estimates while clock is contradicted; retain original outputs',
          'hashes':{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in cache.glob('*.zip')}}
    (output/'specification.json').write_text(json.dumps(spec,indent=2))
    spx=load(daily,'SP500').combine_first(load(daily,'SPX')).sort_index()
    official={'SPXUSD':spx,'NSXUSD':load(daily,'NASDAQ100')}
    results={}
    for symbol,official_prices in official.items():
        pieces=[load_histdata(p)[0] for p in sorted(cache.glob(symbol+'_*.zip'))]
        base=pd.concat(pieces).sort_index();variants={};close_tables={}
        for profile in profiles:
            bars=interpret_clock(base,profile)
            parts={}
            for period in ['2022','2026']:
                aligned=close_alignment(bars.loc[period],official_prices)
                close_tables[(profile,period)]=pd.DataFrame(aligned['close_pairs']).set_index('date')
                pairs=pd.DataFrame(aligned['close_pairs']).set_index('date').pct_change(fill_method=None)*100
                idx=official_prices.index.get_indexer(pd.to_datetime(pairs.index))
                adjacent=pd.Series(idx,index=pairs.index).diff()==1
                error=(pairs.provider-pairs.official).abs()[adjacent].dropna()*100
                aligned['mean_absolute_return_difference_bp']=float(error.mean())
                parts[period]={k:v for k,v in aligned.items() if k!='close_pairs'}
            anchors={}
            for date in ['2022-09-13','2022-11-10','2026-07-14','2026-09-11']:
                target=pd.Timestamp(date+' 08:30',tz=NY).tz_convert('UTC')
                window=bars.loc[target-pd.Timedelta(minutes=90):target+pd.Timedelta(minutes=90)]
                r=window.close.pct_change(fill_method=None)*100
                strongest=r.abs().idxmax()
                anchors[date]={'largest_jump_source_bar_ny':str(strongest.tz_convert(NY)),
                               'minutes_from_release':float((strongest-target).total_seconds()/60),
                               'return_pct':float(r.loc[strongest])}
            variants[profile]={'alignment':parts,'event_clock_anchors':anchors}
            # Added after the first audit: an independent FOMC timestamp during
            # the US/EU DST mismatch, with no CPI alert outcomes involved.
            target=pd.Timestamp('2022-03-16 14:00',tz=NY).tz_convert('UTC')
            r=bars.close.pct_change(fill_method=None)*100
            window=r.loc[target-pd.Timedelta(minutes=90):target+pd.Timedelta(minutes=90)]
            ix=window.abs().nlargest(3).index
            variants[profile]['independent_fomc_dst_check']=[{'bar_ny':str(t.tz_convert(NY)),
                'minutes_from_1400':float((t-target).total_seconds()/60),'return_pct':float(r.loc[t])} for t in ix]
        common_scores={}
        for period in ['2022','2026']:
            common=close_tables[(profiles[0],period)].index
            for profile in profiles[1:]:common=common.intersection(close_tables[(profile,period)].index)
            positions=official_prices.index.get_indexer(pd.to_datetime(common))
            adjacent=pd.Series(positions,index=common).diff()==1
            for profile in profiles:
                table=close_tables[(profile,period)].reindex(common)
                returns=table.pct_change(fill_method=None)*100
                errors=(returns.provider-returns.official).abs()[adjacent].dropna()*100
                variants[profile].setdefault('common_date_alignment',{})[period]={
                    'n':len(errors),'mean_absolute_return_difference_bp':float(errors.mean()),
                    'return_correlation':float(returns.provider[adjacent].corr(returns.official[adjacent]))}
                if period=='2022':common_scores[profile]=float(errors.mean())
        best=min(common_scores.values())
        tied=[profile for profile in profiles if abs(common_scores[profile]-best)<1e-9]
        results[symbol]={'best_common_date_profiles_using_2022_only':tied,'profiles':variants}
        print(symbol,json.dumps(results[symbol]),flush=True)
    (output/'results.json').write_text(json.dumps({'specification':spec,'assets':results},indent=2,allow_nan=False))


def main():
    p=argparse.ArgumentParser();p.add_argument('--cache',type=Path,required=True);p.add_argument('--daily',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True);a=p.parse_args();run(a.cache,a.daily,a.output)


if __name__=='__main__':main()
