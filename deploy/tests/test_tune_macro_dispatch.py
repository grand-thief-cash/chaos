from pathlib import Path
import os,hashlib
import sys
import pytest
import yaml

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from tune_macro_dispatch import prepare_config,snapshot_executable,proc_snapshot


def test_change_preserves_comments_credentials_and_every_other_setting():
    text='app: keep\nbiz_config:\n  scheduler:\n    poll_interval: 60s # supported setting\n  executor:\n    worker_pool_size: 1\nprivate:\n  password: placeholder\n'
    changed=prepare_config(text)
    before=yaml.safe_load(text);after=yaml.safe_load(changed)
    before['biz_config']['scheduler']['poll_interval']='1s'
    assert after==before and changed==text.replace('poll_interval: 60s','poll_interval: 1s')


@pytest.mark.parametrize('value',['1s','5s','0s'])
def test_unreviewed_current_configuration_is_not_overwritten(value):
    with pytest.raises(ValueError):
        prepare_config('biz_config:\n  scheduler:\n    poll_interval: '+value+'\n')


def test_multiple_poll_fields_are_not_globally_replaced():
    text='biz_config:\n  scheduler:\n    poll_interval: 60s\nother:\n  poll_interval: 60s\n'
    with pytest.raises(ValueError):prepare_config(text)


def test_backup_uses_running_executable_when_launch_path_has_disappeared(tmp_path):
    process=proc_snapshot(os.getpid())
    process['args']=['/previous/build/removed-executable','--config','preserved.yaml']
    args,digest=snapshot_executable(process,tmp_path)
    assert args==[str(tmp_path/'cronjob'),'--config','preserved.yaml']
    assert digest==hashlib.sha256(Path('/proc/self/exe').read_bytes()).hexdigest()
    assert (tmp_path/'cronjob').stat().st_mode & 0o777==0o700
