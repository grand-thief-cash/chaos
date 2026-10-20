import json
import os
from copy import deepcopy

import pytest

from leto.catalog import ProviderCatalog
from leto.config import Config
from leto.store import RuntimeErrorCode


@pytest.fixture
def catalog(tmp_path,monkeypatch):
    monkeypatch.setenv('CATALOG_TEST_KEY','old-secret-value')
    config=Config.model_validate({'endpoints':{'model-a':{'provider':'test','base_url':'http://provider/v1','model':'actual-a',
        'extra_body':{'provider':{'require_parameters':True}},'credentials':[{'id':'slot-a','secret_env':'CATALOG_TEST_KEY'}]}},
        'callers':{'atlas':{'token_env':'TEST_TOKEN','models':['model-a'],'operation_prefixes':['atlas.']}}})
    return ProviderCatalog(config,tmp_path/'private'/'providers.yaml')


def payload(catalog):
    public=catalog.public()
    return {'providers':deepcopy(public['providers'])},public['revision']


def test_import_preserves_alias_permissions_options_and_never_returns_secrets(catalog):
    public=catalog.public();key=public['providers'][0]['keys'][0]
    assert key['configured'] and key['hint']=='••••alue'
    assert public['providers'][0]['models'][0]['key_ids'] is None
    assert 'old-secret-value' not in json.dumps(public)
    assert 'CATALOG_TEST_KEY' not in json.dumps(public)
    assert not catalog.path.exists()
    endpoint=catalog.config.endpoints['model-a']
    assert endpoint.extra_body=={'provider':{'require_parameters':True}}
    assert catalog.config.callers['atlas'].models==['model-a']


def test_multiple_keys_and_models_persist_privately_and_survive_restart(catalog):
    body,revision=payload(catalog);pool=body['providers'][0]
    pool['keys'].append({'id':'slot-b','secret':'new-secret-value'})
    pool['models'].append({'alias':'model-b','model':'actual-b','callers':['atlas'],'options':{}})
    result=catalog.save(body,revision)
    assert len(catalog.config.endpoints['model-a'].credentials)==2
    assert len(catalog.config.endpoints['model-b'].credentials)==2
    assert catalog.path.stat().st_mode & 0o077==0
    assert catalog.path.parent.stat().st_mode & 0o077==0
    assert 'new-secret-value' in catalog.path.read_text()
    assert 'new-secret-value' not in json.dumps(result)
    restarted=ProviderCatalog(catalog.base.model_copy(deep=True),catalog.path)
    assert restarted.config.endpoints['model-b'].credentials[1].secret_value.get_secret_value()=='new-secret-value'
    body,revision=payload(restarted)
    result=restarted.save(body,revision)
    assert restarted.config.endpoints['model-a'].credentials[1].secret_value.get_secret_value()=='new-secret-value'
    assert restarted.path.with_suffix('.previous.yaml').stat().st_mode & 0o077==0
    assert result['revision']==result['applied_revision']


def test_stale_revision_and_business_alias_removal_are_rejected(catalog):
    body,revision=payload(catalog);body['providers'][0]['provider']='updated-provider';catalog.save(deepcopy(body),revision)
    with pytest.raises(RuntimeErrorCode,match='CONFIG_CHANGED'):catalog.save(deepcopy(body),revision)
    body,current=payload(catalog);body['providers'][0]['models']=[]
    with pytest.raises(RuntimeErrorCode,match='MODEL_IN_USE'):catalog.save(body,current)
    assert 'model-a' in catalog.config.endpoints


def test_write_failure_does_not_activate_new_secrets(catalog,monkeypatch):
    body,revision=payload(catalog)
    body['providers'][0]['keys'][0]['secret']='replacement'
    def fail(*args):raise OSError('disk unavailable')
    monkeypatch.setattr(os,'replace',fail)
    with pytest.raises(OSError):catalog.save(body,revision)
    assert not catalog.path.exists()
    assert catalog.config.endpoints['model-a'].credentials[0].secret_value.get_secret_value()=='old-secret-value'


def test_key_scope_and_model_options_cannot_override_execution_fields(catalog):
    body,revision=payload(catalog);body['providers'][0]['models'][0]['options']['credentials']=[]
    with pytest.raises(RuntimeErrorCode,match='INVALID_MODEL_OPTIONS'):catalog.save(body,revision)
    body,revision=payload(catalog);body['providers'][0]['keys'][0]['secret_env']='LETO_DATABASE_URL'
    with pytest.raises(RuntimeErrorCode,match='INVALID_PROVIDER_CONFIG'):catalog.save(body,revision)


def test_duplicate_provider_secret_cannot_create_a_second_budget_identity(catalog):
    body,revision=payload(catalog)
    body['providers'][0]['keys'].append({'id':'another-slot','secret':'old-secret-value'})
    with pytest.raises(RuntimeErrorCode,match='DUPLICATE_PROVIDER_KEY'):catalog.save(body,revision)


def test_existing_file_and_active_config_survive_failed_replacement(catalog,monkeypatch):
    body,revision=payload(catalog);catalog.save(body,revision)
    before=catalog.path.read_bytes();body,revision=payload(catalog)
    body['providers'][0]['keys'][0]['secret']='replacement'
    original=catalog.atomic
    def fail_current(path,raw):
        if path==catalog.path:raise OSError('disk full')
        original(path,raw)
    monkeypatch.setattr(catalog,'atomic',fail_current)
    with pytest.raises(OSError):catalog.save(body,revision)
    assert catalog.path.read_bytes()==before
    assert catalog.config.endpoints['model-a'].credentials[0].secret_value.get_secret_value()=='old-secret-value'
