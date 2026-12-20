from datetime import datetime, timedelta
import json


def halt_status(base, now):
    """A bulletin is an observation. Neither its presence nor absence grants trading access."""
    try:
        path = base / "halts/latest.json"
        if path.stat().st_size > 1_000_000:
            raise ValueError("Too large")
        row = json.loads(path.read_text())
        checked = datetime.fromisoformat(row["checked"])
        if not timedelta(0) <= now-checked <= timedelta(hours=2):
            return {"status": "STALE", "checked": checked.isoformat(), "notices": []}
        if row["status"] not in ("OBSERVED", "REVIEW_REQUIRED", "PARTIAL"):
            return dict(checked=checked.isoformat(), status=row["status"] if row["status"]
                        in ("INVALID", "ACCESS_LIMIT") else "UNAVAILABLE", notices=[])
        published = datetime.fromisoformat(row["published"])
        if not -timedelta(minutes=2) <= now-published <= timedelta(hours=2):
            return dict(status="STALE", checked=checked.isoformat(), notices=[])
        if not isinstance(row["notices"], list):
            raise ValueError("Invalid notices")
        return dict(status=row["status"], checked=checked.isoformat(), published=published.isoformat(),
                    records=int(row["records"]), incomplete=int(row["incomplete"]), notices=[
                        dict(code=r["code"], halt_at=datetime.fromisoformat(r["halt_at"]).isoformat(),
                             affected=int(r["affected"])) for r in row["notices"]])
    except FileNotFoundError:
        return {"status": "MISSING", "notices": []}
    except (OSError, KeyError, ValueError, TypeError, OverflowError):
        return {"status": "INVALID", "notices": []}
