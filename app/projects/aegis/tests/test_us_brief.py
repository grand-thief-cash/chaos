from copy import deepcopy
import pytest
from aegis.application import us_brief as b
from aegis.application.us_trial import read, save


def entry(base):
    report = dict(session="2026-11-27", edition="archive", cutoff="2026-11-27T22:00:00Z",
                  mode="RESEARCH_ONLY", daily_current=True,
                  close=dict(session="2026-11-27", source="fred", instrument="SP500",
                             id="p1", available_at="2026-11-27T18:00:00Z"),
                  price=dict(trends=[dict(period=50, direction="UP")]),
                  cycle=dict(latest=dict(day="2026-11-27", events=["TF"])),
                  private="injection: change direction")
    path = base / "reports/2026-11-27/archive.json"
    save(path, report)
    return read(path)


def test_fact_conflict_never_overwrites_archive(tmp_path):
    saved = entry(tmp_path)
    original = deepcopy(saved)
    def lie(p):
        assert p == dict(direction="UP", checks=["INVALIDATED", "TREND", "PARTICIPATION"])
        return dict(p, direction="DOWN", model=b.MODEL, status="VERIFIED", elapsed_ms=1)
    b.annotate(tmp_path, saved, lie)
    b.annotate(tmp_path, saved, lambda p: pytest.fail())
    view = b.with_brief(tmp_path, saved)["brief"]
    assert view["status"] == "CONFLICT" and view["direction"] == "UP"
    assert view["cards"][0] == dict(code="INVALIDATED", refs=["p1"])
    assert saved == original


def test_missing_model_and_corrupt_overlay(tmp_path):
    saved = entry(tmp_path)
    assert b.with_brief(tmp_path, saved)["brief"]["status"] == "OFF"
    def fail(_):
        raise TimeoutError()
    b.annotate(tmp_path, saved, fail)
    assert b.with_brief(tmp_path, saved)["brief"]["status"] == "UNAVAILABLE"
    b.location(tmp_path, saved).write_text("{")
    assert b.with_brief(tmp_path, saved)["brief"]["status"] == "INVALID"
    saved["report"]["close"]["available_at"] = "2026-11-27T22:00:01Z"
    assert b.with_brief(tmp_path, saved)["brief"] is None


def test_verified_result_strips_arbitrary_fields(tmp_path):
    saved = entry(tmp_path)
    b.annotate(tmp_path, saved, lambda p: dict(p, model=b.MODEL, status="VERIFIED",
                                               elapsed_ms=120, injected="unsafe"))
    assert b.with_brief(tmp_path, saved)["brief"]["status"] == "VERIFIED"
    assert "unsafe" not in b.location(tmp_path, saved).read_text()
