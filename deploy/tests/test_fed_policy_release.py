from copy import deepcopy
from pathlib import Path
import hashlib
import json
import sys

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import deploy_fed_policy_release as release
from deploy_macro_change_release import automatic_job


def test_policy_config_preserves_original_text_values_comments_and_is_idempotent():
    text = '# retained\ntasks: # root\n  OLD:\n    variants: []\nother: retained\n'
    updated, changed = release.policy_task_config(text)
    assert changed and updated.startswith('# retained\ntasks: # root\n')
    assert '  OLD:\n    variants: []\nother: retained\n' in updated
    expected = yaml.safe_load(text)
    expected['tasks']['FOMC_RELEASE_REFRESH'] = {'variants': [{'match': {}, 'config': {'scope': 'latest'}}]}
    assert yaml.safe_load(updated) == expected
    assert release.policy_task_config(updated) == (updated, False)


def test_policy_config_does_not_replace_different_existing_settings():
    with pytest.raises(ValueError, match='differs'):
        release.policy_task_config('tasks:\n  FOMC_RELEASE_REFRESH: {scope: other}\n')


def test_single_policy_collector_and_legacy_employment_window_selection():
    policy = {'task_id': 1, 'scope': 'latest'}
    assert automatic_job({'policy': policy}) is policy
    window = {'task_id': 2, 'scope': 'window'}
    assert automatic_job({'calendar': {'scope': 'calendar'}, 'window': window}) is window
    with pytest.raises(ValueError, match='Ambiguous'):
        automatic_job({'a': {'scope': 'latest'}, 'b': {'scope': 'calendar'}})


def test_policy_statuses_include_every_preexisting_task():
    before = [{'id': 1, 'name': 'old', 'status': 'ENABLED'}, {'id': 2, 'name': 'disabled', 'status': 'DISABLED'}]
    after = deepcopy(before) + [{'id': 3, 'name': release.JOB, 'status': 'ENABLED'}]
    assert all(value for key, value in release.statuses(before, after).items() if key != 'original_task_count_checked')
    after[1]['status'] = 'ENABLED'
    assert not release.statuses(before, after)['original_task_statuses_restored']


@pytest.mark.parametrize('status', ['SUCCESS', 'SKIPPED'])
def test_configure_restores_scheduler_plans_and_requires_actual_success(monkeypatch, status):
    original = release.scheduler.PLANS
    def configure(host, enable, verify):
        assert host == '192.168.31.142' and enable is False and verify is True
        assert release.scheduler.PLANS == [release.PLAN]
        return {release.JOB: {'status': status}}
    monkeypatch.setattr(release.scheduler, 'configure', configure)
    if status == 'SUCCESS':
        assert release.configure_policy('192.168.31.142')[release.JOB]['status'] == status
    else:
        with pytest.raises(ValueError):
            release.configure_policy('192.168.31.142')
    assert release.scheduler.PLANS is original


def test_release_versions_rebuild_all_changed_components():
    from build_fed_policy_release import VERSIONS, BASE_IMAGES
    assert VERSIONS == {'phoenixa': '1.53.0', 'artemis': '0.70.0', 'aegis': '0.14.0', 'cthulhu': '0.51.0'}
    assert BASE_IMAGES == {'phoenixa': 'phoenixa:v1.52.3', 'artemis': 'artemis:v0.69.0', 'aegis': 'aegis:v0.13.0'}
    assert all(release.RUNTIME_FILES[name] for name in BASE_IMAGES)


def test_sealed_frontend_identity_belongs_to_the_compiled_artifact(tmp_path, monkeypatch):
    import build_fed_policy_release as build
    directory = tmp_path / 'logs/artifact'
    browser = directory / 'payload/browser'
    browser.mkdir(parents=True)
    (browser / 'index.html').write_bytes(b'index')
    package = directory / 'payload.tar.gz'
    package.write_bytes(b'tested package')
    monkeypatch.setattr(build.pipeline.base, 'ROOT', tmp_path)
    manifest = {'passed': True, 'versions': build.VERSIONS, 'commit': 'b' * 40,
                'directory': str(directory), 'package': str(package),
                'package_sha256': hashlib.sha256(package.read_bytes()).hexdigest(),
                'frontend_sha256': hashlib.sha256(b'index').hexdigest()}
    sealed = build.seal_frontend_metadata(manifest)
    assert json.loads((browser / 'macro-frontend-release.json').read_text()) == {'version': '0.51.0', 'commit': 'b' * 40}
    assert sealed['frontend_sha256'] == manifest['frontend_sha256']
    assert sealed['package_sha256'] == hashlib.sha256(package.read_bytes()).hexdigest()
    assert json.loads((directory / 'release-manifest.json').read_text()) == sealed
