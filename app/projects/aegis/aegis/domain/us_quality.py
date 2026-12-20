"""Retrospective price labels. Never an input to a live decision."""
from statistics import median


def swings(days, prices, threshold):
    high = low = 0
    seek = None
    result = []
    for i, value in enumerate(prices):
        if value > prices[high]:
            high = i
        if value < prices[low]:
            low = i
        if seek != "LOW" and 100*value <= (100-threshold)*prices[high]:
            if seek == "HIGH":
                result.append(dict(kind=seek, day=days[high], known=days[i], index=high))
            low, seek = i, "LOW"
        elif seek != "HIGH" and 100*value >= (100+threshold)*prices[low]:
            if seek == "LOW":
                result.append(dict(kind=seek, day=days[low], known=days[i], index=low))
            high, seek = i, "HIGH"
    return result


def forward(prices, i, window):
    if i+window >= len(prices):
        return None
    future = prices[i+1:i+window+1]
    return {"return_pct": 100*(future[-1]-prices[i])/prices[i],
            "worst_pct": 100*(min(future)-prices[i])/prices[i]}


def evaluation(days, prices, alerts):
    offsets = {d: i for i, d in enumerate(days)}
    for alert in alerts:
        i = offsets[alert["session"]]
        alert["outcomes"] = {str(n): forward(prices, i, n) for n in (5, 20, 60)}
    comparisons = []
    for label in ("prior", "short", "extra"):
        events = [a for a in alerts if a[label]]
        for n in (5, 20, 60):
            matured = [e["outcomes"][str(n)] for e in events if e["outcomes"][str(n)]]
            comparisons.append(dict(kind=label, window=n, count=len(matured),
                                    pending=len(events)-len(matured),
                                    median_return=median(e["return_pct"] for e in matured) if matured else None,
                                    median_worst=median(e["worst_pct"] for e in matured) if matured else None))
    return dict(comparisons=comparisons,
                swings={str(p): swings(days, prices, p) for p in (5, 10, 15, 20)})
