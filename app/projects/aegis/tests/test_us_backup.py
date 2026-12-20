import json
import pytest

from aegis.application.us_backup import backup, recover
from aegis.application.us_trial import save, digest, read, readiness


def fixture(base):
    report = dict(session="2022-07-21", mode="RESEARCH_ONLY", edition="archive",
                  cutoff="2022-07-21T20:30:00-04:00", rules="r1")
    path = base / "reports/2022-07-21/archive.json"
    save(path, report)
    save(path.with_name("preliminary.json"), dict(report, edition="preliminary"))
    return path, digest(report)


def test_recover_approved_only_and_never_overwrite(tmp_path):
    path, tag = fixture(tmp_path)
    target = tmp_path/"out"
    bundle = tmp_path/"backup"
    with pytest.raises(ValueError):
        backup(tmp_path, bundle, [])
    expected = backup(tmp_path, bundle, [tag])
    assert bundle.stat().st_mode & 0o077 == 0
    with pytest.raises(FileExistsError):
        backup(tmp_path, bundle, [tag])
    assert recover(bundle, target, expected) == 1
    assert read(target/path.relative_to(tmp_path)) == read(path)
    assert len(list(target.rglob("*.json"))) == 1
    with pytest.raises(FileExistsError):
        recover(bundle, target, expected)


def test_tamper_and_path_validation(tmp_path):
    path, tag = fixture(tmp_path)
    bundle = tmp_path/"backup"
    expected = backup(tmp_path, bundle, [tag])
    payload = json.loads(bundle.read_text())
    record = payload["records"][0]
    record["report"]["session"] = "../escape"
    record["sha256"] = digest(record["report"])
    bundle.write_text(json.dumps(payload))
    for checksum in [expected, digest(payload)]:
        with pytest.raises(ValueError):
            recover(bundle, tmp_path/"out", checksum)
        assert not (tmp_path/"out").exists()


def test_trial_thresholds_exclude_late_and_pending():
    rows = [dict(archive=dict(status="SAVED", on_minute=i>0, same_day=i>0,
                               price=True, etf=True, core=i>1), revisions=0) for i in range(20)]
    assert readiness(rows[:-1])["quantitative"] == "COLLECTING"
    result = readiness([dict(archive=dict(status="PENDING"))]+rows)
    assert result["on_minute"] == 19 and result["core"] == 18
    assert result["quantitative"] == "THRESHOLDS_MET"
    assert result["release"] == "RESEARCH_ONLY" and result["announcements"] is None
    rows[2]["archive"]["on_minute"] = False
    assert readiness(rows)["quantitative"] == "BELOW_TARGET"
