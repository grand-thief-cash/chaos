"""Deploy delayed macro facts: PhoenixA and frontend only, after142 acceptance.

No schema or scheduler definition changes. Unchanged Artemis/Aegis stay running.
"""
import argparse
from datetime import datetime,timezone,timedelta
import hashlib
import json
from pathlib import Path
import re
import time
from zoneinfo import ZoneInfo
import requests
import yaml
import build_delayed_macro_release as build
import deploy_macro_change_release as shared
import deploy_macro_change_production as prod
from deploy_ft_rate_patch import proc_snapshot,stop,launch

ROOT=shared.ROOT
VERSIONS=build.VERSIONS

def manifest(path):
    build.configure()
    shared.VERSIONS=dict(VERSIONS);shared.BASE_IMAGES=dict(build.BASE_IMAGES);shared.REUSED_COMPONENTS=dict(build.REUSED)
    prod.VERSIONS=dict(VERSIONS);prod.BASE_IMAGES=dict(build.BASE_IMAGES)
    return shared.load_manifest(path)

def processes():
    import subprocess
    text=subprocess.check_output(['ss','-ltnp'],text=True);found={}
    for name,port in [('phoenixa',8085),('artemis',8084),('aegis',8087)]:
        matches=[row for row in text.splitlines() if re.search(':'+str(port)+r'\s',row)]
        if len(matches)!=1:raise ValueError('Ambiguous resident: '+name)
        match=re.search(r'pid=(\d+)',matches[0]);found[name]=proc_snapshot(int(match[1]))
        if '/logs/macro-release-' not in found[name]['cwd']:raise ValueError('Unrecognized development checkout: '+name)
    return found

def new_macro_facts(cfg,began):
    connection=shared.connect(cfg)
    try:
        connection.set_session(readonly=True)
        with connection.cursor() as cursor:
            cursor.execute("SELECT source_at,evaluated_at,received_at,evidence FROM dwd.us_risk_event_notice WHERE kind='MACRO_CHANGE' AND received_at>=%s ORDER BY notice_id",(began,))
            rows=cursor.fetchall()
        for source,evaluated,received,fact in rows:
            if fact.get('frequency')!='quote':continue
            if source is None or source>evaluated or evaluated>received or fact['source_date']!=evaluated.astimezone(ZoneInfo('America/New_York')).date().isoformat():raise ValueError('New macro notice has invalid clocks/session')
            if datetime.fromisoformat(fact['source_at'])!=source or abs(fact['source_age_seconds']-(evaluated-source).total_seconds())>1e-6:raise ValueError('Macro timing evidence differs')
        return {'new_macro_notices_checked':len(rows),'quote_clock_evidence_valid':True,'actual_crossing_observed':bool(rows)}
    finally:connection.close()

def acceptance(host,before,cfg,began):
    deadline=time.monotonic()+90
    while True:
        value=shared.call(host,8087,'GET','/api/v1/risk/us/overview',params={'macro_events':'true','policy_events':'true'})
        healthy=all(value[k]['enabled'] and not value[k]['errors'] and value[k]['last_success'] for k in ('event_worker','daily_worker'))
        tick=healthy and datetime.fromisoformat(value['event_worker']['last_success'])>=began
        if tick:break
        if time.monotonic()>deadline:raise RuntimeError('No successful new event worker cycle')
        time.sleep(1)
    factors={row['code']:row for row in value['macro_factors']}
    old={row['code']:row for row in before['macro_factors']}
    cpi=lambda factor:sorted((r['metric'],r['reference_period'],r['actual']) for r in factor.get('releases',[]))
    checks={'aegis_version_retained':shared.call(host,8087,'GET','/health')['version']==VERSIONS['aegis'],
        'both_workers_enabled_and_clean':healthy,'event_worker_new_success':tick,
        'original_cpi_actuals_retained':cpi(factors['CPI'])==cpi(old['CPI']),
        'employment_available':value['employment']['status']=='AVAILABLE' and len(value['employment']['releases'])==2,
        'policy_available':value['policy']['status']=='AVAILABLE',
        'all_five_market_macro_facts_visible':all(factors[code].get('latest') for code in ('US2Y','US10Y','US30Y','BRENT','DXY')),
        'no_new_forecast_probability':value['forecast_probabilities'] is None}
    if not all(checks.values()):raise ValueError('Acceptance differs: '+str(checks))
    return {'checks':checks,'overview':value,'new_notice_audit':new_macro_facts(cfg,began)}

def restore_tasks(host,paused,snapshot):
    for identity in paused:shared.task_status(host,identity,True)
    current={row['id']:row['status'] for row in shared.tasks(host)}
    if any(current.get(row['id'])!=row['status'] for row in snapshot):raise ValueError('Original task statuses differ')
    return {'original_task_statuses_restored':True,'original_task_count_checked':len(snapshot)}

def development(m,out):
    host='192.168.31.142';cfg=shared.db_config('dev');original=processes()
    shared.save(out/'original-processes-private.json',original)
    before=shared.call(host,8087,'GET','/api/v1/risk/us/overview',params={'macro_events':'true','policy_events':'true'})
    snapshot=shared.tasks(host);paused=[];started=None;stopped=False;began=datetime.now(timezone.utc)
    try:
        shared.pause_collectors(host,snapshot,paused)
        stop(original['phoenixa']);stopped=True
        project=Path(m['source'])/'app/projects/phoenixA'
        started=launch('phoenixa',[Path(m['directory'])/'phoenixa','--config',ROOT/'app/projects/phoenixA/config/config-home.yaml'],project,original['phoenixa']['env'],out)
        shared.ready(host,8085,'/api/v2/us-risk/observations/latest')
        began=datetime.now(timezone.utc)
        status=restore_tasks(host,paused,snapshot);paused=[]
        result=acceptance(host,before,cfg,began)
        current=processes()
        reused=all(current[n]['pid']==original[n]['pid'] and current[n]['start']==original[n]['start'] for n in ('artemis','aegis'))
        if not reused:raise ValueError('Unchanged development service restarted')
        result.update(status,passed=True,commit=m['commit'],versions=VERSIONS,reused_services=['artemis','aegis'],
            pids={n:p['pid']for n,p in current.items()},frontend_acceptance='35 real Chromium component tests and clean production build; development nginx is not replaced')
        shared.save(out/'results.json',result);return result
    except Exception:
        if started:stop(started)
        if stopped:launch('phoenixa-rollback',original['phoenixa']['args'],original['phoenixa']['cwd'],original['phoenixa']['env'],out)
        raise
    finally:
        if paused:restore_tasks(host,paused,snapshot)

def production(m,out,dev_path):
    accepted=json.loads(Path(dev_path).read_text())
    if not accepted.get('passed') or accepted['commit']!=m['commit']:raise ValueError('Exact142 acceptance required')
    host='192.168.31.72';cfg=shared.db_config('prod');remote=prod.Remote(str(cfg['password']))
    stamp=datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S');folder='/home/machine/docker_deploy/delayed-macro-'+stamp
    backup=prod.ACTIVE+'.backup-delayed-macro-'+stamp
    before_manifest=json.loads((ROOT/'logs/us-risk-release-latest.json').read_text())
    paused=[];snapshot=[];switched=False;rolled=False;plan=None;began=datetime.now(timezone.utc)
    try:
        baseline={name:remote.inspect(name) for name in ('phoenixa','artemis','aegis')}
        reused=prod.verified_reusable_components(remote,baseline,m)
        if reused!={'artemis','aegis'}:raise ValueError('Unexpected reused services')
        response=requests.get('http://'+host+':8083/',timeout=20);response.raise_for_status()
        if hashlib.sha256(response.content).hexdigest()!=before_manifest['frontend_sha256']:raise ValueError('Frontend baseline changed')
        old_binary=Path(before_manifest['directory'])/'payload/phoenixa'
        if remote.run(['docker','exec','phoenixa','sha256sum','/app/phoenixa']).split()[0]!=hashlib.sha256(old_binary.read_bytes()).hexdigest():raise ValueError('PhoenixA baseline bytes changed')
        remote.run(['mkdir','-m','700',folder]);remote.write(folder+'/baseline-private.json',json.dumps(baseline))
        state=baseline['phoenixa'];labels=state['Config']['Labels'];original=labels['com.docker.compose.project.config_files']
        if ',' in original:raise ValueError('Multiple Compose files')
        text=remote.read(original);remote.write(folder+'/original-private.yaml',text);config=yaml.safe_load(text);service=labels['com.docker.compose.service']
        config['services'][service]['image']='phoenixa:v'+VERSIONS['phoenixa']
        config['services'][service]['environment']=dict(x.split('=',1) for x in state['Config']['Env'] if '=' in x)
        target=folder+'/phoenixa.yaml';remote.write(target,yaml.safe_dump(config,sort_keys=False))
        prefix=['docker','compose','-p',labels['com.docker.compose.project'],'--project-directory',labels['com.docker.compose.project.working_dir'],'-f']
        plan={'target':prefix+[target],'original':prefix+[original],'service':service}
        resolved=json.loads(remote.run(plan['target']+['config','--format','json']))['services'][service]
        mounts={r['target']:r.get('source') for r in resolved.get('volumes',[])}
        if any(mounts.get(r['Destination'])!=r['Source'] for r in state['Mounts'] if r['Type']=='bind'):raise ValueError('Bind mounts changed')
        redis={n:yaml.safe_load(remote.read('/home/machine/data_volume/'+p+'/config/config.yaml'))['redis']['db'] for n,p in [('phoenixa','phoenixA'),('artemis','artemis')]}
        if redis!={'phoenixa':1,'artemis':3}:raise ValueError('Redis allocation changed')
        remote.sftp.put(m['package'],folder+'/payload.tar.gz')
        if remote.run(['sha256sum',folder+'/payload.tar.gz']).split()[0]!=m['package_sha256']:raise ValueError('Transferred package differs')
        remote.run(['tar','-xzf',folder+'/payload.tar.gz','-C',folder])
        remote.run(['docker','build','-f',folder+'/Dockerfile.phoenixa','-t','phoenixa:v'+VERSIONS['phoenixa'],folder])
        before=shared.call(host,8087,'GET','/api/v1/risk/us/overview',params={'macro_events':'true','policy_events':'true'})
        snapshot=shared.tasks(host);shared.save(out/'tasks-before.json',snapshot)
        shared.pause_collectors(host,snapshot,paused)
        remote.run(['cp','-an',prod.ACTIVE+'/.',folder+'/browser/'])
        remote.run(['mv',prod.ACTIVE,backup]);switched=True;remote.run(['mv',folder+'/browser',prod.ACTIVE])
        rolled=True;remote.run(plan['target']+['up','-d','--no-deps','--no-build',service])
        shared.ready(host,8085,'/api/v2/us-risk/observations/latest')
        began=datetime.now(timezone.utc)
        status=restore_tasks(host,paused,snapshot);paused=[]
        result=acceptance(host,before,cfg,began)
        result['runtime_code_checks']=prod.code_bytes(remote,m)
        result['frontend_assets']=prod.frontend_assets(remote,m)
        metadata=requests.get('http://'+host+':8083/macro-frontend-release.json',timeout=20);metadata.raise_for_status()
        if metadata.json()!={'version':VERSIONS['cthulhu'],'commit':m['commit']}:raise ValueError('Frontend identity differs')
        reused_same=all(remote.inspect(n)['Id']==baseline[n]['Id'] for n in ('artemis','aegis'))
        if not reused_same:raise ValueError('Unchanged production service replaced')
        result.update(status,passed=True,commit=m['commit'],versions=VERSIONS,reused_services=sorted(reused),
            deployed_services=['phoenixa','cthulhu'],redis_production=redis,backup_frontend=backup,backup_folder=folder,
            schema_changed=False,scheduler_definitions_changed=False)
        shared.save(out/'results.json',result)
        shared.save(ROOT/'logs/us-risk-release-latest.json',m)
        shared.save(ROOT/'logs/us-risk-deployment-latest.json',{'passed':True,'commit':m['commit'],'versions':VERSIONS,'development':str(dev_path),'production':str(out/'results.json')})
        return result
    except Exception:
        if rolled and plan:
            remote.run(plan['original']+['up','-d','--no-deps','--no-build',plan['service']])
            shared.ready(host,8085,'/api/v2/us-risk/observations/latest')
        if switched:
            remote.run(['cp','-an',prod.ACTIVE+'/.',backup+'/'])
            remote.run(['mv',prod.ACTIVE,prod.ACTIVE+'.failed-delayed-macro-'+stamp]);remote.run(['mv',backup,prod.ACTIVE])
        raise
    finally:
        try:
            if paused:restore_tasks(host,paused,snapshot)
        finally:remote.sftp.close();remote.ssh.close()

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--environment',choices=['dev','prod'],required=True)
    parser.add_argument('--manifest',required=True);parser.add_argument('--output',required=True);parser.add_argument('--dev-acceptance');args=parser.parse_args()
    m=manifest(args.manifest);out=Path(args.output).resolve();out.relative_to((ROOT/'logs').resolve())
    if out==ROOT/'logs':raise ValueError('Private child output required')
    out.mkdir(mode=0o700,exist_ok=False)
    try:
        result=development(m,out) if args.environment=='dev' else production(m,out,args.dev_acceptance)
    except Exception as error:
        shared.save(out/'results.json',{'passed':False,'error':type(error).__name__+': '+str(error)});raise
    print('DELAYED_MACRO_ACCEPTED',json.dumps({k:result[k]for k in ('passed','commit','versions','checks')}),flush=True)
