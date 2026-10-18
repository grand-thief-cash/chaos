"""Promote a tested142 US-risk artifact to72 apps /35 PostgreSQL and Redis."""
from pathlib import Path
from datetime import datetime,timezone
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import yaml
import psycopg2
import requests

from deploy_macro_release import Remote,wait_api
from configure_us_risk_tasks import configure,PLANS

ROOT=Path(__file__).resolve().parents[2]
ACTIVE='/home/machine/data_volume/nginx/html/browser'
TASK_CONFIG='/home/machine/data_volume/artemis/config/task.yaml'
PENDING=['0020_macro_risk_release_journal.sql','0021_us_risk_observation_journal.sql','0022_us_risk_daily_state.sql','0023_us_risk_event_notice.sql']

def request(method,path,**kwargs):
    response=requests.request(method,'http://192.168.31.72:8082/api/v1'+path,timeout=20,**kwargs)
    response.raise_for_status();return response.json() if response.content else {}

def migrate(source,output):
    db=yaml.safe_load((ROOT/'app/projects/phoenixA/config/config-production.yaml').read_text())['postgres_gorm']['data_sources']['security']
    assert db['host']=='192.168.31.35' and db['database']=='security_prod'
    conn=psycopg2.connect(host=db['host'],port=db['port'],dbname=db['database'],user=db.get('username',db.get('user')),password=db['password'],connect_timeout=10)
    try:
        with conn:
            with conn.cursor() as cursor:
                cursor.execute('SELECT filename,checksum FROM ods._migrations ORDER BY filename');applied=cursor.fetchall()
                cursor.execute('SELECT source_id,source_code FROM govern.data_source_registry ORDER BY source_id');registry=cursor.fetchall()
                names=sorted(path.name for path in (source/'app/projects/phoenixA/migrations/postgresql/security').glob('*.sql'))
                assert [name for name in names if name not in {row[0] for row in applied}]==PENDING
                for identity,code in ((16,'baidu'),(17,'forexfactory'),(18,'tencent'),(19,'cboe')):
                    assert all((i!=identity or c==code) and (c!=code or i==identity) for i,c in registry)
                (output/'production-database-before.json').write_text(json.dumps({'host':db['host'],'database':db['database'],'applied':applied,'registry':registry},indent=2)+'\n')
                cursor.execute("SET LOCAL lock_timeout='5s'")
                for filename in PENDING:
                    cursor.execute((source/'app/projects/phoenixA/migrations/postgresql/security'/filename).read_text())
                    cursor.execute('INSERT INTO ods._migrations(filename,checksum) VALUES(%s,%s)',(filename,''))
    finally:conn.close()

def seed_inputs():
    base='http://192.168.31.72:8085'
    cache=ROOT/'logs/macro-market-research-20261018';rows=[]
    for metric,name,source in [('SPX','SP500','fred'),('NDX','NASDAQ100','fred'),('SOX','NASDAQSOX','fred'),('VIX','VIX','cboe')]:
        raw=(cache/(name+'.json')).read_bytes();data=json.loads(raw)
        for row in data['rows']:
            if row['date']<'2010-01-01':continue
            rows.append(dict(metric=metric,source=source,provider_identity=name,frequency='daily',observation_date=row['date'],source_at=None,
                first_seen_at=data['retrieved_at'],value=row['value'],unit='index_points',baseline_value=None,baseline_kind='',baseline_date=None,
                source_title=data.get('source') or name,raw_payload={'original_url':data['url'],'cache_sha256':hashlib.sha256(raw).hexdigest(),
                  'data_type':'retained actual history; server receipt assigned now, not historical first availability'}))
    count=0
    for offset in range(0,len(rows),1000):
        response=requests.post(base+'/api/v2/us-risk/observations/upsert',json=rows[offset:offset+1000],timeout=90)
        response.raise_for_status();count+=response.json()['inserted']
        print('SEED_ACTUAL_HISTORY',min(offset+1000,len(rows)),len(rows),flush=True)
    recent=json.loads((ROOT/'logs/macro-r37-daily/recent-live-captures.json').read_text())['rows']
    quotes=json.loads((ROOT/'logs/macro-r36-resident/acceptance/source-captures.json').read_text())['rows']
    response=requests.post(base+'/api/v2/us-risk/observations/upsert',json=recent+quotes,timeout=45);response.raise_for_status();count+=response.json()['inserted']
    cpi=json.loads((ROOT/'logs/macro-r31-cpi-final-replay-20261018/capture_fixture.json').read_text())['captures']
    response=requests.post(base+'/api/v2/macro-risk/releases/upsert',json=cpi,timeout=30);response.raise_for_status()
    return {'retained_daily_rows':len(rows),'total_observations_inserted':count,'cpi_capture_rows':len(cpi),'cpi_inserted':response.json()['inserted']}

def deploy(manifest,password):
    assert manifest['passed']
    source=Path(manifest['source']);source.resolve().relative_to((ROOT/'logs').resolve())
    assert subprocess.check_output(['git','rev-parse',manifest['commit']+':app'],cwd=ROOT,text=True).strip()==manifest['app_tree']
    assert json.loads((ROOT/'logs/macro-r37-daily/dev-release/results.json').read_text())['passed']
    package=Path(manifest['package']);assert hashlib.sha256(package.read_bytes()).hexdigest()==manifest['package_sha256']
    output=ROOT/'logs/macro-r37-daily/production';output.mkdir(mode=0o700,exist_ok=False)
    host=Remote(password);stamp=time.strftime('%Y%m%d-%H%M%S')
    folder='/home/machine/docker_deploy/us-risk-'+stamp
    backup_front=ACTIVE+'.backup-us-risk-'+stamp
    backup_aegis='aegis-backup-us-risk-'+stamp
    host.run(['mkdir','-m','700',folder])
    baseline={name:host.inspect(name) for name in ('phoenixa','artemis','aegis')}
    assert all(baseline[name]['Config']['Image']==manifest['base_images'][name] for name in baseline)
    assert baseline['aegis']['HostConfig']['NetworkMode']=='host' and not baseline['aegis']['Mounts']
    host.write(folder+'/baseline.json',json.dumps(baseline))
    plans={}
    for name in ('phoenixa','artemis'):
        state=baseline[name];labels=state['Config']['Labels'];original=labels['com.docker.compose.project.config_files'];assert ',' not in original
        text=host.read(original);host.write(folder+'/'+name+'-original.yaml',text)
        configuration=yaml.safe_load(text);service=labels['com.docker.compose.service']
        configuration['services'][service]['image']=name+':v'+manifest['versions'][name]
        configuration['services'][service]['environment']=dict(value.split('=',1) for value in state['Config']['Env'] if '=' in value)
        target=folder+'/'+name+'.yaml';host.write(target,yaml.safe_dump(configuration,sort_keys=False))
        args=['docker','compose','-p',labels['com.docker.compose.project'],'--project-directory',labels['com.docker.compose.project.working_dir'],'-f',target]
        resolved=json.loads(host.run(args+['config','--format','json']))
        mounts={row['target']:row.get('source') for row in resolved['services'][service].get('volumes',[])}
        assert all(mounts.get(row['Destination'])==row['Source'] for row in state['Mounts'] if row['Type']=='bind')
        plans[name]={'args':args,'service':service,'original':original}
    task_original=host.read(TASK_CONFIG);host.write(folder+'/task-config.backup',task_original)
    task_data=yaml.safe_load(task_original);task_data.setdefault('tasks',{})
    for code,scope in [('US_RISK_REFRESH','quotes'),('CPI_RELEASE_REFRESH','calendar')]:
        task_data['tasks'].setdefault(code,{'variants':[{'match':{},'config':{'scope':scope}}]})
    # Both existing applications already have isolated DBs; verify their mounted
    # configurations and preserve them byte-for-byte.
    phoenix_config=yaml.safe_load(host.read('/home/machine/data_volume/phoenixA/config/config.yaml'))
    artemis_config=yaml.safe_load(host.read('/home/machine/data_volume/artemis/config/config.yaml'))
    assert phoenix_config['redis']['db']==1 and artemis_config['redis']['db']==3
    host.sftp.put(str(package),folder+'/payload.tar.gz')
    actual=host.run(['sha256sum',folder+'/payload.tar.gz']).split()[0];assert actual==manifest['package_sha256']
    host.run(['tar','-xzf',folder+'/payload.tar.gz','-C',folder])
    for name in ('phoenixa','artemis','aegis'):
        print('BUILD_PRODUCTION_IMAGE',name,flush=True)
        host.run(['docker','build','-f',folder+'/Dockerfile.'+name,'-t',name+':v'+manifest['versions'][name],folder])
    paused=[];rolled=[];aegis_old_moved=False;aegis_new=False;front_switched=False;success=False
    try:
        tasks=request('GET','/tasks/?limit=200')['items'];(output/'tasks-before.json').write_text(json.dumps(tasks,indent=2)+'\n')
        for task in tasks:
            if task['target_service']=='artemis' and task['status']=='ENABLED':request('PATCH',f'/tasks/{task["id"]}/disable');paused.append(task['id'])
        deadline=time.monotonic()+60
        while True:
            active=request('GET','/runs/active?limit=200')['items']
            if not [row for row in active if row.get('target_service')=='artemis' and row['status'] in ('RUNNING','DISPATCHING','WAIT_CALLBACK','CALLBACK_PENDING') and not row.get('end_time')]:break
            if time.monotonic()>deadline:raise RuntimeError('Active jobs have not drained; no service was replaced')
            time.sleep(2)
        migrate(source,output);print('PRODUCTION_ADDITIVE_MIGRATIONS_COMMITTED',flush=True)
        host.write(TASK_CONFIG,yaml.safe_dump(task_data,allow_unicode=True,sort_keys=False))
        for name,port,path in [('phoenixa',8085,'/api/v2/us-risk/observations/latest'),('artemis',8084,'/tasks')]:
            plan=plans[name];rolled.append(name)
            host.run(plan['args']+['up','-d','--no-deps','--no-build',plan['service']]);wait_api(port,path)
            print('PRODUCTION_SERVICE_READY',name,flush=True)
        seeded=seed_inputs()
        host.run(['docker','stop','--time','20','aegis']);host.run(['docker','rename','aegis',backup_aegis]);aegis_old_moved=True
        args=['docker','run','-d','--name','aegis','--network','host','--restart','unless-stopped','--memory',str(baseline['aegis']['HostConfig']['Memory'])]
        environment=dict(value.split('=',1) for value in baseline['aegis']['Config']['Env'] if '=' in value)
        environment.update(AEGIS_US_DAILY_ENABLED='true',AEGIS_US_EVENTS_ENABLED='true',AEGIS_MACRO_PHOENIXA_URL='http://127.0.0.1:8085')
        assert all('\n' not in value and '\r' not in value for value in environment.values())
        host.write(folder+'/aegis.env','\n'.join(key+'='+value for key,value in environment.items())+'\n')
        args+=['--env-file',folder+'/aegis.env']
        args.append('aegis:v'+manifest['versions']['aegis']);host.run(args);aegis_new=True
        wait_api(8087,'/health');deadline=time.monotonic()+90
        while True:
            body=wait_api(8087,'/api/v1/risk/us/overview',duration=5)
            if len(body['market_channels'])==3 and all(row['daily_state'] for row in body['market_channels']):break
            if time.monotonic()>deadline:raise RuntimeError('US daily initialization did not finish')
            time.sleep(2)
        assert not body['source_errors'] and not body['daily_worker']['errors'] and not body['event_worker']['errors']
        assert not body['notices'],'Historical inputs must not create live notices'
        print('PRODUCTION_US_DATA_INITIALIZED',flush=True)
        jobs=configure('192.168.31.72',enable=True,verify=True)
        host.run(['cp','-an',ACTIVE+'/.',folder+'/browser/'])
        host.run(['mv',ACTIVE,backup_front]);front_switched=True;host.run(['mv',folder+'/browser',ACTIVE])
        actual=host.run(['docker','exec','nginx','sha256sum','/usr/share/nginx/html/browser/index.html']).split()[0]
        assert actual==manifest['frontend_sha256'];host.run(['docker','exec','nginx','nginx','-t'])
        web=requests.get('http://192.168.31.72:8083/',timeout=15);web.raise_for_status()
        assert hashlib.sha256(web.content).hexdigest()==manifest['frontend_sha256']
        latest=wait_api(8087,'/api/v1/risk/us/overview');feed=wait_api(8087,'/api/v1/risk/us/notices')
        checks={'three_correct_image_revisions':all(host.inspect(name)['Config']['Labels'].get('org.opencontainers.image.revision')==manifest['commit'] for name in baseline),
          'api_version':wait_api(8087,'/health')['version']=='0.11.0','three_states':all(row['daily_state'] for row in latest['market_channels']),
          'five_collectors_verified':len(jobs)==5,'no_bootstrap_alerts':not feed['notices'],'six_macro_rows':len(latest['macro_factors'])==6,
          'both_us_workers_enabled':latest['daily_worker']['enabled'] and latest['event_worker']['enabled'],
          'frontend_served_exact_artifact':hashlib.sha256(web.content).hexdigest()==manifest['frontend_sha256']}
        assert all(checks.values())
        state={'passed':True,'commit':manifest['commit'],'versions':manifest['versions'],'checks':checks,'seeded':seeded,'jobs':jobs,'overview':latest,
          'backup_folder':folder,'aegis_backup_container':backup_aegis,'frontend_backup':backup_front,'frontend_sha256':actual,
          'app_host':'192.168.31.72','data_host':'192.168.31.35','at':datetime.now(timezone.utc).isoformat()}
        (output/'deployment.json').write_text(json.dumps(state,ensure_ascii=False,indent=2)+'\n');success=True
        print('PRODUCTION_DEPLOYED',json.dumps({key:state[key] for key in ('passed','commit','versions','checks','backup_folder')}),flush=True)
        return state
    except Exception:
        print('ROLLBACK_STARTED',flush=True)
        current=request('GET','/tasks/?limit=200')['items'];names={row[0] for row in PLANS};old_ids={row['id'] for row in tasks} if 'tasks' in locals() else set()
        for task in current:
            if task['name'] in names and task['id'] not in old_ids:request('PATCH',f'/tasks/{task["id"]}/disable')
        if front_switched:
            # Keep failed new files for diagnosis, restore the original directory.
            try:host.run(['mv',ACTIVE,ACTIVE+'.failed-us-risk-'+stamp])
            except RuntimeError:pass
            host.run(['mv',backup_front,ACTIVE])
        if aegis_new:
            assert host.inspect('aegis')['Config']['Labels'].get('org.opencontainers.image.revision')==manifest['commit']
            host.run(['docker','rm','-f','aegis'])
        if aegis_old_moved:host.run(['docker','rename',backup_aegis,'aegis']);host.run(['docker','start','aegis'])
        host.write(TASK_CONFIG,task_original)
        for name in reversed(rolled):
            plan=plans[name];host.run(plan['args'][:-1]+[plan['original'],'up','-d','--no-deps','--no-build',plan['service']])
        print('ROLLBACK_COMPLETE_ADDITIVE_DATA_RETAINED',flush=True)
        raise
    finally:
        for identity in paused:request('PATCH',f'/tasks/{identity}/enable')
        host.sftp.close();host.ssh.close()

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--manifest',default=str(ROOT/'logs/us-risk-release-latest.json'));args=parser.parse_args()
    deploy(json.loads(Path(args.manifest).read_text()),os.environ['CHAOS_DEPLOY_PASSWORD'])
