"""Private append-only operator reviews. No HTTP write path or order permissions."""
from datetime import datetime, timezone
import hashlib
import json
import os
import sys

from aegis.domain.us_cash_calendar import NY, close_hour, is_cash_session
from aegis.domain.us_incident import Rule, Finding, review


def required(item, key):
    value = item[key]
    if not isinstance(value, str) or not value.strip() or len(value) > 500:
        raise ValueError(key)
    return value


def when(item, key):
    stamp = datetime.fromisoformat(required(item, key))
    if stamp.tzinfo is None:
        raise ValueError(key)
    return stamp


def evaluate(records, day, cutoff):
    rules, held, checks, seen = {}, {}, {}, set()
    pending = set()
    last = None
    digest = hashlib.sha256()
    for row in records:
        at = when(row, "received")
        if at > cutoff:
            break
        if last and at < last:
            raise ValueError("Out of order")
        last = at
        key = required(row, "rule_id")
        actor = required(row, "reviewer")
        required(row, "reason")
        required(row, "reference")
        action = row["action"]
        digest.update(json.dumps(row, sort_keys=True, allow_nan=False).encode())
        if action == "REGISTER":
            if key in rules or row["function"] not in ("TRADING", "SETTLEMENT"):
                raise ValueError("Rule conflict")
            rules[key] = Rule(key, required(row, "operator"), "OUTAGE", row["function"], "MARKET",
                              required(row, "condition"), required(row, "recovery_source"), actor,
                              required(row, "release_condition"), at)
            continue
        rule = rules[key]
        if actor != rule.reviewer:
            raise ValueError("Reviewer mismatch")
        if action == "CHECK":
            local = at.astimezone(NY)
            if (not is_cash_session(local.date()) or local.hour < close_hour(local.date())
                    or type(row["feed_gap"]) is not bool or type(row["complete"]) is not bool):
                raise ValueError("Invalid session check")
            checks[key] = (local.date(), row["complete"] and not row["feed_gap"])
            continue
        event = (key, required(row, "event_id"))
        if action in ("REQUEST", "DISPUTE", "CORRECT", "REJECT", "NARROW"):
            # A dispute is not a verified restoration. Scope changes are only for pending cases.
            if action in ("REJECT", "NARROW"):
                if event in held or event not in pending:
                    raise ValueError("Active incident requires restoration")
                if action == "NARROW":
                    required(row,"scope")
                pending.remove(event)
            else:
                pending.add(event)
            checks.pop(key,None)
            continue
        started, known = when(row, "started"), when(row, "known")
        if not rule.approved_at <= started <= known <= at or row["verified"] is not True:
            raise ValueError("Invalid event chronology or missing verification")
        fact = Finding(required(row, "source"), row["event_type"], row["function"], row["affected"],
                       started, known, row.get("unplanned") is True, True, actor, at)
        if action == "OPEN":
            due = when(row, "due")
            if (event in seen or due <= at
                    or not review(rule, fact, at)["incident_held"]):
                raise ValueError("Ineligible event")
            held[event] = (fact, due)
            seen.add(event)
        elif action == "RESTORE":
            incident, _ = held[event]
            decision = review(rule, incident, at, recovery=fact, other_clear=row["other_clear"] is True,
                              feed_gap=row["feed_gap"] is not False)
            if decision["state"] != "REVIEWED_RECOVERY":
                raise ValueError("Recovery not confirmed")
            del held[event]
        else:
            raise ValueError("Unknown action")
        pending.discard(event)
        checks.pop(key, None)
    complete = bool(rules) and not pending and all(checks.get(k) == (day, True) for k in rules)
    latest = max((fact for fact,_ in held.values()),key=lambda fact:fact.reviewed,default=None)
    return dict(known=latest.known.isoformat() if latest else None,
                confirmed=latest.reviewed.isoformat() if latest else None,
                state="CONFIRMED" if held else "CLEAR" if complete else "UNVERIFIED",
                rules=len(rules), pending=len(pending), active=len(held), overdue=sum(due <= cutoff for _, due in held.values()),
                complete=complete, received=last.isoformat() if last else None,
                digest=digest.hexdigest() if last else None, order_permission=False)


def system_review(base, day, cutoff):
    try:
        if base:
            with (base/"system-reviews.jsonl").open() as stream:
                return evaluate((json.loads(line) for line in stream), day, cutoff)
    except FileNotFoundError:
        pass
    except (ValueError, TypeError, KeyError, OSError, OverflowError, AttributeError):
        return dict(evaluate([], day, cutoff), invalid=True)
    return evaluate([], day, cutoff)


def record(base, row):
    import fcntl
    if not base or not isinstance(row, dict) or "received" in row:
        raise ValueError("Require local trial and an unstamped review")
    path = base/"system-reviews.jsonl"
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    with os.fdopen(os.open(path, os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o600), "a+") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        stream.seek(0)
        history = [json.loads(line) for line in stream]
        at = datetime.now(timezone.utc)
        entry = dict(row, received=at.isoformat())
        if history and when(history[-1], "received") > at:
            raise ValueError("Clock reversal")
        result = evaluate([*history, entry], at.astimezone(NY).date(), at)
        stream.write(json.dumps(entry, allow_nan=False) + "\n")
        stream.flush()
        os.fsync(stream.fileno())
        return result


if __name__ == "__main__":
    from aegis.application.us_trial import home
    print(json.dumps(record(home(), json.load(sys.stdin))))
