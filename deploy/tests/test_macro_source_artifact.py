from pathlib import Path
import sys
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import build_macro_change_release as builder


@pytest.mark.parametrize('changed,allowed',[
    ('app/projects/aegis/tools/verify_us_dxy_runtime.py\n',True),
    ('app/projects/aegis/tests/test_new.py\n',True),
    ('app/projects/aegis/CHANGELOG\n',True),
    ('app/projects/aegis/aegis/domain/macro_release.py\n',False),
    ('app/projects/aegis/config/config.yaml\n',False),
    ('app/projects/aegis/requirements.txt\n',False),
])
def test_reuse_accepts_test_only_edits_but_rejects_every_runtime_config_or_dependency_change(monkeypatch,changed,allowed):
    monkeypatch.setattr(builder,'REUSED_COMPONENTS',{'aegis':'accepted'})
    monkeypatch.setattr(builder.subprocess,'check_output',lambda *a,**k:changed)
    if allowed:builder.verify_reused_components('new')
    else:
        with pytest.raises(ValueError):builder.verify_reused_components('new')


def test_reused_frontend_requires_whole_project_unchanged(monkeypatch):
    monkeypatch.setattr(builder,'REUSED_COMPONENTS',{'cthulhu':'accepted'})
    monkeypatch.setattr(builder.subprocess,'check_output',lambda *a,**k:'app/projects/cthulhu/src/page.html\n')
    with pytest.raises(ValueError):builder.verify_reused_components('new')
