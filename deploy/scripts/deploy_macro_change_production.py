"""Promote the142-accepted quantitative macro artifact to72/35."""
from copy import deepcopy
from datetime import datetime,timezone
import argparse
import hashlib
import json
from pathlib import Path
import re
import textwrap

import requests
import yaml
from deploy_macro_release import Remote
from deploy_macro_change_release import (ROOT,VERSIONS,BASE_IMAGES,load_manifest,migrate,acceptance,automatic_job,
    configure_employment,verify_cpi_collector,verify_dollar_collector,disable_new_jobs,task_status_checks,db_config,audit_database,call,ready,tasks,task_status,pause_collectors,save)
from tune_macro_dispatch import measure

ACTIVE='/home/machine/data_volume/nginx/html/browser'
TASK_CONFIG='/home/machine/data_volume/artemis/config/task.yaml'


def frontend_baseline(manifest):
    """A separately accepted frontend patch must not relabel backend artifacts."""
    result=deepcopy(manifest)
    patch=manifest.get('frontend_override')
    if patch is None:return result
    if (patch.get('kind')!='frontend_only' or patch.get('passed') is not True
        or patch.get('base_artifact_commit')!=manifest.get('commit')
        or patch.get('backend_runtime_changed') is not False
        or not re.fullmatch('[0-9a-f]{40}',str(patch.get('commit','')))
        or not re.fullmatch('[0-9a-f]{64}',str(patch.get('frontend_sha256','')))
        or not re.fullmatch(r'\d+\.\d+\.\d+',str(patch.get('version','')))):
        raise ValueError('Unverified independent frontend baseline')
    result['versions']['cthulhu']=patch['version']
    result['component_revisions']['cthulhu']=patch['commit']
    result['frontend_sha256']=patch['frontend_sha256']
    return result


def verified_reusable_components(remote,baseline,manifest):
    """Resume a partial rollout only when installed target bytes are exact."""
    files={'phoenixa':['phoenixa','migrations/postgresql/security/0026_cfi_dollar_source.sql'],
           'artemis':['artemis/services/cfi_dollar.py','artemis/services/us_risk_sources.py','artemis/services/economic_release_sources.py','artemis/engines/task_engine/download/cpi_release.py',
                      'artemis/engines/task_engine/download/employment_release.py'],
           'aegis':['aegis/__init__.py','aegis/api/us_risk_routes.py','aegis/domain/macro_release.py','aegis/domain/inflation_pace.py','aegis/domain/event_candidates.py','aegis/application/us_risk_overview.py']}
    reused=set();payload=Path(manifest['directory'])/'payload'
    for name,state in baseline.items():
        if not state['State']['Running']:
            raise ValueError('Application is not running: '+name)
        image=state['Config']['Image'];target=name+':v'+VERSIONS[name]
        if image==target:
            expected=manifest['component_revisions'][name]
            if state['Config']['Labels'].get('org.opencontainers.image.revision')!=expected:
                raise ValueError('Existing target revision differs: '+name)
            for path in files[name]:
                actual=remote.run(['docker','exec',name,'sha256sum','/app/'+path]).split()[0]
                if actual!=hashlib.sha256((payload/path).read_bytes()).hexdigest():
                    raise ValueError('Existing target bytes differ: '+name+':'+path)
            reused.add(name)
        elif image!=BASE_IMAGES[name]:
            raise ValueError('Application image baseline changed: '+name)
    return reused


def employment_task_config(text):
    original=yaml.safe_load(text)
    desired={'variants':[{'match':{},'config':{'scope':'calendar'}}]}
    code='EMPLOYMENT_RELEASE_REFRESH'
    if code in original['tasks']:
        if original['tasks'][code]!=desired:raise ValueError('Employment configuration already differs')
        return text,False
    headers=list(re.finditer(r'^tasks:[ \t]*(?:#.*)?$',text,re.MULTILINE))
    if len(headers)!=1:raise ValueError('Expected one block-mapping task root')
    fragment=textwrap.indent(yaml.safe_dump({code:desired},sort_keys=False),'  ').rstrip('\n')
    end=headers[0].end();updated=text[:end]+'\n'+fragment+text[end:]
    expected=deepcopy(original);expected['tasks'][code]=desired
    if yaml.safe_load(updated)!=expected:raise ValueError('Unrelated task configuration changed')
    return updated,True


def environment_file(values):
    if any('\n' in value or '\r' in value for value in values.values()):
        raise ValueError('Multiline environment values require explicit preservation')
    return '\n'.join(key+'='+value for key,value in values.items())+'\n'


def frontend_assets(remote,manifest):
    directory=Path(manifest['directory'])/'payload/browser'
    response=requests.get('http://192.168.31.72:8083/',timeout=20);response.raise_for_status()
    if hashlib.sha256(response.content).hexdigest()!=manifest['frontend_sha256']:
        raise ValueError('Served frontend does not match the artifact')
    assets=re.findall(r'(?:src|href)="([^"?]+\.(?:js|css))"',response.text)
    if not assets:raise ValueError('No frontend entry assets')
    # Include lazy route chunks: the macro panel need not be in an entry asset.
    assets=sorted(set(assets)|{p.relative_to(directory).as_posix() for p in directory.rglob('*') if p.is_file() and p.suffix in ('.js','.css')})
    hashes={}
    for asset in assets:
        path=(directory/asset).resolve();path.relative_to(directory.resolve())
        served=requests.get('http://192.168.31.72:8083/'+asset,timeout=20);served.raise_for_status()
        digest=hashlib.sha256(path.read_bytes()).hexdigest()
        if hashlib.sha256(served.content).hexdigest()!=digest:raise ValueError('Frontend asset differs: '+asset)
        hashes[asset]=digest
    return hashes


def code_bytes(remote,manifest):
    payload=Path(manifest['directory'])/'payload'
    checks={}
    files={'phoenixa':['phoenixa','migrations/postgresql/security/0026_cfi_dollar_source.sql'],
           'artemis':['artemis/services/cfi_dollar.py','artemis/services/us_risk_sources.py','artemis/services/employment_release_sources.py','artemis/services/economic_release_sources.py',
                      'artemis/engines/task_engine/download/employment_release.py','artemis/engines/task_engine/download/cpi_release.py'],
           'aegis':['aegis/__init__.py','aegis/api/us_risk_routes.py','aegis/domain/macro_release.py','aegis/domain/inflation_pace.py','aegis/domain/event_candidates.py','aegis/application/us_risk_overview.py']}
    for name,paths in files.items():
        state=remote.inspect(name)
        checks[name+'_image_revision']=(state['State']['Running'] and state['Config']['Image']==name+':v'+manifest['versions'][name]
            and state['Config']['Labels'].get('org.opencontainers.image.revision')==manifest.get('component_revisions',{}).get(name,manifest['commit']))
        for path in paths:
            actual=remote.run(['docker','exec',name,'sha256sum','/app/'+path]).split()[0]
            checks[name+':'+path]=actual==hashlib.sha256((payload/path).read_bytes()).hexdigest()
    if not all(checks.values()):raise ValueError('Container code differs from committed artifact: '+str(checks))
    return checks


def deploy(manifest,out,dev_acceptance):
    dev_path=Path(dev_acceptance).resolve();dev_path.relative_to((ROOT/'logs').resolve())
    dev=json.loads(dev_path.read_text())
    cadence=json.loads((ROOT/'logs/macro-r48-prod/results.json').read_text())
    if not dev['passed'] or dev['commit']!=manifest['commit'] or not cadence['passed']:
        raise ValueError('Artifact142 or production scheduler acceptance absent')
    host='192.168.31.72';cfg=db_config('prod');remote=Remote(str(cfg['password']))
    stamp=datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')
    folder='/home/machine/docker_deploy/macro-changes-'+stamp
    backup_front=ACTIVE+'.backup-macro-changes-'+stamp;backup_aegis='aegis-backup-macro-changes-'+stamp
    paused=[];snapshot=[];rolled=[];plans={};aegis_moved=False;aegis_new=False;backend_floor=False
    front_switched=False;task_config_changed=False;task_original=None;task_mode=None;jobs={};success=False
    began=datetime.now(timezone.utc)
    try:
        baseline={name:remote.inspect(name) for name in ('phoenixa','artemis','aegis')}
        reused=verified_reusable_components(remote,baseline,manifest)
        if baseline['aegis']['HostConfig']['NetworkMode']!='host' or baseline['aegis']['Mounts']:
            raise ValueError('Aegis topology changed')
        reuse_aegis = 'aegis' in reused
        previous_front=frontend_baseline(json.loads((ROOT/'logs/us-risk-release-latest.json').read_text()))
        html=requests.get('http://192.168.31.72:8083/',timeout=20);html.raise_for_status()
        if hashlib.sha256(html.content).hexdigest()!=previous_front['frontend_sha256']:
            raise ValueError('Frontend baseline changed; do not overwrite another deployment')
        remote.run(['mkdir','-m','700',folder]);remote.write(folder+'/baseline-private.json',json.dumps(baseline))
        for name in ('phoenixa','artemis'):
            state=baseline[name];labels=state['Config']['Labels'];original=labels['com.docker.compose.project.config_files']
            if ',' in original:raise ValueError('Multiple Compose files require reviewed merging')
            text=remote.read(original);remote.write(folder+'/'+name+'-original-private.yaml',text)
            config=yaml.safe_load(text);service=labels['com.docker.compose.service']
            config['services'][service]['image']=name+':v'+VERSIONS[name]
            config['services'][service]['environment']=dict(x.split('=',1) for x in state['Config']['Env'] if '=' in x)
            target=folder+'/'+name+'.yaml';remote.write(target,yaml.safe_dump(config,sort_keys=False))
            args=['docker','compose','-p',labels['com.docker.compose.project'],'--project-directory',labels['com.docker.compose.project.working_dir'],'-f',target]
            resolved=json.loads(remote.run(args+['config','--format','json']))
            mounts={r['target']:r.get('source') for r in resolved['services'][service].get('volumes',[])}
            if any(mounts.get(r['Destination'])!=r['Source'] for r in state['Mounts'] if r['Type']=='bind'):
                raise ValueError('Application bind mount changed')
            plans[name]={'args':args,'service':service,'original':original}
        task_original=remote.read(TASK_CONFIG);task_mode=remote.sftp.stat(TASK_CONFIG).st_mode & 0o777
        task_updated,need_task_config=employment_task_config(task_original)
        remote.write(folder+'/task-config-original-private.yaml',task_original)
        redis_dbs={name:yaml.safe_load(remote.read('/home/machine/data_volume/'+path+'/config/config.yaml'))['redis']['db']
                   for name,path in (('phoenixa','phoenixA'),('artemis','artemis'))}
        if redis_dbs!={'phoenixa':1,'artemis':3}:raise ValueError('Redis isolation differs')
        remote.sftp.put(manifest['package'],folder+'/payload.tar.gz')
        if remote.run(['sha256sum',folder+'/payload.tar.gz']).split()[0]!=manifest['package_sha256']:
            raise ValueError('Transferred package checksum differs')
        remote.run(['tar','-xzf',folder+'/payload.tar.gz','-C',folder])
        for name in baseline:
            if name in reused:
                continue
            print('BUILD_MACRO_IMAGE',name,flush=True)
            remote.run(['docker','build','-f',folder+'/Dockerfile.'+name,'-t',name+':v'+VERSIONS[name],folder])
        snapshot=tasks(host);save(out/'tasks-before.json',snapshot)
        before=call(host,8087,'GET','/api/v1/risk/us/overview');db_before=audit_database(cfg)
        before_counts={'observations':sum(r[1] for r in db_before['source_counts']),'events':db_before['event_notice_count']}
        save(out/'database-before.json',db_before)
        pause_collectors(host,snapshot,paused)
        if not reuse_aegis:
            remote.run(['docker','stop','--time','20','aegis']);remote.run(['docker','rename','aegis',backup_aegis]);aegis_moved=True
        migration=migrate(cfg,manifest['source'])
        if 'phoenixa' not in reused:
            plan=plans['phoenixa'];rolled.append('phoenixa')
            remote.run(plan['args']+['up','-d','--no-deps','--no-build',plan['service']])
        ready(host,8085,'/api/v2/us-risk/observations/latest')
        print('MACRO_PRODUCTION_READY','phoenixa',flush=True)
        if not reuse_aegis:
            env=dict(x.split('=',1) for x in baseline['aegis']['Config']['Env'] if '=' in x)
            remote.write(folder+'/aegis-private.env',environment_file(env))
            args=['docker','run','-d','--name','aegis','--network','host','--restart','unless-stopped']
            limits=baseline['aegis']['HostConfig']
            for key,option in [('Memory','--memory'),('MemorySwap','--memory-swap'),('NanoCpus','--cpus'),('CpuQuota','--cpu-quota'),('CpuPeriod','--cpu-period'),('PidsLimit','--pids-limit')]:
                if limits.get(key):args+=[option,str(limits[key]/1e9 if key=='NanoCpus' else limits[key])]
            if limits.get('CpusetCpus'):args+=['--cpuset-cpus',limits['CpusetCpus']]
            remote.run(args+['--env-file',folder+'/aegis-private.env','aegis:v'+VERSIONS['aegis']]);aegis_new=True
        ready(host,8087,'/health',VERSIONS['aegis']);backend_floor=True
        print('MACRO_PRODUCTION_READY','aegis',flush=True)
        if remote.read(TASK_CONFIG)!=task_original:raise ValueError('Task configuration changed during image build')
        if need_task_config:remote.write(TASK_CONFIG,task_updated,task_mode);task_config_changed=True
        if 'artemis' not in reused:
            plan=plans['artemis'];rolled.append('artemis')
            remote.run(plan['args']+['up','-d','--no-deps','--no-build',plan['service']])
        ready(host,8084,'/tasks')
        print('MACRO_PRODUCTION_READY','artemis',flush=True)
        jobs=configure_employment(host)
        cpi_job=verify_cpi_collector(host)
        dollar_job=verify_dollar_collector(host)
        result=acceptance(host,before,before_counts,cfg,began)
        result['code_checks']=code_bytes(remote,manifest)
        reuse_frontend=(manifest['component_revisions']['cthulhu']==previous_front['component_revisions']['cthulhu']
                        and manifest['versions']['cthulhu']==previous_front['versions']['cthulhu'])
        if not reuse_frontend:
            remote.run(['cp','-an',ACTIVE+'/.',folder+'/browser/'])
            remote.run(['mv',ACTIVE,backup_front]);front_switched=True;remote.run(['mv',folder+'/browser',ACTIVE])
            remote.run(['docker','exec','nginx','nginx','-t'])
        result['frontend_assets']=frontend_assets(remote,manifest)
        for job in jobs.values():task_status(host,job['task_id'],True);job['enabled']=True
        result.update(commit=manifest['commit'],versions=VERSIONS,jobs=jobs,cpi_job=cpi_job,dollar_job=dollar_job,migration=migration,reused_components=sorted(reused),
                      backup_folder=folder,backup_frontend=backup_front if front_switched else None,reused_frontend=reuse_frontend,backup_aegis=None if reuse_aegis else backup_aegis,
                      compatibility_floor={'phoenixa':VERSIONS['phoenixa'],'aegis':VERSIONS['aegis']},redis_production=redis_dbs)
        success=True
    except Exception as error:
        recovery=[]
        try:disable_new_jobs(host)
        except Exception as restore_error:recovery.append('disable jobs: '+str(restore_error))
        if front_switched:
            try:
                remote.run(['cp','-an',ACTIVE+'/.',backup_front+'/'])
                remote.run(['mv',ACTIVE,ACTIVE+'.failed-macro-changes-'+stamp]);remote.run(['mv',backup_front,ACTIVE])
            except Exception as restore_error:recovery.append('frontend: '+str(restore_error))
        if task_config_changed:
            try:
                if remote.read(TASK_CONFIG)==task_updated:remote.write(TASK_CONFIG,task_original,task_mode)
                else:recovery.append('task configuration changed externally; preserved')
            except Exception as restore_error:recovery.append('task config: '+str(restore_error))
        for name in reversed(rolled):
            if backend_floor and name=='phoenixa':continue
            try:
                plan=plans[name];remote.run(plan['args'][:-1]+[plan['original'],'up','-d','--no-deps','--no-build',plan['service']])
            except Exception as restore_error:recovery.append(name+': '+str(restore_error))
        if not backend_floor:
            try:
                if aegis_new:remote.run(['docker','rm','-f','aegis'])
                if aegis_moved:remote.run(['docker','rename',backup_aegis,'aegis']);remote.run(['docker','start','aegis'])
            except Exception as restore_error:recovery.append('aegis: '+str(restore_error))
        save(out/'results.json',{'passed':False,'error':type(error).__name__+': '+str(error),
                                'compatible_backends_retained':backend_floor,'recovery_errors':recovery})
        raise
    finally:
        for identity in paused:task_status(host,identity,True)
        remote.sftp.close();remote.ssh.close()
    if success:
        statuses=task_status_checks(snapshot,tasks(host))
        result.update(statuses,passed=False,stage='automatic-cadence-acceptance')
        save(out/'results.json',result)
        try:
            if not result['original_task_statuses_restored']:raise RuntimeError('Original task statuses differ')
            if not result['employment_jobs_enabled']:raise RuntimeError('Planned employment jobs not enabled')
            result['automatic_window']=measure(host,automatic_job(jobs)['task_id'],datetime.now(timezone.utc))
            result.update(passed=True,stage='accepted',finished_at=datetime.now(timezone.utc).isoformat())
            save(out/'results.json',result)
        except Exception as error:
            result['acceptance_error']=type(error).__name__+': '+str(error);save(out/'results.json',result);raise
        print('MACRO_PRODUCTION_ACCEPTED',json.dumps({k:result[k] for k in ('passed','commit','versions','checks','original_task_statuses_restored')}),flush=True)
        return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest',default=str(ROOT/'logs/macro-changes-release-latest.json'))
    parser.add_argument('--dev-acceptance',required=True)
    parser.add_argument('--output',required=True);args=parser.parse_args()
    out=Path(args.output).resolve();out.relative_to((ROOT/'logs').resolve())
    if out==ROOT/'logs':raise ValueError('Output must be a private child directory')
    out.mkdir(mode=0o700,exist_ok=False);deploy(load_manifest(args.manifest),out,args.dev_acceptance)
