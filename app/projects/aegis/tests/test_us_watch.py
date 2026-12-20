from decimal import Decimal

from aegis.domain.us_watch import drawdown_band, recovery, watches
from aegis.domain.us_quality import swings, forward, evaluation


def test_recovery_boundaries_and_equal_low():
    assert [drawdown_band(100, Decimal(x)) for x in ("97.01","97","95","88.01","88")] == [
        "NONE","SHALLOW","REGULAR","REGULAR","OUTSIDE"]
    prices = list(map(Decimal,range(1,251)))+[Decimal(v) for v in (240,240,245,248)]
    result = recovery(list(range(len(prices))), prices)
    assert result["low_day"] == 250
    assert result["state"] == "RECOVERED"
    assert recovery(list(range(250)),prices[:250]) is None


def test_defense_never_cancels_trend_or_grants_constituents():
    price = dict(trends=[{}, {"direction":"UP"}], alerts=["L10"])
    ctx = dict(etf=dict(sec50=6,sec50_delta=-3,rows=[dict(symbol="RSP",rs20=-2.4),
                                                        dict(symbol="SPY",medium="UP")]))
    result = watches(price, ctx, False)
    assert result["trend"] and result["defense"] and result["defense_etf"]
    assert not result["trend_etf"] and result["quantity"] is None
    assert result["constituent"] == "UNKNOWN"
    assert watches(price, {}, False)["trend_etf"] is None
    assert watches(price, ctx, True)["status"] == "STALE"


def test_swing_known_dates_and_maturity():
    assert swings(list(range(7)), [100,90,80,80,88,100,90], 10) == [
        dict(kind="LOW",day=2,index=2,known=4), dict(kind="HIGH",day=5,index=5,known=6)]
    assert forward([100]*20,0,20) is None
    assert forward([100]*20+[105],0,20)["return_pct"] == 5
    summary = evaluation(list(range(20)),[100]*20,
                         [dict(session=0,prior=True,short=True,extra=False)])
    assert summary["comparisons"][1]["pending"] == 1
    assert summary["comparisons"][1]["median_worst"] is None
