"""Validate financial V1 using production GETs; never call rebuild/write APIs.

Run on 142 with PYTHONPATH=. ../../../venv/bin/python
scripts/validate_company_quality_readonly.py --full-universe
"""
from __future__ import annotations

import argparse
import json
import math
import time
from datetime import datetime, timezone

import httpx

import artemis.engines.task_engine  # noqa: F401 - initialize logging/config imports
from artemis.core.clients.phoenixA_client import PhoenixAClient
from artemis.services.bi import BIService
from artemis.services.bi.company_quality import INCOME_FIELDS, BALANCE_FIELDS, CASHFLOW_FIELDS, METRICS
from artemis.services.bi.company_quality_core import CORE_METRICS


def probe_free_source():
    """Bounded public JSON probe from AKShare's documented Eastmoney adapter.

    This is only an availability probe, not a validated alternate provider and
    never a fallback used by the scorecard.
    """
    base = "https://emweb.securities.eastmoney.com/PC_HSF10/NewFinanceAnalysis/"
    params = {"companyType": "4", "reportDateType": "0", "code": "SZ300750"}
    result = []
    with httpx.Client(timeout=20, follow_redirects=True) as client:
        for name, dates_path, values_path in [
            ("balance_sheet", "zcfzbDateAjaxNew", "zcfzbAjaxNew"),
            ("income", "lrbDateAjaxNew", "lrbAjaxNew"),
            ("cashflow", "xjllbDateAjaxNew", "xjllbAjaxNew"),
        ]:
            try:
                response = client.get(base + dates_path, params=params)
                response.raise_for_status()
                dates = response.json().get("data") or []
                sample_dates = ",".join(str(r["REPORT_DATE"])[:10] for r in dates[:2])
                if not sample_dates:
                    raise ValueError("no report dates")
                response = client.get(base + values_path, params={**params, "reportType": "1", "dates": sample_dates})
                response.raise_for_status()
                rows = response.json().get("data") or []
                result.append({"source": "eastmoney_public_json", "statement": name, "status": "responding",
                               "date_count": len(dates), "sample_rows": len(rows),
                               "sample_field_count": len(rows[0]) if rows else 0,
                               "scope": "one probe; not a stability or field-semantics acceptance"})
            except Exception as exc:
                result.append({"source": "eastmoney_public_json", "statement": name, "status": "unverified",
                               "error_type": type(exc).__name__})
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="192.168.31.72")
    parser.add_argument("--port", type=int, default=8085)
    parser.add_argument("--symbols", default="300750,002847,600519,002714,000651")
    parser.add_argument("--full-universe", action="store_true")
    parser.add_argument("--probe-free-source", action="store_true")
    args = parser.parse_args()
    start = time.monotonic()
    service = BIService()
    client = PhoenixAClient(args.host, args.port, timeout_seconds=100)
    service._client = lambda _environment=None: client
    # Bypass both L1 and Redis; validation reads and computes only.
    if args.full_universe:
        snapshot = service._build_company_quality_snapshot(environment="production", financial_source="amazing_data")
        records = snapshot["items"]
        result = {
            "companies": len(records), "published": sum(r.get("company_score") is not None for r in records),
            "ranked_companies": sum(r.get("eligible_for_pilot_watchlist", False) for r in records),
            "metric_valid_counts": {code: sum(r["metrics"][code]["absolute_score"] is not None for r in records) for code in CORE_METRICS},
            "ranking_coverage": service._ranking_coverage(records),
            "unscored_reasons": {},
        }
        for row in records:
            for reason in row.get("score_unpublished_reasons", []):
                result["unscored_reasons"][reason] = result["unscored_reasons"].get(reason, 0) + 1
            if row.get("company_score") is not None:
                assert row["coverage"] == 1 and row["valid_metric_count"] == 12
                assert not row["score_unpublished_reasons"]
                assert math.isclose(sum(m["contribution"] or 0 for m in row["metrics"].values()), row["company_score"], abs_tol=.01)
            assert all(m["weight"] == 0 and m["metric_score"] is None for m in row["supplemental_metrics"].values())
        service._get_company_quality_snapshot = lambda **_: snapshot
        ranked = service.get_company_quality_watchlist(limit=1)
        assert result["published"] > 0, "No published scores: reject source-selection regression"
        assert result["published"] / result["companies"] >= .9, "Reject broad-coverage regression"
        assert ranked["total"] == result["published"] == result["ranked_companies"]
        result["default_rank_total"] = ranked["total"]
    else:
        result = {"scope": "raw sample only; no market peer scores"}
        snapshot = None
    securities = client.get_securities(symbols=args.symbols.split(","), exchanges=["SH", "SZ"])
    result["samples"] = []
    for sid, security in securities.items():
        if snapshot is not None:
            if sid not in snapshot["by_id"]:
                result["samples"].append({"symbol": security["symbol"], "status": "outside_non_financial_universe"})
                continue
            detail = service.get_company_quality_detail(security_id=sid)
        else:
            tables = []
            for statement, fields in [("income", INCOME_FIELDS), ("balance_sheet", BALANCE_FIELDS), ("cashflow", CASHFLOW_FIELDS)]:
                tables.append(service._index_period_rows(service._fetch_financial_rows("production", "amazing_data", statement,
                    fields, "1990-01-01", datetime.now(timezone.utc).date().isoformat(), sid, None)))
            inc, bal, cf = tables
            annual_inc = {p: r for p, r in inc.items() if p.endswith("12-31")}
            detail = service._calculate_company_record(security=security, income=annual_inc, balance=bal, cashflow=cf, industry=None)
            detail["trend_views"] = service._build_trend_views(inc, bal, cf)
        assert len(detail["metrics"]) == 12
        eps = detail["supplemental_metrics"]["adjusted_eps_cagr_5y"]
        if eps.get("raw_value") is not None:
            assert eps["evidence"]["status"] == "valid"
            assert len(eps["evidence"]["annual"]) == 6
        if detail.get("company_score") is not None:
            assert detail["coverage"] == 1 and not detail["score_unpublished_reasons"]
            assert detail["eligible_for_pilot_watchlist"]
            assert math.isclose(sum(m["contribution"] or 0 for m in detail["metrics"].values()), detail["company_score"], abs_tol=.01)
        views = detail["trend_views"]
        result["samples"].append({
            "symbol": security["symbol"], "name": security["name"], "company_score": detail.get("company_score"),
            "coverage": detail.get("coverage"),
            "roic_data_gaps": detail["supplemental_metrics"]["roic_5y_median"].get("data_gaps", []),
            "scoring_window": detail.get("scoring_window"), "risk_flags": detail.get("risk_flags"),
            "report_revision_warnings": detail.get("report_revision_warnings", []),
            "missing_metrics": detail.get("missing_metrics") or [{"code": code, "reason": m["reason_code"]}
                for code, m in detail["metrics"].items() if m["raw_value"] is None],
            "history": views["metadata"], "point_counts": {k: len(views[k]) for k in ("annual", "half_yearly", "quarterly", "ttm")},
            "latest_quarters": [{k: p.get(k) for k in ("period", "revenue", "revenue_yoy", "adjusted_net_profit_yoy", "operating_cashflow_yoy")}
                for p in views["quarterly"][-2:]],
            "eps_evidence": eps.get("evidence"),
        })
    if args.probe_free_source:
        result["free_source_probe"] = probe_free_source()
    result["elapsed_seconds"] = round(time.monotonic() - start, 2)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
