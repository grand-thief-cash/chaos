#!/usr/bin/env python3
"""Promote Leto and Cthulhu together without replacing business callers.

Run on142. Build from an immutable Git revision; require the accepted 0.1.2
runtime image, preserve private runtime configuration, and retain rollback.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import time

import requests
import yaml

import release_leto_production as common

ROOT = Path(__file__).resolve().parents[2]
VERSIONS = {'leto':'0.2.0','cthulhu':'0.54.0'}
BASE_RUNTIME_VERSION = '0.1.2'
CATALOG_DIRECTORY = '/home/machine/data_volume/leto/catalog'
ENV_FILE = '/home/machine/data_volume/leto/runtime.env'
UNCHANGED = ['atlas','artemis','phoenixa','aegis','cronjob','nginx']
BASE = 'http://' + common.PROD + ':8083/leto-runtime'


def runtime_compose(original, image, catalog_directory=None):
    """Only the runtime image changes; ports, callers and mounts are preserved."""
    result = json.loads(json.dumps(original))
    result['services']['leto']['image'] = image
    if catalog_directory:
        volumes=result['services']['leto'].setdefault('volumes',[])
        def target(value):return value.split(':')[1] if isinstance(value,str) else value.get('target')
        volumes[:]=[value for value in volumes if target(value)!='/run/leto/catalog']
        volumes.append(catalog_directory+':/run/leto/catalog:rw')
    return result


def build(commit):
    revision=subprocess.check_output(['git','rev-parse',commit],cwd=ROOT,text=True).strip()
    artifacts=Path.home()/'.local/share/leto/artifacts';artifacts.mkdir(mode=0o700,parents=True,exist_ok=True)
    out=artifacts/('leto-ui-'+revision[:12]);out.mkdir(mode=0o700)
    source=out/'source';source.mkdir()
    archive=out/'source.tar'
    common.run(['git','archive','--format=tar','--output',archive,revision,
                'app/projects/leto','app/projects/cthulhu'],cwd=ROOT)
    with tarfile.open(archive) as stream: stream.extractall(source,filter='data')
    archive.unlink()
    for service,version in VERSIONS.items():
        assert (source/'app/projects'/service/'CHANGELOG').read_text().splitlines()[:2]==['# VERSION','v'+version]
    project=source/'app/projects/cthulhu'
    (project/'node_modules').symlink_to(ROOT/'app/projects/cthulhu/node_modules',target_is_directory=True)
    # Reuse the host's verified toolchain; do not download dependencies.
    env=dict(os.environ,PATH='/usr/local/node-v22.14.0-linux-x64/bin:'+os.environ['PATH'],
             **common.browser_environment(),NG_BUILD_MAX_WORKERS='2',CI='true')
    tests={}
    values=dict(line.split('=',1) for line in (Path.home()/'.local/share/leto/database.env').read_text().splitlines() if line and not line.startswith('#'))
    py=Path.home()/'.local/share/leto/venvs/f4bb0dd66c41/bin/python'
    leto=source/'app/projects/leto'
    with (out/'leto-tests.log').open('w') as log:
        common.run([py,'-m','pytest','tests','-q','--tb=short'],cwd=leto,
                   env=dict(env,PYTHONPATH=str(leto),LETO_TEST_DSN=values['LETO_MIGRATION_DATABASE_URL']),stdout=log,stderr=subprocess.STDOUT)
    tests['leto']=(out/'leto-tests.log').read_text().splitlines()[-1]
    with (out/'frontend-tests.log').open('w') as log:
        common.run(['node','node_modules/@angular/cli/bin/ng.js','test','--watch=false','--progress=false',
                    '--karma-config=karma.us-risk.conf.cjs'],cwd=project,env=env,stdout=log,stderr=subprocess.STDOUT)
    tests['cthulhu']=(out/'frontend-tests.log').read_text().splitlines()[-1]
    with (out/'frontend-build.log').open('w') as log:
        common.run(['npm','run','build:prod'],cwd=project,env=env,stdout=log,stderr=subprocess.STDOUT)
    payload=out/'payload';payload.mkdir()
    shutil.copytree(leto/'leto',payload/'leto/leto',ignore=shutil.ignore_patterns('__pycache__'))
    shutil.copytree(project/'dist/cthulhu/browser',payload/'browser')
    for filename in ['release.json','macro-frontend-release.json']:
        (payload/'browser'/filename).write_text(json.dumps({'version':VERSIONS['cthulhu'],'commit':revision})+'\n')
    files={p.relative_to(payload).as_posix():common.digest(p) for p in payload.rglob('*') if p.is_file()}
    package=out/'payload.tar.gz'
    with tarfile.open(package,'w:gz') as stream:
        for p in payload.iterdir(): stream.add(p,arcname=p.name)
    manifest=dict(passed=True,commit=revision,versions=VERSIONS,tests=tests,files=files,
                  package=str(package),package_sha256=common.digest(package),directory=str(out))
    common.save(out/'manifest.json',manifest)
    print('BUILD_PASSED',out/'manifest.json',tests,flush=True)


def wait_idle(headers=None):
    until=time.monotonic()+300
    consecutive=0
    while time.monotonic()<until:
        active=[]
        for status in ['QUEUED','RUNNING']:
            response=requests.get(BASE+'/admin/api/runs',params={'status':status,'limit':100},headers=headers,timeout=15)
            response.raise_for_status();active.extend(response.json())
        consecutive=consecutive+1 if not active else 0
        if consecutive==2: return
        time.sleep(2)
    raise RuntimeError('Runtime still has active work; production was not replaced')


def ready(version):
    for _ in range(45):
        try:
            response=requests.get(BASE+'/health/live',timeout=3)
            if response.status_code==200 and response.json()['version']==version:
                response=requests.get(BASE+'/health/ready',timeout=3)
                if response.status_code==200:return
        except requests.RequestException: pass
        time.sleep(1)
    raise RuntimeError('Runtime readiness failed')


def verify_unchanged(host,baseline):
    for name in UNCHANGED:
        current=host.inspect(name)
        if current['Id']!=baseline[name]['Id'] or current['State']['StartedAt']!=baseline[name]['State']['StartedAt']:
            raise RuntimeError('Unexpected unrelated container change: '+name)


def restore(host,state):
    folder=state['folder']
    if state['front_changed']:
        host.run(['mv',common.ACTIVE,folder+'/browser-failed'])
        host.run(['mv',folder+'/browser-before',common.ACTIVE])
    host.write(ENV_FILE,host.read(folder+'/runtime-env-before'))
    host.run(state['old_command']+['up','-d','--no-deps','--no-build','leto'])
    ready(BASE_RUNTIME_VERSION)


def deploy(manifest_path):
    manifest_path=Path(manifest_path);m=json.loads(manifest_path.read_text());assert m['passed'] and m['versions']==VERSIONS
    assert common.digest(m['package'])==m['package_sha256']
    host=common.Remote(common.PROD,os.environ['CHAOS_DEPLOY_PASSWORD'])
    folder='/home/machine/docker_deploy/leto-ui-'+datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')
    state={'folder':folder,'front_changed':False,'commit':m['commit']}
    switched=False
    try:
        baseline={name:host.inspect(name) for name in ['leto',*UNCHANGED]}
        assert baseline['leto']['Config']['Image']=='leto:v'+BASE_RUNTIME_VERSION,'Runtime baseline changed'
        labels=baseline['leto']['Config']['Labels'];config=labels['com.docker.compose.project.config_files']
        assert ',' not in config,'Multiple compose inputs require explicit review'
        original=yaml.safe_load(host.read(config))
        old_env=host.read(ENV_FILE)
        values=dict(line.split('=',1) for line in old_env.splitlines() if line and not line.startswith('#'))
        headers={'Authorization':'Bearer '+values['LETO_ADMIN_TOKEN']} if values.get('LETO_ADMIN_TOKEN') else {}
        previous_index=hashlib.sha256(requests.get('http://'+common.PROD+':8083/',timeout=15).content).hexdigest()
        state['old_command']=['docker','compose','-p',labels['com.docker.compose.project'],'--project-directory',labels['com.docker.compose.project.working_dir'],'-f',config]
        host.run(['mkdir','-m','700',folder]);host.write(folder+'/baseline-private.json',json.dumps(baseline))
        host.write(folder+'/runtime-env-before',old_env)
        host.sftp.put(m['package'],folder+'/payload.tar.gz')
        assert host.run(['sha256sum',folder+'/payload.tar.gz']).split()[0]==m['package_sha256']
        host.run(['tar','-xzf',folder+'/payload.tar.gz','-C',folder])
        # BuildKit treats a raw sha256 ID in FROM as a registry image name.
        # Bind a local tag to the inspected image ID and keep pulls disabled.
        base_tag='leto-runtime-base:'+baseline['leto']['Image'].removeprefix('sha256:')
        host.run(['docker','image','tag',baseline['leto']['Image'],base_tag])
        dockerfile='FROM '+base_tag+'\nUSER root\nRUN rm -rf /app/web\nCOPY leto /app/leto\nUSER 10001:10001\nLABEL org.opencontainers.image.revision="'+m['commit']+'"\n'
        host.write(folder+'/leto/Dockerfile',dockerfile)
        host.run(['docker','build','--pull=false','--network=none','-t','leto:v'+VERSIONS['leto'],folder+'/leto'])
        base=json.loads(host.run(['docker','image','inspect',base_tag]))[0]
        image=json.loads(host.run(['docker','image','inspect','leto:v'+VERSIONS['leto']]))[0]
        assert base['Id']==baseline['leto']['Image']
        assert image['RootFS']['Layers'][:len(base['RootFS']['Layers'])]==base['RootFS']['Layers']
        host.prepare_catalog_directory()
        target=runtime_compose(original,'leto:v'+VERSIONS['leto'],CATALOG_DIRECTORY)
        host.write(folder+'/runtime.yaml',yaml.safe_dump(target,sort_keys=False))
        state['new_command']=['docker','compose','-p',labels['com.docker.compose.project'],'--project-directory',labels['com.docker.compose.project.working_dir'],'-f',folder+'/runtime.yaml']
        common.save(manifest_path.parent/'rollback-private.json',state)
        wait_idle(headers)
        assert host.read(ENV_FILE)==old_env,'Concurrent private environment change'
        host.write(ENV_FILE,'\n'.join(line for line in old_env.splitlines() if not line.startswith('LETO_ADMIN_TOKEN='))+'\n')
        switched=True
        host.run(state['new_command']+['up','-d','--no-deps','--no-build','leto'])
        ready(VERSIONS['leto'])
        for path in ['summary','models','callers','runs']:
            response=requests.get(BASE+'/admin/api/'+path,timeout=15);response.raise_for_status()
        assert requests.get(BASE+'/',timeout=15).status_code==404
        assert requests.get(BASE+'/assets/app.js',timeout=15).status_code==404
        assert requests.post(BASE+'/v1/runs',json={},timeout=15).status_code==401
        assert not host.inspect('leto')['HostConfig']['PortBindings']
        catalog=requests.get(BASE+'/admin/api/providers',timeout=15);catalog.raise_for_status();catalog=catalog.json()
        assert catalog['editable'] and catalog['storage']=='file'
        persisted=requests.put(BASE+'/admin/api/providers',json={'revision':catalog['revision'],'providers':catalog['providers']},timeout=20)
        persisted.raise_for_status();catalog=persisted.json()
        assert catalog['revision']==catalog['applied_revision']
        state['catalog_revision']=catalog['revision']
        # A separate process must recover the same catalog without opening the DB.
        host.run(['docker','exec','leto','python','-c',
            "from pathlib import Path;from leto.config import load;from leto.catalog import ProviderCatalog;"
            "p=Path('/run/leto/catalog/providers.yaml');assert p.stat().st_mode & 0o077 == 0;"
            "c=load('/run/leto/config.yaml');s=ProviderCatalog(c,p);assert s.public()['revision']==s.active_revision"])
        common.validate_models(values,manifest_path.parent)
        actual=hashlib.sha256(requests.get('http://'+common.PROD+':8083/',timeout=15).content).hexdigest()
        assert actual==previous_index,'Concurrent frontend deployment'
        # Keep prior hashed chunks available to already-open Cthulhu tabs.
        host.run(['cp','-an',common.ACTIVE+'/.',folder+'/browser/'])
        host.run(['mv',common.ACTIVE,folder+'/browser-before']);state['front_changed']=True
        common.save(manifest_path.parent/'rollback-private.json',state)
        host.run(['mv',folder+'/browser',common.ACTIVE])
        for path,expected in m['files'].items():
            if path.startswith('browser/'):
                response=requests.get('http://'+common.PROD+':8083/'+path.removeprefix('browser/'),timeout=15)
                assert response.status_code==200 and hashlib.sha256(response.content).hexdigest()==expected,path
        verify_unchanged(host,baseline)
        state['frontend_hash']=hashlib.sha256(requests.get('http://'+common.PROD+':8083/',timeout=15).content).hexdigest()
        state['environment_hash']=hashlib.sha256(host.read(ENV_FILE).encode()).hexdigest()
        common.save(manifest_path.parent/'rollback-private.json',state)
        common.save(manifest_path.parent/'results.json',dict(passed=True,commit=m['commit'],versions=VERSIONS,
                    deployment_revision=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),
                    deploy_script_sha256=common.digest(__file__),base_image=baseline['leto']['Image'],
                    unchanged_services=UNCHANGED,admin_login_required=False,standalone_web_removed=True,folder=folder))
        print('PRODUCTION_UI_RELEASE_PASSED',json.dumps(VERSIONS),flush=True)
    except Exception:
        if switched:restore(host,state)
        raise
    finally:host.close()


def rollback(path):
    state=json.loads(Path(path).read_text());host=common.Remote(common.PROD,os.environ['CHAOS_DEPLOY_PASSWORD'])
    try:
        assert host.inspect('leto')['Config']['Labels']['org.opencontainers.image.revision']==state['commit']
        assert hashlib.sha256(requests.get('http://'+common.PROD+':8083/',timeout=15).content).hexdigest()==state['frontend_hash']
        assert hashlib.sha256(host.read(ENV_FILE).encode()).hexdigest()==state['environment_hash'],'Private environment changed after this release'
        current=requests.get(BASE+'/admin/api/providers',timeout=15);current.raise_for_status()
        assert current.json()['revision']==state['catalog_revision'],'Provider configuration changed after this release'
        wait_idle();restore(host,state)
        print('ROLLBACK_PASSED',flush=True)
    finally:host.close()


if __name__=='__main__':
    parser=argparse.ArgumentParser();group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--build');group.add_argument('--deploy');group.add_argument('--rollback');args=parser.parse_args()
    if args.build:build(args.build)
    elif args.deploy:deploy(args.deploy)
    else:rollback(args.rollback)
