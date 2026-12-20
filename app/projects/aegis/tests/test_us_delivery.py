import pytest
from aegis.application.us_delivery import sync
from aegis.application.us_trial import save, read


def test_separate_receipts_skip_and_retry(tmp_path):
    cfg=tmp_path/"cfg"
    cfg.write_text("{}")
    cfg.chmod(0o600)
    path=tmp_path/"reports/2026-12-18/archive.json"
    save(path,dict(session="2026-12-18",edition="archive",rules="r1"))
    original=path.read_bytes()
    def send(_,entry):
        return dict(snapshot=entry["sha256"],verified=True,sha256="f"*64,
                    key="agent_research/us-market/2026-12-18/archive/r1/daily-v1/"+"e"*64+".json")
    assert sync(tmp_path,None)["uploaded"]==0
    assert sync(tmp_path,cfg,lambda *_:{})["failed"]==1
    assert sync(tmp_path,cfg,send)["uploaded"]==1
    assert sync(tmp_path,cfg,lambda *_: pytest.fail())["skipped"]==1
    assert path.read_bytes()==original
    note=read(next((tmp_path/"deliveries").glob("*/*.json")))
    assert note["report"]["snapshot"]==read(path)["sha256"]
    assert "access_key" not in str(note)
    cfg.chmod(0o644)
    with pytest.raises(ValueError):
        sync(tmp_path,cfg,send)
