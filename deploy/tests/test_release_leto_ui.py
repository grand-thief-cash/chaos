import importlib
from pathlib import Path
from types import SimpleNamespace
import pytest


@pytest.fixture
def release(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1]/'scripts'))
    return importlib.import_module('release_leto_ui')


def test_runtime_promotion_does_not_touch_callers_ports_mounts_or_secrets(release):
    original={'services':{'leto':{'image':'old','env_file':'private.env','volumes':['private.yaml:/run/leto/config.yaml:ro'],'networks':['runtime']},
                          'atlas':{'image':'accepted-atlas','ports':['18400:8086']}}}
    result=release.runtime_compose(original,'new')
    assert original['services']['leto']['image']=='old'
    assert result['services']['atlas']==original['services']['atlas']
    assert result['services']['leto']=={**original['services']['leto'],'image':'new'}


def test_wait_idle_requires_both_queues_empty_twice_and_supports_old_auth(release,monkeypatch):
    calls=[];responses=iter([[],[{'status':'RUNNING'}],[],[],[],[]])
    def get(url,**kwargs):
        calls.append(kwargs);return SimpleNamespace(raise_for_status=lambda:None,json=lambda:next(responses))
    monkeypatch.setattr(release.requests,'get',get);monkeypatch.setattr(release.time,'sleep',lambda _:None)
    release.wait_idle({'Authorization':'Bearer synthetic'})
    assert len(calls)==6 and all(c['headers']=={'Authorization':'Bearer synthetic'} for c in calls)
    assert [c['params']['status'] for c in calls]==['QUEUED','RUNNING']*3


def test_post_release_verification_detects_unrelated_container_restart(release):
    baseline={name:{'Id':name,'State':{'StartedAt':'before'}} for name in release.UNCHANGED}
    def inspect(name):return {'Id':name,'State':{'StartedAt':'after' if name=='artemis' else 'before'}}
    with pytest.raises(RuntimeError,match='artemis'):
        release.verify_unchanged(SimpleNamespace(inspect=inspect),baseline)
