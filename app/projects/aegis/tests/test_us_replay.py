from datetime import date,timedelta
import pytest
from aegis.domain.us_replay import experiments,replay,inputs


def path(n=61):
    rows=[dict(rules="r",session=(date(2026,1,1)+timedelta(days=i)).isoformat(),snapshot="test",
               returns=dict(XLK=0,SPY=0),close=95,targets=dict(XLK=dict(medium="UP",line=.95))) for i in range(n)]
    rows[0].update(candidates={("XLK","BREAKOUT","P"):dict(state="MET"),
                               ("XLK","BREAKOUT","E"):dict(state="WATCH")})
    return rows


def test_next_close_never_gets_signal_to_entry_gain():
    rows=path()
    rows[1]["returns"]["XLK"]=50
    result=experiments(rows,2026)[0]
    assert result["entry"]==rows[1]["session"] and result["etf"]=="WATCH"
    assert result["handoff"]==rows[20]["session"] and result["exit"] is None
    assert [v["bp"] for v in result["costs"]]==[2,5,10,20]
    assert all(v["net"]<0 and abs(v["excess"])<1e-10 for v in result["costs"])


def test_two_at_frozen_line_and_one_day_execution_delay():
    rows=path()
    rows[1]["returns"]["XLK"]=-5
    rows[3]["returns"]["XLK"]=-10
    rows[4]["returns"]["XLK"]=100
    result=replay(rows,0,"XLK","BREAKOUT")
    assert result["reason"]=="LINE_FAILED" and result["exit"]==rows[3]["session"]
    assert result["adverse"]==pytest.approx(-10) and result["costs"][0]["net"]<-10


def test_insufficient_pending_and_no_version_splicing():
    rows=path()
    run=lambda records:replay(records,0,"XLK","BREAKOUT")["status"]
    assert run(rows[:-1])=="PENDING"
    rows[60]["rules"]="next"
    assert run(rows)=="INSUFFICIENT"
    rows[60]["rules"]="r"
    del rows[1]["returns"]["SPY"]
    assert run(rows)=="INSUFFICIENT"


def test_pullback_breach_and_no_replacement_with_late_quotes():
    rows=path()
    rows[2]["recovery"]=dict(low_day=rows[0]["session"],state="RECOVERED",low=92,high=104)
    rows[3]["close"]=92
    rows[4]["close"]=91
    result=replay(rows,2,"XLK","PULLBACK")
    assert result["reason"]=="LOW_BREACH" and result["exit"]==rows[5]["session"]
    rows[1]["returns"].clear()
    assert replay(rows,2,"XLK","PULLBACK")["status"]=="INSUFFICIENT"


def test_archive_uses_only_same_day_breakout():
    report=dict(session="d",context=dict(etf=dict(rows=[dict(symbol="XLK",breakout=dict(
        events=[dict(price_date="previous",line_ratio=.9)]))])))
    assert inputs(report,{"XLK":2})["targets"]["XLK"]["line"] is None
