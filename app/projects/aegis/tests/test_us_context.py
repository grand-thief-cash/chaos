from datetime import date, timedelta
from decimal import Decimal
import pytest

from aegis.domain.us_context import credit, volatility, scenarios, highlights
from aegis.domain.us_price import indicators


def observations(levels):
    from aegis.domain.us_cash_calendar import previous_cash_session
    day = date(2026, 11, 27)
    values = {}
    for level in reversed(levels):
        values[day] = Decimal(str(level))
        day = previous_cash_session(day)
    return values


def test_distinct_credit_clocks_and_separate_caution():
    values = [7.35]*20+[5.8]*4
    assert credit(observations(values))["state"] == "FROZEN"
    clear = credit(observations(values+[5.8]))
    assert clear["progress"] == 5 and clear["state"] == "CAUTION"
    assert credit(observations([4]*24))["state"] == "UNKNOWN"
    assert credit(observations([4]*25))["state"] == "NORMAL"
    assert credit(observations([4]*25+[5]))["state"] == "FROZEN"
    assert credit(observations([5]*25+[5.5]))["state"] == "FROZEN"


def test_frozen_support_does_not_change_in_flat_scenario():
    day = date(2026, 11, 27)
    dates = [str(i) for i in range(21)] + [day.isoformat()]
    values = [Decimal(100)]*21+[Decimal(96)]
    current = indicators(dates, values)
    flat = scenarios(dates, values, day, current)
    assert flat["session"] == "2026-11-30"
    assert flat["breakdown"]["day"] == 2 and current["breakdown"]["day"] == 1
    assert current["alerts"] == ["L10", "L20", "DROP"]
    assert highlights(current, [], {}, False) == ["SUPPORT"]
    assert "credit" not in flat and "vix" not in flat
    assert scenarios(dates, values, day+timedelta(days=3), current) is None


def test_volatility_never_implies_market_direction():
    assert volatility([30]) == dict(level="EXTREME", change5=None, from_peak_pct=None)
    assert volatility([20]+[25]*19)["from_peak_pct"] == pytest.approx(20)
