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


def test_filing_locates_the_exact_sentence_and_rejects_wrong_source():
    from aegis.application.us_reading import locate
    from aegis.application.us_trial import digest
    lead=dict(topic="ORDERS",evidence="d"*64,locator="block 6, sentence 2")
    item=dict(symbol="XYZ",digest="a"*64,status="REVIEW_REQUIRED",accession="0000000001-24-000001",
              source="https://www.sec.gov/Archives/edgar/data/1/000000000124000001/ex99.htm",
              accepted="2024-02-04T00:00Z",retrieved="2024-02-04T12:00Z",leads=[lead])
    source=dict(key="A",ref=digest([item["digest"],lead["evidence"]]))
    locate(source,dict(context={}),dict(items=[item]))
    assert source["source"]==item["source"] and source["locator"]==lead["locator"]
    assert source["available"]==item["retrieved"]
    for bad in (dict(item,source="https://example.com/"),dict(item,digest="b"*64)):
        with pytest.raises(ValueError):
            locate(source,dict(context={}),dict(items=[bad]))


def test_published_and_visible_are_distinct():
    from aegis.application.us_reading import locate
    fed=dict(announced_at="2024-02-01T18:00Z",available_at="2024-02-01T18:30Z",
             statement_url="https://www.federalreserve.gov.example.com/")
    source=dict(key="F")
    locate(source,dict(context=dict(policy=fed)),None)
    assert source["published"]!=source["available"] and "source" not in source


def test_select_exact_revision(tmp_path):
    folder = tmp_path/"reports"/"2024-02-09"
    for rule in ("old", "new"):
        report = dict(session=folder.name, edition="latest", rules=rule)
        save(folder / (revision(report)+".json"), report)
    menu = snapshot(folder, "revision")["revisions"]
    assert [v["rules"] for v in menu] == ["new", "old"]
    selected = snapshot(folder, "revision", menu[1]["sha256"])
    assert selected["report"]["rules"] == "old" and selected["revisions"] == menu
    for key in ("../archive", "f"*64):
        with pytest.raises(FileNotFoundError):
            snapshot(folder, "revision", key)
    with pytest.raises(FileNotFoundError):
        snapshot(folder, "archive", menu[1]["sha256"])
