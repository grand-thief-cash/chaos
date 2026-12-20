from datetime import datetime,timezone
from copy import deepcopy

from aegis.application.us_filing_study import research, attach, read, location


def source():
    when = "2025-01-01T12:00:00Z"
    item = dict(digest="b"*64,status="REVIEW_REQUIRED",symbol="A",accepted=when,retrieved=when,
                accession="0000000001-25-000001", extractor="sec-leads-v1",
                source="https://www.sec.gov/Archives/edgar/data/1/000000000125000001/doc.htm",
                leads=[dict(topic="ORDERS",cue="NEGATED",locator="block 2, sentence 1",evidence="a"*64)])
    return dict(checked=when,items=[item])


def test_only_opaque_signals_and_never_promote_to_fact(tmp_path):
    record = source()
    def model(items):
        assert items == [dict(topic="ORDERS",cue="NEGATED")]
        return dict(status="MATCHED",model="Qwen",elapsed_ms=31,pairs=[
            dict(ref="E1",main="SUPPLY",rival="TIMING")])
    research(tmp_path,record,model)
    research(tmp_path,record,lambda _:1/0)
    correction = deepcopy(record)
    correction["items"][0]["digest"] = "c"*64
    attach(tmp_path,correction,datetime.now(timezone.utc))
    assert "research" not in correction["items"][0]
    attach(tmp_path,record,datetime.now(timezone.utc))
    card=record["items"][0]["research"]
    assert not card["reviewed"] and card["status"]=="MATCHED" and card["cue"]=="NEGATED"


def test_rejects_arbitrary_pair_and_late_items(tmp_path):
    record=source()
    item=record["items"][0]
    research(tmp_path,record,lambda _:dict(status="MATCHED",pairs=[dict(ref="E1",main="IGNORE",rival="TIMING")]))
    assert read(location(tmp_path,item))["report"]["status"]=="CONFLICT"
    attach(tmp_path,record,datetime(2020,1,1,tzinfo=timezone.utc))
    assert "research" not in item


def test_model_off_and_invalid_source(tmp_path):
    record=source()
    item=record["items"][0]
    research(tmp_path,record,None)
    assert read(location(tmp_path,item))["report"]["status"]=="OFF"
    item["source"]="https://example.org/doc.htm"
    attach(tmp_path,record,datetime.now(timezone.utc))
    assert "research" not in item
