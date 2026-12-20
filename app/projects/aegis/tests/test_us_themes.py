from datetime import datetime, timezone
import json

from aegis.application.us_themes import themes


def poll(*cues):
    items = []
    for i, cue in enumerate(cues):
        acc = f"0000000001-25-00000{i}"
        item = dict(symbol=f"S{i}", accession=acc, digest="a"*64, form="8-K", status="REVIEW_REQUIRED",
                    source=f"https://www.sec.gov/Archives/edgar/data/1/{acc.replace('-', '')}/ex.htm",
                    accepted="2025-03-04T15:00:00Z", retrieved="2025-03-05T13:00:00Z", extractor="sec-leads-v1",
                    leads=[dict(topic="ORDERS", cue=c, locator="block 1, sentence 2", evidence="b"*64)
                           for c in cue.split()])
        items.append(item)
    return dict(checked="2025-03-05T14:00:00Z", items=items)


def test_denominator_and_repeated_filings(tmp_path):
    r = poll("DOWN", "NEGATED", "DOWN UP", "", "CONDITIONAL", "DOWN", "UP")
    r["items"][-1]["status"] = "INDEX_ONLY"
    r["items"][-2]["retrieved"] = "2025-03-05T15:00:00Z"
    r["items"].append(r["items"][0].copy())
    result = themes(tmp_path, r, datetime(2025, 3, 5, 15, tzinfo=timezone.utc))
    assert result["size"] == 7
    assert result["counts"] == dict(PARSED=5, FAILED=1, INVALID=1, EXPIRED=0)
    row = result["rows"][0]
    assert row["hits"] == 1 and row["percent"] == 20 and row["silent"] == 1
    assert row["cases"][2]["cue"] == "MIXED"
    assert themes(tmp_path, r, datetime(2025, 4, 1, tzinfo=timezone.utc).replace(hour=15))["rows"][0]["percent"] is None


def test_changed_document_not_carried_forward(tmp_path):
    prior = poll("DOWN")
    (tmp_path/"20250305T134500Z.json").write_text(json.dumps(prior))
    current = poll("WITHDRAWAL")
    current["checked"] = "2025-03-05T16:00:00Z"
    item = current["items"][0]
    item.update(digest="c"*64, retrieved="2025-03-05T15:00:00Z")
    item["leads"][0]["topic"] = "GUIDANCE"
    v = themes(tmp_path, current, datetime(2025, 3, 5, 17, tzinfo=timezone.utc))
    assert item["prior_version"]["change"] == "DOCUMENT_CHANGED"
    assert v["rows"][0]["hits"] == 0 and v["rows"][3]["hits"] == 1


def test_no_inferred_financing_silence_from_legacy_or_shortlist(tmp_path):
    r = poll("UP", "NEGATED", "DOWN")
    first, second, third = r["items"]
    third["leads"] *= 8
    first["signals"] = [dict(first["leads"][0], topic="FINANCING", cue="DIFFICULTY")]
    result = themes(tmp_path, r, datetime(2025, 3, 5, 15, tzinfo=timezone.utc))
    assert result["counts"]["INVALID"] == 1
    assert result["rows"][0]["denominator"] == 2
    row = result["rows"][-1]
    assert row["denominator"] == 1 and row["percent"] == 100 and row["silent"] == 0
