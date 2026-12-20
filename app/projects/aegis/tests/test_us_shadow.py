from decimal import Decimal as D
from datetime import date, timedelta
import pytest

from aegis.domain.us_shadow import capture, compare, evaluate, path


def test_v01_capture_uses_compound_and_excludes_flat():
    pairs = [(D(".06"), D(".10")), (D("-.02"), D("-.05")), (D(0), D(0))]
    assert capture(pairs, True)["ratio_pct"] == 60
    assert capture(pairs, False)["ratio_pct"] == 40
    assert capture(pairs[:1], False)["ratio_pct"] is None
    assert capture([(D(".02"), D("-.05"))], False)["ratio_pct"] == -40
    assert capture(pairs*2, True)["strategy_pct"] == pytest.approx(12.36)


@pytest.mark.parametrize("target, expected", [(108, 5), (98, -5)])
def test_v02_difference_in_nav_units(target, expected):
    # Signal at D, buy D+1 close, no capture of that day's movement.
    first = D(target)/D(103)-1
    observations = [(D(".80"), True, {"participation"}),
                    (first, True, set()),
                    (D("1.03")-1, False, set())]
    result = compare(observations, 0)
    assert result["nav"] == 103
    assert result["comparisons"][0]["difference"] == pytest.approx(expected)
    assert result["comparisons"][1]["difference"] == 0


def test_overlapping_restrictions_and_fees():
    observations = [(D(".8"), True, {"participation", "equal_weight"}), (D(".1"), False, set())]
    assert all(c["difference"] == 0 for c in compare(observations, 2)["comparisons"])
    p = path([(D(".5"), True, set()), (D("-.10"), False, set())], 10)
    assert p["nav"] == D("89.82009") and p["changes"] == 2


def test_missing_day_breaks_common_sample():
    days = [date(2026, 1, 1)+timedelta(days=i) for i in range(110)]
    support = {day: (8, D("-1")) for day in days}
    values = list(map(D, range(1, 111)))
    support[days[-5]] = (None, D(0))
    result = evaluate(values, days, support)
    assert result["periods"] == 3
    assert [c["bp"] for c in result["costs"]] == [2, 5, 10, 20]
    support[days[-2]] = (7, None)
    assert evaluate(values, days, support)["status"] == "INSUFFICIENT"
