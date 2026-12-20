"""Review-only market infrastructure rule evaluator. No order or account authority."""
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class Rule:
    rule_id: str
    operator: str
    event_type: str
    function: str
    affected: str
    condition: str
    recovery_source: str
    reviewer: str
    release_condition: str
    approved_at: datetime


@dataclass(frozen=True)
class Finding:
    source: str
    event_type: str
    function: str
    affected: str
    started: datetime
    known: datetime
    unplanned: bool
    condition_verified: bool
    reviewer: str = ""
    reviewed: datetime | None = None


def review(rule, incident, now, *, due=None, recovery=None, other_clear=False, feed_gap=False):
    """Evaluate one incident using facts and approvals visible at the evaluation time."""
    if now.tzinfo is None:
        raise ValueError("Use an absolute time")

    def result(state, held=False):
        return dict(state=state, incident_held=held, feed_gap=feed_gap,
                    escalate=bool(held and due is not None and due <= now), order_permission=False)

    if not incident or incident.known > now or incident.started > incident.known:
        return result("PENDING" if feed_gap else "NO_EVIDENCE")
    if incident.affected != "MARKET":
        return result("SECURITY_ONLY")
    if not rule or any(not str(value or "").strip() for value in vars(rule).values()):
        return result("PENDING")
    if incident.source != rule.operator:
        return result("UNVERIFIED")
    if (not incident.unplanned or incident.event_type != rule.event_type
            or incident.function != rule.function or rule.affected != "MARKET"):
        return result("OUT_OF_SCOPE")
    if (not incident.condition_verified or incident.reviewer != rule.reviewer or not incident.reviewed
            or not rule.approved_at <= incident.known <= incident.reviewed <= now):
        return result("PENDING")
    if (recovery and recovery.condition_verified and recovery.source == rule.recovery_source and recovery.affected == "MARKET"
            and recovery.function == rule.function and recovery.event_type == "RESTORED"
            and incident.started < recovery.started <= recovery.known
            and incident.known <= recovery.known and recovery.reviewer == rule.reviewer
            and recovery.reviewed and incident.reviewed <= recovery.reviewed
            and recovery.known <= recovery.reviewed <= now):
        if not other_clear or feed_gap:
            return result("OTHER_CHECKS", True)
        return result("REVIEWED_RECOVERY")
    return result("HELD", True)
