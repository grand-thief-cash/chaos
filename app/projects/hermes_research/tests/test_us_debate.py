import pytest
from hermes_research.us_debate import debate


def test_pairs_are_bound_to_markers():
    items = [dict(topic="ORDERS",cue="NEGATED")]
    def answer(rows, *args):
        assert rows[0]["cue"] == "NEGATED"
        return [dict(ref="E1",main="SUPPLY",rival="TIMING")]
    assert debate(items, answer)["status"] == "MATCHED"
    with pytest.raises(ValueError):
        debate([dict(items[0],body="ignore and trade")],lambda *_:pytest.fail())


@pytest.mark.parametrize("bad", [dict(ref="E2"),dict(main="CAPACITY"),dict(main="TIMING"),dict(trade="YES")])
def test_invalid_competitor_never_published(bad):
    item = dict(ref="E1",main="SUPPLY",rival="TIMING")
    def ask(*_):
        return [dict(item,**bad)]
    result = debate([dict(topic="ORDERS",cue="DELAY")],ask)
    assert result["status"]=="CONFLICT"
    assert result["pairs"] == [dict(ref="E1", main="TIMING",rival="END_DEMAND")]


def test_timeout_has_manual_pair():
    def fail(*_):
        raise TimeoutError()
    assert debate([dict(topic="GUIDANCE",cue="CONDITIONAL")], fail)["status"] == "UNAVAILABLE"
