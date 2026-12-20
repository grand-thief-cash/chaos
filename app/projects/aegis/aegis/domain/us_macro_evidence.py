"""Release surprises visible by report cutoff. No inference about price or causation."""
from collections import defaultdict
from datetime import timedelta
from math import isfinite
import re

from aegis.domain.macro_release import available_time, release_views, utc_time

PAIRS = {
    "CPI_MOM": ("CPI_HEADLINE_MOM_SA", "CPI_CORE_MOM_SA"),
    "CPI_YOY": ("CPI_HEADLINE_YOY_NSA", "CPI_CORE_YOY_NSA"),
    "JOBS": ("NFP_PAYROLL_CHANGE_SA", "UNEMPLOYMENT_RATE_SA"),
}


def month(period):
    if not period or not re.fullmatch(r"[0-9]{4}-(?:0[1-9]|1[0-2])", period):
        return None
    return int(period[:4]) * 12 + int(period[5:])


def pair(name, metrics, rows, at):
    events = defaultdict(dict)
    by_id = {r["observation_id"]: r for r in rows}
    for view in release_views(rows, at):
        if utc_time(view["scheduled_at"]) > at or month(view["reference_period"]) is None:
            continue
        metric = view["metric"]
        actual = by_id.get(view["actual_observation_id"])
        forecast = by_id.get(view["consensus_observation_id"])
        unit = "thousand_persons" if metric == "NFP_PAYROLL_CHANGE_SA" else "percent"
        if any(r and r.get("unit", unit) != unit for r in (actual, forecast)):
            raise ValueError("Unit mismatch")
        delta = view["surprise_value"]
        if delta is not None and (not isfinite(delta) or not actual or not forecast):
            raise ValueError("Untraceable surprise")
        events[view["scheduled_at"], view["reference_period"]][metric] = dict(
            metric=metric, unit=unit, actual=view["actual"], previous=view["previous"],
            source=view["actual_source"], revisions=view["actual_revision_count"],
            available=available_time(actual).isoformat() if actual else None,
            observation=view["actual_observation_id"], expectation=view["pre_release_consensus"],
            forecast=view["consensus_observation_id"], frozen=view["consensus_available_at"], delta=delta)
    recent = []
    for (scheduled, period), values in sorted(events.items(), reverse=True)[:2]:
        sides = [values.get(key) for key in metrics]
        split = None
        if all(v and v["delta"] is not None for v in sides):
            # A positive unemployment surprise points in the opposite direction to payrolls.
            product = sides[0]["delta"] * sides[1]["delta"]
            split = product > 0 if name == "JOBS" else product < 0
        recent.append(dict(scheduled=scheduled, period=period, split=split, sides=sides))
    status = "INSUFFICIENT"
    if recent and at - utc_time(recent[0]["scheduled"]) > timedelta(days=45):
        status = "STALE"
    elif recent and recent[0]["split"] is not None:
        prior = (len(recent) == 2 and month(recent[0]["period"]) - month(recent[1]["period"]) == 1
                 and recent[1]["split"] is True)
        if recent[0]["split"]:
            status = "CONTINUING" if prior else "OPEN"
        else:
            status = "ENDED" if prior else "NO_SPLIT"
    return dict(name=name, status=status, recent=recent)


def macro_evidence(rows, cutoff):
    result = []
    for name, metrics in PAIRS.items():
        try:
            chosen = [r for r in rows if isinstance(r, dict) and r.get("metric") in metrics
                      and available_time(r) <= cutoff]
            result.append(pair(name, metrics, chosen, cutoff))
        except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError):
            result.append(dict(name=name, status="INVALID", recent=[]))
    return result
