from aegis.domain.us_outlook import outlook


def report():
    return dict(session="2026-12-18", cutoff="2026-12-19T01:30:00Z", daily_current=True,
                price=dict(trends=[{},dict(direction="UP")]), focus=["SUPPORT","DIRECTION"],
                changes=[{}], errors={}, cycle=dict(latest=dict(events=["TF","B4","B5"],
                alerts=["L10","L20","DROP"])),context=dict(hy=dict(state="NORMAL"),
                etf=dict(status="AVAILABLE",session="2026-12-18",sec50=6,
                         rows=[dict(symbol="RSP",rs20=-2)])))


def test_invalidations_and_merged_alerts_rank_before_rotation():
    r=report()
    view=outlook(r)
    assert view["focus"]==["TF","B5","DIRECTION"]
    assert view["hidden"]==2 and view["counter"]=="NARROW"
    r["cycle"]["latest"]["events"]=[]
    assert outlook(r)["focus"].count("SUPPORT")==1


def test_stale_and_misaligned_never_become_today_signals():
    r=report()
    r["daily_current"]=False
    r["context"]["etf"]["session"]="2026-12-17"
    assert outlook(r)["focus"]==["STALE"]
    assert outlook(r)["direction"]==outlook(r)["participation"]=="UNKNOWN"


def test_hard_risks_survive_truncation():
    r=report()
    r["errors"]={"quote":"OFF"}
    r["context"]["system_risk"]="CONFIRMED"
    r["cycle"]["latest"]["events"]=["BF","TF"]
    view=outlook(r)
    assert len(view["urgent"])==4 and len(view["focus"])==3
