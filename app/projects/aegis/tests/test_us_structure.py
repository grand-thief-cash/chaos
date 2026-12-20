from datetime import date
from decimal import Decimal

import pytest

from aegis.application.us_benchmark import compare, END, START
from aegis.application.us_research import ETF_POOL
from aegis.application.us_structure import structure, analyze, turnover
from aegis.domain.us_cash_calendar import previous_cash_session
from aegis.domain.us_etf_input import COLUMNS


def dataset(count):
    day = date(2026, 11, 27)
    prices = {}
    for i in range(count):
        for k in ETF_POOL:
            prices[k, day] = Decimal(500-i*(2 if k == 'XLK' else 1)), Decimal(1), Decimal(0), None
        day = previous_cash_session(day)
    return prices


def test_full_pool_and_partial_history():
    prices = dataset(100)
    result = structure(prices, 'v1', 'fixture', 'local')
    assert result["sec50"] == 11 and result["sec200"] is None
    assert result["leaders"] == ["XLK"]
    assert result["turnover"]["pct"] == 0
    xlk = next(r for r in result["rows"] if r["symbol"] == "XLK")
    assert xlk["rank"] == 1 and xlk["rs60"] > 0
    assert xlk["medium"] == "UP" and xlk["long"] == "UNKNOWN"
    del prices['XLC', date(2026, 11, 27)]
    partial = structure(prices, 'v1', 'fixture', 'local')
    assert partial["sec50"] is partial["leaders"] is None
    assert all(r["rank"] is None for r in partial["rows"])


def test_unknown_actions_and_incomplete_source():
    data = dataset(100)
    for key, row in data.items():
        data[key] = row[0], row[1], None, None
    result = structure(data, 'v', 'fixture', 'local')
    assert all(r["status"] == "RAW_ONLY" and r["rs20"] is None for r in result["rows"])
    assert turnover({"A","B","C"}, {"B","C","D"})["pct"] == 50
    assert turnover(None, set())["status"] == "UNKNOWN"
    assert turnover(set(), set())["status"] == "EMPTY"


def test_csv_preview():
    src = ",".join(COLUMNS)+"\n2026-11-27,SPY,USD,RAW_CLOSE,100,1,0,fixture,v1,2026-11-27T18:01Z,local"
    assert analyze(src, "fixture", "local")["rows"][0]["count"] == 1
    with pytest.raises(ValueError):
        analyze(src, "fixture", "other")


def test_experiment_rejects_gaps_and_groups_simultaneous_breaks():
    days = [END]
    while days[-1] > START:
        days.append(previous_cash_session(days[-1]))
    values = [(d, Decimal(100)) for d in reversed(days)]
    values[-3] = (values[-3][0], Decimal(94))
    result = compare(values)
    assert result["evaluated"] == 2476 and result["counts"]["prior"] == 1
    assert result["counts"]["short"] == 1 and result["counts"]["extra"] == 0
    with pytest.raises(ValueError):
        compare(values[:400]+values[401:])


@pytest.mark.asyncio
async def test_journal_uses_visible_actions_and_does_not_rewrite_old_view():
    from datetime import datetime, timezone
    from aegis.application.us_structure import recorded

    day = date(2026, 11, 27)
    row = dict(metric="ETF_CLOSE", source="tiingo", frequency="daily", provider_identity="SPY",
               observation_date=day.isoformat(), unit="usd_per_share", observation_id="first",
               first_seen_at="2026-11-27T20:00Z", received_at="2026-11-27T20:00Z", value=100,
               raw_payload={"source_row":dict(price_type="RAW_CLOSE", currency="USD", splitFactor=1, divCash=0)})

    class Feed:
        async def _pages(self, *args):
            return [row, dict(row, observation_id="revision", value=101, received_at="2026-11-28T03:00Z")]

    first = await recorded(Feed(), None, day, datetime(2026,11,28,2,tzinfo=timezone.utc))
    latest = await recorded(Feed(), None, day, datetime(2026,11,28,4,tzinfo=timezone.utc))
    assert first["evidence"]["SPY"] == "first" and first["rows"][0]["close"] == 100
    assert latest["evidence"]["SPY"] == "revision" and latest["rows"][0]["close"] == 101
    assert first["leaders"] is None and latest["leaders"] is None
