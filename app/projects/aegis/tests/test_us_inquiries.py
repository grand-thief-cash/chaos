from datetime import datetime, timezone
import pytest

from aegis.domain.us_inquiries import identify
from aegis.application.us_evidence import validate


def report():
    return dict(daily_current=True, session="2026-12-18", close=dict(id="price"),
        price=dict(trends=[dict(period=n,direction="UP") for n in (20,50,200)]),
        context=dict(etf=dict(mode="OBSERVED",status="AVAILABLE",session="2026-12-18",evidence={"QQQ":"a","RSP":"b"},
                     sec50_previous=9, sec50=6,rows=[dict(symbol=s,rs20=-2,status="VERIFIED_ACTIONS")
                                                    for s in ("RSP","QQQ")]),
                     hy=dict(session="2026-12-17",value=5,delta_bp=16,id="hy")))


def test_cross_asset_and_unchanged_price():
    r = report()
    extra = {k:dict(id=k,value=v) for k,v in (("cuts",True),("support",True),("real20",-10))}
    cases = [dict(id="a",symbol="A",cue="UP"),dict(id="b",symbol="B",cue="DELAY")]
    view = identify(r, extra, cases)
    assert {x["topic"] for x in view["cards"]} == {"NARROW","RATES","SUPPORT","CREDIT","ORDERS","EARNINGS"}
    assert identify(r, extra, cases) == view and r == report()
    assert view["cards"][0]["due"] == "2027-01-05"
    assert view["cards"][-1]["subject"] == "B"


def test_missing_evidence_not_positive():
    r = report()
    r["context"]["hy"]["stale"] = True
    r["context"]["etf"]["mode"] = "PREVIEW_ONLY"
    view = identify(r, {}, [])
    assert not view["cards"]
    assert {"NARROW","RATES","CREDIT","ORDERS","SUPPORT","EARNINGS"} == {x["topic"] for x in view["gaps"]}


def test_reject_future_policy_and_synthetic_breadth():
    now = datetime(2026,12,18,22,tzinfo=timezone.utc)
    item = dict(field="support", value=True, reviewed=True, basis="active", session="2026-12-18",
                source="https://example.org",locator="row",reviewer="local",published=now.isoformat(),
                effective=now.isoformat())
    assert validate(item,item["session"],now)["value"]
    for args in (dict(effective="2026-12-19T01:00Z"),dict(field="b50",value=60),dict(reviewed=False)):
        with pytest.raises(ValueError):
            validate(dict(item,**args),item["session"],now)


def test_frozen_test_and_underlying_identifiers():
    item = report()
    item["context"]["etf"]["version"]="as-of"
    card = identify(item, {}, [])["cards"][0]
    assert "as-of" not in card["refs"] and card["test"]["required"] == 3
    item["context"]["etf"]["evidence"]["RSP"]="different"
    assert identify(item, {}, [])["cards"][0]["id"] != card["id"]
