from datetime import date, datetime, timedelta, timezone

import pytest

from aegis.application import us_annual as a
from aegis.application import us_price_report as p


def days():
    return [dict(session=(date(2025,12,29)+timedelta(days=i)).isoformat(),status="OK",rules="a",
                 direction="UP",ma50=100,close=110+i) for i in range(125)]


def test_cross_year_outcomes_and_common_benchmark_dates():
    rows=days()
    g=a.score(rows,2025)["groups"][0]
    assert g["days"]==3
    for c in g["comparisons"]:
        assert c["hits"]==c["days"]==3
        assert c["matched"]==c["model"]==c["average"]==c["previous"]==2
    m=g["matrix"][0]
    assert m["count"]==m["total"]==3 and m["quarters"][-1]==[3,3]
    assert 0<m["bounds"][0]<100 and m["bounds"][1]==pytest.approx(100)


def test_version_break_missing_and_immaturity():
    rows=days()[:22]
    rows[4]["rules"]="b"
    g=a.score(rows,2025)["groups"][0]
    assert g["comparisons"][0]["missing"]==2
    assert g["comparisons"][0]["pending"]==1
    assert not g["matrix"][0]["total"] and g["matrix"][0]["bounds"] is None
    rows[4].update(rules="a",status="LATE")
    assert a.score(rows,2025)["groups"][0]["comparisons"][0]["days"]==0


def test_transition_days_count_separately():
    rows=days()
    rows[1]["direction"]="TRANSITION"
    rows[21]["direction"]="DOWN"
    g=a.score(rows,2025)["groups"][0]
    assert g["matrix"][7]["count"]==1
    assert g["comparisons"][0]["matched"]==0


def test_empty_year(tmp_path,monkeypatch):
    monkeypatch.setattr(a,'home',lambda:tmp_path)
    at=datetime(2026,1,5,13,tzinfo=timezone.utc)
    item=a.annual(at)
    assert item["expected"]==1 and item["coverage"]=={"MISSING":1} and not item["groups"]
    with pytest.raises(ValueError):
        a.annual(at,2027)


@pytest.mark.asyncio
async def test_participation_survives_until_strategy_evaluation(monkeypatch):
    from types import SimpleNamespace
    seen=[]
    async def mock_context(*args):
        return dict(etf=dict(participation_history={"2025-02-03":dict(sec50=9)},status="MISSING"),
                    hy={},policy={},system_risk="UNVERIFIED")
    async def empty(*args):
        return {},None
    def observe(cycle,extra,*args):
        seen.append(extra["etf"]["participation_history"]["2025-02-03"]["sec50"])
        return []
    monkeypatch.setattr(p,"context",mock_context)
    monkeypatch.setattr(p,"_read",empty)
    monkeypatch.setattr(p,"opportunities",observe)
    r=await p.price_report(SimpleNamespace(url="http://test",transport=None),date(2025,2,3))
    assert seen==[9] and "participation_history" not in r["context"]["etf"]
