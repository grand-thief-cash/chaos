from __future__ import annotations

import re
from io import StringIO
from typing import Any, Dict, Iterable, List

import pandas as pd
import requests

from artemis.engines.task_engine.download.risk_download_utils import (
    date_string,
    incremental_start_date,
    optional_number,
)


def opportunity_start_date(
    params: Dict[str, Any],
    last_update: Any,
    default: str = "2015-01-01",
) -> str:
    """Resolve an incremental cursor, with an explicit one-off backfill override.

    Scheduled jobs do not set ``backfill_start_date`` and therefore keep their
    normal last-update cursor.  A manual backfill can set the override without
    changing the cron configuration or deleting already stored observations.
    """
    backfill_start = date_string((params or {}).get("backfill_start_date"))
    if backfill_start:
        return backfill_start
    return incremental_start_date(
        (params or {}).get("start_date"),
        last_update,
        default,
    )


def observation_date(value: Any) -> str:
    """Normalize daily values and Chinese YYYY/MM month labels to period end."""
    text = str(value or "").strip()
    match = re.fullmatch(r"(\d{4})年?(\d{1,2})(?:月|月份)?", text)
    if not match:
        match = re.fullmatch(r"(\d{4})(\d{2})", text)
    if match:
        year, month = int(match.group(1)), int(match.group(2))
        if 1 <= month <= 12:
            return pd.Period(f"{year:04d}-{month:02d}", freq="M").end_time.strftime("%Y-%m-%d")
    parsed = pd.to_datetime(value, errors="coerce")
    return "" if pd.isna(parsed) else parsed.strftime("%Y-%m-%d")


def fred_frame(series_id: str, timeout_seconds: float = 30.0) -> pd.DataFrame:
    response = requests.get(
        "https://fred.stlouisfed.org/graph/fredgraph.csv",
        params={"id": series_id},
        timeout=timeout_seconds,
        headers={"User-Agent": "ArtemisOpportunityDiscovery/1.0"},
    )
    response.raise_for_status()
    return pd.read_csv(StringIO(response.text))


def registry_by_code(rows: Iterable[Dict[str, Any]], id_field: str) -> Dict[str, Dict[str, Any]]:
    return {
        str(row.get("series_code") or row.get("spot_code") or "").strip(): {
            **row,
            id_field: int(row[id_field]),
        }
        for row in rows
        if row.get(id_field) is not None
        and str(row.get("series_code") or row.get("spot_code") or "").strip()
        and row.get("enabled", True)
    }


def frame_rows(
    frame: Any,
    *,
    date_field: str,
    value_fields: Dict[str, str],
    identities: Dict[str, Dict[str, Any]],
    id_field: str,
    date_output_field: str,
    value_output_field: str,
    start_dates: Dict[int, str],
    end_date: str,
    extra: Dict[str, Any] | None = None,
) -> List[Dict[str, Any]]:
    if not isinstance(frame, pd.DataFrame) or frame.empty:
        return []
    result: List[Dict[str, Any]] = []
    for record in frame.to_dict("records"):
        date = observation_date(record.get(date_field))
        if not date or (end_date and date > end_date):
            continue
        for code, source_field in value_fields.items():
            identity = identities.get(code)
            if identity is None:
                continue
            identity_id = int(identity[id_field])
            if date < start_dates.get(identity_id, ""):
                continue
            value = optional_number(record.get(source_field))
            if value is None:
                continue
            result.append({
                id_field: identity_id,
                date_output_field: date,
                value_output_field: value,
                "extra_json": {
                    "source_field": source_field,
                    **(extra or {}),
                },
            })
    return result
