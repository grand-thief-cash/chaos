from pathlib import Path
from copy import deepcopy
import hashlib
import sys
import pytest
import yaml

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from deploy_macro_change_production import employment_task_config,environment_file,verified_reusable_components,VERSIONS,BASE_IMAGES


def test_independent_frontend_baseline_preserves_every_backend_identity():
    from deploy_macro_change_production import frontend_baseline
    original={'commit':'b'*40,'versions':{'cthulhu':'0.50.0','aegis':'0.13.0'},
              'component_revisions':{'cthulhu':'o'*40,'aegis':'a'*40},'frontend_sha256':'0'*64,
              'directory':'accepted-full-backend-artifact'}
    saved=deepcopy(original)
    assert frontend_baseline(original)==saved
    original['frontend_override']={'kind':'frontend_only','passed':True,'base_artifact_commit':'b'*40,
        'backend_runtime_changed':False,'commit':'c'*40,'version':'0.50.1','frontend_sha256':'f'*64,
        'versions':{'aegis':'untrusted-extra-field'}}
    patched=frontend_baseline(original)
    assert patched['versions']=={'cthulhu':'0.50.1','aegis':'0.13.0'}
    assert patched['component_revisions']=={'cthulhu':'c'*40,'aegis':'a'*40}
    assert patched['frontend_sha256']=='f'*64
    assert patched['directory']==saved['directory'] and original['versions']==saved['versions']


@pytest.mark.parametrize('field,value',[('passed',False),('base_artifact_commit','different'),
    ('backend_runtime_changed',True),('kind','full_release'),('frontend_sha256','bad'),('commit','bad')])
def test_independent_frontend_baseline_rejects_unverified_or_wrong_base_patch(field,value):
    from deploy_macro_change_production import frontend_baseline
    patch={'kind':'frontend_only','passed':True,'base_artifact_commit':'b'*40,
           'backend_runtime_changed':False,'commit':'c'*40,'version':'0.50.1','frontend_sha256':'f'*64}
    patch[field]=value
    with pytest.raises(ValueError,match='Unverified independent frontend'):
        frontend_baseline({'commit':'b'*40,'frontend_override':patch})


@pytest.mark.parametrize('corrupt_lazy',[False,True])
def test_frontend_verification_checks_lazy_macro_route_bytes(tmp_path,monkeypatch,corrupt_lazy):
    import deploy_macro_change_production as module
    browser=tmp_path/'payload/browser';browser.mkdir(parents=True)
    html=b'<script src="main.js"></script>'
    (browser/'main.js').write_bytes(b'main');(browser/'macro-lazy.js').write_bytes(b'macro')
    class Response:
        def __init__(self,content):self.content=content;self.text=content.decode()
        def raise_for_status(self):pass
    def get(url,**kwargs):
        content=html if url.endswith('/') else (browser/url.rsplit('/',1)[-1]).read_bytes()
        if corrupt_lazy and url.endswith('macro-lazy.js'):content=b'old macro'
        return Response(content)
    monkeypatch.setattr(module.requests,'get',get)
    manifest={'directory':str(tmp_path),'frontend_sha256':hashlib.sha256(html).hexdigest()}
    if corrupt_lazy:
        with pytest.raises(ValueError,match='macro-lazy'):module.frontend_assets(None,manifest)
    else:assert set(module.frontend_assets(None,manifest))=={'main.js','macro-lazy.js'}


def test_append_employment_without_rewriting_original_task_text_or_values():
    original='# preserve comments\ntasks: # existing namespace\n  ORIGINAL:\n    variants: []\nother: retained\n'
    updated,changed=employment_task_config(original)
    assert changed and updated.startswith('# preserve comments\ntasks: # existing namespace\n')
    assert '  ORIGINAL:\n    variants: []\nother: retained\n' in updated
    assert yaml.safe_load(updated)['tasks']['ORIGINAL']=={'variants':[]}
    assert yaml.safe_load(updated)['other']=='retained'
    assert employment_task_config(updated)==(updated,False)


def test_different_existing_employment_configuration_is_not_overwritten():
    with pytest.raises(ValueError):employment_task_config('tasks:\n  EMPLOYMENT_RELEASE_REFRESH: {different: value}\n')


def test_environment_preserves_literal_values_and_rejects_multiline_records():
    assert environment_file({'A':'literal=value','B':' spaces kept '})=='A=literal=value\nB= spaces kept \n'
    with pytest.raises(ValueError):environment_file({'A':'value\nB=injected'})


@pytest.mark.parametrize('mutation',['none','revision','bytes','unknown_image','stopped'])
def test_partial_rollout_reuses_only_running_exact_target_revision_and_bytes(tmp_path,mutation):
    payload=tmp_path/'payload';payload.mkdir()
    files=['phoenixa','migrations/postgresql/security/0026_cfi_dollar_source.sql',
           'aegis/__init__.py','aegis/api/us_risk_routes.py','aegis/domain/macro_release.py','aegis/domain/inflation_pace.py','aegis/domain/event_candidates.py','aegis/application/us_risk_overview.py']
    for path in files:
        target=payload/path;target.parent.mkdir(parents=True,exist_ok=True);target.write_text('verified '+path)
    baseline={n:{'State':{'Running':True},'Config':{'Image':BASE_IMAGES[n],
              'Labels':{'org.opencontainers.image.revision':'tested'}}} for n in ('phoenixa','artemis','aegis')}
    baseline['phoenixa']['Config']['Image']='phoenixa:v'+VERSIONS['phoenixa']
    baseline['aegis']['Config']['Image']='aegis:v'+VERSIONS['aegis']
    manifest={'directory':str(tmp_path),'component_revisions':{n:'tested' for n in baseline}}
    if mutation=='revision':baseline['phoenixa']['Config']['Labels']['org.opencontainers.image.revision']='different'
    if mutation=='unknown_image':baseline['artemis']['Config']['Image']='unreviewed'
    if mutation=='stopped':baseline['phoenixa']['State']['Running']=False
    class Remote:
        def run(self,args):
            assert args[:2]==['docker','exec'] and args[3]=='sha256sum'
            return ('changed' if mutation=='bytes' else hashlib.sha256((payload/args[4].removeprefix('/app/')).read_bytes()).hexdigest())+'  file'
    if mutation=='none':
        assert verified_reusable_components(Remote(),baseline,manifest)=={'phoenixa','aegis'}
    else:
        with pytest.raises(ValueError):verified_reusable_components(Remote(),baseline,manifest)
