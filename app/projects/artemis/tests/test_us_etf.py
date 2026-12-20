from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from artemis.services.cpi_release_sources import CaptureState
from artemis.services.us_etf import collect, parse, PILOT

NOW = datetime(2026, 11, 28, 1, 17, tzinfo=timezone.utc)
ROW = dict(date="2026-11-27T00:00:00Z", close=50, adjClose=20, splitFactor=2, divCash=0)


@pytest.mark.parametrize("code,count", [(200, 3), (429, 1), (402, 1), (403, 1)])
def test_limit_and_single_attempt(monkeypatch, code, count):
    calls = []
    state = CaptureState()
    monkeypatch.setenv("ARTEMIS_TIINGO_PERSONAL", "pilot")
    monkeypatch.setenv("TIINGO_API_TOKEN", "private_token")
    def get(url, **kwargs):
        calls.append(url)
        return SimpleNamespace(status_code=code, json=lambda: [ROW])
    rows, status = collect(state, clock=lambda: NOW, get=get)
    assert not collect(state, clock=lambda: NOW, get=get)[0]
    assert len(calls) == count and "private_token" not in str((calls, status, rows))
    if code == 200:
        assert tuple(r["provider_identity"] for r in rows) == PILOT
        assert rows[0]["value"] == 50
        assert rows[0]["raw_payload"]["source_row"]["splitFactor"] == 2
    else:
        assert not rows


@pytest.mark.parametrize("row", [dict(ROW, divCash=None), dict(ROW, close=-1),
                                  dict(ROW, splitFactor=0), dict(ROW, divCash="NaN")])
def test_no_imputation(row):
    with pytest.raises((ValueError, TypeError)):
        parse("SPY", [row], NOW, datetime(2026, 11, 27).date(), NOW.date())
