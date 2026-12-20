from hermes_research.storage import FileStore
from hermes_research.us_follow import sweep, read, load_note
from hermes_research.us_review_text import describe
from test_us_deep import source, model
import json


def seal(root):
    entry=source()
    archive=root/"reports"/entry["report"]["session"]/"archive.json"
    archive.parent.mkdir(parents=True)
    archive.write_text(json.dumps(entry))
    return entry


def test_restart_idempotence_and_two_objects(tmp_path):
    entry=seal(tmp_path)
    store=FileStore(tmp_path/"bucket")
    state=tmp_path/"state"
    assert sweep(store,tmp_path,state,{},model)=={"HERMES":1}
    note=load_note(state,entry)
    assert len(describe(note)["questions"])==2
    assert sweep(store,tmp_path,state,{},None)=={"SKIPPED":1}
    assert len(list(store.root.rglob("*.json")))==2
    saved=read(next((state/"verified").rglob("*.json")))
    assert saved["verified"] and store.get_bytes(saved["note"])


def test_no_receipt_until_both_read_back(tmp_path,monkeypatch):
    seal(tmp_path)
    store=FileStore(tmp_path/"bucket")
    state=tmp_path/"state"
    put=store.put_bytes
    def interrupt(key,*args):
        if "questions-v1" in key:
            raise IOError()
        put(key,*args)
    monkeypatch.setattr(store,"put_bytes",interrupt)
    assert sweep(store,tmp_path,state,{},model)=={"RETRY":1}
    assert not (state/"verified").exists()
    monkeypatch.setattr(store,"put_bytes",put)
    assert sweep(store,tmp_path,state,{},None)=={"HERMES":1}


def test_unavailable_model_keeps_report(tmp_path):
    def timeout(prompt):
        raise TimeoutError()
    entry=seal(tmp_path)
    store=FileStore(tmp_path/"bucket")
    state=tmp_path/"state"
    assert sweep(store,tmp_path,state,{},timeout)=={"UNAVAILABLE":1}
    assert not load_note(state,entry)["reviewed"]


def test_bad_archive_does_not_get_an_ack(tmp_path):
    seal(tmp_path)
    store=FileStore(tmp_path/"bucket")
    state=tmp_path/"state"
    next((tmp_path/"reports").rglob("*.json")).write_text("{}")
    assert sweep(store,tmp_path,state,{},None)=={"RETRY":1}
    assert not state.exists()
