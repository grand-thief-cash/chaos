"""Deterministic teaching cases only. Never read the store or produce notifications."""
from datetime import date
from decimal import Decimal

from aegis.domain.us_cash_calendar import previous_cash_session
from aegis.domain.us_cycle import replay


def example(name):
    if name == "rebound":
        prices = list(range(500, 240, -1)) + list(range(310, 340))
        rows = [dict(b50=20 if i < 260 else 62, sec50=8, b200=60, credit="FROZEN")
                for i in range(len(prices))]
    elif name == "failure":
        prices = [100]*250+[96, 97, 98, 100, Decimal("100.01")]
        rows = [dict(b50=75 if i < 250 else 53) for i in range(len(prices))]
    elif name == "divergence":
        prices = list(range(100, 380))
        rows = [dict(b50=82 if i < 270 else 70, b200=65, sec50=9, ew20=-3, earnings="NEGATIVE",
                     pe_percentile=95, vix=18, credit="NORMAL") for i in range(len(prices))]
    else:
        raise ValueError("Unknown case")
    sessions = [date(2026, 12, 18)]
    for _ in prices[1:]:
        sessions.append(previous_cash_session(sessions[-1]))
    days = [d.isoformat() for d in reversed(sessions)]
    result = replay(days, list(map(Decimal, prices)), dict(zip(days, rows)))
    return dict(result, status="SIMULATED", scenario=name, credit=rows[-1].get("credit"),
                series=[dict(day=d, close=float(v)) for d, v in zip(days[-60:], prices[-60:])])
