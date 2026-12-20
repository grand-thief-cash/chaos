from datetime import date
from decimal import Decimal as D

import pytest

from aegis.domain.us_cycle import replay
from aegis.domain.us_cash_calendar import previous_cash_session


def series(prices, features=None):
    days = [date(2026, 12, 18)]
    for _ in prices[1:]:
        days.append(previous_cash_session(days[-1]))
    dates = [d.isoformat() for d in reversed(days)]
    data = {dates[i]: v for i, v in enumerate(features or [])}
    return replay(dates, [D(str(p)) for p in prices], data)


def kinds(result):
    return [event["kind"] for event in result["events"]]


def low(after, lag=0):
    base = [110]*100+[100]*12
    prices = base+[101, 100.5, 100.2]+after
    return series(prices, [dict(b50=25 if i < len(base)+2+lag else 38) for i in range(len(prices))])


def high(after, lag=0):
    base = [100]*110
    prices = base+[96, 97, 98]+after
    return series(prices, [dict(b50=75 if i < len(base)+2+lag else 53) for i in range(len(prices))])


@pytest.mark.parametrize("fn,side,hold", [(low, "B", 101), (high, "T", 99)])
def test_window_includes_four_not_five(fn, side, hold):
    ok = fn([hold]*4, 4)
    assert kinds(ok).count(side+"4") == 1
    assert ok["latest"]["turns"][side]["confirmed"] == ok["latest"]["day"]
    assert side+"4" not in kinds(fn([hold]*5, 5))
    assert "WINDOW_END" in kinds(fn([hold]*5, 5))
    assert "EXPIRED" in kinds(fn([hold]*20))


@pytest.mark.parametrize("fn,side,fail", [(low, "B", 99.99), (high, "T", 100.01)])
def test_hard_failure_precedes_any_upgrade(fn, side, fail):
    assert "TOUCH" in kinds(fn([100])) and side+"F" not in kinds(fn([100]))
    result = fn([100, fail])
    assert result["latest"]["turns"][side]["anchor"] == 100
    assert result["latest"]["turns"][side]["ended"] == side+"F"
    assert side+"5" not in kinds(result)


def test_block_and_release_with_repaired_breadth():
    assert high([100, 100])["latest"]["turns"]["T"]["blocked"]
    result = high([100, 100, 98, 97])
    assert "UNBLOCKED" in kinds(result)
    assert not result["latest"]["turns"]["T"]["blocked"]


def test_second_path_and_partial_health():
    prices = [110]*110+[100,104,101,105,106]
    result = series(prices, [{"b50": 25}]*(len(prices)-1)+[{"b50": 40}])
    winner = next(e for e in result["events"] if e["kind"] == "B4")
    assert winner["path"]["route"] == "RETEST" and winner["path"]["line"] == 104
    assert series([100]*60,[{"b50":65, "b200":60}]*60)["latest"]["health"] == dict(best=1,worst=2,missing=1)


def test_missing_and_breadth_lift_are_independent():
    r = low([])
    assert r["latest"]["evidence"]["plus"]
    assert high([])["latest"]["evidence"]["minus"]
    assert replay(["2026-12-15","2026-12-17"],[1,2])["status"] == "GAP"
    r = series([100]*100+[95,96,97])
    assert "T4" not in kinds(r)
    assert r["latest"]["turns"]["T"]["attempts"][0]["remaining"] == 4
    assert r["history"][-3]["alerts"] == ["L10","L20","DROP"]


def test_same_day_promotion_and_tags():
    prices = list(range(400, 280, -1))+[345+i for i in range(90)]
    result = series(prices, [dict(b50=25 if i < 120 else 66, b200=61, sec50=9) for i in range(len(prices))])
    assert "B4" in kinds(result) and "B5" in kinds(result)
    assert "B6" not in kinds(result)
    prices = list(range(100, 380))
    data = [dict(b50=82 if i < 270 else 70, b200=65, sec50=9, ew20=-3, earnings="NEGATIVE",
                 pe_percentile=95, vix=18) for i in range(len(prices))]
    latest = series(prices, data)["latest"]
    assert latest["turns"]["T"]["warnings"]["T3"]
    assert latest["health"]["best"] == 1
    assert set(latest["tags"]) >= {"R03","R13"}
    assert "R02" not in latest["tags"]
    assert latest["turns"]["B"] is None

def test_examples_are_offline_and_repeatable():
    from aegis.application.us_examples import example
    reb = example("rebound")
    assert reb == example("rebound")
    assert "B5" in kinds(reb) and reb["credit"] == "FROZEN"
    assert "TF" in kinds(example("failure"))
    assert "R03" in example("divergence")["latest"]["tags"]

@pytest.mark.parametrize("bottom", [True, False])
def test_expiry_day_promotes_before_timeout_and_can_reach_six(bottom):
    from aegis.domain.us_turns import Attempt, Round
    prefix = "B" if bottom else "T"
    target = "UP" if bottom else "DOWN"
    item = Round(bottom, 0, 90 if bottom else 110, 0, peak=4,
                 locked=0, before=True, winner=Attempt("DIRECT", 100, 0))
    days = list(map(str, range(21)))
    row = dict(close=101 if bottom else 99, medium=target, long=target,
               fifth_top=True, fifth_bottom=True, weak_bottom=False, weak_top=False,
               sixth_bottom=True, sixth_top=True)
    events = item.update([row]*21, days, False, False)
    assert [e["kind"] for e in events] == [prefix+"5", prefix+"6"]
    item = Round(bottom, 0, 90 if bottom else 110, 0, peak=4,
                 locked=0, before=False, winner=Attempt("DIRECT", 100, 0))
    assert item.update([row]*21, days, False, False)[0]["kind"] == "CONTINUED"
