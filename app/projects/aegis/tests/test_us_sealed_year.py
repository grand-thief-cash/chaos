"""Exercise the actual sealed reader and annual path without any external data."""
from datetime import date, datetime, timedelta, timezone
import json
from math import sin

from aegis.application import us_annual
from aegis.application.us_research import ETF_POOL
from aegis.application.us_trial import cutoffs, digest
from aegis.domain.us_inquiries import identify
from aegis.domain.us_cash_calendar import is_cash_session


def generate(folder, day, i):
    t = cutoffs(day)["archive"].isoformat()
    session = day.isoformat()
    index = 100 + 8*sin(i/13)
    weak = i%50 in (1,2,3)
    tight = i%40 in range(6)
    assets = [dict(symbol=s,status="VERIFIED_ACTIONS",medium="UP",daily_pct=.25 if not weak else -1.5,
                   rs20=-3 if tight else 1) for s in ETF_POOL]
    etf = dict(rows=assets,mode="OBSERVED",status="AVAILABLE",session=session,source="fixture",
               evidence={s:s+session for s in ETF_POOL},sec50=6 if tight else 9,sec50_previous=9)
    audit = dict(complete=True,received=t,active=int(weak))
    hy = dict(value=5,session=session,delta_bp=20,id=session,state="CAUTION" if tight else "NORMAL",relief=False)
    ctx = dict(etf=etf,hy=hy,system_review=audit,system_risk="CONFIRMED" if weak else "CLEAR")
    price = dict(trends=[dict(period=n,direction="UP",ma=100) for n in (20,50,200)],
                 alerts=["L10"] if weak else [],l10=99)
    candidates = [dict(symbol=s,decisions=[],layers=[
        dict(strategy=k,price=True,etf=weak if k=="DEFENSE" else not tight)
        for k in ("TREND","DEFENSE","SECTOR")]) for s in ETF_POOL]
    report = dict(mode="RESEARCH_ONLY",rules="demo",session=session,cutoff=t,edition="archive",
                  daily_current=True,market="UP",context=ctx,price=price,opportunities=candidates,
                  vix=dict(session=session,value=20),close=dict(session=session,source="fred",
                  instrument="SP500",value=index,id=session,available_at=t))
    report["inquiries"] = identify(report,dict(b50=dict(value=59)),[])
    path = folder/"reports"/session/"archive.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(dict(captured=t,report=report,sha256=digest(report))))
    return path


def test_full_annual_from_locked_days(tmp_path,monkeypatch):
    monkeypatch.setattr(us_annual,"home",lambda:tmp_path)
    start = date(2024,5,1)
    paths = [generate(tmp_path, day, i) for i in range(780)
             if is_cash_session(day:=start+timedelta(days=i))]
    at = datetime(2026,6,21,tzinfo=timezone.utc)
    v = us_annual.annual(at, 2025)
    assert v["coverage"]["OK"] == v["expected"]
    assert v["validation"]["events"]["groups"] and v["docket"]["months"]
    assert len(v["validation"]["paired"]["groups"]) == 3
    assert v["validation"]["folds"][-1]["holdout"]
    assert len(v["credit"]["segments"]) == 1
    assert {r["kind"] for r in v["paths"] if r["status"]=="MATURE"} >= {"TREND","DEFENSE","SECTOR"}
    assert len(json.dumps(v,allow_nan=False)) > 0
    paths[240].write_text("{}")
    later = us_annual.annual(at,2025)
    assert later["coverage"]["INVALID"] == 1
    assert len(later["credit"]["segments"]) == 2


def test_eight_stress_cases_do_not_change_the_locked_rule():
    from aegis.domain.us_validation import layers
    from aegis.domain.us_quality import forward
    from aegis.domain.us_credit_lab import eligible

    cases = {
        "uptrend": [100+i for i in range(21)],
        "narrow": [100+i for i in range(21)],
        "rich": [100+i for i in range(21)],
        "shallow": [100,98]+[100+i for i in range(19)],
        "reversal": [100,80]+[95+i for i in range(19)],
        "frozen": [100,85]+[100+2*i for i in range(19)],
        "bear": [100-i for i in range(21)],
        "range": [100+i%2 for i in range(21)],
    }
    for name,prices in cases.items():
        weak = name=="narrow"
        state = "FROZEN" if name=="frozen" else "NORMAL"
        row = dict(direction="DOWN" if name=="bear" else "UP",signals=[],vix=18,
                   sec50=4 if weak else 9, system="CLEAR",review_at="2026-05-01",credit=dict(state=state),
                   inquiries=dict(facts=dict(b50=65)),valuation="HIGH" if name=="rich" else None)
        flags = layers(row)
        result = forward(prices,0,20)
        assert flags["PRICE"] == (name=="bear")
        assert flags["ALL"] == (name in ("narrow","bear","frozen"))
        if name=="range":
            assert result["return_pct"]==0
        if name=="shallow":
            assert result["worst_pct"]==-2 and result["return_pct"]>0
        if name=="reversal":
            assert result["worst_pct"]==-20 and result["return_pct"]>0
        if name=="frozen":
            assert result["return_pct"]>0
            point=dict(current=True,state=state,system_clear=True,candidate=True,exit=False,
                       up=True,relief=False,participation=True,delta_bp=-5)
            assert eligible(point)["B"] is False
