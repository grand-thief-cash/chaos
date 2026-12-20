from datetime import date
from decimal import Decimal
from aegis.domain.us_cash_calendar import previous_cash_session
from aegis.domain.us_context import credit
from aegis.domain.us_credit_lab import compare, eligible, example


def test_all_arms_require_review_and_only_d_relaxes_numeric_freeze():
    row = dict(current=True, up=True, state="FROZEN", delta_bp=0, candidate=True,
               exit=False, participation=True, relief=True, system_clear=True)
    assert eligible(row) == dict(A=True, B=False, C=False, D=True)
    assert not eligible(dict(row, delta_bp=1))["D"]
    assert not eligible(dict(row, system_clear=None))
    assert not any(eligible(dict(row, system_clear=False)).values())
    assert eligible(dict(row, state="CAUTION")) == dict(A=True, B=False, C=True, D=False)
    assert not eligible(dict(row, state="CAUTION", participation=False))["C"]
    assert eligible(dict(row, current=False)) is None


def test_five_distinct_peak_relief_observations_keep_freeze():
    days = [date(2026, 12, 18)]
    for _ in range(25):
        days.append(previous_cash_session(days[-1]))
    points = {d:Decimal("7.35") if i<5 else Decimal("7.85") for i,d in enumerate(days)}
    last = credit(points)
    assert last["state"] == "FROZEN" and last["relief"] and last["peak_gap_bp"] == 50
    points.pop(days[0])
    assert credit(points)["relief"] is False
    points.pop(days[2])
    assert credit(points)["relief"] is None


def test_matched_quote_clock_and_costs():
    for study in example()["studies"]:
        assert study["paths"]["B"]["difference"] == 0
        assert len({arm["bp"] for arm in study["paths"].values()}) == 1
        for path in study["paths"].values():
            assert path["clock"] == "NEXT_CLOSE" and path["events"]
            assert all(event["signal"] < event["session"] for event in path["events"])
    assert compare([],5)["status"] == "INSUFFICIENT"
