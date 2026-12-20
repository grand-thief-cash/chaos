"""Locked, exploratory industry narrowing check for PRD 14.12, example 1."""

RULE = "SEC50_EW20_10D_V1"


def candidate(report):
    if not report["daily_current"] or report["price"]["trends"][1]["direction"] != "UP":
        return None
    etf = report["context"]["etf"]
    if etf.get("status") != "AVAILABLE":
        return None
    before, current = etf.get("sec50_previous"), etf.get("sec50")
    ew = next((r["rs20"] for r in etf["rows"] if r["symbol"] == "RSP"), None)
    if before is None or current is None or ew is None:
        return None
    if before >= 9 and current <= 6 and ew <= -2:
        return dict(rule=RULE, before=before, current=current, ew=ew, horizon=10,
                    support=dict(sec_max=6, ew_max=-2), reject=dict(sec_min=8, ew_min=0),
                    last=5, required=3)
    return None


def evaluate(following):
    if len(following) < 10:
        return {"state": "PENDING"}
    points = following[5:10]
    if any(point is None or None in point for point in points):
        return {"state": "INSUFFICIENT"}
    positive = sum(sec <= 6 and ew <= -2 for sec, ew in points)
    negative = sum(sec >= 8 and ew >= 0 for sec, ew in points)
    return dict(state="SUPPORTED" if positive >= 3 else "REJECTED" if negative >= 3 else "MIXED",
                positive=positive, negative=negative)
