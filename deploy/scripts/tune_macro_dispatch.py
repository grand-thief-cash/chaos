"""Apply the supported1s scheduler cadence and measure real15s task starts."""
from copy import deepcopy
from datetime import datetime, timezone
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import statistics
import time

import yaml
from deploy_ft_rate_patch import ROOT,call,ready,tasks,proc_snapshot,stop,launch,save,db_config
from deploy_macro_release import Remote


def prepare_config(text):
    before=yaml.safe_load(text)
    if before['biz_config']['scheduler']['poll_interval']!='60s':
        raise ValueError('Scheduler setting differs from the reviewed60s baseline')
    updated,count=re.subn(r'^(\s+poll_interval:\s*)60s(\s*(?:#.*)?)$',r'\g<1>1s\2',text,flags=re.MULTILINE)
    expected=deepcopy(before);expected['biz_config']['scheduler']['poll_interval']='1s'
    if count!=1 or yaml.safe_load(updated)!=expected:
        raise ValueError('Configuration change exceeds the scheduler interval')
    return updated


def snapshot_executable(process,out):
    """Preserve the mapped executable even if its original path was deleted."""
    if proc_snapshot(process['pid'])['start']!=process['start']:
        raise ValueError('Scheduler PID changed before executable backup')
    source=Path('/proc')/str(process['pid'])/'exe'
    target=out/'cronjob'
    if target.exists():raise ValueError('Executable backup already exists')
    shutil.copyfile(source,target);target.chmod(0o700)
    digest=hashlib.sha256(target.read_bytes()).hexdigest()
    if digest!=hashlib.sha256(source.read_bytes()).hexdigest():
        raise ValueError('Mapped executable backup differs')
    return [str(target),*process['args'][1:]],digest


def measure(host,task_id,since):
    deadline=time.monotonic()+150;last=0
    while time.monotonic()<deadline:
        rows=call(host,8082,'GET',f'/api/v1/tasks/{task_id}/runs',params={'limit':40})['items']
        recent=[r for r in rows if datetime.fromisoformat(r['scheduled_time'].replace('Z','+00:00'))>=since]
        completed=sorted([r for r in recent if r['status']=='SUCCESS' and r['start_time'] and r['end_time']],key=lambda r:r['scheduled_time'])
        if len(completed)>last:
            last=len(completed);print('CADENCE_COMPLETIONS',host,last,flush=True)
        if len(completed)>=5:
            sample=completed[-5:]
            at=lambda value:datetime.fromisoformat(value.replace('Z','+00:00'))
            starts=[at(r['start_time']) for r in sample]
            gaps=[(b-a).total_seconds() for a,b in zip(starts,starts[1:])]
            delays=[(at(r['start_time'])-at(r['scheduled_time'])).total_seconds() for r in sample]
            durations=[(at(r['end_time'])-at(r['start_time'])).total_seconds() for r in sample]
            checks={'five_autonomous_completions':len(sample)==5,
                    'median_start_interval_15s':13<=statistics.median(gaps)<=17,
                    'no_gap_above20s':max(gaps)<=20,
                    'dispatch_delay_under5s':all(-.2<=v<5 for v in delays),
                    'no_overlap_skips_after_restart':not any(r['status']=='OVERLAP_SKIP' for r in recent)}
            result={'checks':checks,'passed':all(checks.values()),'start_gaps_seconds':gaps,
                    'dispatch_delay_seconds':delays,'execution_seconds':durations,
                    'runs':[{k:r[k] for k in ('id','task_id','scheduled_time','start_time','end_time','status')} for r in sample]}
            if not result['passed']:raise RuntimeError('Actual cadence differs: '+json.dumps(result))
            return result
        time.sleep(2)
    raise RuntimeError('Five autonomous15-second runs not observed within150seconds')


def development(out,preflight):
    host='192.168.31.142';record=preflight['dev'];original=proc_snapshot(record['pid'])
    if original['cwd']!=record['cwd'] or not original['args'][0].endswith('cronjob-opportunity'):
        raise ValueError('Development scheduler process changed')
    private=out/'original-process-private.json';save(private,original);private.chmod(0o600)
    path=Path(record['config']).resolve();path.relative_to(ROOT)
    text=path.read_text()
    if hashlib.sha256(text.encode()).hexdigest()!=record['config_sha256']:raise ValueError('Development configuration changed')
    updated=prepare_config(text);mode=path.stat().st_mode & 0o777
    backup=out/'original-config-private.yaml';backup.write_text(text);backup.chmod(0o600)
    launch_args,binary_hash=snapshot_executable(original,out)
    snapshot={r['id']:r['status'] for r in tasks(host)};new=None;stopped=False
    try:
        candidate=out/'config-candidate-private.yaml';candidate.write_text(updated);candidate.chmod(mode)
        os.replace(candidate,path)
        stop(original);stopped=True
        new=launch('cronjob',launch_args,original['cwd'],original['env'],out)
        ready(host,8082,'/api/v1/tasks/?limit=1')
        print('SCHEDULER_1S_READY',host,new['pid'],flush=True)
        since=datetime.now(timezone.utc)
        result=measure(host,48,since)
        result.update(task_statuses_unchanged={r['id']:r['status'] for r in tasks(host)}==snapshot,
                      pid=new['pid'],binary_sha256=binary_hash,config_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),poll_interval='1s',
                      scope='development scheduler configuration only; existing binary and task definitions retained')
        if not result['task_statuses_unchanged']:raise RuntimeError('Task statuses changed during scheduler acceptance')
        save(out/'results.json',result);return result
    except Exception as error:
        if new:
            try:stop(new)
            except (FileNotFoundError,ProcessLookupError):pass
        path.write_text(text);path.chmod(mode)
        failure={'passed':False,'error':type(error).__name__+': '+str(error),'rollback_pid':None}
        save(out/'results.json',failure)
        if stopped:
            try:failure['rollback_pid']=launch('cronjob-rollback',launch_args,original['cwd'],original['env'],out)['pid']
            except Exception as rollback_error:failure['rollback_error']=type(rollback_error).__name__+': '+str(rollback_error)
        save(out/'results.json',failure)
        raise


def production(out,preflight):
    dev=json.loads((ROOT/'logs/macro-r48-dev-recovery/results.json').read_text())
    if not dev['passed']:raise ValueError('Development cadence acceptance absent')
    host='192.168.31.72';remote=Remote(str(db_config('prod')['password']))
    path='/home/machine/data_volume/cronjob/config/config.yaml';changed=False;text=None
    try:
        state=remote.inspect('cronjob')
        if not state['State']['Running'] or state['Config']['Image']!=preflight['prod']['image']:
            raise ValueError('Production scheduler image changed')
        text=remote.read(path)
        if hashlib.sha256(text.encode()).hexdigest()!=preflight['prod']['config_sha256']:raise ValueError('Production scheduler configuration changed')
        updated=prepare_config(text);mode=remote.sftp.stat(path).st_mode & 0o777
        folder='/home/machine/docker_deploy/macro-dispatch-'+datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')
        remote.run(['mkdir','-m','700',folder]);remote.write(folder+'/config-original-private.yaml',text)
        snapshot={r['id']:r['status'] for r in tasks(host)}
        remote.write(path,updated,mode);changed=True
        remote.run(['docker','restart','--time','20','cronjob']);ready(host,8082,'/api/v1/tasks/?limit=1')
        print('SCHEDULER_1S_READY',host,state['Config']['Image'],flush=True)
        result=measure(host,62,datetime.now(timezone.utc))
        current=remote.inspect('cronjob')
        result.update(task_statuses_unchanged={r['id']:r['status'] for r in tasks(host)}==snapshot,
                      image_retained=current['Config']['Image']==state['Config']['Image'],
                      config_sha256=hashlib.sha256(remote.read(path).encode()).hexdigest(),
                      poll_interval='1s',backup_folder=folder,
                      scope='production scheduler configuration only; existing image and task definitions retained')
        if not result['task_statuses_unchanged'] or not result['image_retained']:raise RuntimeError('Scheduler topology/status changed')
        save(out/'results.json',result);return result
    except Exception as error:
        if changed:
            remote.write(path,text,mode);remote.run(['docker','restart','--time','20','cronjob'])
        save(out/'results.json',{'passed':False,'error':type(error).__name__+': '+str(error),'original_config_restored':changed})
        raise
    finally:remote.sftp.close();remote.ssh.close()


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--stage',choices=('dev','prod'),required=True)
    args=parser.parse_args();out=ROOT/('logs/macro-r48-'+args.stage);out.mkdir(mode=0o700,exist_ok=False)
    preflight=json.loads((ROOT/'logs/macro-r48-poll-preflight.json').read_text())
    result=development(out,preflight) if args.stage=='dev' else production(out,preflight)
    print('MACRO_CADENCE_ACCEPTED',json.dumps({k:result[k] for k in ('passed','start_gaps_seconds','dispatch_delay_seconds','poll_interval')}),flush=True)
