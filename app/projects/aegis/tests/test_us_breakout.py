from datetime import date, timedelta
from decimal import Decimal

from aegis.domain.us_breakout import breakouts
from aegis.domain.us_narrowing import evaluate, candidate


def run(prices, support=(6, 0)):
    days = [date(2025, 1, 1)+timedelta(days=i) for i in range(len(prices))]
    return breakouts(list(map(Decimal, prices)), days, {day: support for day in days})


def test_frozen_line_equality_and_maturity():
    block = [100]*60
    failed = run(block+[101, 100, 101])
    assert failed["status"] == "FAILED" and not failed["events"][0]["price_date"]
    up = list(range(1, 71)) + [71, 72, 73]
    # One uninterrupted advance keeps the first line, including after confirmation.
    held = run(up)["events"]
    assert len(held) == 1 and held[0]["line"] == 60 and held[0]["state"] == "HELD"
    assert held[0]["etf"] is None
    assert held[0]["outcomes"]["5"] > 0 and held[0]["outcomes"]["20"] is None
    up = list(range(1, 61)) + [60]*5 + [61, 62, 63]
    assert run(up)["events"][0]["etf"] is True
    assert run(up, (6, -2))["events"][0]["etf"] is False
    assert run(up, (None, 1))["events"][0]["etf"] is None
    assert run(up+[60])["status"] == "ENDED"


def test_locked_narrowing_evidence():
    report = dict(daily_current=True, price={"trends": [{}, {"direction": "UP"}]},
                  context={"etf": dict(status="AVAILABLE", sec50_previous=9, sec50=6,
                                       rows=[dict(symbol="RSP", rs20=-2.4)])})
    assert candidate(report)["horizon"] == 10
    report["daily_current"] = False
    assert candidate(report) is None
    evidence = [None]*5 + [(6, -2)]*3 + [(8, 0)]*2
    assert evaluate(evidence[:9])["state"] == "PENDING"
    assert evaluate(evidence)["state"] == "SUPPORTED"
    assert evaluate(evidence + [(9, 1)])["state"] == "SUPPORTED"
    evidence[5] = (None, 0)
    assert evaluate(evidence)["state"] == "INSUFFICIENT"
    evidence[5] = (7, -1)
    assert evaluate(evidence)["state"] == "MIXED"
    evidence[5] = (8, 0)
    assert evaluate(evidence)["state"] == "REJECTED"
