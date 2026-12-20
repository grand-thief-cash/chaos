from datetime import date, timedelta
from aegis.domain.us_validation import validation, episodes, splits, sensitivity


def history():
    rows = []
    for n in range(565):
        session = (date(2024,7,1)+timedelta(days=n)).isoformat()
        rows.append(dict(session=session, rules="one", snapshot=session, ma50=99,status="OK", close=100+n,
                         signals=[],direction="UP",inquiries=dict(facts=dict(b50=62)), system="CLEAR",
                         sec50=8, vix=12, review_at=session,credit=dict(value=4,state="NORMAL",delta_bp=30)))
    return rows


def test_common_population_and_lead():
    rows = history()[184:205]
    rows[3].update(system="CONFIRMED",event_known=rows[3]["session"])
    rows[4]["close"] = 100
    v = episodes(rows,2025)
    g = v["groups"][0]
    assert g["metrics"][0]["misses"] == 1
    assert g["metrics"][2]["lead"] == 1
    assert g["metrics"][2]["interval"] is None
    rows[10]["inquiries"] = {}
    assert not episodes(rows,2025)["groups"]
    assert episodes(rows,2025)["gaps"]["COMMON"] == 1


def test_rolling_purge_and_held_block():
    rows = history()
    v = splits(rows,2025)
    assert len(v) == 4 and v[-1]["holdout"] and not v[-1]["blind"]
    assert v[0]["train"] == 126 and v[0]["test"] == 43 and v[0]["purged"] == 20
    for row in rows:
        if row["session"] >= v[1]["start"]:
            row["close"] = 1
    assert splits(rows,2025)[0] == v[0]


def test_all_attempts_retained_without_tuning():
    rows = history()
    grid = sensitivity(rows,2025)
    assert len(grid) == 15 and sum(item["baseline"] for item in grid) == 5
    assert grid[-3]["groups"]["one"]["signals"] == 0
    assert grid[-1]["groups"]["one"]["signals"] > 0
    assert grid[0]["groups"]["one"]["skipped"] > 0
    rows[184]["status"] = "LATE"
    assert sensitivity(rows,2025)[0]["groups"]["one"]["missing"] >= 25
    assert validation([],2025)["release"] == "RESEARCH_ONLY"


def test_adjacent_layers_require_only_their_own_inputs():
    from aegis.domain.us_validation import paired
    rows = history()[184:205]
    for row in rows:
        row["inquiries"] = dict(facts=dict(ew=-3))
    rows[3]["sec50"] = 5
    result = paired(rows,2025)
    assert result["full"] == {"PRICE":1,"ETF":1}
    assert len(result["groups"]) == 1 and result["groups"][0]["counts"]["new_false"] == 1
    rows[4]["close"] = 100
    assert paired(rows,2025)["groups"][0]["counts"]["new_hit"] == 1
    rows[2]["sec50"] = None
    assert paired(rows,2025)["full"] == {"PRICE":1}
