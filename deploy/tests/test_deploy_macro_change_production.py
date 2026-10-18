from pathlib import Path
from copy import deepcopy
import hashlib
import sys
import pytest
import yaml

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from deploy_macro_change_production import employment_task_config,environment_file,verified_reusable_components,VERSIONS,BASE_IMAGES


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
    files=['phoenixa','migrations/postgresql/security/0025_macro_change_and_employment.sql',
           'aegis/__init__.py','aegis/api/us_risk_routes.py','aegis/domain/event_candidates.py','aegis/application/us_risk_overview.py']
    for path in files:
        target=payload/path;target.parent.mkdir(parents=True,exist_ok=True);target.write_text('verified '+path)
    baseline={n:{'State':{'Running':True},'Config':{'Image':BASE_IMAGES[n],
              'Labels':{'org.opencontainers.image.revision':'tested'}}} for n in ('phoenixa','artemis','aegis')}
    baseline['phoenixa']['Config']['Image']='phoenixa:v'+VERSIONS['phoenixa']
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
