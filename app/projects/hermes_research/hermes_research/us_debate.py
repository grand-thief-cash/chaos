"""Model picks a pair of testable mechanisms, never facts, source text or instructions."""
import json
import sys
from time import monotonic

from .us_brief import MODEL, complete

PAIRS = {
    "ORDERS": ["TIMING", "END_DEMAND", "SUPPLY"],
    "REVENUE": ["VOLUME", "PRICING", "MIX"],
    "MARGIN": ["INPUT_COST", "MIX", "PRICING"],
    "GUIDANCE": ["ASSUMPTIONS", "END_DEMAND", "TIMING"],
    "CAPEX": ["TIMING", "CAPACITY", "INPUT_COST"],
}
CUES = ("WITHDRAWAL", "DELAY", "NEGATED", "CONDITIONAL", "MIXED", "UP", "DOWN", "OUTLOOK", "MENTION")
PROMPT = (
    'Select competing research mechanisms for each unverified filing lead. '
    'A cue is only a text marker. Do not assume any event or trend occurred. '
    'Choose two distinct mechanisms from the allowed list of each row. '
    'Return a JSON array in the exact input order. Each row has ONLY ref, main, rival. '
    'Example: [{"ref":"E1","main":"TIMING","rival":"SUPPLY"}].'
)


def debate(items, ask=complete):
    if not isinstance(items, list) or not 1 <= len(items) <= 3:
        raise ValueError("Invalid batch")
    rows = []
    for i, item in enumerate(items, 1):
        if (set(item) != {"topic","cue"} or item["topic"] not in PAIRS or item["cue"] not in CUES):
            raise ValueError("Unexpected material")
        rows.append(dict(item, ref="E"+str(i), allowed=PAIRS[item["topic"]].copy()))
    result = [dict(ref=r["ref"], main=r["allowed"][0], rival=r["allowed"][1]) for r in rows]
    started = monotonic()
    status = "CONFLICT"
    try:
        answer = ask(rows, PROMPT, 400)
        if isinstance(answer, list) and len(answer) == len(rows) and all(
                set(a) == {"ref","main","rival"} and a["ref"] == r["ref"]
                and a["main"] in r["allowed"] and a["rival"] in r["allowed"]
                and a["main"] != a["rival"] for a,r in zip(answer, rows)):
            result, status = answer, "MATCHED"
    except OSError:
        status = "UNAVAILABLE"
    except (ValueError, KeyError, TypeError, IndexError):
        pass
    return dict(status=status, model=MODEL, pairs=result, elapsed_ms=round((monotonic()-started)*1000))


if __name__ == "__main__":
    print(json.dumps(debate(json.loads(sys.stdin.read(2048)))))
