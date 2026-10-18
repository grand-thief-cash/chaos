"""Failure recovery and artifact integrity tests; no service/DB connections."""
import importlib.util
import json
from pathlib import Path
import sys
import pytest

SCRIPT=Path(__file__).resolve().parents[1]/'scripts/deploy_ft_rate_patch.py'
spec=importlib.util.spec_from_file_location('ft_patch',SCRIPT)
patch=importlib.util.module_from_spec(spec);spec.loader.exec_module(patch)

def setup_development(monkeypatch,tmp_path,failed_service):
    monkeypatch.setattr(patch,'ROOT',tmp_path)
    previous=tmp_path/'previous.json';previous.write_text(json.dumps({'pids':{'phoenixa':1,'artemis':2,'aegis':3}}))
    original={i:{'pid':i,'args':['/clean/phoenixa'] if i==1 else ['python','-m',name+'.main'],
        'cwd':'/repo/logs/macro-release-old/app/projects/'+name,'env':{},'start':'100'} for i,name in [(1,'phoenixa'),(2,'artemis'),(3,'aegis')]}
    monkeypatch.setattr(patch,'proc_snapshot',lambda pid:original[pid])
    monkeypatch.setattr(patch,'db_config',lambda env:{})
    monkeypatch.setattr(patch,'audit_database',lambda cfg:{})
    monkeypatch.setattr(patch,'tasks',lambda host:[{'id':7,'name':patch.RATE_JOB}])
    monkeypatch.setattr(patch,'call',lambda *args,**kwargs:{})
    monkeypatch.setattr(patch,'migrate',lambda *args:None)
    monkeypatch.setattr(patch,'pause_collectors',lambda host,snapshot,paused:paused.append(99))
    stops=[];launches=[];statuses=[];readiness=[]
    monkeypatch.setattr(patch,'stop',lambda proc:stops.append(proc['pid']))
    def launch(name,args,cwd,env,out):
        pid=100+len(launches);launches.append((name,pid));return {'pid':pid}
    monkeypatch.setattr(patch,'launch',launch)
    def ready(host,port,*args):
        readiness.append(port)
        if port==failed_service:raise RuntimeError('injected readiness failure')
        return {}
    monkeypatch.setattr(patch,'ready',ready)
    monkeypatch.setattr(patch,'task_status',lambda host,identity,enabled:statuses.append((identity,enabled)))
    return previous,stops,launches,statuses

def test_late_failure_retains_source20_compatible_phoenix_and_restores_other_consumers(monkeypatch,tmp_path):
    previous,stops,launches,statuses=setup_development(monkeypatch,tmp_path,8084)
    out=tmp_path/'out';out.mkdir()
    with pytest.raises(RuntimeError,match='injected'):
        patch.development({'source_path':tmp_path/'source','directory':str(tmp_path)},out,previous)
    assert ('phoenixa',100) in launches and 100 not in stops
    assert not any(name=='phoenixa-rollback' for name,pid in launches)
    assert {'artemis-rollback','aegis-rollback'} <= {name for name,pid in launches}
    assert statuses==[(7,False),(99,True)]
    assert json.loads((out/'results.json').read_text())['compatible_phoenix_retained'] is True

def test_pre_acceptance_failure_restores_old_phoenix_before_any_ft_ingestion(monkeypatch,tmp_path):
    previous,stops,launches,statuses=setup_development(monkeypatch,tmp_path,8085)
    out=tmp_path/'out';out.mkdir()
    with pytest.raises(RuntimeError,match='injected'):
        patch.development({'source_path':tmp_path/'source','directory':str(tmp_path)},out,previous)
    assert 100 in stops and any(name=='phoenixa-rollback' for name,pid in launches)
    assert json.loads((out/'results.json').read_text())['compatible_phoenix_retained'] is False
    assert statuses[-1]==(99,True)

def test_rate_only_configuration_never_reconfigures_existing_collectors_and_restores_plan(monkeypatch):
    import types
    original=[('us_risk_quotes',),('us_risk_daily_history',),(patch.RATE_JOB,)]
    fake=types.SimpleNamespace(PLANS=original)
    def configure(*args,**kwargs):
        assert fake.PLANS==[(patch.RATE_JOB,)]
        assert kwargs=={'enable':False,'verify':True}
        raise RuntimeError('injected collector failure')
    fake.configure=configure;monkeypatch.setitem(sys.modules,'configure_us_risk_tasks',fake)
    with pytest.raises(RuntimeError,match='injected'):
        patch.configure_rate('192.168.31.142')
    assert fake.PLANS is original

def test_tampered_release_is_rejected_before_migration_or_service_calls(monkeypatch,tmp_path):
    monkeypatch.setattr(patch,'ROOT',tmp_path)
    (tmp_path/'logs/source').mkdir(parents=True)
    package=tmp_path/'payload.tar.gz';package.write_bytes(b'tampered')
    manifest={'passed':True,'versions':patch.EXPECTED,'source':str(tmp_path/'logs/source'),
              'package':str(package),'package_sha256':'0'*64}
    path=tmp_path/'manifest.json';path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError,match='checksum'):patch.load_manifest(path)
