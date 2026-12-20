from decimal import Decimal as D

from aegis.domain.us_opportunity import assess, budget, range_reclaim


def fixture():
    market = dict(current=True, medium="UP", b50=65, b200=58, sec50=9, T3=False, ew20=0,
                  credit="NORMAL", system_clear=True, hy_delta=-5)
    target = dict(medium="UP", third=True, unit_risk=2, tradable=True)
    account = dict(holdings=dict(TREND=False, BREAKOUT=False),
                   limits=dict(portfolio=10, sector=20, direction=15, single=9, overlap=12))
    return market, target, account


def by_name(*args):
    return {r["strategy"]:r for r in assess(*args)}


def test_s05_keep_both_candidates_once():
    market, target, account = fixture()
    result = by_name(market, target, account)
    assert result["TREND"]["fresh"] == "SIMULATED"
    assert result["BREAKOUT"]["covered_by"] == "TREND"
    assert result["BREAKOUT"]["state"] == "MET"
    assert all(not r["executable"] and r["quantity"] is None for r in result.values())


def test_a20_s04_s10_exit_before_reversal_and_no_net_order():
    m, t, account = fixture()
    m.update(T3=True, credit="FROZEN", bottom_entry=True, prior_down=True, bottom_clear=True)
    t.update(medium="DOWN", above5=True)
    account["holdings"].update(TREND=True, REVERSAL=False)
    rows = by_name(m, t, account)
    assert rows["TREND"]["existing"] == "EXIT"
    assert rows["REVERSAL"]["state"] == "MET"
    assert set(rows["REVERSAL"]["risk"]) == {"CREDIT_FROZEN", "EXIT_FIRST"}


def test_s01_s03_strong_pullback_does_not_need_b4():
    m, t, _ = fixture()
    m.update(recovered=True, low_b50=68, b50=75, b200=61, prior_down=False)
    t.update(held20=True)
    result = by_name(m, t)
    assert result["PULLBACK"]["state"] == "MET"
    assert result["PULLBACK"]["existing"] == "UNKNOWN"
    assert result["REVERSAL"]["state"] != "MET"


def test_s07_range():
    v = list(map(D, [4800,5200]+[5000]*58+[4850,4890]))
    assert range_reclaim(v, "RANGE", "RANGE")
    assert not range_reclaim(v[:-1]+[D(4880)], "RANGE", "RANGE")
    assert not range_reclaim(v, "UP", "RANGE")


def test_d18_limit_and_missing_risk():
    m, t, account = fixture()
    assert budget(account["limits"],2) == 4
    assert budget({"single":5},2) is None
    account["limits"]["portfolio"] = 0
    result = by_name(m,t,account)["TREND"]
    assert result["state"] == "MET" and result["account"] == ["LIMIT"]
    assert result["fresh"] == "RESTRICTED"
    m.update(b50=None,system_clear=None)
    result = by_name(m,t,account)["TREND"]
    assert result["state"] == "UNKNOWN" and "SYSTEM_REVIEW" in result["risk"]

def test_s09_d17_restoration_does_not_buy_expired_breakout():
    from aegis.domain.us_opportunity import scenario
    result = {r["strategy"]:r for r in scenario("restored")[0]["decisions"]}
    assert result["TREND"]["change"] == "RESTORED"
    assert result["BREAKOUT"]["change"] == "LAPSED"
    assert result["BREAKOUT"]["fresh"] == "PENDING"
