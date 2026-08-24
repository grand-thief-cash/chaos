from artemis.services.opportunity_industry_cards import (
    INDUSTRY_CARD_SPECS,
    build_industry_card,
)

IDENTITIES = {
    "industry": {
        "US_PCB_PPI": 1,
        "US_SEMICONDUCTOR_PPI": 2,
    },
    "spots": {},
    "futures": {"CU0": 3},
    "companies": {
        "AAPL": 11,
        "MSFT": 12,
        "AMZN": 13,
        "GOOGL": 14,
        "META": 15,
        "NVDA": 16,
        "AVGO": 17,
    },
}


def fake_change_loader(**kwargs):
    return {
        "domain": kwargs["domain"],
        "identity_id": kwargs["identity_id"],
        "source": kwargs["source"],
        "code": str(kwargs["identity_id"]),
        "coverage": {"row_count": 10, "freshness_days": 1, "freshness_status": "current"},
        "latest": {"date": "2026-08-01", "value": 100},
        "changes": {"previous": None, "1m": None, "3m": None, "12m": None},
    }


def test_each_pilot_is_bounded_to_eight_explicit_indicator_slots():
    assert set(INDUSTRY_CARD_SPECS) == {"pcb", "memory"}
    assert all(len(spec["indicators"]) == 8 for spec in INDUSTRY_CARD_SPECS.values())


def test_pcb_card_separates_direct_proxy_and_missing_capabilities():
    card = build_industry_card(
        "pcb",
        client=object(),
        identities=IDENTITIES,
        change_loader=fake_change_loader,
    )

    assert card["capability"] == {"direct": 2, "proxy": 1, "missing": 5}
    assert card["indicator_count"] == 8
    capex = card["indicators"][0]
    assert capex["runtime_status"] == "ready"
    assert len(capex["summaries"]) == 7
    assert all(item["domain"] == "capex" for item in capex["summaries"])
    assert card["indicators"][1]["runtime_status"] == "missing"


def test_memory_card_does_not_present_broad_proxies_as_direct_data():
    card = build_industry_card(
        "memory",
        client=object(),
        identities=IDENTITIES,
        change_loader=fake_change_loader,
    )

    assert card["capability"] == {"direct": 0, "proxy": 2, "missing": 6}
    available = [item for item in card["indicators"] if item["summaries"]]
    assert {item["availability"] for item in available} == {"proxy"}
    assert card["indicators"][0]["name"] == "DRAM 现货与合约价格"


def test_indicator_is_stale_when_every_populated_summary_is_stale():
    def stale_loader(**kwargs):
        summary = fake_change_loader(**kwargs)
        summary["coverage"]["freshness_status"] = "stale"
        return summary

    card = build_industry_card(
        "pcb",
        client=object(),
        identities=IDENTITIES,
        change_loader=stale_loader,
    )

    assert card["indicators"][0]["runtime_status"] == "stale"
