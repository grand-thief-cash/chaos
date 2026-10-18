from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import deploy_macro_change_release as release
import configure_us_risk_tasks as tasks_module


@pytest.fixture
def artifact(tmp_path,monkeypatch):
    folder=tmp_path/'logs/build';folder.mkdir(parents=True)
    package=folder/'payload.tar.gz';package.write_bytes(b'checked artifact')
    manifest={'passed':True,'versions':deepcopy(release.VERSIONS),'base_images':deepcopy(release.BASE_IMAGES),
              'source':str(folder/'source'),'directory':str(folder),'package':str(package),
              'package_sha256':hashlib.sha256(package.read_bytes()).hexdigest(), 'commit':'tested', 'app_tree':'tree'}
    monkeypatch.setattr(release,'ROOT',tmp_path)
    monkeypatch.setattr(release.subprocess,'check_output',lambda *args,**kwargs:'tree\n')
    return folder,manifest


@pytest.mark.parametrize('mutation',['none','version','base','checksum','tree','outside'])
def test_load_artifact_rejects_unreviewed_or_changed_inputs(artifact,mutation):
    folder,manifest=artifact
    if mutation=='version':manifest['versions']['aegis']='old'
    if mutation=='base':manifest['base_images']['artemis']='unreviewed'
    if mutation=='checksum':manifest['package_sha256']='changed'
    if mutation=='tree':manifest['app_tree']='different'
    if mutation=='outside':manifest['source']=str(folder.parents[1]/'outside')
    path=folder/'manifest.json';path.write_text(json.dumps(manifest))
    if mutation=='none':assert release.load_manifest(path)['commit']=='tested'
    else:
        with pytest.raises(ValueError):release.load_manifest(path)


def test_employment_configuration_does_not_touch_original_six_collectors(monkeypatch):
    original=tasks_module.PLANS
    def fail(*args,**kwargs):
        assert {p[0] for p in tasks_module.PLANS}==release.JOB_NAMES
        raise RuntimeError('scheduler unavailable')
    monkeypatch.setattr(tasks_module,'configure',fail)
    with pytest.raises(RuntimeError):release.configure_employment('192.168.31.142')
    assert tasks_module.PLANS is original


@pytest.mark.parametrize('failure,keep_new_backends',[('aegis-start',False),('jobs',True)])
def test_development_failure_restores_tasks_and_respects_backend_compatibility_floor(tmp_path,monkeypatch,failure,keep_new_backends):
    monkeypatch.setattr(release,'ROOT',tmp_path)
    preflight=tmp_path/'logs/preflight';preflight.mkdir(parents=True)
    out=tmp_path/'logs/output';out.mkdir()
    original={}
    for name,pid in [('phoenixa',1),('aegis',2),('artemis',3)]:
        original[name]={'pid':pid,'start':'same','cwd':str(tmp_path/'logs/old'/name),'env':{},
                        'args':['/old/phoenixa'] if name=='phoenixa' else ['python','-m',name+'.main']}
    (preflight/'development-processes-private.json').write_text(json.dumps(original))
    monkeypatch.setattr(release,'proc_snapshot',lambda pid:deepcopy(next(p for p in original.values() if p['pid']==pid)))
    monkeypatch.setattr(release,'db_config',lambda *args:{})
    monkeypatch.setattr(release,'audit_database',lambda *args:{'source_counts':[],'event_notice_count':0})
    monkeypatch.setattr(release,'call',lambda *args,**kwargs:{})
    monkeypatch.setattr(release,'tasks',lambda *args:[{'id':20,'name':'original','status':'ENABLED'}])
    changes=[];stops=[];launches=[]
    monkeypatch.setattr(release,'task_status',lambda host,identity,enabled:changes.append((identity,enabled)))
    monkeypatch.setattr(release,'pause_collectors',lambda host,snapshot,paused:paused.append(20))
    monkeypatch.setattr(release,'stop',lambda proc:stops.append(proc['pid']))
    monkeypatch.setattr(release,'migrate',lambda *args:{'changed':True})
    def launch(name,args,cwd,env,output):
        launches.append(name)
        return {'pid':9+len(launches),'args':args,'cwd':str(cwd),'env':env}
    monkeypatch.setattr(release,'launch',launch)
    def ready(host,port,*args):
        if failure=='aegis-start' and port==8087:raise RuntimeError('new backend startup failed')
        return {}
    monkeypatch.setattr(release,'ready',ready)
    monkeypatch.setattr(release,'configure_employment',lambda *args:(_ for _ in ()).throw(RuntimeError('new jobs failed')))
    manifest={'source':str(tmp_path/'logs/source'),'directory':str(tmp_path/'logs/artifact')}
    with pytest.raises(RuntimeError):release.development(manifest,out,preflight)
    result=json.loads((out/'results.json').read_text())
    assert result['compatible_backends_retained'] is keep_new_backends
    assert (20,True) in changes
    if keep_new_backends:
        assert 10 not in stops and 11 not in stops
        assert launches==['phoenixa','aegis','artemis','artemis-rollback']
    else:
        assert 10 in stops and 11 in stops
        assert launches==['phoenixa','aegis','phoenixa-rollback','aegis-rollback','artemis-rollback']
