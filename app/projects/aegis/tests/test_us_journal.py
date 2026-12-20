import json
from datetime import date, timedelta

import pytest
from aegis.application import us_journal as j
from aegis.application.us_trial import save


def samples(n):
    return [dict(session=(date(2026, 1, 1)+timedelta(days=i)).isoformat(),
                 close=100+i, status="OK", rules="r1", snapshot="id", direction="UP",
                 signals=[]) for i in range(n)]


def test_a15_pending_and_breach_after_equality():
    rows = samples(20)
    rows[0]["signals"].append(dict(kind="T4", layer="CYCLE", anchor=101))
    windows = j.summarize(rows)["events"][0]["windows"]
    assert windows["20"] == dict(status="PENDING", remaining=1)
    assert windows["5"]["breach"] == rows[2]["session"]
    assert windows["5"]["return_pct"] == pytest.approx(5)
    rows[2].update(close=None, status="STALE")
    assert j.summarize(rows)["events"][0]["windows"]["5"]["status"] == "INSUFFICIENT"


def test_transition_counts_but_is_not_a_direction():
    rows = samples(9)
    rows[1]["direction"] = rows[3]["direction"] = "TRANSITION"
    rows[2]["direction"] = "DOWN"
    month = j.summarize(rows)["monthly"][0]
    assert (month["changes"], month["mature"], month["reversed"]) == (2, 1, 1)
    rows[3]["rules"] = "other"
    assert j.summarize(rows)["monthly"][-1]["mature"] == 0


def test_d26_no_late_backfill_or_revision_as_original(tmp_path):
    day = date(2026, 11, 27)
    due = j.cutoffs(day)["archive"]
    folder = tmp_path / "reports" / day.isoformat()
    save(folder / "archive.json", dict(session=day.isoformat(), edition="archive"))
    path = folder / "archive.json"
    record = json.loads(path.read_text())
    record["captured"] = (due+timedelta(days=1)).isoformat()
    path.write_text(json.dumps(record))
    assert j.sample(tmp_path, day, due+timedelta(days=2))["status"] == "LATE"
    assert j.sample(tmp_path, date(2026, 11, 30), due)["status"] == "MISSING"


@pytest.mark.asyncio
async def test_journal_http(monkeypatch):
    from fastapi import FastAPI
    import httpx
    from types import SimpleNamespace
    from aegis.api.us_risk_routes import install_us_risk_routes
    app = FastAPI()
    install_us_risk_routes(app, SimpleNamespace(macro_phoenixa_url="http://unused",
                           us_daily_interval_seconds=300, us_events_interval_seconds=300))
    monkeypatch.setattr(j, "home", lambda: None)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://app") as client:
        assert (await client.get("/api/v1/research/us/evaluations")).json() == {"enabled": False}
