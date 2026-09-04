"""Bounded task-level retries for transient AmazingData query failures."""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from typing import Any, TypeVar

from artemis.core import TaskContext


T = TypeVar("T")

AMAZING_DATA_RETRY_PARAM_KEYS = (
    "amazing_data_query_max_attempts",
    "amazing_data_query_initial_backoff_seconds",
    "amazing_data_query_max_backoff_seconds",
)


def forwarded_amazing_data_retry_params(params: Mapping[str, Any]) -> dict[str, Any]:
    """Copy only explicitly configured retry settings into a child spec."""
    return {
        key: params[key]
        for key in AMAZING_DATA_RETRY_PARAM_KEYS
        if key in params
    }


def _retry_settings(ctx: TaskContext) -> tuple[int, float, float]:
    params = ctx.params or {}
    try:
        max_attempts = int(params.get("amazing_data_query_max_attempts", 3))
        initial_backoff = float(
            params.get("amazing_data_query_initial_backoff_seconds", 5.0)
        )
        max_backoff = float(
            params.get("amazing_data_query_max_backoff_seconds", 60.0)
        )
    except (TypeError, ValueError) as exc:
        raise ValueError(f"invalid AmazingData retry configuration: {exc}") from exc

    if max_attempts < 1:
        raise ValueError("amazing_data_query_max_attempts must be at least 1")
    if initial_backoff < 0:
        raise ValueError(
            "amazing_data_query_initial_backoff_seconds must be non-negative"
        )
    if max_backoff < initial_backoff:
        raise ValueError(
            "amazing_data_query_max_backoff_seconds must be greater than or equal "
            "to amazing_data_query_initial_backoff_seconds"
        )
    return max_attempts, initial_backoff, max_backoff


def call_amazing_data_with_retry(
    ctx: TaskContext,
    label: str,
    operation: Callable[[], T],
) -> T:
    """Retry a complete SDK call after its own immediate retries are exhausted."""
    max_attempts, initial_backoff, max_backoff = _retry_settings(ctx)

    for attempt in range(1, max_attempts + 1):
        try:
            result = operation()
            if attempt > 1:
                ctx.logger.info({
                    "event": "amazing_data_query_recovered",
                    "label": label,
                    "attempt": attempt,
                    "max_attempts": max_attempts,
                    "run_id": ctx.run_id,
                })
            return result
        except Exception as exc:
            if attempt >= max_attempts:
                ctx.logger.warning({
                    "event": "amazing_data_query_retries_exhausted",
                    "label": label,
                    "attempt": attempt,
                    "max_attempts": max_attempts,
                    "error": str(exc),
                    "run_id": ctx.run_id,
                })
                raise

            delay = min(initial_backoff * (2 ** (attempt - 1)), max_backoff)
            ctx.logger.warning({
                "event": "amazing_data_query_retry",
                "label": label,
                "attempt": attempt,
                "max_attempts": max_attempts,
                "next_delay_seconds": delay,
                "error": str(exc),
                "run_id": ctx.run_id,
            })
            if delay > 0:
                time.sleep(delay)

    raise RuntimeError("unreachable AmazingData retry state")
