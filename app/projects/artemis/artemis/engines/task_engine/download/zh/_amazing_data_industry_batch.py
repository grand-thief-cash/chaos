from __future__ import annotations

import os
import re
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Tuple

import pandas as pd

from artemis.core import TaskContext


_SAFE_CODE = re.compile(r"^[A-Za-z0-9._-]+$")
_CACHE_ERROR_MARKERS = (
    "hdf",
    "pytables",
    "items_variety",
    "problems appending",
    "does not exist in node",
    "cannot find the correct atom type",
)


def _is_cache_error(exc: Exception) -> bool:
    text = str(exc).lower()
    return any(marker in text for marker in _CACHE_ERROR_MARKERS)


def _cache_paths(cache_dir: str, dataset: str, code: str) -> List[Path]:
    if not _SAFE_CODE.fullmatch(code):
        return []
    root = Path(cache_dir).resolve()
    # The second form is the exact legacy path produced before the trailing
    # separator fix. Both candidates stay within the known cache namespace.
    candidates = [
        root / "infodata" / dataset / f"{code}.h5",
        Path(str(root) + "infodata") / dataset / f"{code}.h5",
    ]
    return list(dict.fromkeys(candidates))


def quarantine_corrupt_cache(
    ctx: TaskContext,
    cache_dir: str,
    dataset: str,
    codes: List[str],
    exc: Exception,
) -> List[str]:
    if not _is_cache_error(exc):
        return []
    text = str(exc).lower()
    matched = [code for code in codes if code.lower() in text]
    if not matched and len(codes) == 1:
        matched = list(codes)
    moved: List[str] = []
    for code in matched:
        for path in _cache_paths(cache_dir, dataset, code):
            if not path.is_file():
                continue
            quarantine = path.with_name(
                f"{path.name}.corrupt.{time.time_ns()}"
            )
            os.replace(path, quarantine)
            moved.append(str(quarantine))
            if ctx.logger:
                ctx.logger.warning({
                    "event": "amazing_data_cache_quarantined",
                    "dataset": dataset,
                    "code": code,
                    "cache_path": str(path),
                    "quarantine_path": str(quarantine),
                    "error": str(exc),
                    "run_id": ctx.run_id,
                })
    return moved


def fetch_industry_frames(
    ctx: TaskContext,
    fetcher: Callable[..., Any],
    *,
    dataset: str,
    codes: List[str],
    cache_dir: str,
    date_kwargs: Dict[str, Any],
) -> Tuple[Dict[str, pd.DataFrame], List[Dict[str, str]]]:
    """Retry a batch, split failures, and preserve all successful siblings."""
    params = ctx.params or {}
    attempts = min(max(int(params.get("sdk_retry_attempts", 3)), 1), 6)
    initial_backoff = max(
        float(params.get("sdk_retry_initial_backoff_seconds", 2)), 0.0,
    )
    max_backoff = max(
        float(params.get("sdk_retry_max_backoff_seconds", 30)),
        initial_backoff,
    )

    def fetch_group(group: List[str]) -> Tuple[Dict[str, pd.DataFrame], List[Dict[str, str]]]:
        last_error: Exception = RuntimeError("industry batch did not run")
        for attempt in range(1, attempts + 1):
            try:
                raw = fetcher(
                    group,
                    local_path=cache_dir,
                    is_local=False,
                    **date_kwargs,
                )
                if not isinstance(raw, dict):
                    raise ValueError(
                        f"{dataset} returned {type(raw).__name__}, expected dict"
                    )
                normalized = {
                    str(code): frame for code, frame in raw.items()
                    if isinstance(frame, pd.DataFrame)
                }
                empty = [
                    code for code in group
                    if code not in normalized or normalized[code].empty
                ]
                if empty:
                    raise ValueError(
                        f"{dataset} returned no rows for codes {empty}"
                    )
                return normalized, []
            except Exception as exc:
                last_error = exc
                quarantine_corrupt_cache(
                    ctx, cache_dir, dataset, group, exc,
                )
                if ctx.logger:
                    ctx.logger.warning({
                        "event": "amazing_data_industry_batch_failed",
                        "dataset": dataset,
                        "codes": group,
                        "attempt": attempt,
                        "max_attempts": attempts,
                        "error": str(exc),
                        "run_id": ctx.run_id,
                    })
                if attempt < attempts:
                    delay = min(
                        initial_backoff * (2 ** (attempt - 1)), max_backoff,
                    )
                    if delay:
                        time.sleep(delay)

        if len(group) == 1:
            return {}, [{"code": group[0], "error": str(last_error)}]

        middle = len(group) // 2
        if ctx.logger:
            ctx.logger.warning({
                "event": "amazing_data_industry_batch_split",
                "dataset": dataset,
                "codes": group,
                "left_size": middle,
                "right_size": len(group) - middle,
                "run_id": ctx.run_id,
            })
        left_rows, left_failures = fetch_group(group[:middle])
        right_rows, right_failures = fetch_group(group[middle:])
        return (
            {**left_rows, **right_rows},
            [*left_failures, *right_failures],
        )

    return fetch_group(list(dict.fromkeys(codes)))
