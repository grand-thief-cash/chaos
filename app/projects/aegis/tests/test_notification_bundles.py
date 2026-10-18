import sys
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from audit_notification_bundles import bundle_events,payload_hash


def event(identifier,run,asset):return {'event_id':identifier,'evaluation_id':run,'asset':asset,'detail':'real pressure'}


def test_same_evaluation_is_lossless_and_idempotent():
    events=[event('a','run1','SPX'),event('b','run1','NDX')]
    b=bundle_events(events+events)
    assert len(b)==1 and payload_hash(b[0]['events'])==payload_hash(events)


def test_same_day_separate_evaluations_are_not_suppressed():
    events=[event('a','2026-10-14T13:31','SPX'),event('b','2026-10-14T14:20','SPX')]
    assert len(bundle_events(events))==2


def test_idempotency_key_collision_does_not_silently_hide_changed_data():
    events=[event('a','run1','SPX'),event('a','run1','NDX')]
    with pytest.raises(ValueError,match='Conflicting'):bundle_events(events)


def test_later_nested_evidence_update_cannot_rewrite_an_earlier_message():
    item=event('a','run1','SPX');item['evidence']={'values':[1.,2.]}
    bundled=bundle_events([item])
    item['evidence']['values'].append(3.)
    assert bundled[0]['events'][0]['evidence']['values']==[1.,2.]
