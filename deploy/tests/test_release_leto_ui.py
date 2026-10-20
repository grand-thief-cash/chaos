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


def test_catalog_mount_is_the_only_added_writable_path(release):
    original={'services':{'leto':{'image':'old','read_only':True,'volumes':['private.yaml:/run/leto/config.yaml:ro']},
                          'atlas':{'image':'accepted'}}}
    result=release.runtime_compose(original,'new',release.CATALOG_DIRECTORY)
    assert result['services']['leto']['read_only'] is True
    assert result['services']['leto']['volumes']==['private.yaml:/run/leto/config.yaml:ro',release.CATALOG_DIRECTORY+':/run/leto/catalog:rw']
    assert original['services']['leto']['volumes']==['private.yaml:/run/leto/config.yaml:ro']
    assert result['services']['atlas']==original['services']['atlas']


def test_catalog_directory_chown_is_scoped_and_keeps_password_out_of_command(release):
    import io
    import shlex
    calls=[];info=SimpleNamespace(st_mode=0o40700,st_uid=1000)
    class Input(io.StringIO):
        channel=SimpleNamespace(shutdown_write=lambda:None)
    class Output(io.BytesIO):
        channel=SimpleNamespace(recv_exit_status=lambda:0)
    stdin=Input()
    remote=release.common.Remote.__new__(release.common.Remote);remote.password='synthetic-password'
    remote.sftp=SimpleNamespace(lstat=lambda path:info,listdir=lambda path:[])
    def execute(command,timeout):
        calls.append(command);info.st_uid=10001;return stdin,Output(),Output()
    remote.ssh=SimpleNamespace(exec_command=execute)
    remote.prepare_catalog_directory()
    assert shlex.split(calls[0])[-2:]==['10001:10001',release.CATALOG_DIRECTORY]
    assert remote.password not in calls[0] and stdin.getvalue()==remote.password+'\n'


def test_catalog_directory_refuses_symlinks_and_existing_foreign_owned_files(release):
    remote=release.common.Remote.__new__(release.common.Remote)
    remote.sftp=SimpleNamespace(lstat=lambda path:SimpleNamespace(st_mode=0o120700,st_uid=1000))
    with pytest.raises(RuntimeError,match='real directory'):remote.prepare_catalog_directory()
    remote.sftp=SimpleNamespace(lstat=lambda path:SimpleNamespace(st_mode=0o40700,st_uid=1000),listdir=lambda path:['providers.yaml'])
    with pytest.raises(RuntimeError,match='ownership migration'):remote.prepare_catalog_directory()
