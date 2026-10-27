from datetime import datetime, timedelta
import re
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Shanghai")


def now() -> str:
    return datetime.now(TZ).isoformat(timespec="seconds")


def period_range(period: str | None = None, clock: datetime | None = None) -> dict:
    clock = clock or datetime.now(TZ)
    current_monday = clock.astimezone(TZ).date() - timedelta(days=clock.astimezone(TZ).weekday())
    if period is None:
        start = current_monday - timedelta(days=7)
    else:
        if not re.fullmatch(r"\d{4}-W\d{2}", period):
            raise ValueError("period must be ISO YYYY-Www")
        year, week = period.split("-W")
        start = datetime.fromisocalendar(int(year), int(week), 1).date()
        if start >= current_monday:
            raise ValueError("only completed weeks may be researched")
    year, week, _ = start.isocalendar()
    return {"period": f"{year}-W{week:02}", "start_date": start.isoformat(),
            "end_date": (start + timedelta(days=6)).isoformat()}
