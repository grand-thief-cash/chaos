"""Coverage checks for a dated universe. Never infer constituents from ETF holdings."""
from collections import Counter
from decimal import Decimal


def health(b50, b200, sec50):
    terms = ((b50, 60), (b200, 55), (sec50, 8))
    known = sum(value is not None and value >= threshold for value, threshold in terms)
    missing = sum(value is None for value, _ in terms)
    return {"best": 4-known-missing, "worst": 4-known, "missing": missing}


def breadth(members, windows, verified):
    """One dated member per security ID, split-adjusted prices ending at the cutoff.

    Missing sessions must be present as None. Each metric excludes only the
    securities for which its own trailing window is incomplete.
    """
    if not verified or not members or len(set(members)) != len(members):
        raise ValueError("Need verified, unique, effective security identities")
    result = {}
    tests = {
        "b50": (50, lambda x: 50*x[-1] > sum(x)),
        "b200": (200, lambda x: 200*x[-1] > sum(x)),
        "nl": (21, lambda x: x[-1] < min(x[:-1])),
        "nh": (21, lambda x: x[-1] > max(x[:-1])),
    }
    for name, (n, predicate) in tests.items():
        valid = positive = 0
        exclusions = Counter()
        for member in members:
            series = windows.get(member, [])[-n:]
            if len(series) < n:
                exclusions["SHORT_HISTORY"] += 1
            elif any(v is None or not v.is_finite() or v <= 0 for v in series):
                exclusions["GAP_OR_UNVERIFIED"] += 1
            else:
                valid += 1
                positive += predicate(series)
        result[name] = {"positive": positive, "valid": valid, "all": len(members),
                        "excluded": dict(exclusions), "coverage": 100*valid/len(members),
                        "value": Decimal(100)*positive/valid if 100*valid >= 95*len(members) else None}
    return result


def breadth_change(series):
    if len(series) < 21 or None in series[-21:]:
        return None
    move = series[-1]-series[-21]
    lift = series[-1]-min(series[-20:])
    return {"net": move, "from_low": lift, "repaired": series[-1] >= 35 and lift >= 10}
