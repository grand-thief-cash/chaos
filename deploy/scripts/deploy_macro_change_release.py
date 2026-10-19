"""Accept the committed macro-change release on142; shared promotion checks."""
from datetime import datetime, timezone, timedelta
from decimal import Decimal
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import time

from build_macro_change_release import VERSIONS, BASE_IMAGES, REUSED_COMPONENTS
from deploy_ft_rate_patch import (ROOT, call, ready, db_config, connect, audit_database,
    tasks, task_status, pause_collectors, proc_snapshot, stop, launch, save)

MIGRATION = '0026_cfi_dollar_source.sql'
JOB_NAMES = {'us_risk_jobs_calendar', 'us_risk_jobs_window'}


def load_manifest(path):
    manifest = json.loads(Path(path).read_text())
    if not manifest.get('passed') or manifest['versions'] != VERSIONS or manifest['base_images'] != BASE_IMAGES:
        raise ValueError('Wrong quantitative macro release artifact')
    if manifest.get('component_revisions') != {name:REUSED_COMPONENTS.get(name,manifest['commit']) for name in VERSIONS}:
        raise ValueError('Unreviewed component revision')
    for key in ('source', 'directory', 'package'):
        Path(manifest[key]).resolve().relative_to((ROOT/'logs').resolve())
    if hashlib.sha256(Path(manifest['package']).read_bytes()).hexdigest() != manifest['package_sha256']:
        raise ValueError('Artifact checksum differs')
    tree = subprocess.check_output(['git','rev-parse',manifest['commit']+':app'],cwd=ROOT,text=True).strip()
    if tree != manifest['app_tree']:
        raise ValueError('Application tree differs')
    return manifest


def migrate(cfg, source):
    path = Path(source)/'app/projects/phoenixA/migrations/postgresql/security'/MIGRATION
    text = path.read_text(); digest = hashlib.sha256(text.encode()).hexdigest()
    conn = connect(cfg)
    try:
        with conn:
            with conn.cursor() as cursor:
                cursor.execute("SET LOCAL lock_timeout='5s'")
                cursor.execute('SELECT pg_advisory_xact_lock(70861025)')
                cursor.execute('SELECT filename,checksum FROM ods._migrations')
                applied = dict(cursor.fetchall())
                if '0025_macro_change_and_employment.sql' not in applied:
                    raise ValueError('Required macro schema predecessor absent')
                if MIGRATION in applied:
                    if applied[MIGRATION] != digest:
                        raise ValueError('Existing migration checksum differs')
                    changed = False
                else:
                    cursor.execute(text)
                    cursor.execute('INSERT INTO ods._migrations(filename,checksum) VALUES(%s,%s)',(MIGRATION,digest))
                    changed = True
                cursor.execute("SELECT to_regclass('dwd.macro_change_cursor')::text")
                if cursor.fetchone() != ('dwd.macro_change_cursor',):
                    raise ValueError('Macro cursor schema absent')
                cursor.execute('SELECT source_id,source_code FROM govern.data_source_registry WHERE source_id=21')
                if cursor.fetchone()!=(21,'cfi'):raise ValueError('CFI registry identity differs')
        return {'changed':changed, 'filename':MIGRATION, 'checksum':digest}
    finally:
        conn.close()


def configure_employment(host):
    import configure_us_risk_tasks as module
    original = module.PLANS
    try:
        module.PLANS = [plan for plan in original if plan[0] in JOB_NAMES]
        if {p[0] for p in module.PLANS} != JOB_NAMES:
            raise ValueError('Employment task definitions absent')
        return module.configure(host,enable=False,verify=True)
    finally:
        module.PLANS = original


def verify_cpi_collector(host):
    import configure_us_risk_tasks as module
    original = module.PLANS
    try:
        module.PLANS = [plan for plan in original if plan[0] == 'us_risk_cpi_calendar']
        return module.configure(host,enable=False,verify=True)
    finally:
        module.PLANS = original


def verify_dollar_collector(host):
    import configure_us_risk_tasks as module
    original=module.PLANS
    try:
        module.PLANS=[plan for plan in original if plan[0]=='us_risk_quotes']
        return module.configure(host,enable=False,verify=True)
    finally:module.PLANS=original


def disable_new_jobs(host):
    for task in tasks(host):
        if task['name'] in JOB_NAMES:
            task_status(host,task['id'],False)


def task_status_checks(before, after):
    current={r['id']:r for r in after}
    original=[r for r in before if r['name'] not in JOB_NAMES]
    planned={r['name']:r['status'] for r in after if r['name'] in JOB_NAMES}
    return {'original_task_statuses_restored':all(r['id'] in current and current[r['id']]['status']==r['status'] for r in original),
            'original_task_count_checked':len(original),
            'employment_jobs_enabled':set(planned)==JOB_NAMES and all(s=='ENABLED' for s in planned.values())}


def wait_automatic_window(host, job):
    deadline = time.monotonic()+60
    while time.monotonic() < deadline:
        rows = call(host,8082,'GET',f"/api/v1/tasks/{job['task_id']}/runs",params={'limit':10})['items']
        for row in rows:
            stamp = datetime.fromisoformat(row['scheduled_time'].replace('Z','+00:00'))
            if row['id'] > job['run_id'] and stamp.second % 15 == 0 and row['status'] in ('SUCCESS','SKIPPED'):
                return {k:row[k] for k in ('id','task_id','scheduled_time','status','end_time')}
        time.sleep(1)
    raise RuntimeError('No autonomous employment window completion observed')


def automatic_job(jobs):
    """Select the fast window, or the sole collector in an incremental release."""
    windows = [job for job in jobs.values() if job.get('scope') == 'window']
    if len(windows) == 1:
        return windows[0]
    if len(jobs) == 1:
        return next(iter(jobs.values()))
    raise ValueError('Ambiguous automatic collector acceptance')


def database_facts(cfg):
    conn = connect(cfg)
    try:
        conn.set_session(readonly=True)
        with conn.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM dwd.macro_change_cursor WHERE ruleset_version='MACRO_CHANGES_V1'")
            cursors = cursor.fetchone()[0]
            cursor.execute('SELECT count(*) FROM ods.us_risk_observation')
            observations = cursor.fetchone()[0]
            cursor.execute('SELECT count(*) FROM dwd.us_risk_event_notice')
            events = cursor.fetchone()[0]
            cursor.execute("SELECT count(*) FROM dwd.macro_change_cursor c JOIN ods.us_risk_observation o ON o.observation_id=c.last_observation_id WHERE o.metric='DXY' AND o.source=21")
            dollar_cursors=cursor.fetchone()[0]
        return {'macro_cursors':cursors, 'observations':observations, 'events':events,'dollar_cursors':dollar_cursors}
    finally:
        conn.close()


def wait_worker_cycles(host, cfg, started_at, timeout=360):
    # A retained production daily worker normally ticks every300seconds.
    # Require a new successful cycle; do not race its existing phase with a
    # startup-only50second timeout used when every worker was restarted.
    deadline = time.monotonic()+timeout
    while True:
        overview = call(host,8087,'GET','/api/v1/risk/us/overview')
        counts = database_facts(cfg)
        workers_ok = all(overview[k]['enabled'] and not overview[k]['errors'] and overview[k]['last_success']
            and datetime.fromisoformat(overview[k]['last_success'].replace('Z','+00:00')) >= started_at
            for k in ('daily_worker','event_worker'))
        if workers_ok and counts['macro_cursors'] >= 5 and counts['dollar_cursors']>=1:
            return overview,counts,workers_ok
        if time.monotonic() > deadline:
            raise RuntimeError('New worker health/cursor initialization incomplete')
        time.sleep(1)


def inflation_context_matches(overview, releases):
    """Check displayed momentum against exact persisted monthly inputs."""
    rows={r['observation_id']:r for r in releases}
    pace=overview['macro_factors'][0].get('inflation_pace',[])
    if {p['metric'] for p in pace}!={'CPI_HEADLINE_MOM_SA','CPI_CORE_MOM_SA'}:return False
    for item in pace:
        periods=item['previous_periods']+item['recent_periods']
        if len(item['months'])!=6:return False
        for period,month in zip(periods,item['months']):
            if not month or month['observation_id'] not in rows:return False
            row=rows[month['observation_id']]
            if (row['metric'],row['source'],row['reference_period'],row['actual'])!=(item['metric'],item['source'],period,month['actual']):return False
        for key,part in (('previous',item['months'][:3]),('recent',item['months'][3:])):
            if not item[key]:return False
            factor=Decimal(1)
            for row in part:factor*=1+Decimal(str(row['actual']))/100
            if abs(Decimal(str(item[key]['annualized_pct']))-(factor**4-1)*100)>Decimal('1e-10'):return False
    return True


def acceptance(host, before, before_counts, cfg, started_at):
    overview,counts,workers_ok=wait_worker_cycles(host,cfg,started_at)
    jobs = overview.get('employment') or {}
    current, upcoming = jobs.get('releases',[]), jobs.get('upcoming',[])
    releases = call(host,8085,'GET','/api/v2/macro-risk/releases',params={'start_date':(started_at-timedelta(days=240)).date().isoformat(),'limit':1000})['data']
    actual = [r for r in releases if r['metric'] in {'NFP_PAYROLL_CHANGE_SA','UNEMPLOYMENT_RATE_SA'} and r['actual'] is not None]
    source_ok = bool(actual)
    for row in actual:
        raw = row['raw_payload']['source_row']
        if row['source'] == 'eastmoney':
            value = Decimal(str(raw['VALUE']))
        elif row['source'] == 'baidu':
            multiplier = 10 if row['metric']=='NFP_PAYROLL_CHANGE_SA' else 1
            value = Decimal(str(raw['pubVal']).replace(',','').replace('−','-').removesuffix('%')) * multiplier
        else:
            raise ValueError('Unverified employment value contract: '+row['source'])
        source_ok &= Decimal(str(row['actual'])) == value
    factors = {r['code']:r for r in overview['macro_factors']}
    dollar=factors['DXY'].get('latest')
    dollar_raw=(dollar or {}).get('raw_payload',{}).get('source_row',{})
    old_factors = {r['code']:r for r in before['macro_factors']}
    cpi = lambda rows: sorted((r['metric'],r['scheduled_at'],r['actual']) for r in rows)
    units = {r['metric']:r.get('unit') for r in current}
    checks = {
        'health_version':call(host,8087,'GET','/health')['version'] == VERSIONS['aegis'],
        'both_workers_healthy_after_start':workers_ok,
        'macro_cursor_initialized':counts['macro_cursors']>=5,
        'employment_two_actuals':jobs.get('status')=='AVAILABLE' and len(current)==2,
        'employment_native_units':units=={'NFP_PAYROLL_CHANGE_SA':'thousand_persons','UNEMPLOYMENT_RATE_SA':'percent'},
        'employment_independent_source_active':all(r['actual_source']=='eastmoney' for r in current),
        'actual_source_numbers_roundtrip':source_ok,
        'retrospective_consensus_not_prior':all(r['pre_release_consensus'] is None for r in current),
        'upcoming_two_actuals_empty':len(upcoming)==2 and all(r['actual'] is None for r in upcoming),
        'original_cpi_four_retained':len(factors['CPI']['releases'])==4 and cpi(factors['CPI']['releases'])==cpi(old_factors['CPI']['releases']),
        'six_month_cpi_context_matches_persisted_inputs':inflation_context_matches(overview,releases),
        'cfi_dollar_actual_clock_and_own_baseline':bool(dollar and dollar['source']=='cfi' and dollar['provider_identity']=='14007:UDI'
            and dollar['unit']=='index_points' and dollar['source_at'] and dollar['baseline_kind']=='previous_close'
            and Decimal(str(dollar['value']))==Decimal(dollar_raw['price_text'])
            and Decimal(str(dollar['baseline_value']))==Decimal(dollar_raw['price_text'])-Decimal(dollar_raw['point_change_text'])),
        'cfi_dollar_persisted_consumer_cursor':counts['dollar_cursors']>=1,
        'cpi_independent_sources_active':{r['metric']:r['actual_source'] for r in factors['CPI']['releases']}=={
            'CPI_HEADLINE_MOM_SA':'eastmoney','CPI_HEADLINE_YOY_NSA':'eastmoney','CPI_CORE_MOM_SA':'eastmoney','CPI_CORE_YOY_NSA':'fred'},
        'original_market_states_retained':{r['asset']:r['daily_state']['state_id'] for r in overview['market_channels']}=={r['asset']:r['daily_state']['state_id'] for r in before['market_channels']},
        'original_observations_retained':counts['observations']>=before_counts['observations'],
        'no_archive_notice_broadcast':counts['events']==before_counts['events'],
        'macro_movement_units_match':all(r.get('movement') is None or (r['movement']['unit']==r['change']['unit'] and abs(r['movement']['value']-r['change']['value'])<1e-9) for r in factors.values()),
        'independent_five_macro_facts_retained':all(factors[k].get('latest') for k in ('US2Y','US10Y','US30Y','BRENT')) and len(factors)==6,
        'legacy_macro_api_available':bool(call(host,8087,'GET','/api/v1/risk/macro/overview')),
    }
    if not all(checks.values()):
        raise RuntimeError('Macro acceptance failed: '+str(checks))
    return {'checks':checks,'overview':overview,'database_counts':counts}


def development(manifest, out, preflight):
    host='192.168.31.142';source=Path(manifest['source']);cfg=db_config('dev')
    recorded=json.loads((Path(preflight)/'development-processes-private.json').read_text())
    original={name:proc_snapshot(proc['pid']) for name,proc in recorded.items()}
    for name,proc in original.items():
        if proc['start']!=recorded[name]['start'] or not proc['cwd'].startswith(str(ROOT/'logs')):
            raise ValueError('Development resident changed: '+name)
        if (name=='phoenixa' and not proc['args'][0].endswith('/phoenixa')) or (name!='phoenixa' and name+'.main' not in proc['args']):
            raise ValueError('Unexpected development process: '+name)
    private=out/'original-processes-private.json';save(private,original);private.chmod(0o600)
    snapshot=tasks(host);save(out/'tasks-before.json',snapshot)
    before=call(host,8087,'GET','/api/v1/risk/us/overview')
    before_counts={'observations':sum(row[1] for row in audit_database(cfg)['source_counts']), 'events':audit_database(cfg)['event_notice_count']}
    save(out/'database-before.json',audit_database(cfg))
    paused=[];started={};stopped=set();backend_floor=False;jobs={};success=False
    began=datetime.now(timezone.utc)
    try:
        pause_collectors(host,snapshot,paused)
        for name in ('aegis','artemis'):
            stop(original[name]);stopped.add(name)
        migration=migrate(cfg,source)
        stop(original['phoenixa']);stopped.add('phoenixa')
        for name in ('phoenixa','aegis','artemis'):
            project=source/'app/projects'/('phoenixA' if name=='phoenixa' else name)
            env=dict(original[name]['env'])
            if name=='phoenixa':
                args=[Path(manifest['directory'])/'phoenixa','--config',ROOT/'app/projects/phoenixA/config/config-home.yaml'];port=8085;path='/api/v2/us-risk/observations/latest'
            elif name=='aegis':
                env.update(PYTHONPATH=str(project),AEGIS_US_DAILY_ENABLED='true',AEGIS_US_EVENTS_ENABLED='true')
                args=[ROOT/'venv/bin/python','-m','aegis.main','-c',ROOT/'app/projects/aegis/config/config.yaml','-e','development-home'];port=8087;path='/health'
            else:
                env['PYTHONPATH']=str(project)
                args=[ROOT/'venv/bin/python','-m','artemis.main','-c',ROOT/'app/projects/artemis/config/config-home.yaml'];port=8084;path='/tasks'
            started[name]=launch(name,args,project,env,out)
            ready(host,port,path,VERSIONS['aegis'] if name=='aegis' else None)
            if name=='aegis':backend_floor=True
            print('MACRO_DEV_READY',name,started[name]['pid'],flush=True)
        jobs=configure_employment(host)
        cpi_job=verify_cpi_collector(host)
        dollar_job=verify_dollar_collector(host)
        result=acceptance(host,before,before_counts,cfg,began)
        for job in jobs.values():
            task_status(host,job['task_id'],True);job['enabled']=True
        automatic=wait_automatic_window(host,automatic_job(jobs))
        result.update(commit=manifest['commit'],versions=manifest['versions'],jobs=jobs,cpi_job=cpi_job,dollar_job=dollar_job,automatic_window=automatic,
                      migration=migration,pids={n:p['pid'] for n,p in started.items()},compatibility_floor={'phoenixa':VERSIONS['phoenixa'],'aegis':VERSIONS['aegis']})
        success=True
    except Exception as error:
        disable_new_jobs(host)
        for name,proc in reversed(list(started.items())):
            if backend_floor and name in ('phoenixa','aegis'):continue
            try:stop(proc)
            except (FileNotFoundError,ProcessLookupError):pass
        for name in ('phoenixa','aegis','artemis'):
            if name in stopped and not (backend_floor and name in ('phoenixa','aegis')):
                p=original[name];launch(name+'-rollback',p['args'],p['cwd'],p['env'],out)
        save(out/'results.json',{'passed':False,'error':type(error).__name__+': '+str(error),
                                'compatible_backends_retained':backend_floor})
        raise
    finally:
        for identity in paused:task_status(host,identity,True)
    if success:
        statuses=task_status_checks(snapshot,tasks(host))
        if not statuses['original_task_statuses_restored'] or not statuses['employment_jobs_enabled']:
            raise RuntimeError('Original/planned task statuses differ: '+str(statuses))
        result.update(statuses,passed=True,finished_at=datetime.now(timezone.utc).isoformat())
        save(out/'results.json',result)
        print('MACRO_DEV_ACCEPTED',json.dumps({k:result[k] for k in ('passed','commit','pids','checks','automatic_window')}),flush=True)
        return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest',default=str(ROOT/'logs/macro-changes-release-latest.json'))
    parser.add_argument('--preflight',default=str(ROOT/'logs/macro-r46-preflight'))
    parser.add_argument('--output',required=True)
    args=parser.parse_args()
    out=Path(args.output).resolve();out.relative_to((ROOT/'logs').resolve())
    if out==ROOT/'logs':raise ValueError('Deployment output must be a child directory')
    out.mkdir(mode=0o700,exist_ok=False)
    development(load_manifest(args.manifest),out,args.preflight)
