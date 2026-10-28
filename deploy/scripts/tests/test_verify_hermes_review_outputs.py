"""Future-completed local fixtures; no real service, model or source downloads."""
import copy
from datetime import datetime, timedelta
import importlib.util
import json
import os
from pathlib import Path
import shlex
import sqlite3
import subprocess
import sys
from zoneinfo import ZoneInfo

import pytest

from hermes_research.config import Settings
from hermes_research.executor import stream_evidence
from hermes_research.storage import FileStore, encode
from hermes_research.validation import validate_report

spec = importlib.util.spec_from_file_location('verify_review', Path(__file__).parents[1] / 'verify_hermes_review_outputs.py')
verifier = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verifier)


def put_run(settings, run):
    with sqlite3.connect(settings.db_path) as db:
        db.execute('INSERT OR REPLACE INTO runs VALUES(?,?,?)', (run['run_id'],run['status'],json.dumps(run,ensure_ascii=False)))


def fixture_report(run, topic):
    date=run['end_date']
    return {'报告类型':'isolated cycle report '+topic,'报告周期':{'start_date':run['start_date'],'end_date':date},
      '生成时间':(datetime.now(ZoneInfo('Asia/Shanghai'))-timedelta(minutes=5)).isoformat(timespec='seconds'),
      '数据截止':{'observation_date':date},'总体判断':{'结论':'原叙述','六项条件汇总':{'满足':0,'部分满足':0,'未满足':6,'数据不足':0,'总计':6,'统计方式':'服务端由六项明细计算'}},
      '机会评估':{'机会类型':'周期观察','核心逻辑':'孤立测试','证据强度':'不足'},
      '入场观察':{'当前观察结论':'仅支持观察','已满足条件':[],'待触发条件':['等待原文']},
      '指标跟踪':[{'name':'isolated metric '+str(i),'value':1,'unit':'元','observation_date':date,'source_ids':['S1'],'quality':'摘要'} for i in range(6)],
      '六项条件明细':[{'id':i+1,'name':'condition','trigger':'待核验','status':'未满足','evidence_ids':['S1'],'counter_evidence':['缺原文'],'reason':'不足'} for i in range(6)],
      '原始数据台账':[{'metric':'isolated value','value':123.45,'unit':'元','observation_date':date,'published_at':date,'source_ids':['S1'],'evidence_type':'事实'}],
      '计算结果':[{'name':'ratio','formula':'10/2','operation':'divide','inputs':[10,2],'result':5,'unit':'倍','source_ids':['S1']}],
      '数据质量审计':{'缺失':['原文未核验']},'情景分析':[{'名称':str(i)} for i in range(3)],'待验证清单':[],
      '口径与免责':['isolated fixture only'],'来源清单':[{'source_id':'S1','title':'isolated source','publisher':'fixture',
       'url':'https://example.com/source','published_at':date,'observation_date':date,'verification_status':'仅搜索摘要','supports':['isolated metric'],'note':'原边界'}]}


@pytest.fixture
def completed(tmp_path):
    settings=Settings(db_path=str(tmp_path/'queue.sqlite3'),workspace=str(tmp_path/'workspace'))
    with sqlite3.connect(settings.db_path) as db:db.execute('CREATE TABLE runs(id TEXT PRIMARY KEY,status TEXT,payload TEXT)')
    native=tmp_path/'native';native.mkdir()
    with sqlite3.connect(native/'state.db') as db:
        db.execute('CREATE TABLE sessions(id TEXT PRIMARY KEY)')
        db.execute('CREATE TABLE messages(id INTEGER PRIMARY KEY,session_id TEXT,role TEXT,content TEXT,tool_call_id TEXT,tool_calls TEXT,tool_name TEXT,timestamp REAL)')
    store=FileStore(tmp_path/'objects')
    script=tmp_path/'ops'/'apply_hermes_review_patch.py';script.parent.mkdir()
    script.write_bytes((Path(__file__).parents[1]/'apply_hermes_review_patch.py').read_bytes())
    tool=verifier.load_executor(str(script),verifier.sha256(script.read_bytes()).hexdigest())
    schema=json.loads((Path(__file__).parents[3]/'app/projects/hermes_research/prompts/v1/schema/report.schema.json').read_bytes())
    today=datetime.now(ZoneInfo('Asia/Shanghai')).date();monday=today-timedelta(days=today.weekday()+7);sunday=monday+timedelta(days=6)
    year,week,_=monday.isocalendar()
    source={'run_id':'a'*32,'status':'succeeded','period':f'{year}-W{week:02}','start_date':str(monday),'end_date':str(sunday),
      'model':verifier.MODEL,'schema':schema,'schema_sha256':verifier.digest(schema),'items':[]}
    final={**copy.deepcopy(source),'run_id':'b'*32,'items':[]}
    source_info={};reviews={}
    for topic in verifier.TOPICS:
        category='company' if topic.startswith('company') else 'industry' if topic.startswith('industry') else 'market'
        documents=[{'object_key':'agent_research/prompt/frozen.json','document':{'topic':topic}}]
        item={'topic_id':topic,'category':category,'status':'succeeded','prompt_documents':documents,'prompt_sha256':verifier.digest(documents),
              'depends_on':['industry-hog'] if topic=='company-muyuan' else ['industry-copper'] if topic=='company-zijin' else [],
              'optional_depends_on':['market-a-share'] if topic!='market-a-share' else [],'resume_session_id':'local-native-'+topic}
        prefix=f"agent_research/research_report/{source['period']}/{category}/{topic}/{source['run_id']}"
        base=fixture_report(source,topic)
        item['object_key']=prefix+'/report.json'
        envelope={'run_id':source['run_id'],'topic_id':topic,'period':source['period'],'report':base,
                  'model_requested':verifier.MODEL,'prompt_sha256':item['prompt_sha256'],'schema_sha256':source['schema_sha256']}
        store.put(item['object_key'],envelope)
        source['items'].append(copy.deepcopy(item))
        source_info[topic]={'origin_run_id':source['run_id'],'report_key':item['object_key'],'report_sha256':verifier.sha256(store.get_bytes(item['object_key'])).hexdigest(),'session_id':item['resume_session_id']}
        with sqlite3.connect(native/'state.db') as db:db.execute('INSERT INTO sessions VALUES(?)',(item['resume_session_id'],))
        if topic in verifier.TOPICS[:2]:
            item['revision_reused_from']={'run_id':source['run_id'],'object_key':item['object_key'],'sha256':source_info[topic]['report_sha256']}
            final['items'].append(item)
            continue
        kit=script.parent/topic;kit.mkdir()
        def patch(path,old,new):return {'path':path,'expected':copy.deepcopy(old),'replacement':copy.deepcopy(new),'reason':'independent fixture correction','evidence_refs':[{'source_id':'S1','scope':'isolated evidence'}]}
        patches=[patch('/总体判断/结论','原叙述','精确更正')]
        if topic=='company-muyuan':patches.append(patch('/六项条件明细/0/status','未满足','数据不足'))
        if topic=='industry-copper':patches.append(patch('/来源清单/0/note','原边界','继承原文边界，本次不新取文'))
        if topic=='company-zijin':
            replacement={**base['来源清单'][0],'published_at':None,'note':'旧快照而非新访问'}
            patches.append(patch('/来源清单/0',base['来源清单'][0],replacement))
            patches.append(patch('/原始数据台账/0/published_at',source['end_date'],None))
        document={'review_id':'fixture-'+topic,'base_report_sha256':verifier.digest(base),'patches':patches}
        base_path,patch_path=kit/'base-report.json',kit/'patch.json'
        base_path.write_bytes(encode(base));patch_path.write_bytes(encode(document))
        folder=Path(settings.workspace)/final['run_id']/topic/'attempt-1';folder.mkdir(parents=True)
        output=folder/'report.json'
        argv=[sys.executable,str(script),'--base',str(base_path),'--patch',str(patch_path),'--output',str(output)]
        started=(datetime.now(ZoneInfo('Asia/Shanghai'))-timedelta(seconds=2)).isoformat(timespec='seconds')
        process=subprocess.run(argv,capture_output=True,text=True,check=True)
        finished=datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(timespec='seconds')
        reviews[topic]={'review_id':document['review_id'],'script_path':str(script),'script_sha256':verifier.sha256(script.read_bytes()).hexdigest(),
          'terminal_argv_template':[v if v!=str(output) else '__TASK_REPORT_OUTPUT_ABSOLUTE_PATH__' for v in argv],
          'staged_patch_sha256':verifier.sha256(patch_path.read_bytes()).hexdigest(),'base_report_sha256':verifier.digest(base),
          'source_published_report_object_key':item['object_key'],'patch_count':len(patches)}
        command=shlex.join(argv);tool_id='call-'+topic;terminal_output=json.dumps({'output':process.stdout,'exit_code':0,'error':None})
        epoch=datetime.now().timestamp()
        events=[{'type':'system','subtype':'init','model':verifier.MODEL},
          {'type':'tool_use','name':'terminal','tool_call_id':tool_id,'input':{'command':command},'timestamp':int(epoch*1000)},
          {'type':'tool_result','name':'terminal','tool_call_id':tool_id,'output':terminal_output,'is_error':False,'timestamp':int(epoch*1000)},
          {'type':'result','session_id':item['resume_session_id'],'exit_code':0,'tokens':{},'timestamp':int(epoch*1000)}]
        log=folder/'session.log';log.write_text('\n'.join(json.dumps(e,ensure_ascii=False) for e in events)+'\n')
        evidence={'started_at':started,'finished_at':finished,'model_requested':verifier.MODEL,'exit_code':0,'timed_out':False,
          'session_id':item['resume_session_id'],'resumed_session_id':item['resume_session_id'],'log_bytes':log.stat().st_size,
          'prompt_sha256':item['prompt_sha256'],'schema_sha256':final['schema_sha256'],**stream_evidence(log)}
        (folder/'execution.json').write_bytes(encode(evidence))
        with sqlite3.connect(native/'state.db') as db:
            calls=json.dumps([{'id':tool_id,'function':{'name':'terminal','arguments':json.dumps({'command':command})}}])
            db.execute('INSERT INTO messages(session_id,role,tool_calls,timestamp) VALUES(?,?,?,?)',(item['resume_session_id'],'assistant',calls,epoch))
            db.execute('INSERT INTO messages(session_id,role,content,tool_call_id,tool_name,timestamp) VALUES(?,?,?,?,?,?)',(item['resume_session_id'],'tool',terminal_output,tool_id,'terminal',epoch))
        raw=json.loads(output.read_bytes());normalized=copy.deepcopy(raw)
        validation=validate_report(normalized,schema,final,generated_after=started,check_urls=False)
        newprefix=f"agent_research/research_report/{final['period']}/{category}/{topic}/{final['run_id']}"
        artifacts={name:newprefix+'/'+name+'.json' for name in ('ledger','calculations','judgments')}
        artifacts.update(execution=newprefix+'/attempts/1/execution.json',validation=newprefix+'/attempts/1/validation.json',prompt=newprefix+'/attempts/1/prompt.json')
        store.put(artifacts['execution'],evidence);store.put_bytes(newprefix+'/attempts/1/raw_report.json',output.read_bytes())
        store.put(artifacts['validation'],validation)
        for name,body in [('ledger',normalized['原始数据台账']),('calculations',normalized['计算结果']),('judgments',{k:normalized[k] for k in ('总体判断','六项条件明细','机会评估','入场观察')})]:store.put(artifacts[name],body)
        context={}
        for dependency in [*item['depends_on'],*item['optional_depends_on']]:
            upstream=next(i for i in final['items'] if i['topic_id']==dependency)
            context[dependency]=store.get(upstream['object_key'])['report']
        store.put(artifacts['prompt'],{'分层提示文件':documents,'输出JSONSchema':schema,'本期上游研究结果':context})
        item['object_key']=newprefix+'/report.json';item['execution_count']=1
        store.put(item['object_key'],{'run_id':final['run_id'],'topic_id':topic,'period':final['period'],'model_requested':verifier.MODEL,
          'prompt_sha256':item['prompt_sha256'],'schema_sha256':final['schema_sha256'],'report':normalized,'validation':validation,'artifacts':artifacts})
        final['items'].append(item)
    root=f"agent_research/research_report/{final['period']}/revisions/{final['run_id']}"
    request={'source_run_id':source['run_id'],'reason':'isolated approved correction','topic_reviews':reviews}
    metadata={'source_run_id':source['run_id'],'source_snapshot_key':root+'/source-run.json','source_snapshot_sha256':verifier.digest(source),
      'review_request_key':root+'/request.json','review_request_sha256':verifier.digest(request),'receipt_key':root+'/receipt.json',
      'source_reports':source_info,'reused_topics':list(verifier.TOPICS[:2]),'revised_topics':list(verifier.TOPICS[2:])}
    final['revision']=metadata
    store.put(metadata['source_snapshot_key'],source);store.put(metadata['review_request_key'],request)
    store.put(metadata['receipt_key'],{'revision_run_id':final['run_id'],**metadata})
    put_run(settings,source);put_run(settings,final)
    return settings,store,native,source,final,reviews


def test_completed_three_kits_pass_from_actual_local_cli_outputs_without_writes(completed):
    settings,store,native,source,run,reviews=completed
    before={str(p):p.read_bytes() for p in Path(settings.db_path).parent.rglob('*') if p.is_file()}
    result=verifier.verify(settings,store,run_id=run['run_id'],native_home=native)
    assert result['status']=='verified',result
    assert [r['status'] for r in result['reports']]==['verified_reuse','verified_reuse','verified','verified','verified']
    assert all(r['frozen_validation_passed'] for r in result['reports'][2:])
    assert before=={str(p):p.read_bytes() for p in Path(settings.db_path).parent.rglob('*') if p.is_file()}


@pytest.mark.parametrize('state',['queued','running','waiting_quota','control_pending'])
def test_unfinished_queue_is_structured_pending_never_verified(completed,state):
    settings,store,native,source,run,reviews=completed
    run['status']=state;run['items'][2]['status']=state;put_run(settings,run)
    result=verifier.verify(settings,store,run_id=run['run_id'],native_home=native)
    assert result['status']=='pending' and result['model_calls']==0


def test_actual_native_unfinished_cannot_pass_even_with_success_flags(completed):
    settings,store,native,source,run,reviews=completed
    folder=Path(settings.workspace)/run['run_id']/'company-muyuan'/'attempt-1'
    lines=(folder/'session.log').read_text().splitlines();(folder/'session.log').write_text('\n'.join(lines[:-1])+'\n')
    result=verifier.verify(settings,store,run_id=run['run_id'],native_home=native)
    assert result['status']=='pending' and 'terminal result' in result['reason']


@pytest.mark.parametrize('tamper',['receipt_only','financial_value','source_url','published_only','model','session','fake_terminal','native_message_missing','stale_upstream'])
def test_receipts_and_success_flags_cannot_hide_real_output_or_provenance_tampering(completed,tamper):
    settings,store,native,source,run,reviews=completed
    item=run['items'][2];envelope=store.get(item['object_key']);art=envelope['artifacts']
    folder=Path(settings.workspace)/run['run_id']/item['topic_id']/'attempt-1'
    raw=json.loads((folder/'report.json').read_bytes())
    if tamper=='receipt_only':raw['总体判断']['结论']='原叙述'
    if tamper=='financial_value':raw['原始数据台账'][0]['value']=999
    if tamper=='source_url':raw['来源清单'][0]['url']='https://different.example/source'
    if tamper in ('receipt_only','financial_value','source_url'):
        (folder/'report.json').write_bytes(encode(raw));store.put_bytes(art['execution'].rsplit('/',1)[0]+'/raw_report.json',encode(raw))
    if tamper=='published_only':envelope['report']['总体判断']['结论']='extra manual edit';store.put(item['object_key'],envelope)
    if tamper in ('model','session'):
        evidence=store.get(art['execution']);evidence['model_reported' if tamper=='model' else 'session_id']='different'
        store.put(art['execution'],evidence);(folder/'execution.json').write_bytes(encode(evidence))
    if tamper=='fake_terminal':
        events=[json.loads(line) for line in (folder/'session.log').read_text().splitlines()]
        events[1]['input']['command']='echo fake receipt'
        (folder/'session.log').write_text('\n'.join(json.dumps(e,ensure_ascii=False) for e in events)+'\n')
        evidence=store.get(art['execution']);evidence.update(stream_evidence(folder/'session.log'));evidence['log_bytes']=(folder/'session.log').stat().st_size
        store.put(art['execution'],evidence);(folder/'execution.json').write_bytes(encode(evidence))
    if tamper=='native_message_missing':
        with sqlite3.connect(native/'state.db') as db:db.execute("DELETE FROM messages WHERE session_id=? AND role='tool'",(item['resume_session_id'],))
    if tamper=='stale_upstream':
        zi=store.get(run['items'][4]['object_key']);query=store.get(zi['artifacts']['prompt'])
        source_cu=next(i for i in source['items'] if i['topic_id']=='industry-copper')
        query['本期上游研究结果']['industry-copper']=store.get(source_cu['object_key'])['report'];store.put(zi['artifacts']['prompt'],query)
    result=verifier.verify(settings,store,run_id=run['run_id'],native_home=native)
    assert result['status']=='failed',result


@pytest.mark.parametrize('tamper',['script','patch','source_payload','source_object','reuse_declaration'])
def test_script_patch_source_lineage_and_reuse_checksums_are_enforced(completed,tamper):
    settings,store,native,source,run,reviews=completed
    if tamper=='script':
        script=Path(reviews['company-muyuan']['script_path']);script.write_bytes(script.read_bytes()+b'\n# tampered\n')
    if tamper=='patch':
        path=Path(verifier.flag_value(reviews['company-muyuan']['terminal_argv_template'],'--patch'));path.write_bytes(path.read_bytes()+b'\n')
    if tamper=='source_payload':source['status']='failed';put_run(settings,source)
    if tamper=='source_object':
        item=source['items'][0];envelope=store.get(item['object_key']);envelope['report']['总体判断']['结论']='changed source';store.put(item['object_key'],envelope)
    if tamper=='reuse_declaration':run['items'][0]['revision_reused_from']['sha256']='wrong';put_run(settings,run)
    result=verifier.verify(settings,store,run_id=run['run_id'],native_home=native)
    assert result['status']=='failed',result


def test_production_python_c_bootstrap_and_preflight_keep_exact_argv_boundaries():
    bootstrap="import hashlib,runpy,sys; from pathlib import Path; assert hashlib.sha256(Path(sys.argv[1]).read_bytes()).hexdigest()=='approved'; sys.argv=sys.argv[1:]; runpy.run_path(sys.argv[0],run_name='__main__')"
    argv=['/opt/hermes/.venv/bin/python','-c',bootstrap,'/data/research/_ops/apply.py','--base','/data/base.json','--patch','/data/patch.json','--output','/data/new/report.json']
    assert verifier.terminal_segments(shlex.join(argv))==[argv]
    segments=verifier.terminal_segments("date '+%Y-%m-%d' && "+shlex.join(argv)+" && stat /data/new/report.json")
    assert segments[1]==argv and segments[-1]==['stat','/data/new/report.json']


@pytest.mark.parametrize('command,expected_status',[('pwd','verified'),('python -m json.tool /data/report.json','manual_review_required')])
def test_preflight_pwd_is_allowed_and_extra_json_validation_requests_manual_review(completed,command,expected_status):
    settings,store,native,source,run,reviews=completed
    item=run['items'][2];envelope=store.get(item['object_key']);art=envelope['artifacts']
    folder=Path(settings.workspace)/run['run_id']/item['topic_id']/'attempt-1'
    log=folder/'session.log';events=[json.loads(line) for line in log.read_text().splitlines()]
    events[-1:-1]=[{'type':'tool_use','name':'terminal','tool_call_id':'call-preflight','input':{'command':command}},
                   {'type':'tool_result','name':'terminal','tool_call_id':'call-preflight','output':'{"output":"ok","exit_code":0,"error":null}','is_error':False}]
    log.write_text('\n'.join(json.dumps(e,ensure_ascii=False) for e in events)+'\n')
    evidence=store.get(art['execution']);evidence.update(stream_evidence(log));evidence['log_bytes']=log.stat().st_size
    store.put(art['execution'],evidence);(folder/'execution.json').write_bytes(encode(evidence))
    result=verifier.verify(settings,store,run_id=run['run_id'],native_home=native)
    assert result['status']==expected_status,result
    if expected_status=='manual_review_required':assert 'not a finding of incorrect financial content' in result['scope']
