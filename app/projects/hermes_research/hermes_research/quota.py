"""Read free-model UTC-day quota without storing account labels or balances."""
from datetime import datetime, timedelta, timezone
import os
import re

import httpx


def next_utc_reset(clock=None, buffer_seconds=300):
    clock = clock or datetime.now(timezone.utc)
    tomorrow = clock.astimezone(timezone.utc).date() + timedelta(days=1)
    return datetime.combine(tomorrow, datetime.min.time(), timezone.utc) + timedelta(seconds=buffer_seconds)


def daily_quota_error(text):
    text = str(text).lower()
    rate_error = "429" in text or "rate limit" in text or "quota exceeded" in text
    return rate_error and bool(re.search(r"daily|per[ -]?day|requests[ -]?per[ -]?day|free-models-per-day", text))


class QuotaClient:
    def __init__(self, settings):
        self.settings = settings

    def check(self):
        key = os.environ.get(self.settings.quota_key_env)
        if not self.settings.quota_enabled or not key:
            return {"available": None, "reason": "quota check disabled or key environment is unavailable"}
        try:
            response = httpx.get(self.settings.quota_url, headers={"Authorization": "Bearer " + key}, timeout=10, trust_env=True)
            response.raise_for_status()
            daily = response.json().get("data", {}).get("free_model_daily_requests")
            if not isinstance(daily, dict) or daily.get("remaining") is None:
                return {"available": None, "reason": "provider did not return free_model_daily_requests"}
            quota = {name: int(daily[name]) for name in ("used", "limit", "remaining")}
            return {"available": quota["remaining"] >= self.settings.quota_min_remaining, "free_model_daily_requests": quota,
                    "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            return {"available": None, "reason": "quota metadata is temporarily unavailable"}
