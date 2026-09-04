from __future__ import annotations

from typing import Any, Dict, List

import akshare as ak
import pandas as pd

from artemis.consts import DeptServices, TaskCode
from artemis.core import TaskContext
from artemis.engines.task_engine.fanout_unit import FanoutOrchestratorUnit
from artemis.engines.task_engine.download.risk_download_utils import (
    date_string,
    rate_limited_call,
)
from artemis.engines.task_engine.worker_unit import WorkerUnit

from .common import (
    frame_rows,
    fred_frame,
    opportunity_start_date,
    registry_by_code,
)


AK_SPECS = [
    ("macro_china_pmi", {}, "月份", {
        "CN_PMI_MANUFACTURING": "制造业-指数",
        "CN_PMI_NON_MANUFACTURING": "非制造业-指数",
    }),
    ("macro_china_gyzjz", {}, "月份", {"CN_INDUSTRIAL_PRODUCTION_YOY": "同比增长"}),
    ("macro_china_consumer_goods_retail", {}, "月份", {"CN_RETAIL_SALES_YOY": "同比增长"}),
    ("macro_china_gdzctz", {}, "月份", {"CN_FAI_YOY": "同比增长"}),
    ("macro_china_hgjck", {}, "月份", {"CN_EXPORT_YOY": "当月出口额-同比增长"}),
    ("macro_china_cpi", {}, "月份", {"CN_CPI_YOY": "全国-同比增长"}),
    ("macro_china_ppi", {}, "月份", {"CN_PPI_YOY": "当月同比增长"}),
    ("macro_china_money_supply", {}, "月份", {"CN_M2_YOY": "货币和准货币(M2)-同比增长"}),
    ("macro_china_shrzgm", {}, "月份", {"CN_SOCIAL_FINANCING_FLOW": "社会融资规模增量"}),
    ("macro_china_new_financial_credit", {}, "月份", {"CN_NEW_RMB_LOANS": "当月"}),
    ("rate_interbank", {"market": "上海银行同业拆借市场", "symbol": "Shibor人民币", "indicator": "隔夜"}, "报告日", {"CN_SHIBOR_ON": "利率"}),
    ("rate_interbank", {"market": "上海银行同业拆借市场", "symbol": "Shibor人民币", "indicator": "1周"}, "报告日", {"CN_SHIBOR_1W": "利率"}),
    ("rate_interbank", {"market": "上海银行同业拆借市场", "symbol": "Shibor人民币", "indicator": "3月"}, "报告日", {"CN_SHIBOR_3M": "利率"}),
    ("repo_rate_query", {"symbol": "银银间回购定盘利率"}, "date", {"CN_FDR007": "FDR007"}),
]

FRED_SPECS = {
    "US_RETAIL_SALES": "RSAFS",
    "US_INDUSTRIAL_PRODUCTION": "INDPRO",
}


class OpportunityMacroIndicatorsChild(WorkerUnit):
    """Download phase-1 growth, inflation and liquidity observations."""

    def load_dynamic_parameters(self, ctx: TaskContext) -> None:
        phoenix = ctx.dept_http[DeptServices.PHOENIXA]
        identities = registry_by_code(phoenix.list_macro_series(), "series_id")
        required_codes = {
            code for _, _, _, fields in AK_SPECS for code in fields
        } | set(FRED_SPECS)
        missing = sorted(required_codes - identities.keys())
        if missing:
            ctx.fail(f"macro series missing from PhoenixA registry: {missing}", phase="load_dynamic_parameters")
            return
        ctx.params["series_registry"] = identities
        for source, codes in (
            ("akshare", required_codes - set(FRED_SPECS)),
            ("fred", set(FRED_SPECS)),
        ):
            ids = [identities[code]["series_id"] for code in codes]
            latest = phoenix.get_macro_indicator_last_updates(source=source, series_ids=ids)
            ctx.params[f"{source}_start_dates"] = {
                identity_id: opportunity_start_date(
                    ctx.params, latest.get(identity_id), "2015-01-01"
                )
                for identity_id in ids
            }
        ctx.params["pending_requests"] = [
            {
                "source": "akshare",
                "api_name": api_name,
                "kwargs": kwargs,
                "date_field": date_field,
                "value_fields": value_fields,
            }
            for api_name, kwargs, date_field, value_fields in AK_SPECS
        ] + [
            {
                "source": "fred",
                "code": code,
                "series_id": series_id,
            }
            for code, series_id in FRED_SPECS.items()
        ]

    def execute(self, ctx: TaskContext) -> Dict[str, Any]:
        result: Dict[str, Any] = {"akshare": [], "fred": {}}
        for request in (ctx.params or {}).get("pending_requests", []):
            if request["source"] == "akshare":
                api_name = request["api_name"]
                kwargs = request["kwargs"]
                downloader = getattr(ak, api_name)
                frame = rate_limited_call(
                    ctx,
                    api_name,
                    lambda downloader=downloader, kwargs=kwargs:
                    downloader(**kwargs),
                )
                result["akshare"].append((
                    api_name,
                    request["date_field"],
                    request["value_fields"],
                    frame,
                ))
            else:
                code = request["code"]
                series_id = request["series_id"]
                result["fred"][code] = rate_limited_call(
                    ctx,
                    f"fred:{series_id}",
                    lambda series_id=series_id: fred_frame(series_id),
                )
        return result

    def post_process(self, ctx: TaskContext, result: Any) -> Dict[str, List[Dict[str, Any]]]:
        identities = ctx.params["series_registry"]
        end_date = date_string((ctx.params or {}).get("end_date") or pd.Timestamp.now())
        rows: Dict[str, List[Dict[str, Any]]] = {"akshare": [], "fred": []}
        for api_name, date_field, value_fields, frame in result.get("akshare", []):
            rows["akshare"].extend(frame_rows(
                frame,
                date_field=date_field,
                value_fields=value_fields,
                identities=identities,
                id_field="series_id",
                date_output_field="observation_date",
                value_output_field="value",
                start_dates=ctx.params["akshare_start_dates"],
                end_date=end_date,
                extra={"source_api": api_name},
            ))
        for code, frame in result.get("fred", {}).items():
            series_id = FRED_SPECS[code]
            rows["fred"].extend(frame_rows(
                frame,
                date_field="observation_date",
                value_fields={code: series_id},
                identities=identities,
                id_field="series_id",
                date_output_field="observation_date",
                value_output_field="value",
                start_dates=ctx.params["fred_start_dates"],
                end_date=end_date,
                extra={"fred_series_id": series_id},
            ))
        return rows

    def sink(self, ctx: TaskContext, rows: Dict[str, List[Dict[str, Any]]]) -> None:
        phoenix = ctx.dept_http[DeptServices.PHOENIXA]
        for source, source_rows in rows.items():
            if source_rows and not phoenix.upsert_macro_indicators(source=source, rows=source_rows, run_id=ctx.run_id):
                ctx.fail(f"failed to sink {source} macro indicators", phase="sink")
                return
        ctx.stats["akshare_rows"] = len(rows["akshare"])
        ctx.stats["fred_rows"] = len(rows["fred"])


class OpportunityMacroIndicators(FanoutOrchestratorUnit):
    worker_cls = OpportunityMacroIndicatorsChild
    child_task_code = TaskCode.OPPORTUNITY_MACRO_INDICATORS_CHILD
    fanout_param = 'pending_requests'
