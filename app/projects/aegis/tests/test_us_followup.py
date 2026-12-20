from aegis.domain.us_followup import docket
from aegis.domain.us_inquiries import after, VERSION


def days(topic="NARROW", n=10):
    start = "2026-11-02"
    rows = []
    for i in range(n+1):
        day = after(start, i)
        facts = dict(sec=6,ew=-2,hy_day=day,hy=5+i/100)
        card = dict(id=str(i),subject="SPX",topic=topic,values=facts,refs=[str(i)],horizon=10,
                    due=after(day,10) if topic=="NARROW" else None)
        rows.append(dict(status="OK",session=day,rules="r1",captured=day,snapshot=str(i),close=100-i,macro=[],
                         inquiries=dict(version=VERSION,facts=facts,issuers=[],cards=[card],gaps=[])))
    return rows


def test_frozen_narrowing_and_overlap():
    rows = days()
    assert docket(rows[:-1],2026)["cards"][0]["result"] == {"state":"PENDING"}
    for i in (7,8):
        rows[i]["inquiries"]["facts"].update(sec=9,ew=1)
    v = docket(rows,2026)
    assert len(v["cards"]) == v["months"][0]["total"] == 1
    result = v["cards"][0]["result"]
    assert result["positive"] == 3 and result["state"] == "SUPPORTED" and result["spx"] < 0
    rows[9]["status"] = "LATE"
    assert docket(rows,2026)["cards"][0]["result"]["state"] == "INSUFFICIENT"


def test_distinct_credit_days_only():
    rows = days("CREDIT",20)
    result = docket(rows,2026)["cards"][0]["result"]
    assert (result["bp5"],result["bp20"],result["state"]) == (5,20,"SUPPORTED")
    rows.insert(3,rows[2])
    assert docket(rows[:-1],2026)["cards"][0]["result"]["state"] == "PENDING"
    rows[7]["rules"] = "r2"
    assert docket(rows,2026)["cards"][-1]["result"]["state"] == "INSUFFICIENT"


def test_changed_premise_and_missing_next_publication():
    rows = days("ORDERS",1)
    for i,r in enumerate(rows):
        r["inquiries"]["issuers"] = [dict(accession="A",id=str(i))]
        r["inquiries"]["cards"][0]["due"] = "2027-01-01"
    v = docket(rows,2026)["cards"]
    assert v[-1]["result"]["state"] == "DISPUTED" and v[0]["result"]["state"] == "PENDING"
    rows = days("JOBS",1)
    for row in rows:
        row["inquiries"]["facts"]["JOBS"] = "2026-09"
    rows[1]["macro"] = [dict(name="JOBS",recent=[dict(period="2026-11",split=True)])]
    assert docket(rows,2026)["cards"][0]["result"]["state"] == "INSUFFICIENT"


def test_correction_without_any_remaining_order_sentence():
    rows = days("ORDERS",1)
    rows[0]["inquiries"]["issuers"] = [dict(accession="A",id="0")]
    rows[0]["inquiries"]["cards"][0]["due"] = "2027-01-01"
    rows[1]["inquiries"].update(cards=[], versions={"A":"changed"})
    assert docket(rows,2026)["cards"][0]["result"]["state"] == "DISPUTED"
