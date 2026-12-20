import httpx
import pytest

from aegis.api import create_app
from aegis.application.us_research import capabilities
from aegis.application.us_risk_service import USRiskService
from aegis.config import AppConfig, DomesticMarketConfig, IndexConfig

DAY = "2026-11-27"  # Friday after Thanksgiving, 13:00 ET close
ASOF = "2026-11-29T20:00:00Z"


def fact(code, available, *, day=DAY, source_at=None, value=100):
    source, instrument = ("cboe", "VIX") if code == "VIX" else (
        ("tencent", ".INX") if source_at else ("fred", "SP500"))
    return dict(metric=code, frequency="quote" if source_at else "daily",
                provider_identity=instrument, source=source, value=value, unit="index_points",
                observation_id=available, observation_date=day, source_at=source_at,
                first_seen_at=available, received_at=available)


def service(rows, failure=None):
    def handler(request):
        assert request.method == "GET"
        q = request.url.params
        if failure and q["metric"] == "VIX":
            return failure(q)
        return httpx.Response(200, json=dict(data=rows, has_more=False))
    return USRiskService("http://test", transport=httpx.MockTransport(handler))


@pytest.mark.asyncio
async def test_early_close_holiday_and_revision_never_replace_initial_quote():
    q = fact("SPX", DAY+"T18:30:00Z", source_at=DAY+"T18:20:00Z")
    late = fact("SPX", DAY+"T18:31:00Z", source_at=DAY+"T18:29:00Z", value=111)
    before = fact("SPX", DAY+"T17:59:00Z", source_at=DAY+"T17:59:00Z", value=111)
    daily = fact("SPX","2026-11-28T01:30:00Z")
    revised = fact("SPX","2026-11-28T04:30:00Z", value=103)
    vix = fact("VIX", "2026-11-26T05:00:00Z", day="2026-11-25")
    holiday = fact("VIX","2026-11-26T21:00:00Z", day="2026-11-26")
    result = await capabilities(service([late, before, revised, q, daily, holiday, vix]), ASOF, 2)
    first, previous = result["sessions"]
    assert first["preliminary"] == DAY+"T13:30:00-05:00"
    assert first["quote"]["id"] == q["observation_id"]
    assert first["quote_matches_first_daily"] is True
    assert first["spx"]["status"] == "ON_TIME"
    assert first["vix_at_archive"] == previous["session"] == "2026-11-25"
    assert first["vix"]["status"] == "MISSING"
    assert len(set(result["etf_pool"])) == 15


@pytest.mark.asyncio
async def test_future_receipt_hidden_and_late_daily_not_on_time():
    daily = fact("SPX", DAY+"T19:30:00Z")
    daily["received_at"] = "2026-11-28T01:30:01Z"
    svc = service([daily])
    initial = await capabilities(svc, DAY+"T18:05:00Z", 1)
    assert initial["summary"]["quote"]["due"] == 0
    assert initial["sessions"][0]["spx"] == {"status": "PENDING"}
    archive = await capabilities(svc, "2026-11-28T01:30:00Z", 1)
    assert archive["sessions"][0]["spx"] == {"status": "MISSING"}
    late = await capabilities(svc, ASOF, 1)
    assert late["summary"]["spx"]["late"] == 1
    assert late["summary"]["spx"]["on_time"] == 0


@pytest.mark.asyncio
async def test_bad_quote_is_not_a_confirmed_close_and_feed_isolation():
    q = fact("SPX", DAY+"T18:20:01Z", source_at=DAY+"T18:19:00Z", value=99)
    daily = fact("SPX", DAY+"T20:00:00Z")
    for code, reason in [(429, "RATE_LIMITED"), (503, "UNAVAILABLE")]:
        result = await capabilities(service([q, daily], lambda _: httpx.Response(code)), ASOF, 1)
        assert result["errors"] == {"vix": reason}
        assert result["sessions"][0]["quote_matches_first_daily"] is False
        assert result["summary"]["vix"]["on_time"] is None
        assert result["summary"]["spx"]["on_time"] == 1


@pytest.mark.asyncio
async def test_reject_truncated_or_repeated_pages():
    def page(q):
        return httpx.Response(200, json=dict(data=[], has_more=True,
                             next_offset=int(q.get("offset", 0))+1, as_of=q["as_of"]))
    result = await capabilities(service([], page), ASOF)
    assert result["errors"]["vix"] == "INCOMPLETE"
    result = await capabilities(service([], lambda _: httpx.Response(200, json={})), ASOF)
    assert result["errors"]["vix"] == "INVALID"


@pytest.mark.asyncio
async def test_route_limits_timezone_and_daylight_saving():
    cfg = AppConfig(domestic_market=DomesticMarketConfig(indices=[
        IndexConfig(exchange="SH", symbol="000300", name="CSI300")]))
    app = create_app(cfg)
    app.state.us_risk_service = service([])
    url = "/api/v1/research/us/capabilities"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://app") as client:
        for params in [{"days": 0}, {"days": 21}, {"as_of": "2026-03-01T10:00:00"},
                       {"as_of": "2099-01-01T10:00:00Z"}]:
            assert (await client.get(url, params=params)).status_code == 422
        response = await client.get(url, params={"as_of": "2026-03-09T21:00:00Z", "days": 2})
        assert response.headers["cache-control"] == "no-store"
        monday, friday = response.json()["sessions"]
        assert monday["archive"] == "2026-03-09T20:30:00-04:00"
        assert friday["close"] == "2026-03-06T16:00:00-05:00"
