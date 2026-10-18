"""Artemis-only recovery must not duplicate an unchanged resident process."""
import importlib.util
import json
from pathlib import Path
import sys
import pytest

scripts=Path(__file__).resolve().parents[1]/'scripts'
sys.path.insert(0,str(scripts))
spec=importlib.util.spec_from_file_location('cache_fix',scripts/'deploy_ft_cache_fix.py')
patch=importlib.util.module_from_spec(spec);spec.loader.exec_module(patch)

@pytest.mark.parametrize('failure',['before_stop','after_stop'])
def test_rollback_restarts_original_artemis_only_after_it_was_stopped(monkeypatch,tmp_path,failure):
    root=tmp_path;out=root/'cache';out.mkdir()
    prior=root/'logs/macro-r39-development';prior.mkdir(parents=True)
    (prior/'results.json').write_text(json.dumps({'pids':{'artemis':123}}))
    monkeypatch.setattr(patch,'ROOT',root);monkeypatch.setattr(patch,'OUT',out)
    monkeypatch.setattr(patch,'artifact',lambda:{'source':str(root/'source')})
    original={'pid':123,'args':['python','-m','artemis.main'],'cwd':'/logs/macro-release-4c087240d3d9/source','env':{}}
    monkeypatch.setattr(patch,'proc_snapshot',lambda pid:original)
    monkeypatch.setattr(patch,'tasks',lambda host:[])
    stopped=[];launched=[];statuses=[]
    def pause(host,snapshot,paused):
        if failure=='before_stop':raise RuntimeError('injected drain failure')
        paused.append(99)
    monkeypatch.setattr(patch,'pause_collectors',pause)
    monkeypatch.setattr(patch,'stop',lambda proc:stopped.append(proc['pid']))
    def launch(name,*args):launched.append(name);return {'pid':124}
    monkeypatch.setattr(patch,'launch',launch)
    def ready(*args):raise RuntimeError('injected readiness failure')
    monkeypatch.setattr(patch,'ready',ready)
    monkeypatch.setattr(patch,'task_status',lambda host,identity,enabled:statuses.append((identity,enabled)))
    with pytest.raises(RuntimeError,match='injected'):patch.development()
    if failure=='before_stop':assert stopped==[] and launched==[] and statuses==[]
    else:assert stopped==[123,124] and launched==['artemis','artemis-rollback'] and statuses==[(99,True)]
