"""Build and promote the Artemis-only Treasury cache-cadence correction."""
from pathlib import Path
from datetime import datetime,timezone
import argparse,hashlib,json,os,subprocess,sys,tarfile
import redis,yaml
from deploy_ft_rate_patch import (ROOT,call,ready,tasks,task_status,pause_collectors,configure_rate,proc_snapshot,stop,launch,save)
from deploy_macro_release import Remote

OUT=ROOT/'logs/macro-r39-cadence'
COMMIT='d5978a8bf1c1eb42702e2a2795626765292bb1cb'
VERSION='0.67.2'
TESTS=['test_ft_rates.py','test_us_risk_sources.py','test_macro_sources.py','test_cpi_release_sources.py','test_us_recent_history.py','test_risk_data_tasks.py']

def build():
    OUT.mkdir(mode=0o700,exist_ok=True);source=OUT/'source';source.mkdir()
    archive=OUT/'source.tar'
    with archive.open('wb') as stream:subprocess.run(['git','archive',COMMIT,'app'],cwd=ROOT,stdout=stream,check=True)
    with tarfile.open(archive) as bundle:
        if any(not (source/item.name).resolve().is_relative_to(source.resolve()) for item in bundle.getmembers()):raise ValueError('Invalid archive path')
        bundle.extractall(source)
    env=dict(os.environ,PYTHONPATH=str(source/'app/projects/artemis'))
    subprocess.run([str(ROOT/'venv/bin/python'),'-m','pytest',*[str(Path('app/projects/artemis/tests')/p) for p in TESTS],'-q'],cwd=source,env=env,check=True)
    payload=OUT/'payload';payload.mkdir()
    import shutil
    shutil.copytree(source/'app/projects/artemis/artemis',payload/'artemis',ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
    (payload/'Dockerfile').write_text('FROM artemis:v0.67.1\nLABEL org.opencontainers.image.revision="'+COMMIT+'"\nCOPY artemis /app/artemis\n')
    package=OUT/'payload.tar.gz'
    with tarfile.open(package,'w:gz') as bundle:
        for path in payload.iterdir():bundle.add(path,arcname=path.name)
    artifact={'passed':True,'commit':COMMIT,'version':VERSION,'base_image':'artemis:v0.67.1','source':str(source),'package':str(package),
        'package_sha256':hashlib.sha256(package.read_bytes()).hexdigest(),'source_sha256':hashlib.sha256((payload/'artemis/services/us_risk_sources.py').read_bytes()).hexdigest()}
    save(OUT/'artifact.json',artifact);print('ARTEMIS_CACHE_ARTIFACT_READY',json.dumps(artifact),flush=True)

def artifact():
    value=json.loads((OUT/'artifact.json').read_text())
    if not value['passed'] or value['commit']!=COMMIT or hashlib.sha256(Path(value['package']).read_bytes()).hexdigest()!=value['package_sha256']:raise ValueError('Wrong or altered cadence artifact')
    return value

def current_cache(db):
    config=yaml.safe_load((ROOT/'app/projects/phoenixA/config/config-production.yaml').read_text())['postgres_gorm']['data_sources']['security']
    client=redis.Redis(host='192.168.31.35',port=6379,db=db,password=config['password'],socket_timeout=10)
    try:
        result={}
        for symbol in ('US2YT','US10YT'):
            url='https://markets.ft.markitdigital.com/data/bonds/tearsheet/summary?s='+symbol
            digest=hashlib.sha256(json.dumps({'url':url,'params':None,'cadence_seconds':60},sort_keys=True).encode()).hexdigest()
            cursor=0;matches=[]
            for _ in range(50):
                cursor,keys=client.scan(cursor,match='*response:ft:'+digest,count=100);matches.extend(keys)
                if cursor==0:break
            ttls=[client.ttl(key) for key in matches]
            result[symbol]={'keys':len(matches),'ttl_seconds':ttls,'short_cache_observed':any(0<ttl<=60 for ttl in ttls)}
        return result
    finally:client.close()

def validate(host,db):
    cache=current_cache(db)
    if not all(row['short_cache_observed'] for row in cache.values()):raise RuntimeError('Fresh60-second source cache not observed in RedisDB'+str(db))
    rows=call(host,8085,'GET','/api/v2/us-risk/observations/latest')['data']
    if {r['metric'] for r in rows if r['source']=='ft'}!={'US2Y','US10Y'}:raise RuntimeError('Actual Treasury facts missing')
    return cache

def development():
    value=artifact();host='192.168.31.142';out=OUT/'development';out.mkdir(mode=0o700)
    baseline=json.loads((ROOT/'logs/macro-r39-development/results.json').read_text());original=proc_snapshot(baseline['pids']['artemis'])
    if 'artemis.main' not in original['args'] or 'macro-release-4c087240d3d9' not in original['cwd']:raise ValueError('Dev Artemis baseline changed')
    snapshot=tasks(host);paused=[];new=None;stopped=False
    private=out/'original-private.json';save(private,original);private.chmod(0o600)
    try:
        pause_collectors(host,snapshot,paused);stop(original);stopped=True
        project=Path(value['source'])/'app/projects/artemis';env=dict(original['env'],PYTHONPATH=str(project))
        new=launch('artemis',[ROOT/'venv/bin/python','-m','artemis.main','-c',ROOT/'app/projects/artemis/config/config-home.yaml'],project,env,out)
        ready(host,8084,'/tasks');job=configure_rate(host);cache=validate(host,2)
        save(out/'results.json',{'passed':True,'commit':COMMIT,'artemis_pid':new['pid'],'job':job,'cache':cache,'original_tasks':snapshot,'other_services_restarted':False})
    except Exception:
        if new:
            try:stop(new)
            except (FileNotFoundError,ProcessLookupError):pass
        if stopped:launch('artemis-rollback',original['args'],original['cwd'],original['env'],out)
        raise
    finally:
        for identity in paused:task_status(host,identity,True)
    print('DEV_ARTEMIS_CADENCE_ACCEPTED',new['pid'],flush=True)

def production(password):
    value=artifact();host='192.168.31.72';out=OUT/'production';out.mkdir(mode=0o700)
    if not json.loads((OUT/'development/results.json').read_text())['passed']:raise ValueError('142 acceptance missing')
    remote=Remote(password);paused=[];rolled=False;snapshot=[]
    stamp=datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S');folder='/home/machine/docker_deploy/ft-cache-'+stamp
    try:
        state=remote.inspect('artemis')
        if state['Config']['Image']!=value['base_image'] or not state['State']['Running']:raise ValueError('Prod Artemis baseline changed')
        labels=state['Config']['Labels'];original=labels['com.docker.compose.project.config_files'];text=remote.read(original)
        remote.run(['mkdir','-m','700',folder]);remote.write(folder+'/baseline.json',json.dumps(state));remote.write(folder+'/original.yaml',text)
        config=yaml.safe_load(text);service=labels['com.docker.compose.service'];config['services'][service]['image']='artemis:v'+VERSION
        config['services'][service]['environment']=dict(x.split('=',1) for x in state['Config']['Env'] if '=' in x)
        target=folder+'/artemis.yaml';remote.write(target,yaml.safe_dump(config,sort_keys=False))
        args=['docker','compose','-p',labels['com.docker.compose.project'],'--project-directory',labels['com.docker.compose.project.working_dir'],'-f',target]
        resolved=json.loads(remote.run(args+['config','--format','json']))
        mounts={r['target']:r.get('source') for r in resolved['services'][service].get('volumes',[])}
        if any(mounts.get(r['Destination'])!=r['Source'] for r in state['Mounts'] if r['Type']=='bind'):raise ValueError('Mount changed')
        remote.sftp.put(value['package'],folder+'/payload.tar.gz')
        if remote.run(['sha256sum',folder+'/payload.tar.gz']).split()[0]!=value['package_sha256']:raise ValueError('Transfer checksum mismatch')
        remote.run(['tar','-xzf',folder+'/payload.tar.gz','-C',folder]);remote.run(['docker','build','-f',folder+'/Dockerfile','-t','artemis:v'+VERSION,folder])
        snapshot=tasks(host);pause_collectors(host,snapshot,paused);rolled=True
        remote.run(args+['up','-d','--no-deps','--no-build',service]);ready(host,8084,'/tasks')
        actual=remote.run(['docker','exec','artemis','sha256sum','/app/artemis/services/us_risk_sources.py']).split()[0]
        if actual!=value['source_sha256']:raise ValueError('Actual source differs from tested artifact')
        job=configure_rate(host);cache=validate(host,3)
        save(out/'results.json',{'passed':True,'commit':COMMIT,'version':VERSION,'job':job,'cache':cache,'original_tasks':snapshot,'backup_folder':folder,'other_services_restarted':False})
    except Exception:
        if rolled:remote.run(args[:-1]+[original,'up','-d','--no-deps','--no-build',service])
        raise
    finally:
        for identity in paused:task_status(host,identity,True)
        remote.sftp.close();remote.ssh.close()
    print('PROD_ARTEMIS_CADENCE_ACCEPTED',COMMIT,flush=True)

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--stage',choices=('build','dev','prod'),required=True);a=parser.parse_args()
    if a.stage=='build':build()
    elif a.stage=='dev':development()
    else:production(os.environ['CHAOS_DEPLOY_PASSWORD'])
