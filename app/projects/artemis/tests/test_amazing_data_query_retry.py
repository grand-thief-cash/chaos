from __future__ import annotations

from typing import cast

import pytest

from artemis.core import TaskContext
from artemis.engines.task_engine.download.zh import amazing_data_query_retry
from artemis.engines.task_engine.download.zh.amazing_data_query_retry import (
    call_amazing_data_with_retry,
    forwarded_amazing_data_retry_params,
)


class _Logger:
    def __init__(self):
        self.messages = []

    def info(self, message):
        self.messages.append(message)

    def warning(self, message):
        self.messages.append(message)


class _Ctx:
    def __init__(self, params):
        self.params = params
        self.run_id = "retry-run"
        self.logger = _Logger()


def _ctx(params) -> TaskContext:
    return cast(TaskContext, cast(object, _Ctx(params)))


def test_complete_sdk_call_recovers_without_changing_result(monkeypatch):
    calls = []
    delays = []
    expected = {"unchanged": "sdk-result"}

    def operation():
        calls.append(len(calls) + 1)
        if len(calls) < 3:
            raise Exception("查询失败")
        return expected

    monkeypatch.setattr(amazing_data_query_retry.time, "sleep", delays.append)
    ctx = _ctx({
        "amazing_data_query_max_attempts": 4,
        "amazing_data_query_initial_backoff_seconds": 2,
        "amazing_data_query_max_backoff_seconds": 10,
    })

    result = call_amazing_data_with_retry(ctx, "right_issue", operation)

    assert result is expected
    assert calls == [1, 2, 3]
    assert delays == [2.0, 4.0]
    assert ctx.logger.messages[-1]["event"] == "amazing_data_query_recovered"
    assert ctx.logger.messages[-1]["attempt"] == 3


def test_exhausted_attempts_raise_last_sdk_error_without_final_sleep(monkeypatch):
    delays = []
    failures = []

    def operation():
        error = RuntimeError(f"failure-{len(failures) + 1}")
        failures.append(error)
        raise error

    monkeypatch.setattr(amazing_data_query_retry.time, "sleep", delays.append)
    ctx = _ctx({
        "amazing_data_query_max_attempts": 3,
        "amazing_data_query_initial_backoff_seconds": 3,
        "amazing_data_query_max_backoff_seconds": 5,
    })

    with pytest.raises(RuntimeError, match="failure-3") as caught:
        call_amazing_data_with_retry(ctx, "balance_sheet", operation)

    assert caught.value is failures[-1]
    assert delays == [3.0, 5.0]
    assert ctx.logger.messages[-1]["event"] == "amazing_data_query_retries_exhausted"


@pytest.mark.parametrize(
    "params, message",
    [
        ({"amazing_data_query_max_attempts": 0}, "must be at least 1"),
        (
            {"amazing_data_query_initial_backoff_seconds": -1},
            "must be non-negative",
        ),
        (
            {
                "amazing_data_query_initial_backoff_seconds": 10,
                "amazing_data_query_max_backoff_seconds": 5,
            },
            "must be greater than or equal",
        ),
        ({"amazing_data_query_max_attempts": "bad"}, "invalid"),
    ],
)
def test_invalid_retry_configuration_fails_closed(params, message):
    with pytest.raises(ValueError, match=message):
        call_amazing_data_with_retry(_ctx(params), "income", lambda: None)


def test_parent_forwards_only_explicit_retry_settings():
    params = {
        "start_date": "2010-01-01",
        "amazing_data_query_max_attempts": 6,
        "amazing_data_query_initial_backoff_seconds": 10,
        "amazing_data_query_max_backoff_seconds": 120,
    }

    forwarded = forwarded_amazing_data_retry_params(params)

    assert forwarded == {
        "amazing_data_query_max_attempts": 6,
        "amazing_data_query_initial_backoff_seconds": 10,
        "amazing_data_query_max_backoff_seconds": 120,
    }
    assert "start_date" not in forwarded
