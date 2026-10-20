"""Release guards: historical active jobs and production-only config changes."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace


spec = importlib.util.spec_from_file_location('leto_release', Path(__file__).parents[1] / 'scripts/release_leto_production.py')
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)


def test_drain_waits_for_artemis_beyond_first_page_and_retains_other_tasks(monkeypatch):
    events = []
    replies = iter([
        {'items': [{'target_service': 'phoenixa', 'end_time': None}], 'total': 2},
        {'items': [{'target_service': 'artemis', 'end_time': None}], 'total': 2},
        {'items': [{'target_service': 'phoenixa', 'end_time': None}], 'total': 1},
    ])
    def call(host, port, method, path, params):
        assert params['from'] == '2000-01-01T00:00:00Z'
        assert 'RUNNING' in params['status']
        events.append(params['offset'])
        return next(replies)
    scheduler = SimpleNamespace(call=call, task_status=lambda host, identity, enabled: events.append((identity, enabled)))
    monkeypatch.setattr(release.time, 'sleep', lambda seconds: events.append('wait'))
    paused = []
    release.pause_work(scheduler, [
        {'id': 1, 'target_service': 'artemis', 'status': 'ENABLED'},
        {'id': 2, 'target_service': 'artemis', 'status': 'DISABLED'},
        {'id': 3, 'target_service': 'phoenixa', 'status': 'ENABLED'},
    ], paused)
    assert paused == [1]
    assert events == [(1, False), 0, 1, 'wait', 0]


def test_ai_review_cutover_preserves_collectors_connections_and_input():
    original = {'ai_review': {'enabled': True, 'model': 'existing-model'},
                'redis': {'host': 'original'}, 'data_options': {'jobs': [1, 2]}}
    result = release.runtime_ai_config(original)
    assert result['redis'] == original['redis']
    assert result['data_options'] == original['data_options']
    assert result['ai_review']['model'] == 'existing-model'
    assert original['ai_review'] == {'enabled': True, 'model': 'existing-model'}


def test_drain_supports_run_api_without_total_count():
    scheduler = SimpleNamespace(call=lambda *args, **kwargs: {'items': [], 'limit': 500, 'offset': 0})
    release.pause_work(scheduler, [], [])


def test_wheel_recovery_detects_modified_installed_bytes(tmp_path, monkeypatch):
    import hashlib
    import base64
    import pytest
    original = b'original installed bytes'
    (tmp_path / 'package.py').write_bytes(b'modified after installation')
    class File(str):
        hash = SimpleNamespace(mode='sha256', value=base64.urlsafe_b64encode(hashlib.sha256(original).digest()).rstrip(b'=').decode())
    dist = SimpleNamespace(files=[File('package.py')], locate_file=lambda value: tmp_path / value)
    monkeypatch.setattr(release.metadata, 'distribution', lambda name: dist)
    with pytest.raises(ValueError, match='modified package bytes'):
        release.installed_wheel('package', tmp_path)


def test_database_rule_program_is_valid_python_and_does_not_change_other_accounts(monkeypatch):
    import shlex
    import io
    import json
    programs = []
    class Output(io.BytesIO):
        channel = SimpleNamespace(recv_exit_status=lambda: 0)
    class Input(io.StringIO):
        channel = SimpleNamespace(shutdown_write=lambda: None)
    def execute(command):
        program = shlex.split(command)[-1]
        compile(program, '<remote-hba>', 'exec')
        programs.append(program)
        return Input(), Output(b'SSL_RULE_READY'), Output()
    fake = SimpleNamespace(read=lambda path: json.dumps({'leto_prod': 'synthetic', 'leto_prod_migrator': 'synthetic2'}),
                           ssh=SimpleNamespace(exec_command=execute), close=lambda: None)
    monkeypatch.setattr(release, 'Remote', lambda host, password: fake)
    result = release.db_production_access('synthetic-password', 'test-stamp')
    assert result['app'].endswith('/leto?sslmode=require')
    assert 'hostssl leto leto_prod,leto_prod_migrator 192.168.31.72/32 scram-sha-256' in programs[0]
    assert 'CREATE ROLE' not in programs[0]


def test_root_nginx_write_keeps_password_out_of_command_and_preserves_owner(monkeypatch):
    import io
    import shlex
    calls = []
    class Input(io.StringIO):
        channel = SimpleNamespace(shutdown_write=lambda: None)
    class Output(io.BytesIO):
        channel = SimpleNamespace(recv_exit_status=lambda: 0)
    stdin = Input()
    remote = release.Remote.__new__(release.Remote)
    remote.password = 'synthetic-sudo-password'
    remote.sftp = SimpleNamespace(stat=lambda path: SimpleNamespace(st_uid=0, st_gid=0),
                                  remove=lambda path: calls.append(('remove', path)))
    remote.ssh = SimpleNamespace(exec_command=lambda cmd, timeout: (calls.append(('command', cmd)) or (stdin, Output(), Output())))
    monkeypatch.setattr(remote, 'write', lambda path, text: calls.append(('staging', path)))
    remote.write_nginx('synthetic nginx config', 0o644)
    args = shlex.split(next(value for kind, value in calls if kind == 'command'))
    assert args[-1] == release.NGINX and args[args.index('-o') + 1] == '0'
    assert remote.password not in ' '.join(args)
    assert stdin.getvalue() == remote.password + '\n'
    assert any(kind == 'remove' for kind, _ in calls)
