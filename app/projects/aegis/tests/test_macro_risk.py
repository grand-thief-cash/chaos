from datetime import datetime, timedelta, timezone
import pytest
from aegis.domain.macro_risk import evaluate, price_factor, cpi_factor
from aegis.application.macro_risk_service import MacroRiskService


def row(code, value, day, source="eastmoney", frequency="daily", meta=None):
    return dict(
        series_code=code,
        value=value,
        source=source,
        observed_at=day.isoformat(),
        received_at=day.isoformat(),
        frequency=frequency,
        metadata=meta or {},
    )


def test_yield_change_is_basis_points():
    now = datetime(2026, 10, 16, tzinfo=timezone.utc)
    rows = [
        row("US10Y_DAILY", 4.0, now - timedelta(days=1)),
        row("US10Y_DAILY", 4.2, now),
    ]
    f = price_factor(rows, "US10Y", "10Y", "US10Y_QUOTE", "US10Y_DAILY")
    assert f["metrics"][0]["value"] == 20 and f["level"] == "ELEVATED"


def test_brent_settlement_and_spot_are_not_spliced():
    now = datetime(2026, 10, 16, tzinfo=timezone.utc)
    rows = [
        row(
            "BRENT_QUOTE", 84, now, frequency="quote", meta={"previous_settlement": 80}
        ),
        row("BRENT_DAILY", 120, now - timedelta(days=1), "fred"),
        row("BRENT_DAILY", 126, now, "fred"),
    ]
    f = price_factor(rows, "BRENT", "Brent", "BRENT_QUOTE", "BRENT_DAILY")
    assert f["value"] == 84
    assert f["metrics"][0]["value"] == 5 and f["metrics"][0]["name"] == "较昨结"
    assert f["metrics"][1]["value"] == 5


def test_restart_and_retry_keep_identical_snapshot_id():
    now = datetime(2026, 10, 16, tzinfo=timezone.utc)
    rows = [row("US10Y_DAILY", 5.09, now)]
    assert (
        evaluate(rows, now)["snapshot_id"]
        == evaluate(rows, now + timedelta(hours=1))["snapshot_id"]
    )


def test_missing_month_cannot_be_used_as_previous_month():
    now = datetime(2026, 9, 1, tzinfo=timezone.utc)
    old = datetime(2026, 7, 1, tzinfo=timezone.utc)
    rows = [
        row(c, v, t, "fred", "monthly")
        for c in ["CPI_HEADLINE_SA", "CPI_CORE_SA", "CPI_HEADLINE_NSA", "CPI_CORE_NSA"]
        for v, t in [(100, old), (102, now)]
    ]
    f = cpi_factor(rows)
    assert next(m for m in f["metrics"] if m["name"] == "核心环比")["value"] is None


def test_provider_histories_do_not_mix():
    now = datetime(2026, 10, 16, tzinfo=timezone.utc)
    rows = [
        row("US10Y_DAILY", 4, now - timedelta(days=i), "fred") for i in range(1, 10)
    ] + [row("US10Y_DAILY", 5, now)]
    f = price_factor(rows, "US10Y", "10Y", "US10Y_QUOTE", "US10Y_DAILY")
    assert f["metrics"] == []


@pytest.mark.asyncio
async def test_worker_failure_is_reported_without_overwriting_snapshot():
    service = MacroRiskService("http://example.invalid")

    async def rows():
        raise RuntimeError("unavailable")

    service.rows = rows
    with pytest.raises(RuntimeError):
        await service.tick()
    assert service.last_success is None
