"""Read sealed research only. This request path never invokes a model or object store."""
from datetime import datetime, timezone
from hashlib import sha256
import json

from aegis.application.us_trial import read


def snapshot(folder, edition):
    if edition != "revision":
        return read(folder / (edition + ".json"))
    results = (read(p) for p in folder.glob("revision-*.json"))
    selected = max(results, key=lambda r: datetime.fromisoformat(r["captured"]), default=None)
    if not selected:
        raise FileNotFoundError()
    if datetime.fromisoformat(selected["captured"]) > datetime.now(timezone.utc):
        raise ValueError("Future revision")
    return selected


def reading(base, entry):
    if entry["report"]["edition"] == "preliminary":
        return None
    try:
        from hermes_research.us_deep import collect, PROMPT, MODEL
        from hermes_research.us_follow import load_note, visible_filings
        from hermes_research.us_review_text import describe
        note = load_note(base/"agent", entry)
        groups, refs, gaps, hidden = collect(entry, visible_filings(base/"sec", entry))
        prompt = PROMPT + json.dumps(groups, sort_keys=True)
        audit = note["audit"]
        if (refs != note["references"] or gaps != note["gaps"] or hidden != note["hidden"]
                or audit["model"] != MODEL or audit["prompt"] != sha256(prompt.encode()).hexdigest()
                or len(groups) != len(note["cards"])):
            raise ValueError("Evidence mismatch")
        for card, group in zip(note["cards"], groups):
            if any(card[k] != group[k] for k in ("refs", "tags", "id")):
                raise ValueError("Claim mismatch")
        view = describe(note)
        for row, card in zip(view["questions"], note["cards"]):
            row.update(tags=card["tags"], check=card["check"])
        return dict(view, hidden=hidden, status=note["status"], audit=audit, created=note["created"],
                    snapshot=entry["sha256"], version=note["version"])
    except (ImportError, FileNotFoundError):
        return {"status":"MISSING"}
    except (ValueError, TypeError, KeyError, OSError, IndexError, AttributeError, OverflowError):
        return {"status":"INVALID"}
