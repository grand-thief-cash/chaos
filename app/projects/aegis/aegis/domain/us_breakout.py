"""Research observations on contiguous total-return series. No account inference."""
from aegis.domain.us_price import direction, HORIZONS


def breakouts(values, dates, support):
    if len(values) < 61:
        return {"status": "WARMUP", "events": []}
    events = []
    start = None
    for i in range(60, len(values)):
        if start is None:
            line = max(values[i-60:i])
            if values[i] <= line:
                continue
            start = i
            current = dict(opened=dates[i].isoformat(), line=float(line), state="WATCH",
                           price_date=None, etf=None, outcomes={})
            events.append(current)
        if values[i] <= line:
            current.update(state="FAILED" if not current["price_date"] else "ENDED",
                           ended=dates[i].isoformat())
            start = None
            continue
        if i == start + 2:
            medium = direction(values[:i+1], *HORIZONS[1])["direction"]
            sec, ew = support[dates[i]]
            eligible = None
            if medium != "UNKNOWN" and sec is not None and ew is not None:
                eligible = medium == "UP" and sec >= 6 and ew > -2
            current.update(state="HELD", price_date=dates[i].isoformat(), etf=eligible,
                           line_ratio=float(line/values[i]),
                           medium=medium, sec50=sec, ew20=float(ew) if ew is not None else None)
            for window in (5, 20, 60):
                current["outcomes"][str(window)] = (float(100*(values[i+window]/values[i]-1))
                                                    if i+window < len(values) else None)
    return dict(status=events[-1]["state"] if events else "NONE", events=events[::-1])
