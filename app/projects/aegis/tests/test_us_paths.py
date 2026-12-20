from aegis.domain.us_paths import study, comparisons


def series():
    result=[]
    for i in range(62):
        candidates={(s,k,"E"):dict(state="MET" if i and (k!="DEFENSE" or i<5) else "WATCH")
                    for s in ["SPY","XLK","XLF"] for k in ["TREND","DEFENSE","SECTOR"]}
        result.append(dict(session=f"2026-{1+i//28:02d}-{1+i%28:02d}",market="RANGE",status="OK",
                           candidates=candidates,rules="r1",close=100,direction="UP",snapshot="id",ma50=99,
                           targets={s:dict(medium="UP") for s in ["SPY","XLK","XLF"]},
                           returns={"SPY":1,"XLK":2,"XLF":-1}))
    return result


def test_sector_uses_equal_starting_capital_and_complete_set():
    rows=series()
    events=comparisons(rows,2026,["XLK","XLF"])
    assert {x["kind"] for x in events} == {"SECTOR","TREND","DEFENSE"}
    sector=next(r for r in events if r["kind"]=="SECTOR")
    assert sector["costs"][0]["excess"]==0
    del rows[10]["returns"]["XLF"]
    assert study(rows[1:],"SECTOR",["XLK","XLF"],None)["status"]=="INSUFFICIENT"


def test_defense_misses_rebound_and_can_avoid_drawdown():
    rows=series()[1:]
    run=study(rows,"DEFENSE",[],None)["costs"][0]
    assert run["excess"]<0
    rows[2]["returns"]["SPY"]=-20
    run=study(rows,"DEFENSE",[],None)["costs"][0]
    assert run["avoided"]>15 and run["excess"]>0


def test_range_midpoint_is_notice_only_and_exit_next_close():
    rows=series()
    rows[1]["close"]=105
    rows[2]["close"]=112
    run=study(rows,"RANGE",[],(95,110))
    assert run["midpoint"]==rows[1]["session"] and run["reason"]=="UPPER"
    assert 1.9<run["costs"][0]["net"]<2.1
    assert study(rows[:11],"RANGE",[],(95,110))["status"]=="PENDING"
    assert study(series(),"RANGE",[],(95,110))["reason"]=="TIME"
