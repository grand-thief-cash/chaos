import json
import pytest

from hermes_research.storage import FileStore
from hermes_research.us_delivery import deliver, digest, publish


def fixture():
    point = dict(session="2024-03-01", available_at="2024-03-01T21:02Z", value=123.11)
    r = dict(session="2024-03-01", edition="archive", cutoff="2024-03-02T01:30Z",
             rules="R4.2", mode="RESEARCH_ONLY", history=[point], close=point, errors={},
             daily_current=True, basis="2024-03-01", price=dict(count=1,trends=[dict(period=50,direction="UP")]),
             external="raw-material", context=dict(hy=dict(value=1234567)))
    return dict(report=r, sha256=digest(r), captured="2024-03-03T01:33Z")


def test_minimal_immutable_output(tmp_path, monkeypatch):
    store = FileStore(tmp_path)
    entry = fixture()
    saved = publish(store, entry)
    raw = store.get_bytes(saved["key"])
    assert b"123.11" not in raw and b"raw-material" not in raw and b"1234567" not in raw
    assert json.loads(raw)["backfilled"] is True
    monkeypatch.setattr(store, "put_bytes", lambda *args: pytest.fail("overwrite"))
    assert publish(store, entry) == saved
    (tmp_path / saved["key"]).write_bytes(b"bad")
    with pytest.raises(IOError):
        publish(store, entry)


def test_checksum_and_time_checked_before_delivery(tmp_path):
    entry = fixture()
    entry["report"]["close"]["available_at"]="2024-03-02T01:31Z"
    for check in [entry["sha256"],digest(entry["report"])]:
        with pytest.raises(ValueError):
            publish(FileStore(tmp_path), dict(entry,sha256=check))
    with pytest.raises(ValueError):
        deliver(dict(bucket="chaos-prod"),entry)
    assert not list(tmp_path.iterdir())
