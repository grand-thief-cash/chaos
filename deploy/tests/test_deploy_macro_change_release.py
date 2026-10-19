from copy import deepcopy
from datetime import datetime,timezone,timedelta
import hashlib
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import deploy_macro_change_release as release
import configure_us_risk_tasks as tasks_module


@pytest.mark.parametrize('mutation',['none','source','month_value','estimate','missing'])
def test_inflation_context_acceptance_checks_persisted_inputs_not_only_new_api_keys(mutation):
    rows=[];pace=[]
    periods=[f'2026-{m:02d}' for m in range(4,10)]
    for metric in ('CPI_HEADLINE_MOM_SA','CPI_CORE_MOM_SA'):
        months=[]
        for period in periods:
            row={'observation_id':metric+period,'metric':metric,'source':'eastmoney','reference_period':period,'actual':0}
            rows.append(row);months.append(deepcopy(row))
        pace.append({'metric':metric,'source':'eastmoney','months':months,'previous_periods':periods[:3],
                     'recent_periods':periods[3:],'recent':{'annualized_pct':0},'previous':{'annualized_pct':0}})
    overview={'macro_factors':[{'inflation_pace':pace}]}
    if mutation=='source':rows[0]['source']='different'
    if mutation=='month_value':rows[0]['actual']=1
    if mutation=='estimate':pace[0]['recent']['annualized_pct']=9
    if mutation=='missing':pace[0]['months'][0]=None
    assert release.inflation_context_matches(overview,rows)==(mutation=='none')


@pytest.fixture
def artifact(tmp_path,monkeypatch):
    folder=tmp_path/'logs/build';folder.mkdir(parents=True)
    package=folder/'payload.tar.gz';package.write_bytes(b'checked artifact')
    manifest={'passed':True,'versions':deepcopy(release.VERSIONS),'base_images':deepcopy(release.BASE_IMAGES),
              'source':str(folder/'source'),'directory':str(folder),'package':str(package),
              'package_sha256':hashlib.sha256(package.read_bytes()).hexdigest(), 'commit':'tested', 'app_tree':'tree',
              'component_revisions':{name:release.REUSED_COMPONENTS.get(name,'tested') for name in release.VERSIONS}}
    monkeypatch.setattr(release,'ROOT',tmp_path)
    monkeypatch.setattr(release.subprocess,'check_output',lambda *args,**kwargs:'tree\n')
    return folder,manifest


@pytest.mark.parametrize('mutation',['none','version','base','checksum','tree','outside','reused_revision'])
def test_load_artifact_rejects_unreviewed_or_changed_inputs(artifact,mutation):
    folder,manifest=artifact
    if mutation=='version':manifest['versions']['aegis']='old'
    if mutation=='base':manifest['base_images']['artemis']='unreviewed'
    if mutation=='checksum':manifest['package_sha256']='changed'
    if mutation=='tree':manifest['app_tree']='different'
    if mutation=='outside':manifest['source']=str(folder.parents[1]/'outside')
    if mutation=='reused_revision':manifest['component_revisions']['aegis']='unreviewed'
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


def test_cpi_source_validation_does_not_reconfigure_other_jobs(monkeypatch):
    original=tasks_module.PLANS
    def verify(*args,**kwargs):
        assert [p[0] for p in tasks_module.PLANS]==['us_risk_cpi_calendar']
        assert kwargs=={'enable':False,'verify':True}
        return {'us_risk_cpi_calendar':{'status':'SUCCESS'}}
    monkeypatch.setattr(tasks_module,'configure',verify)
    assert release.verify_cpi_collector('192.168.31.142')['us_risk_cpi_calendar']['status']=='SUCCESS'
    assert tasks_module.PLANS is original


def test_dollar_validation_only_runs_existing_quote_task(monkeypatch):
    original=tasks_module.PLANS
    def verify(*args,**kwargs):
        assert [p[0] for p in tasks_module.PLANS]==['us_risk_quotes']
        assert kwargs=={'enable':False,'verify':True}
        return {'us_risk_quotes':{'status':'SUCCESS'}}
    monkeypatch.setattr(tasks_module,'configure',verify)
    assert release.verify_dollar_collector('192.168.31.142')['us_risk_quotes']['status']=='SUCCESS'
    assert tasks_module.PLANS is original


def test_healthy_old_workers_do_not_pass_before_new_dollar_input_is_consumed(monkeypatch):
    began=datetime(2026,10,19,tzinfo=timezone.utc);elapsed=[0]
    worker={'enabled':True,'errors':{},'last_success':began.isoformat()}
    monkeypatch.setattr(release,'call',lambda *a,**kw:{'daily_worker':worker,'event_worker':worker})
    monkeypatch.setattr(release,'database_facts',lambda cfg:{'macro_cursors':9,'dollar_cursors':int(elapsed[0]>=30)})
    monkeypatch.setattr(release.time,'monotonic',lambda:elapsed[0])
    monkeypatch.setattr(release.time,'sleep',lambda seconds:elapsed.__setitem__(0,elapsed[0]+10))
    assert release.wait_worker_cycles('host',{},began)[2] and elapsed[0]==30


def test_retained_daily_worker_must_complete_new_cycle_after_old_fifty_second_window(monkeypatch):
    began=datetime(2026,10,19,tzinfo=timezone.utc);elapsed=[0];calls=[]
    def overview(*args,**kwargs):
        calls.append(elapsed[0])
        completed=began+timedelta(seconds=elapsed[0] if elapsed[0]>=300 else -1)
        worker={'enabled':True,'errors':{},'last_success':completed.isoformat()}
        return {'daily_worker':worker,'event_worker':worker}
    monkeypatch.setattr(release,'call',overview)
    monkeypatch.setattr(release,'database_facts',lambda cfg:{'macro_cursors':9,'dollar_cursors':1})
    monkeypatch.setattr(release.time,'monotonic',lambda:elapsed[0])
    monkeypatch.setattr(release.time,'sleep',lambda seconds:elapsed.__setitem__(0,elapsed[0]+100))
    assert release.wait_worker_cycles('host',{},began)[2]
    assert calls==[0,100,200,300]


def test_worker_errors_still_fail_readiness_after_full_cycle_deadline(monkeypatch):
    elapsed=[0];worker={'enabled':True,'errors':{'write':'failed'},'last_success':None}
    monkeypatch.setattr(release,'call',lambda *a,**kw:{'daily_worker':worker,'event_worker':worker})
    monkeypatch.setattr(release,'database_facts',lambda cfg:{'macro_cursors':9,'dollar_cursors':1})
    monkeypatch.setattr(release.time,'monotonic',lambda:elapsed[0])
    monkeypatch.setattr(release.time,'sleep',lambda seconds:elapsed.__setitem__(0,elapsed[0]+100))
    with pytest.raises(RuntimeError):release.wait_worker_cycles('host',{},datetime.now(timezone.utc))


@pytest.mark.parametrize('mutation',['none','original','planned'])
def test_preexisting_failed_release_jobs_are_activated_while_unrelated_tasks_are_preserved(mutation):
    original=[{'id':1,'name':'existing_enabled','status':'ENABLED'},
              {'id':2,'name':'existing_disabled','status':'DISABLED'},
              {'id':3,'name':'us_risk_jobs_calendar','status':'DISABLED'},
              {'id':4,'name':'us_risk_jobs_window','status':'DISABLED'}]
    after=deepcopy(original);after[2]['status']=after[3]['status']='ENABLED'
    if mutation=='original':after[1]['status']='ENABLED'
    if mutation=='planned':after[3]['status']='DISABLED'
    checks=release.task_status_checks(original,after)
    assert checks['original_task_count_checked']==2
    assert checks['original_task_statuses_restored']==(mutation!='original')
    assert checks['employment_jobs_enabled']==(mutation!='planned')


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
