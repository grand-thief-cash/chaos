from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json

from aegis.domain.us_incident import Rule, Finding, review
from aegis.application.us_halts import halt_status

T = datetime(2026, 12, 18, 15, tzinfo=timezone.utc)
D = timedelta(minutes=2)
RULE = Rule("test", "operator", "OUTAGE", "trading", "MARKET",
            "unexpected interruption", "operator", "reviewer", "confirmed restoration", T-D)
INCIDENT = Finding("operator", "OUTAGE", "trading", "MARKET", T, T, True, True, "reviewer", T+D)


def test_no_rule_or_incomplete_or_unreviewed():
    assert not review(None, INCIDENT, T+D)["incident_held"]
    assert not review(replace(RULE, condition=""), INCIDENT, T+D)["incident_held"]
    assert review(RULE, INCIDENT, T)["state"] == "PENDING"
    assert review(RULE, replace(INCIDENT, affected="SPY"), T+D)["state"] == "SECURITY_ONLY"
    assert review(RULE, replace(INCIDENT, source="media"), T+D, feed_gap=True)["feed_gap"]


def test_no_expiry_or_automatic_release():
    restored = replace(INCIDENT, event_type="RESTORED", started=T+D, known=T+D, reviewed=T+2*D)
    for recovery in (None, replace(restored, condition_verified=False), replace(restored, source="media"), replace(restored, reviewer=""),
                     replace(restored, reviewed=T+4*D), replace(restored, function="other")):
        result = review(RULE, INCIDENT, T+3*D, due=T+D, recovery=recovery, other_clear=True)
        assert result["incident_held"] and result["escalate"]
    assert review(RULE, INCIDENT, T+3*D, recovery=restored)["incident_held"]
    result = review(RULE, INCIDENT, T+3*D, recovery=restored, other_clear=True)
    assert result["state"] == "REVIEWED_RECOVERY" and not result["order_permission"]


def test_feed_age(tmp_path):
    assert halt_status(tmp_path, T)["status"] == "MISSING"
    (tmp_path/"halts").mkdir()
    p = tmp_path/"halts/latest.json"
    p.write_text("[]")
    assert halt_status(tmp_path, T)["status"] == "INVALID"
    p.write_text(json.dumps(dict(checked=T.isoformat(), published=T.isoformat(), status="OBSERVED",
                                 records=15, incomplete=0, notices=[])))
    assert halt_status(tmp_path, T+D)["records"] == 15
    assert halt_status(tmp_path, T+timedelta(hours=3))["status"] == "STALE"
