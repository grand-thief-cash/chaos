"""Optional personal-use supplement to the existing US history run."""
from datetime import date, timedelta

import requests

from artemis.services.us_research_settings import setting

from artemis.services.cpi_release_sources import utc_now
from artemis.services.us_risk_sources import NY, finite, record

SERIES = "BAMLH0A0HYM2"
URL = "https://api.stlouisfed.org/fred/series/observations"


def high_yield(*, get=requests.get, clock=utc_now, state=None):
    if setting("ARTEMIS_HY_INTERNAL_USE") != "1":
        return [], "DISABLED"
    key = setting("FRED_API_KEY")
    if not key:
        return [], "MISSING_KEY"
    if state and state.get("hy:permission-stop", clock()):
        return [], "STOPPED"
    end = clock().astimezone(NY).date()
    start = end - timedelta(days=550)
    try:
        response = get(URL, params=dict(series_id=SERIES, api_key=key, file_type="json",
                       observation_start=start.isoformat(), observation_end=end.isoformat()),
                       timeout=12, allow_redirects=False)
        if state and response.status_code in (401, 402, 403, 429):
            state.put("hy:permission-stop", response.status_code, clock(),
                      86400 if response.status_code == 429 else None)
        if response.status_code != 200:
            return [], {429: "RATE_LIMITED", 402: "PAYMENT_REQUIRED", 403: "ACCESS_DENIED"}.get(
                response.status_code, "HTTP_ERROR")
        captured = clock()
        body = response.json()
        observations = body["observations"]
        if body["count"] != len(observations) or body.get("offset", 0) != 0:
            return [], "INCOMPLETE"
        points = {}
        for row in observations:
            day = date.fromisoformat(row["date"])
            if not start <= day <= end or day in points:
                return [], "INVALID_DATES"
            if row["value"] not in (".", ""):
                points[day] = finite(row["value"], positive=True)
        rows = [record("HY_OAS", "fred", SERIES, "daily", day.isoformat(), captured, value,
                       "percent", title="ICE BofA US High Yield Index Option-Adjusted Spread via FRED",
                       raw={"date": day.isoformat(), "value": value})
                for day, value in sorted(points.items())]
        return rows, "AVAILABLE" if rows else "EMPTY"
    except requests.RequestException:
        # A transport exception may include the query string with the API key.
        return [], "UNAVAILABLE"
    except (ValueError, KeyError, TypeError, OverflowError, AttributeError):
        return [], "INVALID"
