from io import StringIO

import pytest

from tools.verify_us_etf_input import check_csv, COLUMNS

FIRST = "2026-11-25,SPY,USD,RAW_CLOSE,100,1,0,fixture,v1,2026-11-25T22:00:00Z,local"
SECOND = "2026-11-27,SPY,USD,RAW_CLOSE,50,2,0,fixture,v1,2026-11-27T18:00:00Z,local"


def verify(*rows):
    text = "\n".join([",".join(COLUMNS), *rows])
    return check_csv(StringIO(text), source="fixture", license_id="local",
                     as_of="2026-12-01T12:00:00Z")


@pytest.mark.parametrize("values,expected", [("50,2,0", "1"), ("99,1,1", "1"),
                                             ("50,2,1", "1.02"), ("99,1,", None), ("99,,0", None)])
def test_action_adjusted_once_across_early_close_and_holiday(values, expected):
    row = SECOND.replace("50,2,0", values)
    result = verify(row, FIRST, row)
    assert result["rows"] == 2 and result["mode"] == "DRY_RUN"
    assert result["checks"][1]["factor"] == expected
    assert result["comparable"] == int(expected is not None)


@pytest.mark.parametrize("before,after", [("SPY", "SPX"), ("USD", "EUR"), ("RAW_CLOSE", "ADJUSTED"),
    ("50,", "NaN,"), ("local", "unknown"), ("fixture", "other"), ("v1", "v2"),
    ("2026-11-27T18", "2026-11-27T17"), ("2026-11-27T18", "2026-12-15T18"),
    ("2026-11-27,", "2026-11-26,")])
def test_reject_bad_rows(before, after):
    with pytest.raises(ValueError):
        verify(FIRST, SECOND.replace(before, after))


def test_gap_conflict_and_different_funds():
    with pytest.raises(ValueError, match="conflicting"):
        verify(SECOND, SECOND.replace("50,2", "51,2"))
    assert verify(FIRST, SECOND.replace("SPY", "RSP"))["comparable"] == 0
    assert verify(FIRST, SECOND.replace("2026-11-27", "2026-11-30").replace("T18", "T22"))["comparable"] == 0
