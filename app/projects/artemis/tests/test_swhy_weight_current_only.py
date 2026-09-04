from types import SimpleNamespace

import pandas as pd

from artemis.consts import DeptServices
from artemis.engines.task_engine.download.zh.stock_zh_a_industry_weight_swhy_child import (
    StockZHAIndustryWeightSWHYChild,
)
from artemis.engines.task_engine.download.zh.stock_zh_a_industry_weight_swhy_parent import (
    StockZHAIndustryWeightSWHY,
)


class _Logger:
    def __init__(self):
        self.events = []

    def info(self, event):
        self.events.append(event)


def test_current_only_filters_unknown_registry_securities():
    task = StockZHAIndustryWeightSWHYChild()
    ctx = SimpleNamespace(
        params={
            "current_only": True,
            "known_security_keys": [["000001", "SZ"]],
        },
        run_id="weight-current-test",
        logger=_Logger(),
    )
    frame = pd.DataFrame(
        [
            {
                "INDEX_CODE": "801010.SI",
                "CON_CODE": "000001.SZ",
                "TRADE_DATE": "20260101",
                "WEIGHT": 1.5,
            },
            {
                # 退市股：不在 PhoenixA 注册表，整批 upsert 会 400（run 898）。
                "INDEX_CODE": "801010.SI",
                "CON_CODE": "002505.SZ",
                "TRADE_DATE": "20240101",
                "WEIGHT": 0.5,
            },
        ]
    )

    rows = task.post_process(ctx, {"801010.SI": frame})

    assert len(rows) == 1
    assert rows[0]["symbol"] == "000001"
    event = next(
        e for e in ctx.logger.events if e["event"] == "swhy_weight_current_filter"
    )
    assert event["filtered_unknown"] == 1
    assert event["kept"] == 1


def test_current_only_loads_only_active_registry_securities():
    class _Phoenix:
        def get_securities(self, **kwargs):
            assert kwargs["status"] == "active"
            return {
                4889: {
                    "symbol": "000001",
                    "exchange": "SZ",
                }
            }

    task = StockZHAIndustryWeightSWHYChild()
    ctx = SimpleNamespace(
        params={"current_only": True},
        dept_http={DeptServices.PHOENIXA: _Phoenix()},
    )

    task.load_dynamic_parameters(ctx)

    assert ctx.params["known_security_keys"] == [["000001", "SZ"]]


def test_parent_plan_forwards_current_only_to_children():
    task = StockZHAIndustryWeightSWHY()
    ctx = SimpleNamespace(
        params={
            "index_codes": ["801010.SI", "851426.SI"],
            "start_date": "2015-01-01",
            "end_date": None,
            "current_only": True,
        },
        run_id="weight-plan-test",
        logger=_Logger(),
    )

    specs = task.plan(ctx)

    assert len(specs) == 2
    assert all(spec["params"]["current_only"] is True for spec in specs)
