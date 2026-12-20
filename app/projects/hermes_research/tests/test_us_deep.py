import json
import pytest

from hermes_research.us_delivery import digest
from hermes_research.us_deep import collect, research, MODEL


def source():
    day = "2024-02-09"
    known = "2024-02-09T22:00:00Z"
    p = dict(id="SPXSECRET",session=day,available_at=known,value=853.23)
    hy = dict(session=day, available_at=known, delta_bp=35, id="HYSECRET")
    fed = dict(action="CUT", status="AVAILABLE", lower_observation_id="L",upper_observation_id="U",
               available_at=known,announced_at="2024-02-01T17:00:00Z")
    etf = dict(status="AVAILABLE",mode="OBSERVED",session=day,sec50=4,
               rows=[dict(symbol=s,status="VERIFIED_ACTIONS",rs20=-3) for s in ("RSP","SPY")],
               evidence={"SPY":"s","RSP":"r"})
    report = dict(mode="RESEARCH_ONLY", rules="test",session=day,basis=day,edition="archive",history=[p],
                  close=p,price=dict(count=1,trends=[dict(period=50,direction="UP")]),
                  cutoff="2024-02-10T01:30:00Z", errors={},daily_current=True,
                  context=dict(hy=hy,policy=fed,etf=etf))
    return dict(report=report,sha256=digest(report),captured="2024-02-10T01:31:00Z")


def model(prompt):
    assert not any(key in prompt for key in ("SPXSECRET","HYSECRET","853.23"))
    groups=json.loads(prompt.split("/no_think\n")[-1])
    return dict(session="trial",calls=1,tokens=90,model=MODEL,decisions=[
        dict(id=g["id"],refs=g["refs"],main=g["options"][1],rival=g["options"][0],check=g["checks"][0])
        for g in groups])


def test_cross_source_opposition_and_no_raw_values():
    result=research(source(),ask=model)
    assert result["status"]=="HERMES" and not result["reviewed"]
    assert [card["id"] for card in result["cards"]]==["CREDIT","BREADTH"]
    assert result["references"]["C"]=="HYSECRET"


def test_late_and_incomplete_do_not_claim_transmission():
    entry=source()
    ctx=entry["report"]["context"]
    ctx["hy"]["available_at"]="2024-02-10T01:31Z"
    entry["sha256"]=digest(entry["report"])
    groups,refs,gaps,_=collect(entry)
    assert "C" not in refs and "CREDIT" in gaps and groups[-1]["id"]=="POLICY"
    ctx["policy"]["available_at"]="2024-02-10T02:00Z"
    entry["sha256"]=digest(entry["report"])
    assert "F" not in collect(entry)[1]


@pytest.mark.parametrize("bad",[dict(refs=["X"]),dict(main="VOLUME"),dict(orders="BUY"),dict(id="OTHER")])
def test_grounding_rejects_conflicts(bad):
    def ask(prompt):
        data=model(prompt)
        data["decisions"][0].update(bad)
        return data
    assert research(source(),ask=ask)["status"]=="CONFLICT"


def test_timeout_keeps_questions():
    def fail(_):
        raise TimeoutError()
    result=research(source(),ask=fail)
    assert result["status"]=="UNAVAILABLE" and len(result["cards"])==2
