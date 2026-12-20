import json

import pytest

from hermes_research.storage import FileStore
from hermes_research.us_report import archive


def sample():
    close = {"session": "2026-12-17", "available_at": "2026-12-18T19:00Z", "value": 123}
    return {"session": "2026-12-18", "mode": "RESEARCH_ONLY", "errors": {}, "edition": "archive",
            "cutoff": "2026-12-19T01:30Z", "history": [close], "close": close, "daily_current": False,
            "basis": close["session"], "price": {"count": 1}, "rules": "R4.2.0-rc1", "quote": None, "vix": None}


def test_preserves_versions_and_reads_back(tmp_path):
    store = FileStore(tmp_path)
    original = sample()
    first = archive(store, original)
    assert first == archive(store, dict(reversed(original.items())))
    revision = sample()
    revision["close"]["value"] = 456
    assert first["key"] != archive(store, revision)["key"]
    assert json.loads(store.get_bytes(first["key"])) == original
    assert len(list(tmp_path.rglob("*.json"))) == 2


@pytest.mark.parametrize("bad", [{"errors": {"spx": "UNAVAILABLE"}}, {"edition": "../other"},
                                  {"rules": ".."}, {"daily_current": True}, {"cutoff": "2026-12-18T18:00Z"}])
def test_rejects_invalid_evidence_before_writing(tmp_path, bad):
    with pytest.raises(ValueError):
        archive(FileStore(tmp_path), dict(sample(), **bad))
    assert not list(tmp_path.rglob("*"))


def test_verifies_readback(tmp_path, monkeypatch):
    store = FileStore(tmp_path)
    monkeypatch.setattr(store, "get_bytes", lambda key: b"")
    with pytest.raises(IOError):
        archive(store, sample())
