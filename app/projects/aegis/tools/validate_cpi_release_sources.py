#!/usr/bin/env python3
"""R25: actual source identities, reference values and causal release journal."""
import argparse
from datetime import datetime,timezone
from decimal import Decimal,ROUND_HALF_UP
import hashlib
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from aegis.domain.macro_release import parse_baidu,parse_forexfactory,append_vintages,release_view
from experiment_cpi_event_timing import parse_nowcast_archive


def run(root,output):
    output.mkdir(parents=True,exist_ok=False)
    spec=json.loads((root/'logs/r25_source_specification.json').read_text())
    spec['sha256']=hashlib.sha256((root/'logs/r25_source_specification.json').read_bytes()).hexdigest()
    pub=root/'logs/macro-public-calendar-poc-20261018';meta=json.loads((pub/'manifest.json').read_text())
    ff=parse_forexfactory(json.loads((pub/'ff_week.raw').read_text()),meta['ff_week']['received_at'])
    current=parse_baidu(json.loads((pub/'baidu_cpi_day.raw').read_text()),meta['baidu_cpi_day']['received_at'])
    journal=append_vintages([],ff+current)
    captures={};all_observations=current.copy()
    for folder in ['macro-baidu-cpi-validation-20261018','macro-baidu-cpi-extra-validation-20261018']:
        cache=root/'logs'/folder
        for date,record in json.loads((cache/'manifest.json').read_text()).items():
            parsed=[]
            for page in record.get('pages',[]):
                path=cache/(date+'_'+str(page['page'])+'.raw')
                if page.get('status')!=200 or 'error' in page:continue
                parsed.extend(parse_baidu(json.loads(path.read_text()),page['received_at']))
            captures[date]={'observations':parsed,'source_rows':record.get('rows'),
                'page_count':len(record.get('pages',[])),'complete':record.get('complete')}
            all_observations.extend(parsed);journal=append_vintages(journal,parsed)
    reference={'CPI_HEADLINE_MOM_SA':.6,'CPI_CORE_MOM_SA':.3,'CPI_HEADLINE_YOY_NSA':3.7,'CPI_CORE_YOY_NSA':2.6}
    official={'url':'https://www.bls.gov/news.release/cpi.nr0.htm','release_date':'2026-10-14',
        'reference_period':'2026-09','values':reference,'verification':'OfficialBLSwebread, direct142HTTP403. Snapshotreferenceverified2026-10-18; not a live first-publication measurement.'}
    latest={x['metric']:x for x in current}
    actual_checks={m:latest.get(m,{}).get('actual')==v for m,v in reference.items()}
    consensus_checks={m:latest[m]['consensus']==next((x['consensus'] for x in ff if x['metric']==m),None)
                      for m in latest}
    em=json.loads((root/'logs/macro-em-cpi-poc-20261018/cpi_yoy.raw').read_text())['result']['data']
    em_latest=next(x for x in em if x.get('VALUE') is not None)
    em_upcoming=next((x for x in em if x.get('VALUE') is None),None)
    archive,_=parse_nowcast_archive(json.loads((root/'logs/macro-event-sources-20261018/nowcast_month.json').read_text()))
    history=[]
    for date,capture in sorted(captures.items()):
        if date not in archive.index.strftime('%Y-%m-%d'):continue
        expected=archive.loc[date]
        for metric,key in [('CPI_HEADLINE_MOM_SA','headline_actual'),('CPI_CORE_MOM_SA','core_actual')]:
            # Older archives use initial model-archive publication numbers.
            if key not in expected:raise KeyError(('Archiveactualcolumn',key,list(expected.index)))
            value=float(Decimal(str(expected[key])).quantize(Decimal('.1'),rounding=ROUND_HALF_UP))
            found=next((r for r in capture['observations'] if r['metric']==metric),None)
            history.append({'date':date,'metric':metric,'official_initial_rounded':value,
                'actual':found['actual'] if found else None,'matches':bool(found and found['actual']==value)})
    asof=datetime.now(timezone.utc).isoformat()
    latest_views=[release_view(journal,x['event_key'],asof) for x in current]
    upcoming=[release_view(journal,x['event_key'],asof) for x in captures.get('2026-11-10',{}).get('observations',[])]
    initial_dates=spec['historical_dates_to_validate']
    good_dates=[d for d in initial_dates if len([r for r in history if r['date']==d and r['matches']])==2]
    results={'specification':spec,'official_reference':official,'current_actual_checks':actual_checks,
        'current_consensus_crosscheck':consensus_checks,'historical_checks':history,
        'eastmoney_reference':{'latest':em_latest,'upcoming':em_upcoming,
            'matches_bls_headline_yoy':em_latest['VALUE']==reference['CPI_HEADLINE_YOY_NSA'],
            'schedule_precision':'date_only; midnight placeholder is not a publication timestamp'},
        'original_historical_dates_both_mom_match':good_dates,'capture_summary':{d:{k:v for k,v in c.items() if k!='observations'} for d,c in captures.items()},
        'current_views':latest_views,'upcoming_views':upcoming,
        'archived_pre_release_consensus_count_for_past_event':sum(x['pre_release_consensus'] is not None for x in latest_views),
        'original_component_criteria_met':bool(all(actual_checks.values()) and len(good_dates)>=4),
        'decision':'Baidu selected for current CPI fact collection; publishedForexFactoryweeklyexport supplies calendar/consensus crosscheck, EastmoneyYoY/date reference. Historicalsourcecoverage failures retained; do not manufacture pre-releasevintages or a publishinglatencySLA.',
        'limitations_that_change_interpretation':['Currentsourcecaptureoccurred4daysafterOct14,soHTTPdurationisnotreleaseavailabilitylatency',
            'SomeolderBaiducalendarqueriesemptyand2024coremonthlylabelisNSA,notrelabeledSA',
            'ForexFactoryexporthasnoactualandmustbecachedhourly,notusedasactualdatafeed'],
        'journal_observations':len(journal)}
    capture_dirs=['macro-public-calendar-poc-20261018','macro-baidu-cpi-validation-20261018',
                  'macro-baidu-cpi-extra-validation-20261018','macro-em-cpi-poc-20261018']
    results['input_hashes']={str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest()
        for folder in capture_dirs for p in sorted((root/'logs'/folder).iterdir())
        if p.suffix=='.raw' or p.name=='manifest.json'}
    archive_path=root/'logs/macro-event-sources-20261018/nowcast_month.json'
    results['input_hashes'][str(archive_path.relative_to(root))]=hashlib.sha256(archive_path.read_bytes()).hexdigest()
    (output/'journal.json').write_text(json.dumps(journal,indent=2,ensure_ascii=False))
    (output/'results.json').write_text(json.dumps(results,indent=2,ensure_ascii=False,allow_nan=False))
    print(json.dumps({'current_actual_checks':actual_checks,'consensus_checks':consensus_checks,
        'matched_historic_dates':good_dates,'history':history,'upcoming':upcoming},ensure_ascii=False),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,default=Path('.'));p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();run(a.root,a.output)
