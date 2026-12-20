from datetime import datetime, timezone
import json

import pytest

from aegis.application import us_trial as t

AT = datetime(2026, 11, 27, 18, 30, tzinfo=timezone.utc)


def test_early_close_and_disabled(monkeypatch):
    monkeypatch.delenv("AEGIS_US_LOCAL_TRIAL", raising=False)
    assert t.trial(AT) == {"enabled": False}
    assert t.cutoffs(AT.date())["preliminary"] == AT


@pytest.mark.asyncio
async def test_separate_initial_archive_and_revision(monkeypatch, tmp_path):
    monkeypatch.setattr(t, "home", lambda: tmp_path)
    late = False

    async def fake(service, day, edition, at):
        return dict(session=day.isoformat(), edition=edition, current=late and edition == "latest",
                    cutoff=at.isoformat(), context={"etf": {}}, daily_current=False)

    monkeypatch.setattr(t, "price_report", fake)
    await t.capture(None, AT)
    folder = tmp_path / "reports" / "2026-11-27"
    initial = folder / "preliminary.json"
    archive = folder / "archive.json"
    original = initial.read_bytes()
    assert not archive.exists()
    assert t.trial(AT)["sessions"][0]["archive"]["status"] == "PENDING"
    late = True
    await t.capture(None, AT.replace(day=28, hour=2))
    await t.capture(None, AT.replace(day=28, hour=3))
    assert len(list(folder.glob("revision-*.json"))) == 1
    assert not t.read(archive)["report"]["current"]
    assert initial.read_bytes() == original
    tampered = json.loads(original)
    tampered["report"]["current"] = True
    initial.write_text(json.dumps(tampered))
    with pytest.raises(ValueError):
        t.read(initial)


def test_core_requires_true_total_returns():
    rows = [dict(symbol=s, status="VERIFIED_ACTIONS", daily_pct=0, rs20=0) for s in t.ETF_POOL]
    report = dict(context=dict(etf=dict(status="AVAILABLE", rows=rows, sec50=0)), daily_current=True,
                  price=dict(trends=[dict(period=50, direction="TRANSITION")]))
    assert t.core(report)
    rows[-1]["daily_pct"] = None
    assert not t.core(report)

@pytest.mark.parametrize("close,split,cash", [(50, 2, 0), (99, 1, 1)])
def test_daily_return_after_corporate_actions(close, split, cash):
    from decimal import Decimal
    from aegis.application.us_structure import structure
    from aegis.domain.us_cash_calendar import previous_cash_session
    day = AT.date()
    inputs = {("SPY", day): (Decimal(close), Decimal(split), Decimal(cash), None),
              ("SPY", previous_cash_session(day)): (Decimal(100), Decimal(1), Decimal(0), None)}
    result = structure(inputs, "v", "fixture", "test")
    assert next(r for r in result["rows"] if r["symbol"] == "SPY")["daily_pct"] == 0


def test_existing_timer_wakes_for_early_close_and_archive(monkeypatch, tmp_path):
    from datetime import timedelta
    monkeypatch.setattr(t, "home", lambda: tmp_path)
    wake = AT+timedelta(hours=8)
    deadlines = t.report_deadlines(AT-timedelta(seconds=1), wake)
    assert deadlines == [AT, AT.replace(day=28, hour=1)]
    assert not t.report_deadlines(wake, wake+timedelta(days=2))
    assert not t.report_deadlines(AT, AT+timedelta(minutes=15))
    summer = datetime(2026, 7, 6, 20, 30, tzinfo=timezone.utc)
    assert t.report_deadlines(summer-timedelta(minutes=15), summer) == [summer]
    monkeypatch.setattr(t, "home", lambda: None)
    assert not t.report_deadlines(AT-timedelta(seconds=1), wake)


@pytest.mark.asyncio
async def test_extra_wake_never_runs_acquisition(monkeypatch):
    from datetime import timedelta
    from unittest.mock import AsyncMock
    from aegis.application import us_daily_worker as worker
    timer = worker.USDailyWorker("http://unused", interval=900)
    monkeypatch.setattr(t, "report_deadlines", lambda a, b: [b-timedelta(minutes=5)])
    pause = AsyncMock()
    monkeypatch.setattr(worker.asyncio, "sleep", pause)
    timer._report = AsyncMock()
    timer.tick = AsyncMock()
    await timer._wait_for_tick(datetime.now(timezone.utc))
    timer._report.assert_awaited_once()
    timer.tick.assert_not_awaited()
    assert pause.await_count == 2
