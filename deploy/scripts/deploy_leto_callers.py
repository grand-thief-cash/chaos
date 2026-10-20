#!/usr/bin/env python3
"""Switch only development Atlas/Artemis model transport, with private rollback.

Keeps the existing Python interpreter, cwd, argv and environment. Does not
start a second live app (their startup hooks reconcile business runs).
Run from the 142 checkout after Leto and the adapters have passed validation.
"""
from pathlib import Path
import argparse
import copy
import hashlib
import json
import os
import signal
import subprocess
import time
import urllib.request
import yaml
import psycopg2

ROOT=Path(__file__).resolve().parents[2]


def get(url):
    with urllib.request.urlopen(url,timeout=10) as response: return json.load(response)


def find_process(name):
    matches=[]
    for directory in Path('/proc').iterdir():
        if not directory.name.isdigit(): continue
        try:
            argv=[s for s in (directory/'cmdline').read_bytes().decode().split('\0') if s]
            if '-m' in argv and name+'.main' in argv and Path(os.readlink(directory/'cwd'))==ROOT/'app/projects'/name:
                env=dict(s.split('=',1) for s in (directory/'environ').read_bytes().decode().split('\0') if '=' in s)
                matches.append({'pid':int(directory.name),'argv':argv,'cwd':os.readlink(directory/'cwd'),'environment':env})
        except (PermissionError,FileNotFoundError,ProcessLookupError): pass
    if len(matches)!=1: raise RuntimeError(f'{name}: expected one existing process, found {len(matches)}')
    return matches[0]


def stop(state,name):
    current=find_process(name)
    if current['pid']!=state['pid']: raise RuntimeError('target process changed; aborting')
    os.kill(state['pid'],signal.SIGTERM)
    for _ in range(150):
        if not Path('/proc/'+str(state['pid'])).exists(): return
        time.sleep(.2)
    raise RuntimeError(f'{name} did not shut down gracefully; no force kill issued')


def start(state,name,token,folder):
    log_path=folder/(name+'-launch.log')
    log_path.touch(mode=0o600,exist_ok=True);log_path.chmod(0o600)
    with log_path.open('ab') as output:
        return subprocess.Popen(state['argv'],cwd=state['cwd'],
          env={**state['environment'],**({f'LETO_{name.upper()}_TOKEN':token} if token else {})},
          stdin=subprocess.DEVNULL,stdout=output,stderr=output,start_new_session=True)


def readiness(name,process):
    port=8086 if name=='atlas' else 8084
    for _ in range(90):
        if process.poll() is not None: raise RuntimeError(f'{name} exited; see private launch log')
        try:
            paths=get(f'http://127.0.0.1:{port}/openapi.json')['paths']
            if paths: return set(paths)
        except Exception: pass
        time.sleep(.5)
    raise RuntimeError(f'{name} readiness timeout')


def assert_drained(name):
    if name=='atlas':
        if get('http://127.0.0.1:8086/api/v1/atlas-kg/sample-runs/active')['data']:
            raise RuntimeError('Atlas has active sampling jobs; wait for completion')
    cfg=yaml.safe_load((ROOT/'app/projects/cronjob/config/config-home.yaml').read_text())['postgres_gorm']['data_sources']['cronjob']
    with psycopg2.connect(host=cfg['host'],port=cfg['port'],user=cfg['user'],password=cfg['password'],dbname=cfg['database'],connect_timeout=10) as con:
        with con.cursor() as cursor:
            cursor.execute('SELECT count(*) FROM '+cfg['schema']+".task_runs WHERE status IN ('RUNNING','RETRYING') AND target_service ILIKE %s",('%'+name+'%',))
            if cursor.fetchone()[0]: raise RuntimeError(name+' has active cronjob work; wait for completion')


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--service',choices=['atlas','artemis','all'],default='all')
    parser.add_argument('--home',default=str(Path.home()/'.local/share/leto'))
    parser.add_argument('--rollback',action='store_true')
    args=parser.parse_args();home=Path(args.home).resolve()
    if not (ROOT/'app/projects/leto').is_dir(): raise RuntimeError('run on the development checkout')
    values=dict(l.split('=',1) for l in (home/'secrets.env').read_text().splitlines() if l and not l.startswith('#'))
    if not args.rollback: assert get('http://127.0.0.1:8088/health/ready')['environment']=='development'
    names=['atlas','artemis'] if args.service=='all' else [args.service]
    folder=home/'callers';folder.mkdir(parents=True,exist_ok=True);folder.chmod(0o700)
    for name in names:
        assert_drained(name)
        state=find_process(name)
        config_path=ROOT/f'app/projects/{name}/config/config-home.yaml'
        original=config_path.read_bytes()
        manifest=folder/(name+'-before.json');backup=folder/(name+'-before.yaml')
        port=8086 if name=='atlas' else 8084
        old_paths=set(get(f'http://127.0.0.1:{port}/openapi.json')['paths'])
        old_tasks=get(f'http://127.0.0.1:{port}/tasks')['tasks'] if name=='artemis' else []
        if name=='artemis':
            probe=subprocess.run([state['argv'][0],'-c',
              'import json; import artemis.engines.task_engine; from artemis.core import registry; '
              'print("LETO_TASK_CODES="+json.dumps([getattr(k,"value",str(k)) for k in registry.list_tasks()]))'],
              cwd=state['cwd'],env=state['environment'],capture_output=True,text=True,check=True)
            line=next((line for line in probe.stdout.splitlines() if line.startswith('LETO_TASK_CODES=')),None)
            if not line: raise RuntimeError('unable to verify candidate task registry before stopping existing service')
            candidate=set(json.loads(line.split('=',1)[1]))
            missing_codes={t['task_code'] for t in old_tasks}-candidate
            if missing_codes: raise RuntimeError('candidate lacks existing task registrations: '+','.join(sorted(missing_codes)))
        if args.rollback:
            saved=json.loads(manifest.read_text());replacement=backup.read_bytes();token='';launch=saved
        else:
            if manifest.exists():
                current_config=yaml.safe_load(original)
                enabled=current_config.get('model_runtime',{}).get('enabled',False) if name=='atlas' else current_config.get('ai_review',{}).get('runtime_enabled',False)
                if not enabled: raise RuntimeError(name+' has an earlier incomplete snapshot; inspect it before retrying')
            else:
                manifest.write_text(json.dumps(state));manifest.chmod(0o600)
                backup.write_bytes(original);backup.chmod(0o600)
            token=values[f'LETO_{name.upper()}_TOKEN']
            credential=folder/(name+'.env');credential.write_text(f'LETO_{name.upper()}_TOKEN={token}\n');credential.chmod(0o600)
            config=yaml.safe_load(original)
            before=copy.deepcopy(config)
            if name=='atlas':
                config['model_runtime']={'enabled':True,'base_url':'http://127.0.0.1:8088',
                  'token_env':'LETO_ATLAS_TOKEN','credential_file':str(credential),'asynchronous':True,
                  'fallback_models':{'ollama-qwen3-extraction':['openrouter-free'],'ollama-qwen3':['openrouter-free']}}
                for model in config['llm']['models'].values():
                    for key in model['api_keys']: key['key']='';key['key_env']=''
                check=copy.deepcopy(config);check.pop('model_runtime',None)
                restored=copy.deepcopy(before);restored.pop('model_runtime',None)
                for model in restored['llm']['models'].values():
                    for key in model['api_keys']: key['key']='';key['key_env']=''
                assert check==restored
            else:
                config['ai_review'].update({'runtime_enabled':True,'runtime_base_url':'http://127.0.0.1:8088',
                  'runtime_model':'artemis-review','runtime_token_env':'LETO_ARTEMIS_TOKEN','runtime_credential_file':str(credential)})
                assert {k:v for k,v in config.items() if k!='ai_review'}=={k:v for k,v in before.items() if k!='ai_review'}
            replacement=yaml.safe_dump(config,sort_keys=False,allow_unicode=True).encode();launch=state
        stopped=False;process=None
        try:
            config_path.write_bytes(replacement);config_path.chmod(0o600)
            stop(state,name);stopped=True
            process=start(launch,name,token,folder)
            paths=readiness(name,process)
            missing=old_paths-paths
            if missing: raise RuntimeError(name+' lost existing API paths: '+','.join(sorted(missing)))
            if name=='artemis':
                codes={t['task_code'] for t in get('http://127.0.0.1:8084/tasks')['tasks']}
                if any(t['task_code'] not in codes for t in old_tasks): raise RuntimeError('existing Artemis tasks were removed')
            print(name,'healthy, PID',process.pid,'existing API paths retained',len(old_paths),
                  'existing tasks retained',len(old_tasks),flush=True)
        except Exception:
            if process is not None and process.poll() is None:
                process.terminate()
                try: process.wait(timeout=30)
                except subprocess.TimeoutExpired: raise RuntimeError('new caller did not stop; manual inspection required')
            config_path.write_bytes(original)
            if stopped:
                restored=start(state,name,'',folder);readiness(name,restored)
            raise


if __name__=='__main__': main()
