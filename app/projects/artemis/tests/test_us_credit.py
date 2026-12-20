from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
import requests

from artemis.services.us_credit import high_yield


def test_disabled_until_approved(monkeypatch, tmp_path):
    monkeypatch.setenv('HOME',str(tmp_path))
    monkeypatch.delenv("ARTEMIS_HY_INTERNAL_USE", raising=False)
    assert high_yield()[1] == "DISABLED"
    monkeypatch.setenv("ARTEMIS_HY_INTERNAL_USE", "1")
    monkeypatch.delenv("FRED_API_KEY", raising=False)
    assert high_yield()[1] == "MISSING_KEY"


@pytest.mark.parametrize("code,state", [(200, "AVAILABLE"), (403, "ACCESS_DENIED"),
                                         (402, "PAYMENT_REQUIRED"), (429, "RATE_LIMITED")])
def test_hy_no_paid_retry_and_no_secrets(monkeypatch, code, state):
    monkeypatch.setenv("ARTEMIS_HY_INTERNAL_USE", "1")
    monkeypatch.setenv("FRED_API_KEY", "secret-value")
    calls = []
    def fetch(url, **kwargs):
        calls.append(kwargs["params"]["series_id"])
        return SimpleNamespace(status_code=code, json=lambda: {"count": 2, "observations": [
            {"date":"2026-10-09", "value":"5.8"}, {"date":"2026-10-12", "value":"."}]})
    result, status = high_yield(get=fetch, clock=lambda: datetime(2026, 10, 15, tzinfo=timezone.utc))
    assert calls == ["BAMLH0A0HYM2"] and status == state and "secret-value" not in str(result)
    if code == 200:
        assert len(result) == 1 and result[0]["value"] == 5.8 and result[0]["unit"] == "percent"
    else:
        assert not result
    def fail(*a, **kw):
        raise requests.Timeout("secret-value")
    assert high_yield(get=fail) == ([], "UNAVAILABLE")


def test_credit_rejection_does_not_rollback_primary(monkeypatch):
    from artemis.consts import DeptServices
    from artemis.services.observation_sink import OBSERVATION_SINK
    from artemis.engines.task_engine.download.us_risk import USRiskRefresh
    ctx = SimpleNamespace(stats={}, dept_http={DeptServices.PHOENIXA: object()})
    batches = []

    def write(client, path, rows):
        batches.append([r["metric"] for r in rows])
        if len(batches) > 1:
            raise ValueError("old schema")
        return 1, 1

    monkeypatch.setattr(OBSERVATION_SINK, "write", write)
    USRiskRefresh().sink(ctx, [{"metric":"SPX"}, {"metric":"HY_OAS"}])
    assert batches == [["SPX"], ["HY_OAS"]]
    assert ctx.stats["inserted_count"] == 1 and ctx.stats["hy_status"] == "SINK_FAILED"
