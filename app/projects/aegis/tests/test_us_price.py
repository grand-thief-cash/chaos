from datetime import date
from decimal import Decimal

import httpx
import pytest

from aegis.application.us_price_report import price_report
from aegis.application.us_risk_service import USRiskService
from aegis.domain.us_price import indicators


def compute(values):
    return indicators(list(range(len(values))), list(map(Decimal, values)))


@pytest.mark.parametrize("idx,size", [(0, 29), (1, 66), (2, 234)])
def test_warmup_strict_direction_and_today(idx, size):
    prices = list(range(1, size+1))
    assert compute(prices[:-1])["trends"][idx]["missing"] == 1
    assert compute(prices)["trends"][idx]["direction"] == "UP"
    assert compute(prices[::-1])["trends"][idx]["direction"] == "DOWN"
    assert compute([5]*size)["trends"][idx]["direction"] == "TRANSITION"
    assert compute(prices[:-1]+[1])["trends"][idx]["direction"] == "TRANSITION"


def test_frozen_lines_do_not_roll_or_count_equality():
    assert compute([100]*11+[101, Decimal("100.5"), Decimal("100.2")])["breakout"] == {
        "state": "HELD", "line": 100, "day": 3, "start": 11}
    assert compute([100]*11+[101, 100])["breakout"]["state"] == "FAILED"
    assert compute([100]*11+[99, 98, 100])["breakdown"] == {
        "state": "FAILED", "line": 100, "day": 3, "start": 11}
    assert compute([100]*11+[99, 98, 99])["breakdown"]["state"] == "HELD"
    assert compute([100]*11+[99]*8)["breakdown"] is None


def test_return_windows_and_drawdown_are_distinct():
    result = compute([200]*23+[100]*19+[110]*20+[121])
    assert result["r20"] == 10
    assert result["previous_r20"] == -45
    assert result["delta_pp"] == 55
    assert result["d63"] == 39.5
    assert result["h10"] == 110
    assert compute([1]*20)["r20"] is None


@pytest.mark.asyncio
async def test_cuts_gap_quote_and_late_revision():
    def row(day, value, seen, quote=False):
        return dict(observation_date="2026-11-"+day, observation_id=str(value), metric="SPX",
                    frequency="quote" if quote else "daily", value=value, unit="index_points",
                    provider_identity=".INX" if quote else "SP500", source="tencent" if quote else "fred",
                    source_at=seen if quote else None, received_at=seen, first_seen_at=seen)

    rows = [row("23", 1, "2026-11-24T04:00Z"), row("25", 2, "2026-11-26T05:00Z"),
            row("27", 3, "2026-11-27T18:20Z", True), row("27", 4, "2026-11-27T18:31Z", True),
            row("27", 5, "2026-11-28T00:30Z"), row("27", 6, "2026-11-28T02:00Z")]

    def handler(request):
        assert request.method == "GET"
        if request.url.path.endswith("/releases"):
            return httpx.Response(200, json={"data":[]})
        if request.url.params["metric"] == "VIX":
            return httpx.Response(503)
        return httpx.Response(200, json=dict(data=rows, has_more=False))

    service = USRiskService("http://test", transport=httpx.MockTransport(handler))
    for i, edition in enumerate(("preliminary", "archive", "latest")):
        result = await price_report(service, date(2026, 11, 27), edition, "2026-11-29T10:00Z")
        assert result["errors"] == {"vix": "UNAVAILABLE"}
        assert result["quote"]["value"] == 3
        assert result["close"]["value"] == [2, 5, 6][i]
        assert result["price"]["count"] == [1, 2, 2][i]
        assert result["daily_current"] == (i != 0)
    for day in (26, 27):
        with pytest.raises(ValueError):
            await price_report(service, date(2026, 11, day), "archive", "2026-11-27T20:00Z")


@pytest.mark.asyncio
async def test_inventory_never_infers_adjustment_and_isolates_bad_bars():
    from datetime import datetime, timezone
    from aegis.application.us_research import session_window
    from aegis.application.us_etf_inventory import inventory

    days = session_window(datetime.now(timezone.utc), 3)

    def handler(request):
        assert request.method == "GET"
        tickers = ["SPY", "RSP", "XLK", "QQQ", "IWM"]
        if request.url.path.endswith("/securities"):
            rows = [dict(symbol=s, security_id=i, market="us", asset_type="stock",
                         status="active", exchange="TEST") for i, s in enumerate(tickers, 1)]
        else:
            params = request.url.params
            assert params["adjust"] == "nf"
            sid = int(params["security_id"])
            if sid == 4:
                return httpx.Response(429)
            rows = [dict(trade_date=d.isoformat(), close=123, symbol=tickers[sid-1], security_id=sid)
                    for d in (days[0], days[2])]
            if sid == 2:
                rows = []
            if sid == 3:
                rows[0]["security_id"] = 1
            if sid == 5:
                rows.append(rows[0])
        return httpx.Response(200, json={"data": rows})

    data = await inventory(USRiskService("http://test", transport=httpx.MockTransport(handler)))
    assert data["total_return"] is False
    rows = {row["symbol"]: row for row in data["rows"]}
    assert rows["SPY"]["contiguous"] == 1 and rows["SPY"]["count"] == 2
    assert rows["SPY"]["status"] == "RAW_ONLY"
    assert rows["RSP"]["status"] == "EMPTY"
    assert rows["XLK"]["status"] == rows["IWM"]["status"] == "INVALID"
    assert rows["QQQ"]["status"] == "RATE_LIMITED"
    assert rows["XLE"]["status"] == "UNREGISTERED"


@pytest.mark.parametrize("now,before,expected", [
    (0, -2, "FLAT"), (-2, 0, "NEGATIVE"), (1, -2, "TURNED_POSITIVE"),
    (-2, 1, "TURNED_NEGATIVE"), (3, 3, "UNCHANGED"), (-3, -2, "DOWN_FASTER"),
    (-1, -2, "DOWN_SLOWER"), (2, 1, "UP_FASTER"), (1, 2, "UP_SLOWER"),
])
def test_momentum(now, before, expected):
    from aegis.domain.us_price import momentum
    assert momentum(now, before) == expected
