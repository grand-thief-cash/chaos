from __future__ import annotations

import importlib.util
import sys
from datetime import date, timedelta
from pathlib import Path


MODULE_PATH = Path(__file__).resolve().parents[1] / "tools/evaluate_domestic_market_signals.py"
SPEC = importlib.util.spec_from_file_location("market_falsification", MODULE_PATH)
assert SPEC is not None and SPEC.loader is not None
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)


def test_roc_auc_is_tie_aware_and_directional() -> None:
    assert MODULE.roc_auc([False, False, True, True], [0.1, 0.2, 0.8, 0.9]) == 1.0
    assert MODULE.roc_auc([False, True, False, True], [0.5, 0.5, 0.5, 0.5]) == 0.5
    assert MODULE.roc_auc([False, False], [0.1, 0.2]) is None


def test_parse_date_accepts_phoenixa_date_and_midnight_timestamp() -> None:
    assert MODULE._parse_date("2026-09-03") == date(2026, 9, 3)
    assert MODULE._parse_date("2026-09-03T00:00:00Z") == date(2026, 9, 3)


def test_episode_grouping_and_forward_labels_do_not_use_onset_day() -> None:
    start = date(2020, 1, 1)
    samples = []
    for position in range(90):
        stress = position in {30, 31, 50, 75}
        samples.append(
            MODULE.Sample(
                trade_date=start + timedelta(days=position),
                features={
                    "_drawdown_20d": -0.10 if stress else -0.01,
                    "_event_above_ma20_ratio": 0.20 if stress else 0.70,
                    "_event_new_low_ratio": 0.25 if stress else 0.01,
                    "_volatility_ratio": 1.5 if stress else 1.0,
                },
                stress_active=stress,
            )
        )

    episodes = MODULE.identify_episodes(samples, cooldown_days=20)

    assert [item.onset_date for item in episodes] == [start + timedelta(days=30), start + timedelta(days=75)]
    assert samples[10].forward_event_20d is True
    assert samples[30].forward_event_20d is False
    assert samples[55].forward_event_20d is True


def test_decision_stops_composite_without_incremental_oos_auc() -> None:
    metrics = [
        {"kind": "SIMPLE_BASELINE", "auc_test": 0.64},
        {"kind": "SIMPLE_BASELINE", "auc_test": 0.58},
    ]
    deployed = {
        "leading": [
            {
                "signal_code": "DEPLOYED_STRUCTURAL_FRAGILITY",
                "auc_validate": 0.61,
                "auc_test": 0.65,
            }
        ],
        "matched_leading_baselines": [
            {"signal_code": "BASELINE_TRAILING_DRAWDOWN_20D", "auc_test": 0.64}
        ],
    }

    confirmation_baselines = [
        {
            "signal_code": "BASELINE_TRAILING_DRAWDOWN_20D",
            "contemporaneous_stress_auc": 0.90,
        }
    ]
    deployed["confirmation"] = [
        {
            "signal_code": "DEPLOYED_FRACTURE_SIGNAL",
            "contemporaneous_stress_auc": 0.91,
        }
    ]

    decision = MODULE.decide_model(
        metrics, deployed, confirmation_baselines, episode_count=8
    )

    assert decision["decision"] == "STOP_MARKET_COMPOSITE"
    assert decision["incremental_test_auc"] == 0.01
    assert (
        decision["fracture_signal_decision"]
        == "REPLACE_F_WITH_TRANSPARENT_CONFIRMATION_BASELINES"
    )


def test_decision_requires_enough_independent_events() -> None:
    decision = MODULE.decide_model([], {}, [], episode_count=4)

    assert decision["decision"] == "INSUFFICIENT_EVENT_HISTORY"
