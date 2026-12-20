"""Time-locked evidence for observation only. Never changes the market state."""
from datetime import date, timedelta
import hashlib
import json

from aegis.domain.us_cash_calendar import is_cash_session
from aegis.domain.us_narrowing import candidate

VERSION = "cross-v1"
HORIZONS = {"NARROW": 10, "CREDIT": 20, "SUPPORT": 20, "RATES": 20,
            "EARNINGS": 20, "ORDERS": 60, "JOBS": 1, "CPI_MOM": 1, "CPI_YOY": 1}


def code(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, allow_nan=False).encode()).hexdigest()


def after(session, n):
    day = date.fromisoformat(session)
    while n:
        day += timedelta(days=1)
        n -= int(is_cash_session(day))
    return day.isoformat()


def facts(report):
    ctx = report["context"]
    etf, hy = ctx.get("etf", {}), ctx.get("hy", {})
    good = etf.get("mode") == "OBSERVED" and etf.get("status") == "AVAILABLE" and etf.get("session") == report["session"]
    etfs = {r["symbol"]: r.get("rs20") for r in etf.get("rows", [])
            if good and etf.get("evidence", {}).get(r["symbol"]) and r.get("status") == "VERIFIED_ACTIONS"}
    credible = not (hy.get("stale") or ctx.get("hy_error")) and hy.get("id")
    direction = next((r["direction"] for r in report["price"]["trends"] if r["period"] == 50), None)
    current = report.get("daily_current") and not report.get("errors", {}).get("spx")
    return dict(sec=etf.get("sec50") if good else None, ew=etfs.get("RSP"), qqq=etfs.get("QQQ"),
                prior=etf.get("sec50_previous") if good else None,
                up=(direction == "UP") if current and direction in ("UP", "DOWN", "TRANSITION") else None,
                hy=hy.get("value") if credible else None, hy_day=hy.get("session") if credible else None,
                delta=hy.get("delta_bp") if credible else None)


def identify(report, extra, issuers):
    session, ctx = report["session"], report["context"]
    f = facts(report)
    f.update({key: item["value"] for key, item in extra.items()})
    cards, gaps = [], []
    price_id = (report.get("close") or {}).get("id")
    hy_id = ctx.get("hy", {}).get("id")
    etf_ids = ctx.get("etf", {}).get("evidence", {})
    sector_id = code(etf_ids)

    def add(topic, fields, triggered, refs, subject="SPX"):
        missing = [k for k in fields if f.get(k) is None]
        if missing:
            gaps.append(dict(topic=topic, fields=missing))
        elif triggered:
            n = HORIZONS[topic]
            unit = "CALENDAR" if topic == "ORDERS" else "RELEASE" if topic in ("JOBS","CPI_MOM","CPI_YOY") else (
                "OBSERVATIONS" if topic in ("CREDIT","SUPPORT") else "SESSIONS")
            key = code([VERSION, session, topic, subject, refs])
            if topic == "NARROW":
                test = candidate(report)
            elif topic in ("CREDIT","SUPPORT"):
                test = dict(metric="HY_CHANGE_BP", windows=[5,20], support="POSITIVE", reject="NEGATIVE")
            elif topic in ("JOBS","CPI_MOM","CPI_YOY"):
                test = dict(metric="NEXT_REFERENCE_MONTH", support="SPLIT", reject="NO_SPLIT")
            elif topic == "ORDERS":
                test = dict(metric="MANUAL_PRODUCT_REVIEW", peers=3, required=2, silence="UNKNOWN")
            else:
                test = dict(metric="QQQ_RS20" if topic=="RATES" else "CONTINUED_CUTS",
                            support="NEGATIVE" if topic=="RATES" else "TRUE", reject="COMPLEMENT")
            cards.append(dict(id=key, test=test, model=None, topic=topic, subject=subject, refs=[v for v in refs if v], horizon=n,
                              unit=unit, values={k:f[k] for k in fields}, check=after(session, 1),
                              due=after(session,n) if unit=="SESSIONS" else
                              (date.fromisoformat(session)+timedelta(days=n)).isoformat() if unit=="CALENDAR" else None))

    add("NARROW", ["up","sec","prior","ew"], f["up"] and len(report["price"]["trends"]) >= 2 and
        candidate(report), [price_id, sector_id])
    rising = (f["delta"] or 0) > 0
    add("CREDIT", ["up","delta","hy","hy_day"], f["up"] and rising, [price_id, hy_id])
    add("SUPPORT", ["support","delta","hy","hy_day"], f.get("support") and rising,
        [extra.get("support", {}).get("id"), hy_id], "US_HY")
    add("RATES", ["real20","qqq"], (f.get("real20") or 0) < 0 and (f["qqq"] or 0) < 0,
        [extra.get("real20", {}).get("id"), etf_ids.get("QQQ"), etf_ids.get("SPY")], "QQQ/SPY")
    add("EARNINGS", ["up","cuts"], f["up"] and f.get("cuts"), [price_id, extra.get("cuts", {}).get("id")])
    for pair in ctx.get("macro", []):
        topic = pair["name"]
        if topic not in ("JOBS","CPI_MOM","CPI_YOY"):
            continue
        if pair["status"] in ("OPEN","CONTINUING"):
            event = pair["recent"][0]
            f[topic] = event["period"]
            add(topic, [topic], True, [s[k] for s in event["sides"] for k in ("observation","forecast")], "US")
        elif pair["status"] not in ("NO_SPLIT","ENDED"):
            gaps.append(dict(topic=topic,fields=["matched"]))
    if not issuers:
        gaps.append(dict(topic="ORDERS",fields=["filings"]))
    else:
        for item in issuers:
            peers = [v for v in issuers if v["symbol"] != item["symbol"] and v.get("cue") == "UP"]
            if peers and item.get("cue") in ("DOWN","DELAY"):
                add("ORDERS", [], True, [item["id"]]+[p["id"] for p in peers], item["symbol"])
        if not any(c["topic"] == "ORDERS" for c in cards):
            gaps.append(dict(topic="ORDERS",fields=["peers"]))
    return dict(version=VERSION, facts=f, extra=extra, issuers=issuers, cards=cards, gaps=gaps)
