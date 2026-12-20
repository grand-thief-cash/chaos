from datetime import datetime, timezone

import pytest

from artemis.services.us_halts import parse

NOW = datetime(2026, 12, 18, 19, tzinfo=timezone.utc)


def feed(*pairs):
    items = "".join(f"""<item><n:HaltDate>12/18/2026</n:HaltDate><n:HaltTime>12:23:45.005</n:HaltTime>
      <n:IssueSymbol>{symbol}</n:IssueSymbol><n:ReasonCode>{code}</n:ReasonCode></item>"""
                    for symbol, code in pairs)
    return f"""<rss xmlns:n="http://www.nasdaqtrader.com/"><channel><title>NASDAQTrader.com</title>
      <description>NASDAQ Trade Halts</description><pubDate>Fri, 18 Dec 2026 19:00:00 GMT</pubDate>
      <n:numItems>{len(pairs)}</n:numItems>{items}</channel></rss>""".encode()


def test_single_security_never_proves_a_market_halt():
    result = parse(feed(("ONE", "T12"), ("ABC", "LUDP")), NOW)
    assert not result["notices"] and result["status"] == "OBSERVED"
    assert parse(feed(("ABC", "")), NOW)["status"] == "PARTIAL"


def test_market_and_resumption_remain_review_only():
    report = parse(feed(("A", "MWC1"), ("B", "MWC1"), ("A", "MWC1"), ("B", "MWCQ")), NOW)
    assert report["records"] == 3
    assert [item["kind"] for item in report["notices"]] == ["LEVEL1", "RESUMPTION"]
    assert report["notices"][0]["affected"] == 2
    assert report["status"] == "REVIEW_REQUIRED"


def test_stale_truncated_and_unsafe():
    for bad in (feed().replace(b"19:00", b"14:00"), feed().replace(b">0<", b">2<"),
                b"<!DOCTYPE rss>" + feed()):
        with pytest.raises(ValueError):
            parse(bad, NOW)
