from datetime import date
import pytest
from aegis.application.us_annual import warning_cost
from aegis.domain.us_credit_lab import archive_credit
from aegis.domain.us_cash_calendar import previous_cash_session


def series(n=70):
    days=[date(2026,12,18)]
    while len(days)<n:
        days.append(previous_cash_session(days[-1]))
    return [dict(session=d.isoformat(),status="OK",rules="v1",market="UP",direction="UP",system="CLEAR",
                 returns={"SPY":1},signals=[],close=100,sec50=9,targets={"SPY":{"medium":"UP"}},
                 candidates={("SPY","TREND","E"):{"state":"MET"}},
                 credit=dict(state="CAUTION" if i<=4 else "NORMAL",delta_bp=0,relief=False))
            for i,d in enumerate(reversed(days))]


def test_blocked_new_entries_use_actual_next_close_and_distinct_delay():
    rows=series()
    outcome=archive_credit(rows,2026)
    b=outcome["segments"][0]["studies"][0]["paths"]["B"]
    block=b["blocks"][0]
    assert block["signal"]==rows[2]["session"] and block["entry"]==rows[3]["session"]
    assert block["delay"]==1 and block["reentry"]==rows[6]["session"]
    assert block["windows"]["5"]["missed"]==pytest.approx(100*(1.01**5*(1-.0002)/(1+.0002)-1))
    assert block["windows"]["60"]["avoided"]==0


def test_credit_not_reviewed_splits_sample_never_marks_missing_as_clear():
    rows=series()
    rows[9]["system"]="UNVERIFIED"
    rows[8]["returns"]["SPY"]=-10
    rows[4]["credit"]["delta_bp"]=None
    result=archive_credit(rows,2026)
    assert result["missing"]["REVIEW"]==result["missing"]["CREDIT"]==1
    assert len(result["segments"])==3
    assert result["segments"][0]["studies"][0]["paths"]["B"]["blocks"][0]["windows"]["5"]["status"]=="INSUFFICIENT"


def test_defense_excludes_held_and_counterfactual_has_both_signs():
    rows=series()
    rows[8]["credit"]["state"]="FROZEN"
    rows[5]["returns"]["SPY"]=-12
    b=archive_credit(rows,2026)["segments"][0]["studies"][0]["paths"]["B"]
    assert len(b["blocks"])==3 and b["excluded_days"]==4
    assert b["blocks"][0]["windows"]["5"]["avoided"]>0


def test_early_warning_freezes_line_and_includes_recovery_at_equality():
    rows=series(23)
    rows[1].update(floor=100,market="DOWN",close=98,signals=[dict(kind="L10",layer="PRICE")])
    rows[2].update(close=96,signals=[dict(kind="L20",layer="PRICE")])
    item=warning_cost(rows,2026)[0]
    assert item["market"]=="UP" and item["lead1"]==item["recovered"]==1
    assert item["windows"][0]["worst"][1]==pytest.approx(100*(96/98-1))
