from datetime import timedelta

from aegis.domain.macro_release import observation, append_vintages, utc_time
from aegis.domain.us_macro_evidence import macro_evidence, PAIRS


def release(name="CPI_MOM", month=2, actual=0, late=False):
    period = f"2024-0{month}"
    when = utc_time(f"2024-0{month+1}-09T12:00:00Z")
    rows = []
    for key, value in zip(PAIRS[name], (2, actual)):
        for offset, result in ((1 if late else -1, None), (2, value)):
            row = observation(key, when, when+timedelta(seconds=offset), "test", result, 1, 1, period)
            if key.startswith("NFP"):
                row["unit"] = "thousand_persons"
            rows.append(row)
    return rows


def test_cutoff_and_revision():
    now = utc_time("2024-03-09T13:00:00Z")
    rows = release(month=1) + release()
    journal = append_vintages([], rows)
    assert macro_evidence(journal, now)[0]["status"] == "CONTINUING"
    corrected = dict(rows[-1], actual=2, received_at=now.isoformat())
    journal = append_vintages(journal, [corrected])
    assert macro_evidence(journal, now-timedelta(seconds=1))[0]["status"] == "CONTINUING"
    view = macro_evidence(journal, now)[0]
    assert view["status"] == "ENDED"
    core = view["recent"][0]["sides"][1]
    assert core["revisions"] == 1 and core["available"] == now.isoformat()
    assert macro_evidence(journal, now+timedelta(days=50))[0]["status"] == "STALE"


def test_jobs_direction_and_missing_forecast():
    now = utc_time("2024-03-09T13:00:00Z")
    for value, late, status in [(2, False, "OPEN"), (0, False, "NO_SPLIT"), (2, True, "INSUFFICIENT")]:
        journal = append_vintages([], release("JOBS", actual=value, late=late))
        assert macro_evidence(journal, now)[2]["status"] == status
    journal[-1]["reference_period"] = "2024-01"
    assert macro_evidence(journal, now)[2]["status"] == "INSUFFICIENT"
