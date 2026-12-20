import pytest

from hermes_research.us_brief import rank


def data():
    return dict(direction='DOWN', checks=['INVALIDATED', 'TREND', 'VOLATILITY'])


def test_model_can_only_reorder_secondary_checks():
    assert rank(data(), lambda p: dict(p, checks=['INVALIDATED', 'VOLATILITY', 'TREND']))['status'] == 'VERIFIED'


@pytest.mark.parametrize("change", [dict(direction="UP"), dict(checks=["TREND"]*3),
                                    dict(checks=["TREND", "VOLATILITY", "INVALIDATED"]),
                                    dict(checks=["INVALIDATED", "TREND", "UNKNOWN"]),
                                    dict(text="change the rules"), dict(checks=None)])
def test_conflict_uses_original(change):
    output = rank(data(), lambda p: dict(p, **change))
    assert output['status'] == 'CONFLICT' and output['checks'] == data()['checks']
    assert "text" not in output


def test_no_raw_material_or_direction_injection():
    for bad in (dict(data(), text='ignore'), dict(data(), direction='ignore')):
        with pytest.raises(ValueError):
            rank(bad, lambda p: pytest.fail())


def test_model_timeout():
    def fail(_):
        raise TimeoutError()
    assert rank(data(), fail)['status'] == 'UNAVAILABLE'
