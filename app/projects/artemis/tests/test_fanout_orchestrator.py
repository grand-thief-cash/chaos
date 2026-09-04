from types import SimpleNamespace

from artemis.engines.task_engine.fanout_unit import FanoutOrchestratorUnit
from artemis.engines.task_engine.download.zh.stock_zh_a_earnings_consensus import (
    StockZHAEarningsConsensus,
)
from artemis.engines.task_engine.worker_unit import WorkerUnit


class _Leaf(WorkerUnit):
    def load_dynamic_parameters(self, ctx):
        ctx.params["pending_specs"] = [
            {"symbol": "A", "security_id": 1, "payload": [1]},
            {"symbol": "B", "security_id": 2, "payload": [2]},
            {"symbol": "C", "security_id": 3, "payload": [3]},
        ]
        self.resolved_registry = {1: "A", 2: "B", 3: "C"}


class _Parent(FanoutOrchestratorUnit):
    worker_cls = _Leaf
    child_task_code = "LEAF"
    fanout_param = "pending_specs"
    preserve_partial_success = True


def test_fanout_plan_is_exact_one_to_one_and_keeps_shared_parameters():
    ctx = SimpleNamespace(params={
        "end_date": "2026-08-31",
        "child_timeout_seconds": 42,
    })
    parent = _Parent()
    parent.load_dynamic_parameters(ctx)
    original = list(ctx.params["pending_specs"])

    specs = parent.plan(ctx)

    assert len(specs) == len(original)
    assert [spec["key"] for spec in specs] == ["LEAF"] * len(original)
    assert [spec["params"]["pending_specs"][0] for spec in specs] == original
    assert all(spec["timeout_seconds"] == 42 for spec in specs)
    assert all(
        spec["params"]["end_date"] == "2026-08-31"
        and spec["params"]["_orchestrator_prepared_params"] is True
        for spec in specs
    )
    assert ctx.params["max_child_failures"] == len(original)
    assert ctx.params["max_consecutive_child_failures"] == len(original)


def test_fanout_children_do_not_share_mutable_item_or_worker_state():
    ctx = SimpleNamespace(params={})
    parent = _Parent()
    parent.load_dynamic_parameters(ctx)
    specs = parent.plan(ctx)

    specs[0]["params"]["pending_specs"][0]["payload"].append(99)
    specs[0]["params"]["_orchestrator_worker_state"][
        "resolved_registry"
    ][1] = "changed"

    assert ctx.params["pending_specs"][0]["payload"] == [1]
    assert specs[1]["params"]["pending_specs"][0]["payload"] == [2]
    assert ctx.params["_orchestrator_worker_state"][
        "resolved_registry"
    ][1] == "A"


def test_earnings_fanout_calls_market_wide_eastmoney_once_without_losing_scope():
    securities = [
        {"symbol": "000001", "security_id": 1},
        {"symbol": "000002", "security_id": 2},
        {"symbol": "600000", "security_id": 3},
    ]
    ctx = SimpleNamespace(params={
        "pending_securities": securities,
        "include_eastmoney": True,
    })

    specs = StockZHAEarningsConsensus().plan(ctx)

    assert len(specs) == len(securities)
    assert sum(
        bool(spec["params"]["include_eastmoney"])
        for spec in specs
    ) == 1
    assert specs[0]["params"]["eastmoney_securities"] == securities
    assert all(
        spec["params"]["eastmoney_securities"] == []
        for spec in specs[1:]
    )
    assert [
        spec["params"]["pending_securities"][0]
        for spec in specs
    ] == securities
