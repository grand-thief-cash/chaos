from decimal import Decimal
import pytest

from aegis.domain.us_breadth import breadth, breadth_change, health


def test_coverage_excludes_unknown_actions_and_equal_high():
    members = list(range(500))
    flat = [Decimal(100)]*200
    data = {i:flat for i in members[:474]}
    data[474] = flat[:-1]+[None]
    blocked = breadth(members, data, True)
    assert blocked["b50"]["value"] is None
    assert blocked["b50"]["excluded"] == {"SHORT_HISTORY":25, "GAP_OR_UNVERIFIED":1}
    data[474] = flat[:-1]+[Decimal(101)]
    ready = breadth(members, data, True)
    assert ready["b50"]["valid"] == 475
    assert ready["nh"]["positive"] == ready["b50"]["positive"] == 1
    assert ready["nl"]["value"] == 0
    with pytest.raises(ValueError):
        breadth(members+[0], data, True)
    with pytest.raises(ValueError):
        breadth(members, data, False)


def test_repair_differs_from_net_change_and_grade_requires_all_inputs():
    assert breadth_change([50]+[25]*19+[38]) == {"net":-12,"from_low":13,"repaired":True}
    assert breadth_change([50]+[25]*18+[None,38]) is None
    assert health(65,60,None) == {"best":1,"worst":2,"missing":1}
    assert health(None,None,3) == {"best":2,"worst":4,"missing":2}
