"""Small read-time summaries for Opportunity Discovery raw observations.

This module deliberately does not persist scores, stages, formulas or signals.
It answers the first useful question for a personal research workbench: what
changed, over which horizon, and how much history is actually available?
"""

from __future__ import annotations

import calendar
from datetime import date, datetime
from typing import Any, Dict, Iterable, List, Optional

from artemis.core import cfg_mgr
from artemis.core.clients.phoenixA_client import PhoenixAClient
from artemis.log.logger import get_logger


logger = get_logger("opportunity_discovery_service")

SUPPORTED_DOMAINS = {"macro", "industry", "spot", "futures", "capex"}

def _build_client() -> PhoenixAClient:
    dept = cfg_mgr.get_dept_services_for_source(None)
    if not dept or not dept.phoenixA:
        raise ValueError("phoenixA service not configured")
    config = dept.phoenixA
    return PhoenixAClient(
        host=config.host,
        port=config.port,
        logger=logger,
        timeout_seconds=getattr(config, "timeout_seconds", 30),
    )


def _parse_date(value: Any) -> Optional[date]:
    text = str(value or "").strip()[:10]
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        return None


def _number(value: Any) -> Optional[float]:
    try:
        result = float(value)
        return result if result == result and result not in (float("inf"), float("-inf")) else None
    except (TypeError, ValueError):
        return None


def _shift_months(value: date, months: int) -> date:
    month_index = value.year * 12 + value.month - 1 - months
    year, zero_based_month = divmod(month_index, 12)
    month = zero_based_month + 1
    source_last_day = calendar.monthrange(value.year, value.month)[1]
    target_last_day = calendar.monthrange(year, month)[1]
    day = target_last_day if value.day == source_last_day else min(value.day, target_last_day)
    return date(year, month, day)


def _point_at_or_before(
    points: List[Dict[str, Any]], target: date
) -> Optional[Dict[str, Any]]:
    for point in reversed(points):
        if point["_date"] <= target:
            return point
    return None


def _point_near_target(
    points: List[Dict[str, Any]], target: date, *, tolerance_days: int
) -> Optional[Dict[str, Any]]:
    point = _point_at_or_before(points, target)
    if point is None or (target - point["_date"]).days > tolerance_days:
        return None
    return point


def _change(
    latest: Dict[str, Any], reference: Optional[Dict[str, Any]]
) -> Optional[Dict[str, Any]]:
    if reference is None:
        return None
    absolute = latest["value"] - reference["value"]
    percent = None
    if reference["value"] != 0:
        percent = absolute / abs(reference["value"]) * 100.0
    direction = "flat"
    if absolute > 1e-12:
        direction = "up"
    elif absolute < -1e-12:
        direction = "down"
    return {
        "reference_date": reference["date"],
        "reference_value": reference["value"],
        "absolute_change": absolute,
        "percent_change": percent,
        "direction": direction,
    }


def build_change_summary(
    rows: Iterable[Dict[str, Any]],
    *,
    date_field: str,
    value_field: str,
    domain: str,
    identity_id: int,
    source: str,
    name: str = "",
    code: str = "",
    unit: str = "",
    note: str = "",
) -> Dict[str, Any]:
    """Build coverage and previous/1m/3m/12m comparisons from raw rows."""
    by_date: Dict[date, Dict[str, Any]] = {}
    for row in rows:
        observation_date = _parse_date(row.get(date_field))
        value = _number(row.get(value_field))
        if observation_date is None or value is None:
            continue
        by_date[observation_date] = {
            "_date": observation_date,
            "date": observation_date.isoformat(),
            "value": value,
        }
    points = [by_date[key] for key in sorted(by_date)]
    if not points:
        return {
            "domain": domain,
            "identity_id": identity_id,
            "source": source,
            "name": name,
            "code": code,
            "unit": unit,
            "coverage": {"row_count": 0, "first_date": None, "latest_date": None, "freshness_days": None},
            "latest": None,
            "direction": "unknown",
            "primary_period": None,
            "changes": {"previous": None, "1m": None, "3m": None, "12m": None},
            "note": note,
        }

    latest = points[-1]
    references = {
        "previous": points[-2] if len(points) > 1 else None,
        "1m": _point_at_or_before(points[:-1], _shift_months(latest["_date"], 1)),
        "3m": _point_at_or_before(points[:-1], _shift_months(latest["_date"], 3)),
        "12m": _point_at_or_before(points[:-1], _shift_months(latest["_date"], 12)),
    }
    changes = {
        period: _change(latest, reference)
        for period, reference in references.items()
    }
    primary_period = next(
        (period for period in ("3m", "1m", "previous") if changes[period]),
        None,
    )
    freshness_days = max(0, (date.today() - latest["_date"]).days)
    normalized_unit = unit.strip().lower()
    if normalized_unit in {"%", "percent", "percentage point", "percentage_point", "百分比"}:
        change_type = "percentage_point"
    elif normalized_unit in {"cny_per_head", "yuan_per_head", "元/头"}:
        change_type = "absolute"
    else:
        change_type = "percent"
    return {
        "domain": domain,
        "identity_id": identity_id,
        "source": source,
        "name": name,
        "code": code,
        "unit": unit,
        "change_type": change_type,
        "coverage": {
            "row_count": len(points),
            "first_date": points[0]["date"],
            "latest_date": latest["date"],
            "freshness_days": freshness_days,
        },
        "latest": {"date": latest["date"], "value": latest["value"]},
        "direction": changes[primary_period]["direction"] if primary_period else "unknown",
        "primary_period": primary_period,
        "changes": changes,
        "note": note,
    }


def _integer(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _capex_point(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    end_date = _parse_date(row.get("end") or row.get("reporting_period"))
    start_date = _parse_date(row.get("start"))
    value = _number(row.get("capex"))
    if end_date is None or start_date is None or value is None:
        return None
    duration_days = _integer(row.get("duration_days")) or (end_date - start_date).days + 1
    form = str(row.get("form") or "").upper()
    fp = "FY" if form == "10-K" else str(row.get("fp") or "").upper()
    period_rules = {
        "Q1": (60, 125, "ytd", "3M YTD"),
        "Q2": (150, 220, "ytd", "6M YTD"),
        "Q3": (235, 315, "ytd", "9M YTD"),
        "FY": (330, 400, "fy", "FY"),
    }
    rule = period_rules.get(fp)
    if rule is None or not rule[0] <= duration_days <= rule[1]:
        return None
    period_kind = str(row.get("period_kind") or rule[2]).lower()
    if period_kind != rule[2]:
        return None
    return {
        "_date": end_date,
        "date": end_date.isoformat(),
        "value": value,
        "start": start_date.isoformat(),
        "end": end_date.isoformat(),
        "duration_days": duration_days,
        "period_kind": period_kind,
        "period_label": str(row.get("period_label") or rule[3]),
        "fiscal_period": fp,
        "fiscal_year": _integer(row.get("fy")),
        "form": form,
        "filed": str(row.get("filed") or ""),
        "tag": str(row.get("tag") or ""),
        "accn": str(row.get("accn") or ""),
    }


def _aligned_capex_reference(
    latest: Dict[str, Any], points: List[Dict[str, Any]]
) -> Optional[Dict[str, Any]]:
    for point in reversed(points):
        if point["_date"] >= latest["_date"]:
            continue
        if point["fiscal_period"] != latest["fiscal_period"]:
            continue
        if point["period_kind"] != latest["period_kind"]:
            continue
        if abs(point["duration_days"] - latest["duration_days"]) > 14:
            continue
        latest_fy = latest.get("fiscal_year")
        point_fy = point.get("fiscal_year")
        if latest_fy is not None and point_fy is not None:
            if point_fy != latest_fy - 1:
                continue
        elif not 330 <= (latest["_date"] - point["_date"]).days <= 400:
            continue
        return point
    return None


def build_capex_change_summary(
    rows: Iterable[Dict[str, Any]],
    *,
    identity_id: int,
    source: str,
    name: str = "",
    code: str = "",
) -> Dict[str, Any]:
    """Compare only the same fiscal period and cumulative duration."""
    by_context: Dict[tuple, Dict[str, Any]] = {}
    for row in rows:
        point = _capex_point(row)
        if point is None:
            continue
        key = (point["_date"], point["fiscal_period"], point["period_kind"])
        by_context[key] = point
    points = sorted(by_context.values(), key=lambda item: item["_date"])
    empty_changes = {"previous": None, "1m": None, "3m": None, "12m": None}
    if not points:
        return {
            "domain": "capex",
            "identity_id": identity_id,
            "source": source,
            "name": name,
            "code": code,
            "unit": "USD",
            "change_type": "percent",
            "coverage": {
                "row_count": 0,
                "first_date": None,
                "latest_date": None,
                "freshness_days": None,
                "freshness_status": "empty",
            },
            "latest": None,
            "direction": "unknown",
            "primary_period": None,
            "changes": empty_changes,
            "comparison_status": "unavailable",
            "comparison_reason": "no canonical fiscal-period CapEx fact",
            "note": "Only canonical fiscal YTD/FY SEC facts are retained for comparison.",
        }

    latest = points[-1]
    reference = _aligned_capex_reference(latest, points[:-1])
    aligned_change = _change(latest, reference)
    changes = {**empty_changes, "12m": aligned_change}
    freshness_days = max(0, (date.today() - latest["_date"]).days)
    latest_payload = {
        key: value for key, value in latest.items() if key != "_date"
    }
    return {
        "domain": "capex",
        "identity_id": identity_id,
        "source": source,
        "name": name,
        "code": code,
        "unit": "USD",
        "change_type": "percent",
        "coverage": {
            "row_count": len(points),
            "first_date": points[0]["date"],
            "latest_date": latest["date"],
            "freshness_days": freshness_days,
            "freshness_status": "stale" if freshness_days > 180 else "current",
        },
        "latest": latest_payload,
        "direction": aligned_change["direction"] if aligned_change else "unknown",
        "primary_period": "12m" if aligned_change else None,
        "changes": changes,
        "comparison_status": "aligned" if aligned_change else "unavailable",
        "comparison_reason": (
            "same fiscal period and cumulative duration"
            if aligned_change
            else "no prior-year fact with the same fiscal period and cumulative duration"
        ),
        "note": "SEC CapEx comparison is fiscal-period aligned; unmatched periods are not compared.",
    }


def _catalog_item(rows: Iterable[Dict[str, Any]], identity_field: str, identity_id: int) -> Dict[str, Any]:
    return next(
        (row for row in rows if int(row.get(identity_field) or 0) == identity_id),
        {},
    )


def get_change_summary(
    *,
    domain: str,
    identity_id: int,
    source: str = "",
    start_date: str = "2015-01-01",
    end_date: str = "",
    client: Optional[PhoenixAClient] = None,
) -> Dict[str, Any]:
    domain = str(domain or "").strip().lower()
    if domain not in SUPPORTED_DOMAINS:
        raise ValueError(f"unsupported opportunity domain: {domain}")
    if identity_id <= 0:
        raise ValueError("identity_id must be a positive integer")
    end_date = end_date or date.today().isoformat()
    if start_date > end_date:
        raise ValueError("start_date must be <= end_date")

    client = client or _build_client()
    if domain == "macro":
        source = source or "akshare"
        catalog = _catalog_item(client.list_macro_series(), "series_id", identity_id)
        rows = client.query_macro_indicators(
            source=source, series_ids=[identity_id], start_date=start_date, end_date=end_date,
        )
        return build_change_summary(
            rows, date_field="observation_date", value_field="value", domain=domain,
            identity_id=identity_id, source=source, name=str(catalog.get("name_zh") or ""),
            code=str(catalog.get("series_code") or ""), unit=str(catalog.get("unit") or ""),
        )
    if domain == "industry":
        source = source or "fred"
        catalog = _catalog_item(client.list_industry_series(), "series_id", identity_id)
        rows = client.query_industry_indicators(
            source=source, series_ids=[identity_id], start_date=start_date, end_date=end_date,
        )
        return build_change_summary(
            rows, date_field="observation_date", value_field="value", domain=domain,
            identity_id=identity_id, source=source, name=str(catalog.get("name_zh") or ""),
            code=str(catalog.get("series_code") or ""), unit=str(catalog.get("unit") or ""),
        )
    if domain == "spot":
        source = source or "akshare"
        catalog = _catalog_item(client.list_commodity_spots(), "spot_id", identity_id)
        rows = client.query_commodity_spots(
            source=source, spot_ids=[identity_id], start_date=start_date, end_date=end_date,
        )
        return build_change_summary(
            rows, date_field="quote_date", value_field="price", domain=domain,
            identity_id=identity_id, source=source, name=str(catalog.get("name_zh") or ""),
            code=str(catalog.get("spot_code") or ""), unit=str(catalog.get("unit") or ""),
        )
    if domain == "futures":
        source = source or "sina_akshare"
        security = client.get_security_by_id(identity_id) or {}
        rows = client.get_bars(
            asset_type="futures", market="zh", security_id=identity_id,
            start_date=start_date, end_date=end_date, period="daily", adjust="nf",
        )
        return build_change_summary(
            rows, date_field="date", value_field="close", domain=domain,
            identity_id=identity_id, source=source, name=str(security.get("name") or ""),
            code=str(security.get("symbol") or ""), unit="contract quote",
        )

    source = source or "sec"
    security = client.get_security_by_id(identity_id) or {}
    payload = client.query_financial_statements(
        source="sec", statement_type="cashflow", security_id=identity_id,
        period_start=start_date, period_end=end_date, page=1, page_size=500,
    )
    rows = []
    for item in payload.get("rows", []) if isinstance(payload, dict) else []:
        top_level = item.get("top_level") or {}
        data_json = item.get("data_json") or {}
        rows.append({
            "reporting_period": top_level.get("reporting_period"),
            "capex": data_json.get("capex"),
            "start": data_json.get("start"),
            "end": data_json.get("end"),
            "filed": data_json.get("filed"),
            "form": data_json.get("form") or top_level.get("report_type"),
            "fy": data_json.get("fy"),
            "fp": data_json.get("fp"),
            "period_kind": data_json.get("period_kind"),
            "period_label": data_json.get("period_label"),
            "duration_days": data_json.get("duration_days"),
            "tag": data_json.get("tag"),
            "accn": data_json.get("accn"),
        })
    return build_capex_change_summary(
        rows,
        identity_id=identity_id,
        source=source,
        name=str(security.get("name") or ""),
        code=str(security.get("symbol") or ""),
    )
