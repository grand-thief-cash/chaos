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


def test_equal_risk_uses_only_prior_sessions_and_no_leverage():
    from aegis.domain.us_paths import ex_ante
    import copy
    rows = series()
    for i,r in enumerate(rows):
        r["close"] = 98 if i % 4 == 0 else 101
        r["returns"]["SPY"] = (-1)**i * (.1+i*.02)
    risk = ex_ante(rows[:61])
    assert risk["annual"] > 0 and max(risk["trend"],risk["ma"]) == 1
    rows[61]["returns"]["SPY"] = -90
    assert ex_ante(rows[:61]) == risk
    damaged = copy.deepcopy(rows[:61])
    damaged[4]["status"] = "LATE"
    assert ex_ante(damaged) is None
    assert ex_ante(rows[:60]) is None
    assert ex_ante([dict(r,returns={"SPY":0}) for r in rows[:61]]) is None


def test_equal_risk_is_an_additional_paired_result():
    import copy
    rows = series()
    for i,r in enumerate(rows):
        r["close"]=98 if i%4==0 else 101
        r["returns"]["SPY"]=(-1)**i*(.1+i*.02)
    for n in range(61):
        item=copy.deepcopy(rows[n])
        item["session"]=item["session"].replace("2026","2027")
        rows.append(item)
    rows[61]["candidates"]["SPY","TREND","E"]["state"]="WATCH"
    rows[62]["candidates"]["SPY","TREND","E"]["state"]="MET"
    r=next(v for v in comparisons(rows,2027,["XLK","XLF"]) if v["kind"]=="TREND")
    assert r["risk"]["end"] < r["start"]
    for cost in r["costs"]:
        assert cost["risk_excess"] == cost["net"]*r["risk"]["trend"]-cost["ma"]*r["risk"]["ma"]
