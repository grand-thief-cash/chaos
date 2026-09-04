from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import requests

from artemis.consts import DeptServices, TaskCode
from artemis.core import TaskContext
from artemis.engines.task_engine.fanout_unit import FanoutOrchestratorUnit
from artemis.engines.task_engine.download.risk_download_utils import rate_limited_call
from artemis.engines.task_engine.worker_unit import WorkerUnit


CAPEX_TAGS = (
    "PaymentsToAcquirePropertyPlantAndEquipment",
    "PaymentsForAdditionsToPropertyPlantAndEquipment",
    "PaymentsToAcquireProductiveAssets",
)

# CompanyFacts can expose a standalone quarter, fiscal YTD and trailing-twelve-
# month fact for the same 10-Q end date.  Phase 1 deliberately keeps one
# canonical cumulative fact per fiscal period so comparisons stay auditable.
PERIOD_DURATION_RANGES: Dict[str, Tuple[int, int, str, str]] = {
    "Q1": (60, 125, "ytd", "3M YTD"),
    "Q2": (150, 220, "ytd", "6M YTD"),
    "Q3": (235, 315, "ytd", "9M YTD"),
    "FY": (330, 400, "fy", "FY"),
}


def _duration_days(start: Any, end: Any) -> Optional[int]:
    try:
        start_date = datetime.strptime(str(start or "")[:10], "%Y-%m-%d").date()
        end_date = datetime.strptime(str(end or "")[:10], "%Y-%m-%d").date()
    except ValueError:
        return None
    duration = (end_date - start_date).days + 1
    return duration if duration > 0 else None


def _canonical_period(fact: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    form = str(fact.get("form") or "").upper()
    fp = str(fact.get("fp") or "").upper()
    canonical_fp = "FY" if form == "10-K" else fp
    rule = PERIOD_DURATION_RANGES.get(canonical_fp)
    duration = _duration_days(fact.get("start"), fact.get("end"))
    if rule is None or duration is None:
        return None
    minimum, maximum, period_kind, period_label = rule
    if not minimum <= duration <= maximum:
        return None
    return {
        "fp": canonical_fp,
        "period_kind": period_kind,
        "period_label": period_label,
        "duration_days": duration,
    }


class OpportunityUSCapexChild(WorkerUnit):
    """Persist raw SEC CompanyFacts CapEx observations in financial_statement."""

    def load_dynamic_parameters(self, ctx: TaskContext) -> None:
        companies = [item for item in ((ctx.params or {}).get("companies") or []) if isinstance(item, dict)]
        symbols = [str(item.get("symbol") or "").strip().upper() for item in companies]
        phoenix = ctx.dept_http[DeptServices.PHOENIXA]
        securities = phoenix.get_securities(
            symbols=symbols, asset_type="stock", market="us", limit=max(100, len(symbols) * 2),
        )
        by_symbol = {row["symbol"].upper(): row for row in securities.values()}
        missing = sorted(set(symbols) - by_symbol.keys())
        manual_rows = [
            {
                "symbol": symbol,
                "name": str(item.get("name") or "").strip(),
                "exchange": str(item.get("exchange") or "NASDAQ").strip().upper(),
                "asset_type": "stock",
                "market": "us",
                "status": "active",
            }
            for item, symbol in zip(companies, symbols)
            if symbol in missing and str(item.get("name") or "").strip()
        ]
        if manual_rows:
            if not phoenix.upsert_securities(manual_rows, run_id=ctx.run_id):
                ctx.fail("failed to register configured US company identities", phase="load_dynamic_parameters")
                return
            securities = phoenix.get_securities(
                symbols=symbols, asset_type="stock", market="us", limit=max(100, len(symbols) * 2),
            )
            by_symbol = {row["symbol"].upper(): row for row in securities.values()}
            missing = sorted(set(symbols) - by_symbol.keys())
        if missing:
            ctx.fail(f"US stock identities missing: {missing}", phase="load_dynamic_parameters")
            return
        ctx.params["pending_companies"] = [
            {**item, "symbol": symbol, "security_id": int(by_symbol[symbol]["security_id"]), "security_name": by_symbol[symbol]["name"]}
            for item, symbol in zip(companies, symbols)
        ]

    def execute(self, ctx: TaskContext) -> Dict[str, Any]:
        headers = {
            "User-Agent": str((ctx.params or {}).get("sec_user_agent") or "ArtemisOpportunityDiscovery/1.0 machine@local"),
            "Accept-Encoding": "gzip, deflate",
        }
        timeout = float((ctx.params or {}).get("request_timeout_seconds", 30))
        result: Dict[str, Any] = {}
        for company in (ctx.params or {}).get("pending_companies", []):
            cik = str(company.get("cik") or "").strip().zfill(10)
            if not cik:
                continue
            result[company["symbol"]] = {
                "company": company,
                "payload": rate_limited_call(
                    ctx,
                    f"sec_companyfacts:{company['symbol']}",
                    lambda cik=cik: self._companyfacts(cik, headers, timeout),
                ),
            }
        return result

    @staticmethod
    def _companyfacts(cik: str, headers: Dict[str, str], timeout: float) -> Dict[str, Any]:
        response = requests.get(
            f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json",
            headers=headers,
            timeout=timeout,
        )
        response.raise_for_status()
        return response.json()

    def post_process(self, ctx: TaskContext, result: Any) -> List[Dict[str, Any]]:
        start_date = str(
            (ctx.params or {}).get("backfill_start_date")
            or (ctx.params or {}).get("start_date")
            or "2015-01-01"
        )
        rows: Dict[tuple, Dict[str, Any]] = {}
        for item in result.values() if isinstance(result, dict) else []:
            company = item["company"]
            facts = ((item.get("payload") or {}).get("facts") or {}).get("us-gaap") or {}
            for tag in CAPEX_TAGS:
                units = ((facts.get(tag) or {}).get("units") or {}).get("USD") or []
                for fact in units:
                    end = str(fact.get("end") or "")
                    form = str(fact.get("form") or "")
                    filed = str(fact.get("filed") or "")
                    if end < start_date or form not in {"10-K", "10-Q"} or fact.get("val") is None:
                        continue
                    period = _canonical_period(fact)
                    if period is None:
                        continue
                    fp = period["fp"]
                    statement_code = f"SEC_CAPEX_{fp}"
                    row = {
                        "security_id": company["security_id"],
                        "source": "sec",
                        "statement_type": "cashflow",
                        "reporting_period": end,
                        "report_type": form,
                        "statement_code": statement_code,
                        "security_name": company["security_name"],
                        "ann_date": filed,
                        "actual_ann_date": filed,
                        "comp_type_code": 0,
                        "data_json": {
                            "capex": fact["val"],
                            "unit": "USD",
                            "tag": tag,
                            "start": fact.get("start"),
                            "end": end,
                            "filed": filed,
                            "form": form,
                            "fy": fact.get("fy"),
                            "fp": fp,
                            "period_kind": period["period_kind"],
                            "period_label": period["period_label"],
                            "duration_days": period["duration_days"],
                            "frame": fact.get("frame"),
                            "accn": fact.get("accn"),
                        },
                    }
                    key = (company["security_id"], end, form, statement_code)
                    # CompanyFacts repeats comparative periods in later filings.
                    # Keep the earliest filing so the stored fact remains point-in-time.
                    if key not in rows or filed < rows[key]["actual_ann_date"]:
                        rows[key] = row
        return list(rows.values())

    def sink(self, ctx: TaskContext, rows: List[Dict[str, Any]]) -> None:
        phoenix = ctx.dept_http[DeptServices.PHOENIXA]
        for offset in range(0, len(rows), 500):
            if not phoenix.upsert_financial_statements(
                rows[offset:offset + 500], data_source="sec", statement_type="cashflow", run_id=ctx.run_id,
            ):
                ctx.fail("failed to sink SEC CapEx facts", phase="sink")
                return
        ctx.stats["rows"] = len(rows)


class OpportunityUSCapex(FanoutOrchestratorUnit):
    worker_cls = OpportunityUSCapexChild
    child_task_code = TaskCode.OPPORTUNITY_US_CAPEX_CHILD
    fanout_param = 'pending_companies'
