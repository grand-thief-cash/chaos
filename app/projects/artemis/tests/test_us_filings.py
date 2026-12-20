import json
from datetime import datetime, timedelta, timezone

import pytest

from artemis.services import us_filings as sec


def test_guidance_uses_previous_company_range():
    html = """<table><tr><td>Revenues</td><td>$59.5 to $62.5 billion
    (previously $58.5 to $61.5 billion)</td></tr>
    <tr><td>Adjusted (2) Diluted EPS</td><td>$2.45 to $2.65 (previously $2.15 to $2.35)</td></tr></table>"""
    rev, eps = sec.guidance(html)
    assert rev["delta"] == "1.0" and eps["delta"] == "0.30"
    assert eps["unit"] == "USD/share non-GAAP" and eps["locator"] == "table 1, row 2"
    separate = html.replace("(previously", "</td></tr><tr><td>(previously")
    assert sec.guidance(separate)[1]["locator"] == "table 1, row 3-4"
    assert sec.guidance(html * 2) == []
    assert sec.guidance(html.replace("previously", "consensus")) == []


def test_access_limit_is_terminal(tmp_path):
    calls = []

    def fetch(url):
        calls.append(url)
        raise sec.Blocked()

    now = datetime.now(timezone.utc)
    assert sec.refresh(fetch, tmp_path, now) == "ACCESS_LIMIT"
    assert sec.refresh(fetch, tmp_path, now + timedelta(minutes=20)) == "RECENT"
    assert len(calls) == 1
    assert json.loads((tmp_path/"latest.json").read_text())["items"][-1]["status"] == "NOT_POLLED"


def test_version_check_and_retrieval(tmp_path, monkeypatch):
    monkeypatch.setattr(sec, "WATCH", {"PFE": 78003})
    acc = "0000078003-24-000155"
    base = "/Archives/edgar/data/78003/000007800324000155/"
    rows = dict(form=["8-K", "8-K/A"], items=["12.02", "2.02, 9.01"], accessionNumber=["", acc],
                acceptanceDateTime=["", "2024-07-30T15:00:00Z"])
    calls = []

    def index(path):
        return f'<table class="tableFile"><tr><td></td><td></td><td><a href="{path}">doc</a></td><td>EX-99.1</td></tr></table>'

    def fetch(url):
        calls.append(url)
        if url.endswith(".json"):
            return json.dumps(dict(cik=78003, tickers=["PFE"], filings=dict(recent=rows)))
        if url.endswith("-index.html"):
            return index(base + "ex.htm")
        assert url == sec.SEC + base + "ex.htm"
        return b"<html>text not stored</html>"

    for unsafe in ["https://external.example/link.htm", base + "../file.htm", base + "file.htm?redirect"]:
        with pytest.raises(ValueError):
            sec.exhibit(index(unsafe), base)
    now = datetime.now(timezone.utc)
    assert sec.refresh(fetch, tmp_path, now) == "REVIEW_REQUIRED"
    assert sec.refresh(fetch, tmp_path, now + timedelta(hours=2)) == "REVIEW_REQUIRED"
    assert len(calls) == 4
    assert "text not stored" not in (tmp_path/"latest.json").read_text()
    assert len(list(tmp_path.glob("*.json"))) == 3


def test_extended_watch_reuses_capex(monkeypatch):
    from artemis.core.config_manager import cfg_mgr
    assert not sec.watchlist("")
    assert sec.watchlist("pilot") == sec.WATCH
    pool = sec.watchlist("extended")
    assert pool["NVDA"] == 1045810 and pool.keys() >= sec.WATCH.keys()
    assert len(set(pool.values())) == len(pool)
    monkeypatch.setattr(cfg_mgr, "task_variant", lambda *_: dict(companies=[dict(symbol="PFE", cik="1")]))
    with pytest.raises(ValueError):
        sec.watchlist("extended")


def test_guidance_basis():
    row = "<table><tr><td>Net sales $10 - $12 million (previously $8 to $10 million)</td></tr></table>"
    assert sec.guidance(row)[0]["unit"] == "USD million"
    assert sec.guidance(row)[0]["delta"] == "2"
    assert not sec.guidance(row.replace("million", "billion", 1))
    assert not sec.guidance(row + row.replace("million", "billion"))
    eps = row.replace("Net sales", "Adjusted EPS").replace(" million", "")
    assert sec.guidance(eps)[0]["unit"] == "USD/share non-GAAP"
    assert not sec.guidance(eps.replace("Adjusted", "GAAP"))
