import json
from pathlib import Path

import pytest

from aegis.application.us_reading import reading, snapshot
from aegis.application.us_trial import save, revision


def test_latest_capture_not_lexical_or_mtime(tmp_path):
    folder=tmp_path/"2024-02-09"
    with pytest.raises(FileNotFoundError):
        snapshot(folder,"revision")
    for version in ("one","two"):
        r=dict(session=folder.name,edition="latest",rules=version)
        save(folder/(revision(r)+".json"),r)
    assert snapshot(folder,"revision")["report"]["rules"]=="two"
    path=folder/(revision(r)+".json")
    record=json.loads(path.read_text())
    record["report"]["rules"]="other"
    path.write_text(json.dumps(record))
    with pytest.raises(ValueError):
        snapshot(folder,"revision")


def test_independent_of_agent(tmp_path):
    assert reading(tmp_path,dict(report=dict(edition="preliminary"))) is None
    assert reading(tmp_path,dict(report=dict(edition="archive"),sha256="a"*64))==dict(status="MISSING")


@pytest.mark.parametrize("tamper",["references","tags","prompt","snapshot",None])
def test_recheck_agent_against_source(tmp_path,monkeypatch,tamper):
    path=Path(__file__).resolve().parents[2]/"hermes_research"
    if not path.is_dir():
        pytest.skip("Requires sibling service")
    monkeypatch.syspath_prepend(str(path))
    from hermes_research.us_deep import research
    from hermes_research.us_follow import path_for,write
    r=dict(mode="RESEARCH_ONLY", rules="test",session="2024-02-09",basis=None,edition="archive",history=[],
           close=None,price=dict(count=0,trends=[]),cutoff="2024-02-10T01:30:00Z",errors={},daily_current=False,
           context=dict(hy={},etf={},policy=dict(action="CUT",status="AVAILABLE",lower_observation_id="L",
               upper_observation_id="U",available_at="2024-02-01T17:00:00Z",announced_at="2024-02-01T17:00:00Z")))
    folder=tmp_path/r["session"]
    save(folder/"archive.json",r)
    entry=snapshot(folder,"archive")
    note=research(entry,ask=None)
    if tamper=="references":
        note["references"]["F"]="wrong"
    if tamper=="tags":
        note["cards"][0]["tags"]=[]
    if tamper=="prompt":
        note["audit"]["prompt"]="wrong"
    if tamper=="snapshot":
        note["snapshot"]="wrong"
    write(path_for(tmp_path/"agent",entry),note)
    result=reading(tmp_path,entry)
    if tamper:
        assert result==dict(status="INVALID")
    else:
        assert result["status"]=="TEMPLATE" and result["questions"][0]["topic"]=="POLICY"
    assert snapshot(folder,"archive")==entry
