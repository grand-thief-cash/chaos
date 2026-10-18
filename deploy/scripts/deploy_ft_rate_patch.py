"""Incremental FT quote promotion:142 acceptance, then72 apps/35 storage.

No historical seeding. After new PhoenixA accepts traffic, rollback retains
that compatible binary so source20 observations remain readable.
"""
from pathlib import Path
from datetime import datetime,timezone
import argparse
import hashlib
import json
import os
import signal
import subprocess
import sys
import time
import requests
import psycopg2
import yaml

ROOT=Path(__file__).resolve().parents[2]
MIGRATION='0024_ft_yield_published_change.sql'
EXPECTED={'phoenixa':'1.51.1','artemis':'0.67.1','aegis':'0.11.1','cthulhu':'0.48.1'}
RATE_JOB='us_risk_rate_quotes'
ACTIVE='/home/machine/data_volume/nginx/html/browser'

def load_manifest(path):
    value=json.loads(Path(path).read_text())
    if not value.get('passed') or value['versions']!=EXPECTED:raise ValueError('Wrong patch artifact')
    source=Path(value['source']).resolve();source.relative_to((ROOT/'logs').resolve())
    if hashlib.sha256(Path(value['package']).read_bytes()).hexdigest()!=value['package_sha256']:raise ValueError('Package checksum mismatch')
    tree=subprocess.check_output(['git','rev-parse',value['commit']+':app'],cwd=ROOT,text=True).strip()
    if tree!=value['app_tree']:raise ValueError('Application tree mismatch')
    value['source_path']=source
    return value

def call(host,port,method,path,**kwargs):
    r=requests.request(method,f'http://{host}:{port}'+path,timeout=30,**kwargs)
    r.raise_for_status();return r.json() if r.content else {}

def ready(host,port,path,version=None):
    deadline=time.monotonic()+50
    while time.monotonic()<deadline:
        try:
            result=call(host,port,'GET',path)
            if version is None or result.get('version')==version:return result
        except requests.RequestException:pass
        time.sleep(.5)
    raise RuntimeError(f'Service not ready: {host}:{port}{path}')

def db_config(environment):
    filename='config-home.yaml' if environment=='dev' else 'config-production.yaml'
    cfg=yaml.safe_load((ROOT/'app/projects/phoenixA/config'/filename).read_text())['postgres_gorm']['data_sources']['security']
    if cfg['host']!='192.168.31.35' or cfg['database']!='security_'+environment:raise ValueError('Unexpected storage target')
    return cfg

def connect(cfg):
    return psycopg2.connect(host=cfg['host'],port=cfg['port'],dbname=cfg['database'],user=cfg.get('username',cfg.get('user')),password=cfg['password'],connect_timeout=10)

def audit_database(cfg):
    conn=connect(cfg)
    try:
        conn.set_session(readonly=True)
        with conn.cursor() as c:
            c.execute('SELECT filename FROM ods._migrations ORDER BY filename');applied=[r[0] for r in c.fetchall()]
            c.execute('SELECT source_id,source_code FROM govern.data_source_registry ORDER BY source_id');registry=c.fetchall()
            c.execute('SELECT source,count(*) FROM ods.us_risk_observation GROUP BY source ORDER BY source');counts=c.fetchall()
            c.execute('SELECT count(*) FROM dwd.us_risk_event_notice');notices=c.fetchone()[0]
        return {'database':cfg['database'],'applied':applied,'registry':registry,'source_counts':counts,'event_notice_count':notices}
    finally:conn.close()

def migrate(cfg,source):
    conn=connect(cfg)
    try:
        with conn:
            with conn.cursor() as c:
                c.execute("SET LOCAL lock_timeout='5s'")
                c.execute('SELECT pg_advisory_xact_lock(70861024)')
                c.execute('SELECT filename FROM ods._migrations');applied={r[0] for r in c.fetchall()}
                folder=source/'app/projects/phoenixA/migrations/postgresql/security'
                pending=sorted(p.name for p in folder.glob('*.sql') if p.name not in applied)
                if pending not in ([],[MIGRATION]):raise ValueError('Unexpected pending migrations: '+str(pending))
                c.execute("SELECT source_id,source_code FROM govern.data_source_registry WHERE source_id=20 OR source_code='ft'")
                if any(i!=20 or code!='ft' for i,code in c.fetchall()):raise ValueError('FT source identity conflict')
                if pending:
                    text=(folder/MIGRATION).read_text();c.execute(text)
                    c.execute('INSERT INTO ods._migrations(filename,checksum) VALUES(%s,%s)',(MIGRATION,hashlib.sha256(text.encode()).hexdigest()))
                c.execute("SELECT data_type FROM information_schema.columns WHERE table_schema='ods' AND table_name='us_risk_observation' AND column_name='published_day_change_pp'")
                if c.fetchone()!=('numeric',):raise ValueError('FT storage column absent')
        return pending
    finally:conn.close()

def tasks(host):return call(host,8082,'GET','/api/v1/tasks/?limit=200')['items']
def task_status(host,identity,enabled):call(host,8082,'PATCH',f'/api/v1/tasks/{identity}/'+('enable' if enabled else 'disable'))

def pause_collectors(host,snapshot,paused):
    for row in snapshot:
        if row['target_service']=='artemis' and row['status']=='ENABLED':
            task_status(host,row['id'],False);paused.append(row['id'])
    deadline=time.monotonic()+60
    while True:
        active=call(host,8082,'GET','/api/v1/runs/active?limit=200')['items']
        if not [r for r in active if r.get('target_service')=='artemis' and r['status'] in ('RUNNING','DISPATCHING','WAIT_CALLBACK','CALLBACK_PENDING') and not r.get('end_time')]:return
        if time.monotonic()>deadline:raise RuntimeError('Existing collector jobs did not drain')
        time.sleep(1)

def configure_rate(host):
    import configure_us_risk_tasks as module
    previous=module.PLANS
    try:
        module.PLANS=[plan for plan in previous if plan[0]==RATE_JOB]
        if len(module.PLANS)!=1:raise ValueError('Dedicated rate plan missing')
        jobs=module.configure(host,enable=False,verify=True)
        if jobs[RATE_JOB]['status']!='SUCCESS':raise RuntimeError('Rate collector did not execute successfully')
        return jobs[RATE_JOB]
    finally:module.PLANS=previous

def facts(host,before):
    overview=call(host,8087,'GET','/api/v1/risk/us/overview')
    macros={r['code']:r for r in overview['macro_factors']}
    rows=call(host,8085,'GET','/api/v2/us-risk/observations/latest')['data']
    ft={r['metric']:r for r in rows if r['source']=='ft'}
    checks={'both_ft_quotes_persisted':set(ft)=={'US2Y','US10Y'},
        'health_version':call(host,8087,'GET','/health')['version']=='0.11.1',
        'workers_enabled_and_clean':all(overview[k]['enabled'] and not overview[k]['errors'] for k in ('daily_worker','event_worker')),
        'old_states_retained':{r['asset']:r['daily_state']['state_id'] for r in before['market_channels']}=={r['asset']:r['daily_state']['state_id'] for r in overview['market_channels']},
        'old_notices_retained':{r['notice_id'] for r in before['notices']}=={r['notice_id'] for r in overview['notices']},
        'six_macro_rows':len(macros)==6,
        'old_30y_brent_cpi_retained':all(macros[k].get('latest') for k in ('US30Y','BRENT')) and bool(macros['CPI'].get('releases'))}
    for metric,symbol in [('US2Y','US2YT'),('US10Y','US10YT')]:
        row=ft[metric];factor=macros[metric];raw=row['raw_payload']
        pp=row['published_day_change_pp'];source=raw['source_row']
        pp_matches=(pp==float(source['day_change_text'].split('/')[0].strip().replace('−','-'))) if pp is not None else source.get('day_change_text') in (None,'—','--','-')
        change_matches=(factor['change']['baseline_kind']=='published_day_change' and factor['change']['baseline'] is None and abs(factor['change']['value']-pp*100)<1e-9) if pp is not None else factor['change'] is None
        checks[metric+'_native_fact_contract']=(row['provider_identity']==symbol and row['frequency']=='quote' and row['unit']=='percent' and row['source_at'] is not None and row['baseline_value'] is None and row['value']==float(source['yield_text']) and pp_matches)
        checks[metric+'_display_contract']=(factor['latest']['source']=='ft' and factor['latest']['declared_delay_minutes']==raw['declared_delay_minutes'] and change_matches)
        quote=call(host,8087,'GET','/api/v1/risk/us/series',params={'metric':metric,'frequency':'quote','days':7})['streams']
        daily=call(host,8087,'GET','/api/v1/risk/us/series',params={'metric':metric,'frequency':'daily','days':7})['streams']
        checks[metric+'_separate_quote_daily_streams']=(any(r['source']=='ft' and r['provider_identity']==symbol for r in quote) and bool(daily) and all(r['source']!='ft' for r in daily))
    if not all(checks.values()):raise RuntimeError('Patch acceptance failed: '+str(checks))
    return {'checks':checks,'overview':overview,'ft_rows':ft}

def save(path,value):path.write_text(json.dumps(value,ensure_ascii=False,indent=2,default=str)+'\n')
def proc_snapshot(pid):
    proc=Path('/proc')/str(pid)
    args=[os.fsdecode(x) for x in (proc/'cmdline').read_bytes().split(b'\0') if x]
    env=dict(x.split('=',1) for x in os.fsdecode((proc/'environ').read_bytes()).split('\0') if '=' in x)
    return {'pid':pid,'args':args,'env':env,'cwd':str((proc/'cwd').resolve()),'start':(proc/'stat').read_text().split(') ',1)[1].split()[19]}

def stop(proc):
    current=proc_snapshot(proc['pid'])
    if current['start']!=proc['start']:raise RuntimeError('PID was reused; process left untouched')
    os.kill(proc['pid'],signal.SIGTERM);deadline=time.monotonic()+20
    path=Path('/proc')/str(proc['pid'])
    while time.monotonic()<deadline:
        try:
            if not path.exists() or (path/'stat').read_text().split(') ',1)[1].startswith('Z '):return
        except FileNotFoundError:return
        time.sleep(.2)
    raise RuntimeError('Process did not stop')

def launch(name,args,cwd,env,out):
    with (out/(name+'.log')).open('ab') as stream:
        process=subprocess.Popen([str(x) for x in args],cwd=cwd,env=env,stdin=subprocess.DEVNULL,stdout=stream,stderr=subprocess.STDOUT,start_new_session=True)
    return proc_snapshot(process.pid)

def development(manifest,out,previous):
    host='192.168.31.142';source=manifest['source_path'];cfg=db_config('dev')
    previous=json.loads(Path(previous).read_text());original={n:proc_snapshot(pid) for n,pid in previous['pids'].items()}
    if set(original)!={'phoenixa','artemis','aegis'}:raise ValueError('Unexpected resident process set')
    for name,proc in original.items():
        if name=='phoenixa' and not proc['args'][0].endswith('/phoenixa'):raise ValueError('Unexpected PhoenixA process')
        if name!='phoenixa' and name+'.main' not in proc['args']:raise ValueError('Unexpected Python process')
        if '/logs/macro-release-' not in proc['cwd']:raise ValueError('Resident is not a known clean release')
    backup=out/'private-original-processes.json';save(backup,original);backup.chmod(0o600)
    snapshot=tasks(host);save(out/'tasks-before.json',snapshot)
    before=call(host,8087,'GET','/api/v1/risk/us/overview');save(out/'database-before.json',audit_database(cfg))
    paused=[];started={};stopped=set();phoenix_accepted=False;job=None
    try:
        pause_collectors(host,snapshot,paused);migrate(cfg,source)
        for name in ('aegis','artemis','phoenixa'):stop(original[name]);stopped.add(name)
        for name in ('phoenixa','artemis','aegis'):
            project=source/'app/projects'/('phoenixA' if name=='phoenixa' else name);env=dict(original[name]['env'])
            if name=='phoenixa':args=[Path(manifest['directory'])/'phoenixa','--config',ROOT/'app/projects/phoenixA/config/config-home.yaml'];port=8085;path='/api/v2/us-risk/observations/latest'
            elif name=='artemis':env['PYTHONPATH']=str(project);args=[ROOT/'venv/bin/python','-m','artemis.main','-c',ROOT/'app/projects/artemis/config/config-home.yaml'];port=8084;path='/tasks'
            else:env.update(PYTHONPATH=str(project),AEGIS_US_DAILY_ENABLED='true',AEGIS_US_EVENTS_ENABLED='true');args=[ROOT/'venv/bin/python','-m','aegis.main','-c',ROOT/'app/projects/aegis/config/config.yaml','-e','development-home'];port=8087;path='/health'
            started[name]=launch(name,args,project,env,out);ready(host,port,path,'0.11.1' if name=='aegis' else None)
            if name=='phoenixa':phoenix_accepted=True
            print('DEV_PATCH_READY',name,started[name]['pid'],flush=True)
        job=configure_rate(host);result=facts(host,before)
        task_status(host,job['task_id'],True);job['enabled']=True
        result.update(passed=True,commit=manifest['commit'],pids={n:p['pid'] for n,p in started.items()},job=job,database_after=audit_database(cfg),compatibility_floor='PhoenixA1.51.1')
        save(out/'results.json',result);return result
    except Exception as error:
        for task in tasks(host):
            if task['name']==RATE_JOB:task_status(host,task['id'],False)
        for name,proc in reversed(list(started.items())):
            if name=='phoenixa' and phoenix_accepted:continue
            try:stop(proc)
            except (FileNotFoundError,ProcessLookupError):pass
        for name in ('phoenixa','artemis','aegis'):
            if name not in stopped or (name=='phoenixa' and phoenix_accepted):continue
            p=original[name];launch(name+'-rollback',p['args'],p['cwd'],p['env'],out)
        save(out/'results.json',{'passed':False,'error':type(error).__name__+': '+str(error),'compatible_phoenix_retained':phoenix_accepted})
        raise
    finally:
        for identity in paused:task_status(host,identity,True)

def production(manifest,out,password):
    from deploy_macro_release import Remote
    dev=json.loads((ROOT/'logs/macro-r39-development/results.json').read_text())
    if not dev['passed'] or dev['commit']!=manifest['commit']:raise ValueError('This artifact has not passed142 acceptance')
    host='192.168.31.72';cfg=db_config('prod');source=manifest['source_path'];remote=Remote(password)
    stamp=time.strftime('%Y%m%d-%H%M%S');folder='/home/machine/docker_deploy/ft-rates-'+stamp
    backup_front=ACTIVE+'.backup-ft-rates-'+stamp;backup_aegis='aegis-backup-ft-rates-'+stamp
    paused=[];rolled=[];old_aegis=False;new_aegis=False;switched=False;phoenix_accepted=False
    try:
        baseline={n:remote.inspect(n) for n in ('phoenixa','artemis','aegis')}
        if not all(baseline[n]['State']['Running'] and baseline[n]['Config']['Image']==manifest['base_images'][n] for n in baseline):raise ValueError('Production image baseline changed')
        if baseline['aegis']['HostConfig']['NetworkMode']!='host' or baseline['aegis']['Mounts']:raise ValueError('Unexpected Aegis topology')
        remote.run(['mkdir','-m','700',folder]);remote.write(folder+'/baseline.json',json.dumps(baseline))
        plans={}
        for name in ('phoenixa','artemis'):
            state=baseline[name];labels=state['Config']['Labels'];original=labels['com.docker.compose.project.config_files']
            if ',' in original:raise ValueError('Multiple Compose files require an explicit merge')
            text=remote.read(original);remote.write(folder+'/'+name+'-original.yaml',text)
            configuration=yaml.safe_load(text);service=labels['com.docker.compose.service']
            configuration['services'][service]['image']=name+':v'+manifest['versions'][name]
            configuration['services'][service]['environment']=dict(x.split('=',1) for x in state['Config']['Env'] if '=' in x)
            target=folder+'/'+name+'.yaml';remote.write(target,yaml.safe_dump(configuration,sort_keys=False))
            args=['docker','compose','-p',labels['com.docker.compose.project'],'--project-directory',labels['com.docker.compose.project.working_dir'],'-f',target]
            resolved=json.loads(remote.run(args+['config','--format','json']))
            mounts={r['target']:r.get('source') for r in resolved['services'][service].get('volumes',[])}
            if not all(mounts.get(r['Destination'])==r['Source'] for r in state['Mounts'] if r['Type']=='bind'):raise ValueError('Bind mount changed')
            plans[name]={'args':args,'service':service,'original':original}
        redis={n:yaml.safe_load(remote.read('/home/machine/data_volume/'+('phoenixA' if n=='phoenixa' else n)+'/config/config.yaml'))['redis']['db'] for n in ('phoenixa','artemis')}
        if redis!={'phoenixa':1,'artemis':3}:raise ValueError('Unexpected Redis DBs')
        remote.sftp.put(manifest['package'],folder+'/payload.tar.gz')
        if remote.run(['sha256sum',folder+'/payload.tar.gz']).split()[0]!=manifest['package_sha256']:raise ValueError('Transferred artifact checksum mismatch')
        remote.run(['tar','-xzf',folder+'/payload.tar.gz','-C',folder])
        for name in baseline:
            print('BUILD_PATCH_IMAGE',name,flush=True);remote.run(['docker','build','-f',folder+'/Dockerfile.'+name,'-t',name+':v'+manifest['versions'][name],folder])
        snapshot=tasks(host);save(out/'tasks-before.json',snapshot);before=call(host,8087,'GET','/api/v1/risk/us/overview')
        save(out/'database-before.json',audit_database(cfg));pause_collectors(host,snapshot,paused);migrate(cfg,source)
        for name,port,path in [('phoenixa',8085,'/api/v2/us-risk/observations/latest'),('artemis',8084,'/tasks')]:
            plan=plans[name];rolled.append(name);remote.run(plan['args']+['up','-d','--no-deps','--no-build',plan['service']]);ready(host,port,path)
            if name=='phoenixa':phoenix_accepted=True
            print('PRODUCTION_PATCH_READY',name,flush=True)
        remote.run(['docker','stop','--time','20','aegis']);remote.run(['docker','rename','aegis',backup_aegis]);old_aegis=True
        environment=dict(x.split('=',1) for x in baseline['aegis']['Config']['Env'] if '=' in x)
        if any('\n' in v or '\r' in v for v in environment.values()):raise ValueError('Multiline environment value')
        remote.write(folder+'/aegis.env','\n'.join(k+'='+v for k,v in environment.items())+'\n')
        args=['docker','run','-d','--name','aegis','--network','host','--restart','unless-stopped']
        limits=baseline['aegis']['HostConfig']
        for key,option in [('Memory','--memory'),('MemorySwap','--memory-swap'),('NanoCpus','--cpus'),('CpuQuota','--cpu-quota'),('CpuPeriod','--cpu-period'),('PidsLimit','--pids-limit')]:
            value=limits.get(key)
            if value:args+=[option,str(value/1e9 if key=='NanoCpus' else value)]
        if limits.get('CpusetCpus'):args+=['--cpuset-cpus',limits['CpusetCpus']]
        remote.run(args+['--env-file',folder+'/aegis.env','aegis:v'+manifest['versions']['aegis']]);new_aegis=True
        ready(host,8087,'/health','0.11.1');job=configure_rate(host);result=facts(host,before)
        remote.run(['cp','-an',ACTIVE+'/.',folder+'/browser/'])
        remote.run(['mv',ACTIVE,backup_front]);switched=True;remote.run(['mv',folder+'/browser',ACTIVE])
        remote.run(['docker','exec','nginx','nginx','-t'])
        web=requests.get('http://192.168.31.72:8083/',timeout=15);web.raise_for_status()
        if hashlib.sha256(web.content).hexdigest()!=manifest['frontend_sha256']:raise ValueError('Served frontend differs from tested artifact')
        for name in baseline:
            state=remote.inspect(name)
            if not state['State']['Running'] or state['Config']['Labels'].get('org.opencontainers.image.revision')!=manifest['commit']:raise ValueError('Wrong running image revision')
        task_status(host,job['task_id'],True);job['enabled']=True
        result.update(passed=True,commit=manifest['commit'],versions=manifest['versions'],job=job,database_after=audit_database(cfg),backup_folder=folder,backup_aegis=backup_aegis,backup_frontend=backup_front,redis=redis,compatibility_floor='PhoenixA1.51.1')
        save(out/'results.json',result);return result
    except Exception as error:
        if rolled:
            for row in tasks(host):
                if row['name']==RATE_JOB:task_status(host,row['id'],False)
        if switched:
            try:remote.run(['mv',ACTIVE,ACTIVE+'.failed-ft-rates-'+stamp])
            except RuntimeError:pass
            remote.run(['mv',backup_front,ACTIVE])
        if new_aegis:remote.run(['docker','rm','-f','aegis'])
        if old_aegis:remote.run(['docker','rename',backup_aegis,'aegis']);remote.run(['docker','start','aegis'])
        for name in reversed(rolled):
            if name=='phoenixa' and phoenix_accepted:continue
            plan=plans[name];remote.run(plan['args'][:-1]+[plan['original'],'up','-d','--no-deps','--no-build',plan['service']])
        save(out/'results.json',{'passed':False,'error':type(error).__name__+': '+str(error),'compatible_phoenix_retained':phoenix_accepted,'backup_folder':folder})
        raise
    finally:
        for identity in paused:task_status(host,identity,True)
        remote.sftp.close();remote.ssh.close()

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--environment',choices=('dev','prod'),required=True)
    parser.add_argument('--manifest',type=Path,default=ROOT/'logs/us-risk-release-latest.json')
    parser.add_argument('--previous-dev',type=Path,default=ROOT/'logs/macro-r37-daily/dev-release/results.json')
    args=parser.parse_args();manifest=load_manifest(args.manifest)
    out=ROOT/('logs/macro-r39-development' if args.environment=='dev' else 'logs/macro-r39-production')
    out.mkdir(mode=0o700,exist_ok=False)
    if args.environment=='dev':result=development(manifest,out,args.previous_dev)
    else:result=production(manifest,out,os.environ['CHAOS_DEPLOY_PASSWORD'])
    print('FT_PATCH_ACCEPTED',json.dumps({k:result[k] for k in ('passed','commit','job','compatibility_floor')}),flush=True)

if __name__=='__main__':main()
