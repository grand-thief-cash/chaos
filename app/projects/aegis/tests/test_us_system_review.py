from datetime import datetime, timedelta, timezone
import json

import pytest

from aegis.application.us_system_review import evaluate, record, system_review

T = datetime(2026, 12, 18, 22, tzinfo=timezone.utc)
D = timedelta(minutes=1)


def row(action, minutes, **params):
    return dict(rule_id="test", reviewer="operator-reviewer", reason="documented decision", reference="ref",
                received=(T+minutes*D).isoformat(), action=action, **params)


RULE = row("REGISTER", -60, operator="operator", function="TRADING", condition="market interruption",
           recovery_source="operator", release_condition="restoration verified")
CHECK = row("CHECK", 1, complete=True, feed_gap=False)
OPEN = row("OPEN", 4, event_id="x", source="operator", function="TRADING", affected="MARKET", verified=True,
           started=(T+2*D).isoformat(), known=(T+3*D).isoformat(), event_type="OUTAGE", unplanned=True,
           due=(T+5*D).isoformat())
RESTORE = row("RESTORE", 10, event_id="x", source="operator", function="TRADING", affected="MARKET", verified=True,
              started=(T+7*D).isoformat(), known=(T+8*D).isoformat(), event_type="RESTORED",
              feed_gap=False, other_clear=True)


def test_visible_ledger_never_expires_active_events(tmp_path):
    ledger = [RULE, CHECK, OPEN, RESTORE, row("CHECK", 11, complete=True, feed_gap=False)]
    (tmp_path/"system-reviews.jsonl").write_text("".join(json.dumps(x)+"\n" for x in ledger))
    def read(n):
        return system_review(tmp_path, T.date(), T+n*D)
    assert read(0)["state"] == "UNVERIFIED"
    assert read(1)["state"] == "CLEAR"
    assert read(4)["active"] == 1 and not read(4)["complete"]
    assert read(9)["state"] == "CONFIRMED" and read(9)["overdue"] == 1
    assert read(10)["state"] == "UNVERIFIED"
    assert read(11)["state"] == "CLEAR" and not read(11)["order_permission"]
    assert read(1)["digest"] != read(11)["digest"]
    assert evaluate(ledger, (T+4*D).date(), T+4*D)["active"] == 1
    assert evaluate(ledger, (T+3*D*1440).date(), T+3*D*1440)["state"] == "UNVERIFIED"


def test_no_implicit_release_or_backdating(tmp_path):
    assert evaluate([RULE, dict(CHECK, feed_gap=True)], T.date(), T+D)["state"] == "UNVERIFIED"
    for changes in (dict(source="press"), dict(other_clear=False), dict(reviewer="another"), dict(feed_gap=True)):
        with pytest.raises(ValueError):
            evaluate([RULE, OPEN, dict(RESTORE, **changes)], T.date(), T+12*D)
    for changes in (dict(unplanned=False), dict(affected="SPY"), dict(verified="yes")):
        with pytest.raises(ValueError):
            evaluate([RULE, dict(OPEN, **changes)], T.date(), T+12*D)
    with pytest.raises(ValueError):
        record(tmp_path, RULE)
    rule = dict(RULE)
    del rule["received"]
    assert record(tmp_path, rule)["rules"] == 1
    with pytest.raises(ValueError):
        record(tmp_path, rule)
    assert len((tmp_path/"system-reviews.jsonl").read_text().splitlines()) == 1

def test_offline_credit_needs_explicit_review():
    from aegis.domain.us_replay import inputs
    ctx = {"system_risk": "CONFIRMED"}
    assert inputs({"context": ctx}, {})["system"] is None
    ctx["system_review"] = {"complete": True}
    assert inputs({"context": ctx}, {})["system"] == "CONFIRMED"
