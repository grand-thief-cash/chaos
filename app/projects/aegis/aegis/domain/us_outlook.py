"""As-of market reading and ordered attention queue. No model or portfolio inputs."""
from datetime import datetime


def outlook(report):
    candidates = {}
    def add(key, level, at=None):
        stamp = datetime.fromisoformat(at or report["cutoff"]).timestamp()
        candidates[key] = min((level, -stamp, key), candidates.get(key, (99, 0, key)))

    ctx = report["context"]
    etf, hy = ctx["etf"], ctx["hy"]
    current = report["daily_current"]
    cycle = (report.get("cycle") or {}).get("latest") or {}
    close_at = (report.get("close") or {}).get("available_at")
    trend = report["price"]["trends"][1]["direction"] if current else "UNKNOWN"
    aligned = etf.get("session") == report["session"] and etf.get("status") == "AVAILABLE"
    sec = etf.get("sec50") if aligned else None
    ew = next((r.get("rs20") for r in etf.get("rows", []) if r["symbol"] == "RSP"), None) if aligned else None
    participation = ("UNKNOWN" if sec is None or ew is None else "BROAD" if sec >= 8 and ew > -2
                     else "NARROW" if sec <= 6 and ew <= -2 else "MIXED")
    credit = "UNKNOWN" if hy.get("stale") or ctx.get("hy_error") else hy.get("state","UNKNOWN")
    if report["errors"] or ctx.get("hy_error"):
        add("FEED", 0)
    if not current:
        add("STALE", 0)
    if ctx.get("system_risk") == "CONFIRMED":
        add("SYSTEM", 0)
    if current:
        events = set(cycle.get("events", []))
        for code in events & {"BF","TF"}:
            add(code, 0, close_at)
        for side in ("B","T"):
            upgrades = events & {side+str(i) for i in (4, 5, 6)}
            if upgrades and side+"F" not in events:
                add(max(upgrades), 1, close_at)
        if report["changes"]:
            add("DIRECTION", 1, close_at)
        for code in report.get("focus", []):
            if code not in ("DIRECTION", "FEED", "STALE"):
                if code in ("BREAKDOWN","SUPPORT"):
                    code = "SUPPORT"
                add(code, 1 if code.endswith("_HELD") else 2, close_at)
        if set(cycle.get("alerts", [])) & {"L10","L20","DROP"}:
            add("SUPPORT", 2, close_at)
    if credit in ("FROZEN", "CAUTION"):
        add(credit, 1, hy.get("available_at"))
    if aligned and (etf.get("entered") or etf.get("exited")):
        add("ROTATION", 3)
    if participation == "NARROW":
        add("NARROW", 3)
    if not current or trend == "UNKNOWN":
        counter, check = ("STALE" if not current else "SHORT_HISTORY"), "CLOSE"
    elif trend == "UP" and participation == "NARROW":
        counter, check = "NARROW", "PARTICIPATION"
    elif trend == "DOWN" and participation == "BROAD":
        counter, check = "REPAIR", "RESTORE"
    elif credit in ("CAUTION", "FROZEN"):
        counter, check = credit, "CREDIT"
    elif participation == "UNKNOWN":
        counter, check = "MISSING_ETF", "PARTICIPATION"
    elif trend == "UP":
        counter, check = "TREND_RISK", "SUPPORT"
    elif trend == "DOWN":
        counter, check = "BOUNCE", "RESTORE"
    else:
        counter, check = "UNSETTLED", "CONFIRM"
    flags = sorted(candidates.values())
    return dict(direction=trend, participation=participation, credit=credit, sector_count=sec,
                equal_weight=ew, counter=counter, check=check, focus=[v[2] for v in flags[:3]],
                urgent=[v[2] for v in flags if v[0]==0], hidden=max(0,len(flags)-3))
