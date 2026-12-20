import pytest
from aegis.domain.us_unit import simulate


def path(*actions):
    return [dict(signal=i, session=i+1, quote=q, action=a) for i, (a,q) in enumerate(actions)]


def test_unit_book_hold_does_not_rebalance_and_exit():
    rows = path(("BUY",100), ("HOLD",120), ("ADD",100), ("REDUCE",110), ("EXIT",90))
    result = simulate(rows, 0)
    assert [e["shares"] for e in result["events"]] == [.005,.01,.005,0]
    assert result["nav"] == 1
    assert simulate(rows[:2],0)["nav"] == 1.1
    assert simulate(rows[:2],0,full=True)["nav"] == 1.2
    assert simulate(rows,20)["nav"] < 1


def test_cancelled_signals_and_missing_prices():
    rows = path(("BUY",100), ("HOLD",200))
    rows[0]["cancelled"] = True
    assert simulate(rows,5)["nav"] == 1
    rows[1]["quote"] = None
    assert simulate(rows,5)["nav"] is None
    rows[0]["signal"] = 1
    with pytest.raises(ValueError):
        simulate(rows,5)
