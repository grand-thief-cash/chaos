"""Company Quality Score pilot computed directly from PhoenixA raw data.

This is a raw-data pilot of the Company Quality Watch List. It keeps valuation
and price outside the model, adds an auditable financial-health slice, and
uses Redis only as a rebuildable Artemis-owned materialized cache.
"""
from __future__ import annotations

import math
import json
import re
import statistics
import threading
import time
from bisect import bisect_left, bisect_right
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from artemis.services.bi.base import BIServiceBase
from artemis.core import cfg_mgr
from artemis.core.clients.redis_json_cache import RedisJSONCache
from artemis.services.ai_review import AIReviewService
from artemis.services.bi.company_quality_metrics import ADDITIONAL_METRICS, complete_annual_metrics
from artemis.services.bi.company_quality_shares import reconstruct_eps
from artemis.services.bi.company_quality_core import CORE_METRICS, calculate_core


PILOT_VERSION = "company-quality-operations-v2.0"
EVIDENCE_CONTRACT_VERSION = "company-quality-evidence-v1.1"
PILOT_WEIGHT_TOTAL = 100.0
DEFAULT_SNAPSHOT_TTL_SECONDS = 72 * 60 * 60
MIN_INDUSTRY_PEERS = 15

METRICS: Dict[str, Dict[str, Any]] = {
    "roic_5y_median": {
        "label": "ROIC 5年中位数",
        "module": "profitability",
        "weight": 12.0,
        "unit": "ratio",
        "anchors": [(0.0, 0.0), (0.10, 50.0), (0.15, 80.0), (0.225, 98.0), (0.30, 100.0)],
    },
    "adjusted_roe_5y_median": {
        "label": "扣非 ROE 5年中位数",
        "module": "profitability",
        "weight": 8.0,
        "unit": "ratio",
        "anchors": [(0.0, 0.0), (0.10, 50.0), (0.15, 80.0), (0.225, 98.0), (0.30, 100.0)],
    },
    "cfo_to_adjusted_ni_5y_aggregate": {
        "label": "经营现金流 / 扣非利润（5年累计）",
        "module": "earnings_quality",
        "weight": 8.0,
        "unit": "multiple",
        "anchors": [(0.0, 0.0), (0.75, 50.0), (1.0, 80.0), (1.2, 98.0), (1.5, 100.0)],
    },
    "revenue_cagr_5y": {
        "label": "营业收入 5年 CAGR",
        "module": "growth",
        "weight": 6.0,
        "unit": "ratio",
        "anchors": [(-0.10, 0.0), (0.0, 0.0), (0.07, 50.0), (0.13, 80.0), (0.20, 98.0), (0.30, 100.0)],
    },
    "current_ratio_5y_median": {
        "label": "流动比率 5年中位数",
        "module": "financial_health",
        "weight": 3.0,
        "unit": "multiple",
        "anchors": [(0.5, 0.0), (1.0, 40.0), (1.5, 75.0), (2.0, 90.0), (3.0, 100.0)],
    },
    "liabilities_to_assets_5y_median": {
        "label": "资产负债率 5年中位数",
        "module": "financial_health",
        "weight": 3.0,
        "unit": "ratio",
        "anchors": [(0.0, 100.0), (0.30, 95.0), (0.50, 80.0), (0.70, 45.0), (0.90, 0.0)],
    },
    "cash_to_short_debt_latest": {
        "label": "最新年报现金 / 短期有息债务",
        "module": "financial_health",
        "weight": 3.0,
        "unit": "multiple",
        "anchors": [(0.0, 0.0), (0.50, 40.0), (1.0, 75.0), (1.5, 90.0), (2.5, 100.0)],
    },
}
METRICS["liabilities_to_assets_5y_median"]["lower_is_better"] = True
METRICS.update(ADDITIONAL_METRICS)
SUPPLEMENTAL_CODES = {"roic_5y_median", "cfo_to_adjusted_ni_5y_aggregate", "fcf_margin_5y_median",
                      "cash_to_short_debt_latest", "adjusted_eps_cagr_5y", "net_debt_to_ebitda_5y_median",
                      "interest_coverage_5y_median", "goodwill_to_equity_latest"}

INCOME_FIELDS = [
    "OPERA_REV", "TOT_OPERA_REV", "NET_PRO_AFTER_DED_NR_GL", "EBIT",
    "TOTAL_PROFIT", "INCOME_TAX", "LESS_OPERA_COST", "EBITDA", "FIN_EXP_INT_EXP",
]
BALANCE_FIELDS = [
    "TOT_SHARE_EQUITY_INCL_MIN_INT", "TOT_SHARE_EQUITY_EXCL_MIN_INT",
    "TOTAL_ASSETS", "TOTAL_LIAB", "TOTAL_CUR_ASSETS", "TOTAL_CUR_LIAB",
    "CURRENCY_CAP", "ST_BORROWING", "NONCUR_LIAB_DUE_WITHIN_1Y",
    "LT_LOAN", "BONDS_PAYABLE", "LEASE_LIABILITY", "ACCT_RECEIVABLE", "INV", "GOODWILL", "TOT_SHARE",
]
CASHFLOW_FIELDS = ["NET_CASH_FLOW_OPERA_ACT", "FREE_CASH_FLOW"]
DEBT_FIELDS = [
    "ST_BORROWING", "NONCUR_LIAB_DUE_WITHIN_1Y", "LT_LOAN",
    "BONDS_PAYABLE", "LEASE_LIABILITY",
]


class CompanyQualityMixin(BIServiceBase):
    """Read-only company quality pilot over raw annual statements."""

    _company_quality_cache: Dict[Tuple[str, str], Dict[str, Any]] = {}
    _company_quality_cache_lock = threading.Lock()

    @staticmethod
    def _core_window():
        now = datetime.now(timezone.utc)
        # Roll the common cohort in May, not Jan 1 when annual reports for the
        # previous fiscal year are still being published at different times.
        end = now.year - (1 if now.month >= 5 else 2)
        start = max(2021, end - 4)
        periods = [f"{year}-12-31" for year in range(start, end + 1)]
        return {"start_period": periods[0], "end_period": periods[-1], "periods": periods,
                "annual_points": len(periods), "required_annual_points": 5, "growth_years": 4,
                "average_balance_periods": periods[1:]}

    def get_company_quality_config(self) -> Dict[str, Any]:
        return {
            "version": PILOT_VERSION,
            "evidence_contract_version": EVIDENCE_CONTRACT_VERSION,
            "score_method": self._score_method(),
            "status": "financial_v1",
            "official_company_score_published": True,
            "raw_data_only": True,
            "feature_platform_used": False,
            "read_only": True,
            "scored_weight": PILOT_WEIGHT_TOTAL,
            "final_scorecard_weight": 100.0,
            "metrics": [
                {"code": code, **{k: v for k, v in cfg.items() if k != "anchors"}}
                for code, cfg in CORE_METRICS.items()
            ],
            "supplemental_metrics": [{"code": code, "label": cfg["label"], "weight": 0, "role": "evidence_only"}
                                     for code, cfg in METRICS.items() if code in SUPPLEMENTAL_CODES],
            "scoring_window": self._core_window(),
            "boundaries": [
                "仅一套12项经营质量分，固定30/25/25/20权重；基础指标全部可计算才发布，不按缺项重分配权重",
                "最近5个完整年度点，最早从2021年开始；增长为4年，平均资产/权益使用窗口内后4年，不需2020期初",
                "统一年度评分窗口每年5月滚动，不随单家公司提前披露而变动；最新季报和TTM仍独立更新趋势",
                "ROIC、精细债务、商誉和重建EPS等仅作补充证据，不参与总分；不是完整治理评级",
                "指标合成分为绝对分与同行分的几何平均；补充证据缺失不扣分，最新经营趋势不混入年度总分",
                "同行比较以comparison.basis和comparison.unit为准；流动比率比较绝对分，不将分数当作财务比率",
                "亏损、负权益是经营风险，不当作缺数；缺失原始字段不补零，不扣覆盖率惩罚分",
                "榜单展示所有可可靠评分公司；覆盖率只作数据说明，不另设90%入榜门槛",
                "合并报表及调整表按公告日期整行选择；调整表缺原表已有评分字段时保留原表并提示，不跨版本补值",
                "历史租赁空值须核对准则衔接，不自动补零；调整后年初表不同于前一年期末表",
                "不包含估值、股价、动量、目标价或买卖建议",
                "行业归属使用当前申万二级快照，不允许据此做历史行业中性回测",
                "债务和商誉空值不当作零；扣非EPS送转股调整未验证时保留缺失及原因",
                "重建扣非EPS采用按日加权总股本及已实施送转股调整，并非公告基本/稀释EPS；股本需逐年与财报对账",
                "评分窗口与历史趋势分开；年度、半年、单季度及TTM展示全部可用历史，不重复计入评分",
                "当前快照按已知公告日过滤，仅支持当前评价；不承诺历史时点修订回放",
                "95分不自动成为Elite：最新TTM、行业同行及治理数据还需资格验证",
                "银行、保险、证券等金融企业不适用本模型",
            ],
            "cache": {
                "owner": "artemis",
                "backend": "redis_with_memory_l1",
                "ttl_seconds": self._snapshot_ttl_seconds(),
                "manual_refresh_supported": True,
            },
        }

    def get_company_quality_watchlist(
        self,
        *,
        environment: str = "production",
        financial_source: str = "amazing_data",
        query: Optional[str] = None,
        industry_category_id: Optional[int] = None,
        min_score: Optional[float] = None,
        max_score: Optional[float] = None,
        confidence: Optional[str] = None,
        include_excluded: bool = False,
        sort_by: str = "company_score",
        sort_order: str = "desc",
        limit: int = 50,
        offset: int = 0,
        refresh: bool = False,
    ) -> Dict[str, Any]:
        snapshot = self._get_company_quality_snapshot(
            environment=environment,
            financial_source=financial_source,
            refresh=refresh,
        )
        rows = list(snapshot["items"])
        # An explicit search is a lookup, not merely a filter over the ranked
        # watch list.  It must still find companies whose coverage is too low.
        if not include_excluded and not (query and query.strip()) and confidence != "excluded":
            rows = [row for row in rows if row.get("company_score") is not None]
        if query:
            needle = query.strip().lower()
            rows = [
                row for row in rows
                if needle in str(row.get("symbol", "")).lower()
                or needle in str(row.get("name", "")).lower()
            ]
        if industry_category_id is not None:
            rows = [row for row in rows if (row.get("industry") or {}).get("category_id") == industry_category_id]
        if min_score is not None:
            rows = [row for row in rows if row.get("company_score") is not None and row["company_score"] >= min_score]
        if max_score is not None:
            rows = [row for row in rows if row.get("company_score") is not None and row["company_score"] <= max_score]
        if confidence:
            rows = [row for row in rows if row.get("confidence") == confidence]

        allowed_sort = {"pilot_score", "company_score", "industry_percentile", "coverage", "symbol", "name"}
        if sort_by not in allowed_sort:
            raise ValueError(f"unsupported sort_by: {sort_by}")
        if sort_by == "pilot_score":  # Legacy API alias, not a second score.
            sort_by = "company_score"
        reverse = sort_order.lower() != "asc"
        rows.sort(
            key=lambda row: self._sort_key(row.get(sort_by)),
            reverse=reverse,
        )
        total = len(rows)
        page_rows = [self._summary_view(row) for row in rows[offset: offset + limit]]
        scored = [row["company_score"] for row in rows if row.get("company_score") is not None]
        return {
            "generated_at": snapshot["generated_at"],
            "as_of_period": snapshot["as_of_period"],
            "version": PILOT_VERSION,
            "status": "financial_v1",
            "environment": environment,
            "financial_source": financial_source,
            "read_only": True,
            "official_company_score_published": True,
            "items": page_rows,
            "total": total,
            "limit": limit,
            "offset": offset,
            "summary": {
                "scored": len(scored),
                "pilot_95_plus": sum(1 for score in scored if score >= 95),
                "published": sum(row.get("company_score") is not None for row in rows),
                "average_score": round(sum(scored) / len(scored), 2) if scored else None,
                "industries": len({row.get("industry", {}).get("category_id") for row in rows if row.get("industry")}),
            },
            "ranking_coverage": self._ranking_coverage(snapshot["items"]),
            "scoring_window": self._core_window(),
            "cache": self._cache_metadata(snapshot),
            "boundaries": self.get_company_quality_config()["boundaries"],
        }

    def get_company_quality_detail(
        self,
        *,
        security_id: int,
        environment: str = "production",
        financial_source: str = "amazing_data",
        refresh: bool = False,
    ) -> Dict[str, Any]:
        snapshot = self._get_company_quality_snapshot(
            environment=environment,
            financial_source=financial_source,
            refresh=refresh,
        )
        row = snapshot["by_id"].get(int(security_id))
        if row is None:
            raise ValueError(f"no annual non-financial statements found for security_id={security_id}")
        detail = dict(row)
        pulse = self._build_current_pulse(
            security_id=security_id,
            environment=environment,
            financial_source=financial_source,
            annual_metrics={"adjusted_roe_5y_median": row["metrics"]["adjusted_roe_recent"],
                            **row["metrics"], **row.get("supplemental_metrics", {})},
        )
        detail.update(pulse)
        detail["elite_95_eligible"] = bool(
            detail.get("elite_95_annual_eligible")
            and (pulse.get("current_pulse") or {}).get("ttm", {}).get("adjusted_net_profit", 0) is not None
            and ((pulse.get("current_pulse") or {}).get("ttm", {}).get("adjusted_net_profit") or 0) > 0
            and ((pulse.get("current_pulse") or {}).get("ttm", {}).get("operating_cashflow") or 0) > 0
        )
        detail["operating_analysis"] = self._build_operating_analysis(detail)
        detail.update({
            "generated_at": snapshot["generated_at"],
            "version": PILOT_VERSION,
            "evidence_contract_version": EVIDENCE_CONTRACT_VERSION,
            "score_method": self._score_method(),
            "status": "financial_v1",
            "environment": environment,
            "financial_source": financial_source,
            "read_only": True,
            "official_company_score_published": detail.get("company_score") is not None,
            "cache": self._cache_metadata(snapshot),
            "boundaries": self.get_company_quality_config()["boundaries"],
        })
        return detail

    def get_company_quality_ai_review(
        self,
        *,
        security_id: int,
        environment: str = "production",
        financial_source: str = "amazing_data",
    ) -> Dict[str, Any]:
        detail = self.get_company_quality_detail(
            security_id=security_id,
            environment=environment,
            financial_source=financial_source,
            refresh=False,
        )
        evidence = self._anonymous_review_packet(detail)
        result = AIReviewService().review_company_operations(evidence)
        result.update({
            "evidence_version": PILOT_VERSION,
            "as_of_period": detail.get("as_of_period"),
            "latest_period": (detail.get("current_pulse") or {}).get("latest_period"),
        })
        return result

    def get_company_quality_industries(
        self,
        *,
        environment: str = "production",
        financial_source: str = "amazing_data",
        refresh: bool = False,
    ) -> Dict[str, Any]:
        snapshot = self._get_company_quality_snapshot(
            environment=environment,
            financial_source=financial_source,
            refresh=refresh,
        )
        return {
            "generated_at": snapshot["generated_at"],
            "as_of_period": snapshot["as_of_period"],
            "items": snapshot["industries"],
            "ranking_coverage": self._ranking_coverage(snapshot["items"]),
            "cache": self._cache_metadata(snapshot),
        }

    @staticmethod
    def _sort_key(value: Any) -> Tuple[int, Any]:
        return (0, value) if value is not None else (-1, 0)

    @staticmethod
    def _summary_view(row: Dict[str, Any]) -> Dict[str, Any]:
        keys = (
            "security_id", "symbol", "name", "exchange", "industry",
            "as_of_period", "pilot_score", "company_score",
            "industry_percentile", "pilot_band", "coverage", "confidence",
            "eligible_for_pilot_watchlist", "exclusion_reasons", "warnings",
            "score_status", "score_unpublished_reasons", "missing_metrics", "valid_metric_count", "metric_count",
            "core_exclusion_reasons",
            "scoring_window", "risk_flags", "industry_rank_scope", "industry_rank_coverage",
        )
        return {key: row.get(key) for key in keys}

    def _get_company_quality_snapshot(
        self,
        *,
        environment: str,
        financial_source: str,
        refresh: bool,
    ) -> Dict[str, Any]:
        key = (environment, financial_source)
        ttl_seconds = self._snapshot_ttl_seconds()
        now = time.monotonic()
        cached = self._company_quality_cache.get(key)
        cached_ttl = min(ttl_seconds, int((cached or {}).get("_l1_ttl_seconds") or ttl_seconds))
        if not refresh and cached and now - cached["_cached_at"] < cached_ttl:
            cached["_cache_backend"] = "memory"
            return cached
        with self._company_quality_cache_lock:
            cached = self._company_quality_cache.get(key)
            cached_ttl = min(ttl_seconds, int((cached or {}).get("_l1_ttl_seconds") or ttl_seconds))
            if not refresh and cached and now - cached["_cached_at"] < cached_ttl:
                cached["_cache_backend"] = "memory"
                return cached
            redis_key = self._redis_snapshot_key(environment, financial_source)
            if not refresh:
                try:
                    payload, redis_ttl = RedisJSONCache.get_json(redis_key)
                    if payload:
                        payload["by_id"] = {
                            int(row["security_id"]): row for row in payload.get("items", [])
                        }
                        payload["_cached_at"] = time.monotonic()
                        payload["_l1_ttl_seconds"] = redis_ttl or ttl_seconds
                        payload["_cache_backend"] = "redis"
                        payload["_cache_ttl_remaining_seconds"] = redis_ttl
                        self._company_quality_cache[key] = payload
                        return payload
                except Exception:
                    # Cache loss must never make this read-only report unavailable.
                    pass
            built = self._build_company_quality_snapshot(
                environment=environment,
                financial_source=financial_source,
            )
            built["_cached_at"] = time.monotonic()
            built["_l1_ttl_seconds"] = ttl_seconds
            built["_cache_backend"] = "computed"
            built["_cache_ttl_remaining_seconds"] = ttl_seconds
            self._company_quality_cache[key] = built
            try:
                RedisJSONCache.set_json(
                    redis_key,
                    {
                        "generated_at": built["generated_at"],
                        "as_of_period": built["as_of_period"],
                        "items": built["items"],
                        "industries": built["industries"],
                    },
                    ttl_seconds,
                )
            except Exception:
                pass
            return built

    @staticmethod
    def _snapshot_ttl_seconds() -> int:
        try:
            value = int(cfg_mgr.get_config().redis.company_quality_ttl_seconds)
            return max(3600, value)
        except Exception:
            return DEFAULT_SNAPSHOT_TTL_SECONDS

    @staticmethod
    def _redis_snapshot_key(environment: str, financial_source: str) -> str:
        try:
            config = cfg_mgr.get_config()
            prefix = str(config.redis.key_prefix).strip(":")
            runtime_env = str(config.env)
        except Exception:
            prefix, runtime_env = "artemis:v1", "unknown"
        return f"{prefix}:{runtime_env}:company-quality:{PILOT_VERSION}:{EVIDENCE_CONTRACT_VERSION}:{environment}:{financial_source}"

    def _cache_metadata(self, snapshot: Dict[str, Any]) -> Dict[str, Any]:
        ttl_seconds = self._snapshot_ttl_seconds()
        generated = snapshot.get("generated_at")
        expires_at = None
        try:
            expires_at = (datetime.fromisoformat(generated) + timedelta(seconds=ttl_seconds)).isoformat()
        except (TypeError, ValueError):
            pass
        remaining = snapshot.get("_cache_ttl_remaining_seconds")
        if generated:
            try:
                age = (datetime.now(timezone.utc) - datetime.fromisoformat(generated)).total_seconds()
                remaining = max(0, min(ttl_seconds, int(ttl_seconds - age)))
            except (TypeError, ValueError):
                pass
        return {
            "owner": "artemis",
            "backend": snapshot.get("_cache_backend", "memory"),
            "ttl_seconds": ttl_seconds,
            "ttl_remaining_seconds": remaining,
            "generated_at": generated,
            "expires_at": expires_at,
            "manual_refresh_supported": True,
        }

    def _build_company_quality_snapshot(
        self,
        *,
        environment: str,
        financial_source: str,
    ) -> Dict[str, Any]:
        client = self._client(environment)
        securities = client.get_securities(
            asset_type="stock", market="zh_a", exchanges=["SH", "SZ"], limit=20000,
        )
        securities = {
            sid: item for sid, item in securities.items()
            if item.get("exchange") in {"SH", "SZ"} and not self._is_st_name(str(item.get("name", "")))
        }

        current_year = datetime.now(timezone.utc).year
        period_start = f"{current_year - 7}-01-01"
        period_end = f"{current_year - 1}-12-31"
        with ThreadPoolExecutor(max_workers=5) as pool:
            income_future = pool.submit(
                self._fetch_financial_rows, environment, financial_source, "income",
                INCOME_FIELDS, period_start, period_end,
            )
            balance_future = pool.submit(
                self._fetch_financial_rows, environment, financial_source, "balance_sheet",
                BALANCE_FIELDS, period_start, period_end,
            )
            cashflow_future = pool.submit(
                self._fetch_financial_rows, environment, financial_source, "cashflow",
                CASHFLOW_FIELDS, period_start, period_end,
            )
            equity_future = pool.submit(self._fetch_share_evidence_rows, environment,
                                        financial_source, "equity-structure", period_end)
            dividend_future = pool.submit(self._fetch_share_evidence_rows, environment,
                                          financial_source, "dividend", period_end)
            income_rows = income_future.result()
            balance_rows = balance_future.result()
            cashflow_rows = cashflow_future.result()
            equity_rows = equity_future.result()
            dividend_rows = dividend_future.result()

        income_by_id = self._index_annual_rows(income_rows)
        balance_by_id = self._index_annual_rows(balance_rows)
        cashflow_by_id = self._index_annual_rows(cashflow_rows)
        def group(rows):
            result = {}
            for r in rows:
                result.setdefault(int(r["security_id"]), []).append(r)
            return result
        equity_by_id, dividend_by_id = group(equity_rows), group(dividend_rows)
        industries = self._fetch_l2_industry_map(
            environment=environment, financial_source=financial_source,
        )

        records: List[Dict[str, Any]] = []
        for security_id, income in income_by_id.items():
            security = securities.get(security_id)
            if not security:
                continue
            record = self._calculate_company_record(
                security=security,
                income=income,
                balance=balance_by_id.get(security_id, {}),
                cashflow=cashflow_by_id.get(security_id, {}),
                industry=industries.get(security_id),
            )
            self._attach_share_metric(record, income, balance_by_id.get(security_id, {}),
                                     equity_by_id.get(security_id, []), dividend_by_id.get(security_id, []))
            records.append(record)

        self._attach_cross_section_scores(records)
        self._attach_company_scores(records)
        records.sort(key=lambda row: self._sort_key(row.get("company_score")), reverse=True)
        generated_at = datetime.now(timezone.utc).isoformat()
        periods = [str(row.get("as_of_period") or "") for row in records]
        industry_stats = self._build_industry_stats(records)
        return {
            "generated_at": generated_at,
            "as_of_period": max(periods) if periods else None,
            "items": records,
            "by_id": {int(row["security_id"]): row for row in records},
            "industries": industry_stats,
        }

    def _fetch_share_evidence_rows(self, environment, source, kind, period_end):
        client = self._client(environment)
        if kind == "equity-structure":
            path = f"/api/v2/equity-structure/{source}"
            params = {"change_end": period_end,
                      "fields": "security_id,ANN_DATE,CHANGE_DATE,TOT_SHARE,EX_CHANGE_DATE,SHARE_CHANGE_REASON"}
        else:
            path = f"/api/v2/corporate-action/{source}/dividend"
            params = {"fields": "DVD_PER_SHARE_STK,DATE_EX", "progress_code": "3"}
        page, size, rows = 1, 1000, []
        while True:
            response = client.get(path, {**params, "page": str(page), "page_size": str(size)})
            response.raise_for_status()
            payload = response.json()
            batch = self._extract_rows(payload)
            rows.extend(batch)
            total = self._extract_total(payload)
            if len(batch) < size or (total is not None and page * size >= total):
                return rows
            page += 1

    @classmethod
    def _attach_share_metric(cls, record, income, balance, equity_rows, dividends):
        value, evidence = reconstruct_eps(record["annual_periods"], income, balance,
                                          equity_rows, dividends, datetime.now(timezone.utc).date().isoformat())
        item = record.get("supplemental_metrics", record["metrics"])["adjusted_eps_cagr_5y"]
        item.update(raw_value=round(value, 8) if value is not None else None,
                    absolute_score=None,
                    status="valid" if value is not None else "missing", reason_code=evidence["reason_code"],
                    calculation_flags=["reconstructed_total_share_eps_not_reported_eps"], evidence=evidence,
                    source_fields=["income.NET_PRO_AFTER_DED_NR_GL", "balance_sheet.TOT_SHARE",
                                   "equity_structure.TOT_SHARE (万股 × 10000)", "equity_structure.EX_CHANGE_DATE",
                                   "dividend.DVD_PER_SHARE_STK", "dividend.DATE_EX", "dividend.progress_code=3"],
                    source_max_available_at=max([item.get("source_max_available_at") or ""] +
                        [str(r.get("ann_date") or "") for r in equity_rows + dividends
                         if str(r.get("ann_date") or "") <= datetime.now(timezone.utc).date().isoformat()]) or None)
        if value is not None:
            record["warnings"] = [w for w in record["warnings"] if w != "corporate_action_adjustment_unverified"]
            record["warnings"].append("reconstructed_total_share_eps_not_reported_eps")

    def _fetch_financial_rows(
        self,
        environment: str,
        financial_source: str,
        statement_type: str,
        fields: Sequence[str],
        period_start: str,
        period_end: str,
        security_id: Optional[int] = None,
        report_type: Optional[str] = "4",
    ) -> List[Dict[str, Any]]:
        client = self._client(environment)
        path = f"/api/v2/financial/{financial_source}/{statement_type}"
        page_size = 1000
        result: List[Dict[str, Any]] = []
        projected_fields = ["security_id", "reporting_period", "report_type", "ann_date", "actual_ann_date", "statement_code", *fields]
        for statement_code in ("1", "4"):
            result.extend(self._fetch_financial_variant(
                client, path, projected_fields, period_start, period_end,
                security_id, report_type, statement_code, page_size,
            ))
        return result

    def _fetch_financial_variant(self, client, path, projected_fields, period_start,
                                 period_end, security_id, report_type, statement_code, page_size):
        result = []
        page = 1
        while True:
            params = {
                "format": "flat",
                "page": str(page),
                "page_size": str(page_size),
                "period_start": period_start,
                "period_end": period_end,
                "statement_code": statement_code,
                "comp_type_code": "1",
                "fields": ",".join(dict.fromkeys(projected_fields)),
            }
            if report_type:
                params["report_type"] = report_type
            if security_id is not None:
                params["security_id"] = str(security_id)
            response = client.get(path, params)
            response.raise_for_status()
            payload = response.json()
            rows = self._extract_rows(payload)
            cutoff = datetime.now(timezone.utc).date().isoformat()
            result.extend(row for row in rows if self._row_is_visible(row, cutoff))
            total = self._extract_total(payload)
            if len(rows) < page_size or (total is not None and page * page_size >= total):
                break
            page += 1
        return result

    def _build_current_pulse(
        self,
        *,
        security_id: int,
        environment: str,
        financial_source: str,
        annual_metrics: Dict[str, Dict[str, Any]],
    ) -> Dict[str, Any]:
        """Load recent quarterly/YTD statements and derive a non-duplicating TTM overlay."""
        now = datetime.now(timezone.utc)
        # Detail history is independent of the six-point score window. Fetch
        # all available listed/pre-listing history, including YoY/TTM baselines.
        period_start = "1990-01-01"
        period_end = now.date().isoformat()
        with ThreadPoolExecutor(max_workers=3) as pool:
            income_future = pool.submit(
                self._fetch_financial_rows, environment, financial_source, "income",
                INCOME_FIELDS, period_start, period_end, security_id, None,
            )
            balance_future = pool.submit(
                self._fetch_financial_rows, environment, financial_source, "balance_sheet",
                BALANCE_FIELDS, period_start, period_end, security_id, None,
            )
            cashflow_future = pool.submit(
                self._fetch_financial_rows, environment, financial_source, "cashflow",
                CASHFLOW_FIELDS, period_start, period_end, security_id, None,
            )
            income = self._index_period_rows(income_future.result())
            balance = self._index_period_rows(balance_future.result())
            cashflow = self._index_period_rows(cashflow_future.result())

        if not income:
            return {"current_pulse": None, "quarterly_trend": []}
        latest_period = max(income)
        latest_income = income[latest_period]
        previous_same_period = self._previous_year_period(latest_period)
        latest_report_type = str(latest_income.get("report_type") or "")

        ttm_revenue = self._ttm_value(income, latest_period, self._revenue)
        ttm_adjusted_ni = self._ttm_value(
            income, latest_period,
            lambda row: self._number(row.get("NET_PRO_AFTER_DED_NR_GL")),
        )
        ttm_ebit = self._ttm_value(
            income, latest_period, lambda row: self._number(row.get("EBIT")),
        )
        ttm_total_profit = self._ttm_value(
            income, latest_period, lambda row: self._number(row.get("TOTAL_PROFIT")),
        )
        ttm_income_tax = self._ttm_value(
            income, latest_period, lambda row: self._number(row.get("INCOME_TAX")),
        )
        ttm_cfo = self._ttm_value(
            cashflow, latest_period,
            lambda row: self._number(row.get("NET_CASH_FLOW_OPERA_ACT")),
        )

        current_equity = self._number(balance.get(latest_period, {}).get("TOT_SHARE_EQUITY_EXCL_MIN_INT"))
        prior_equity = self._number(balance.get(previous_same_period, {}).get("TOT_SHARE_EQUITY_EXCL_MIN_INT"))
        avg_equity = self._strict_average(current_equity, prior_equity)
        ttm_adjusted_roe = (
            ttm_adjusted_ni / avg_equity
            if ttm_adjusted_ni is not None and avg_equity is not None and avg_equity > 0 else None
        )
        current_capital = self._invested_capital(balance.get(latest_period, {}))
        prior_capital = self._invested_capital(balance.get(previous_same_period, {}))
        avg_capital = self._strict_average(current_capital, prior_capital)
        tax_rate = 0.25
        if ttm_total_profit is not None and ttm_total_profit > 0 and ttm_income_tax is not None:
            candidate = ttm_income_tax / ttm_total_profit
            if 0 <= candidate <= 0.35:
                tax_rate = candidate
        ttm_roic = (
            ttm_ebit * (1 - tax_rate) / avg_capital
            if ttm_ebit is not None and avg_capital is not None and avg_capital > 0 else None
        )

        revenue_yoy = self._yoy_value(income, latest_period, self._revenue)
        adjusted_ni_yoy = self._yoy_value(
            income, latest_period,
            lambda row: self._number(row.get("NET_PRO_AFTER_DED_NR_GL")),
        )
        cfo_yoy = self._yoy_value(
            cashflow, latest_period,
            lambda row: self._number(row.get("NET_CASH_FLOW_OPERA_ACT")),
        )
        annual_roic = (annual_metrics.get("roic_5y_median") or {}).get("raw_value")
        annual_roe = (annual_metrics.get("adjusted_roe_5y_median") or {}).get("raw_value")
        signals = [
            self._growth_signal(revenue_yoy.get("growth") if revenue_yoy else None),
            self._growth_signal(adjusted_ni_yoy.get("growth") if adjusted_ni_yoy else None),
            self._level_signal(ttm_roic, annual_roic),
            self._level_signal(ttm_adjusted_roe, annual_roe),
        ]
        positive = sum(1 for signal in signals if signal > 0)
        negative = sum(1 for signal in signals if signal < 0)
        pulse_status = "improving" if positive >= negative + 2 else "weakening" if negative >= positive + 2 else "stable"

        trend: List[Dict[str, Any]] = []
        for period in sorted(income):
            trend.append({
                "period": period,
                "report_type": str(income[period].get("report_type") or ""),
                "revenue_ytd": self._revenue(income[period]),
                "adjusted_net_profit_ytd": self._number(income[period].get("NET_PRO_AFTER_DED_NR_GL")),
                "operating_cashflow_ytd": self._number(cashflow.get(period, {}).get("NET_CASH_FLOW_OPERA_ACT")),
                "revenue_yoy": (self._yoy_value(income, period, self._revenue) or {}).get("growth"),
                "adjusted_net_profit_yoy": (
                    self._yoy_value(
                        income, period,
                        lambda row: self._number(row.get("NET_PRO_AFTER_DED_NR_GL")),
                    ) or {}
                ).get("growth"),
            })
        return {
            "trend_views": self._build_trend_views(income, balance, cashflow),
            "current_pulse": {
                "latest_period": latest_period,
                "report_type": latest_report_type,
                "report_type_label": {"1": "一季报", "2": "半年报", "3": "三季报", "4": "年报"}.get(latest_report_type, latest_report_type),
                "status": pulse_status,
                "ttm": {
                    "revenue": ttm_revenue,
                    "adjusted_net_profit": ttm_adjusted_ni,
                    "operating_cashflow": ttm_cfo,
                    "roic": ttm_roic,
                    "adjusted_roe": ttm_adjusted_roe,
                },
                "ytd_yoy": {
                    "revenue": revenue_yoy,
                    "adjusted_net_profit": adjusted_ni_yoy,
                    "operating_cashflow": cfo_yoy,
                },
                "method": "flow TTM = current YTD + prior annual - prior-year same-period; balance uses current/prior-year same-period average",
            },
            "quarterly_trend": trend,
        }

    @classmethod
    def _build_operating_analysis(cls, detail: Dict[str, Any]) -> Dict[str, Any]:
        """Turn the same evidence into a compact operating narrative contract.

        This deliberately stays above product/channel-level business analysis:
        raw statements cannot support those claims without additional evidence.
        """
        pulse = detail.get("current_pulse") or {}
        yoy = pulse.get("ytd_yoy") or {}
        revenue_growth = (yoy.get("revenue") or {}).get("growth")
        profit_growth = (yoy.get("adjusted_net_profit") or {}).get("growth")
        cfo_growth = (yoy.get("operating_cashflow") or {}).get("growth")
        ttm = pulse.get("ttm") or {}
        cash_conversion = None
        if ttm.get("operating_cashflow") is not None and ttm.get("adjusted_net_profit") not in (None, 0):
            cash_conversion = ttm["operating_cashflow"] / ttm["adjusted_net_profit"]

        quarter_series = (detail.get("trend_views") or {}).get("quarterly")
        growth_series = [
            {"period": item.get("period"), "value": item.get("revenue_yoy")}
            for item in (quarter_series if quarter_series is not None else detail.get("quarterly_trend", []))
            if item.get("revenue_yoy") is not None
        ][-6:]
        direction = "insufficient_data"
        if len(growth_series) >= 2:
            # Use a small multi-period window so one sequential uptick does
            # not hide a material slowdown from a much higher growth base.
            window = growth_series[-4:]
            delta = window[-1]["value"] - window[0]["value"]
            direction = "accelerating" if delta >= 0.03 else "decelerating" if delta <= -0.03 else "stable"

        signals: List[Dict[str, Any]] = []
        if revenue_growth is not None:
            signals.append({
                "code": "revenue_growth",
                "label": "收入仍在增长" if revenue_growth > 0 else "收入同比收缩",
                "tone": "positive" if revenue_growth >= 0.10 else "neutral" if revenue_growth >= 0 else "negative",
                "evidence": {"period": pulse.get("latest_period"), "value": revenue_growth},
            })
        if revenue_growth is not None and profit_growth is not None:
            spread = profit_growth - revenue_growth
            signals.append({
                "code": "profit_revenue_spread",
                "label": "利润增速快于收入" if spread >= 0 else "利润增速慢于收入",
                "tone": "positive" if spread >= 0.05 else "neutral" if spread >= -0.05 else "negative",
                "evidence": {"profit_growth": profit_growth, "revenue_growth": revenue_growth, "spread": spread},
            })
        if cfo_growth is not None:
            signals.append({
                "code": "operating_cashflow_growth",
                "label": "经营现金流同比改善" if cfo_growth > 0 else "经营现金流同比走弱",
                "tone": "positive" if cfo_growth >= 0.10 else "neutral" if cfo_growth >= 0 else "negative",
                "evidence": {"period": pulse.get("latest_period"), "value": cfo_growth},
            })
        if cash_conversion is not None:
            signals.append({
                "code": "cash_conversion",
                "label": "利润现金含量良好" if cash_conversion >= 1 else "利润现金含量需跟踪",
                "tone": "positive" if cash_conversion >= 1 else "neutral" if cash_conversion >= 0.75 else "negative",
                "evidence": {"ttm_cfo_to_adjusted_profit": cash_conversion},
            })
        if direction != "insufficient_data":
            signals.append({
                "code": "revenue_growth_direction",
                "label": {"accelerating": "收入增速加快", "decelerating": "收入增速放缓", "stable": "收入增速大致稳定"}[direction],
                "tone": "positive" if direction == "accelerating" else "negative" if direction == "decelerating" else "neutral",
                "evidence": {"recent_yoy": growth_series},
            })

        positive = sum(item["tone"] == "positive" for item in signals)
        negative = sum(item["tone"] == "negative" for item in signals)
        if positive and negative:
            assessment = "mixed"
        elif positive >= 2:
            assessment = "improving"
        elif negative >= 2:
            assessment = "weakening"
        else:
            assessment = "mixed"
        return {
            "scope": "company_operations_only",
            "assessment": assessment,
            "latest_period": pulse.get("latest_period"),
            "growth_direction": direction,
            "facts": {
                "revenue_yoy": revenue_growth,
                "adjusted_net_profit_yoy": profit_growth,
                "operating_cashflow_yoy": cfo_growth,
                "profit_minus_revenue_growth": (
                    profit_growth - revenue_growth
                    if revenue_growth is not None and profit_growth is not None else None
                ),
                "ttm_cfo_to_adjusted_profit": cash_conversion,
            },
            "signals": signals,
            "limitations": [
                "仅依据结构化财务报表，不推断产品、渠道、品类或管理层动作",
                "经营现金流较高支持利润现金含量判断，但不证明利润真实性或审计无风险",
                "不包含股价、估值、市场预期或投资建议",
            ],
        }

    @staticmethod
    def _score_method() -> Dict[str, Any]:
        return {
            "purpose": "historical_operating_quality_screening",
            "metric_formula": "sqrt(absolute_score * relative_score)",
            "contribution_formula": "weight * metric_score / 100",
            "module_formula": "sum(weight * metric_score) / sum(module_metric_weights)",
            "company_formula": "round(sum(weight * metric_score / 100), 2)",
            "rounding": "metric scores and contributions: 4 decimals; module and company scores: 2 decimals",
            "relative_score_method": "midrank_percentile_after_winsorization; lower_is_better reverses percentile",
            "comparison_basis": "raw_value except current_ratio_recent, which uses bounded absolute_score",
            "risk_treatment": "explicit economic-risk ratios receive zero metric score, not a fabricated raw ratio",
            "scored_metrics": "metrics with role=scored and positive fixed weight; all 12 required",
            "supplemental_effect": "evidence_only; zero weight; missing evidence does not reduce score",
            "current_pulse_effect": "context_only; latest quarterly/half-year/TTM does not change annual score",
            "interpretation": "not an investment rating; no uncalibrated pass/excellent labels or audit assurance",
            "legacy_winsor_fields": "winsorized_value and peer.winsor bounds are comparison aliases; use comparison.unit, not raw unit",
        }

    @classmethod
    def _anonymous_review_packet(cls, detail: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "evidence_version": detail.get("version"),
            "evidence_contract_version": EVIDENCE_CONTRACT_VERSION,
            "score_method": detail.get("score_method") or cls._score_method(),
            "as_of_period": detail.get("as_of_period"),
            "report_revision_warnings": detail.get("report_revision_warnings", []),
            "scoring_window": detail.get("scoring_window"),
            "risk_flags": detail.get("risk_flags", []),
            "supplemental_metrics": detail.get("supplemental_metrics", {}),
            "industry": detail.get("industry"),
            "score": {
                "company_score": detail.get("company_score"),
                "score_status": detail.get("score_status"),
                "missing_metrics": detail.get("missing_metrics"),
                "coverage": detail.get("coverage"),
                "confidence": detail.get("confidence"),
                "eligible": detail.get("eligible_for_pilot_watchlist"),
                "modules": detail.get("modules"),
                "metrics": detail.get("metrics"),
            },
            "current_pulse": detail.get("current_pulse"),
            "operating_analysis": detail.get("operating_analysis"),
            "annual_trend": detail.get("trend"),
            "quarterly_trend": detail.get("quarterly_trend"),
            "trend_views": detail.get("trend_views"),
            "warnings": detail.get("warnings"),
            "boundaries": detail.get("boundaries"),
        }

    def _fetch_l2_industry_map(
        self,
        *,
        environment: str,
        financial_source: str,
    ) -> Dict[int, Dict[str, Any]]:
        client = self._client(environment)
        category_path = f"/api/v2/taxonomy/{financial_source}/swhy/zh_a/categories"
        response = client.get(category_path, {"level": "2", "page": "1", "page_size": "500"})
        response.raise_for_status()
        categories = self._extract_rows(response.json())

        def load_category(category: Dict[str, Any]) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
            category_id = int(category.get("id") or category.get("category_id") or 0)
            if category_id <= 0:
                return category, []
            path = f"/api/v2/taxonomy/{financial_source}/swhy/mapping/by_category/{category_id}"
            resp = client.get(path, {"page": "1", "page_size": "10000"})
            resp.raise_for_status()
            return category, self._extract_rows(resp.json())

        result: Dict[int, Dict[str, Any]] = {}
        with ThreadPoolExecutor(max_workers=8) as pool:
            for category, mappings in pool.map(load_category, categories):
                category_id = int(category.get("id") or category.get("category_id") or 0)
                meta = {
                    "category_id": category_id,
                    "code": str(category.get("category_code") or category.get("code") or ""),
                    "name": str(category.get("category_name") or category.get("name") or ""),
                    "level": int(category.get("level") or 2),
                    "taxonomy": "swhy",
                }
                for mapping in mappings:
                    sid = self._to_int(mapping.get("security_id"))
                    if sid:
                        result[sid] = meta
        return result

    @classmethod
    def _calculate_company_record(
        cls,
        *,
        security: Dict[str, Any],
        income: Dict[str, Dict[str, Any]],
        balance: Dict[str, Dict[str, Any]],
        cashflow: Dict[str, Dict[str, Any]],
        industry: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        periods = sorted(income.keys())[-6:]
        metrics, trend = cls._calculate_raw_metrics(
            periods=periods, income=income, balance=balance, cashflow=cashflow,
        )
        window = cls._core_window()
        core_metrics, risk_flags = calculate_core(cls, window["periods"], income, balance, cashflow)
        reasons: List[str] = []
        if len(window["periods"]) != 5 or any(p not in income for p in window["periods"]):
            reasons.append("incomplete_shared_annual_window")
        if any(m["absolute_score"] is None for m in core_metrics.values()):
            reasons.append("missing_core_metrics")
        for metric in metrics.values():
            metric.update(weight=0, role="evidence_only", absolute_score=None,
                          relative_score=None, metric_score=None, contribution=None)
        return {
            "security_id": int(security["security_id"]),
            "symbol": str(security.get("symbol") or ""),
            "name": str(security.get("name") or ""),
            "exchange": str(security.get("exchange") or ""),
            "market": str(security.get("market") or "zh_a"),
            "industry": industry,
            "as_of_period": window["end_period"],
            "annual_periods": periods,
            "scoring_window": window,
            "risk_flags": risk_flags,
            "supplemental_metrics": {code: metric for code, metric in metrics.items() if code in SUPPLEMENTAL_CODES},
            "report_revision_warnings": [
                {"statement_type": name, "period": p, **row["_revision_warning"]}
                for name, table in (("income", income), ("balance_sheet", balance), ("cashflow", cashflow))
                for p, row in table.items() if p in periods and row.get("_revision_warning")
            ],
            "metrics": core_metrics,
            "trend": trend,
            "pilot_score": None,
            "company_score": None,
            "industry_percentile": None,
            "pilot_band": "unscored",
            "coverage": 0.0,
            "confidence": "excluded",
            "eligible_for_pilot_watchlist": False,
            "exclusion_reasons": reasons,
            "positive_adjusted_profit_years": sum(
                (cls._number(income[p].get("NET_PRO_AFTER_DED_NR_GL")) or 0) > 0 for p in periods[-5:]
            ),
            "warnings": ["unknown_sparse_fields_not_zero", "current_industry_snapshot_only",
                         "corporate_action_adjustment_unverified", "governance_not_reviewed"],
            "publication_dates_complete": all(
                cls._available_date(table.get(p, {})) is not None
                for table in (income, balance, cashflow) for p in window["periods"]
            ),
        }

    @classmethod
    def _calculate_raw_metrics(
        cls,
        *,
        periods: Sequence[str],
        income: Dict[str, Dict[str, Any]],
        balance: Dict[str, Dict[str, Any]],
        cashflow: Dict[str, Dict[str, Any]],
    ) -> Tuple[Dict[str, Dict[str, Any]], List[Dict[str, Any]]]:
        recent_five = list(periods[-5:])
        tax_rates: List[float] = []
        for period in recent_five[-3:]:
            total_profit = cls._number(income.get(period, {}).get("TOTAL_PROFIT"))
            income_tax = cls._number(income.get(period, {}).get("INCOME_TAX"))
            if total_profit and total_profit > 0 and income_tax is not None:
                rate = income_tax / total_profit
                if 0 <= rate <= 0.35:
                    tax_rates.append(rate)
        normalized_tax_rate = statistics.median(tax_rates) if tax_rates else 0.25

        annual_roic: Dict[str, Optional[float]] = {}
        annual_roe: Dict[str, Optional[float]] = {}
        for index, period in enumerate(periods):
            previous = periods[index - 1] if index > 0 else None
            inc = income.get(period, {})
            bal = balance.get(period, {})
            prev_bal = balance.get(previous, {}) if previous else {}
            ebit = cls._number(inc.get("EBIT"))
            current_capital = cls._invested_capital(bal)
            previous_capital = cls._invested_capital(prev_bal)
            avg_capital = cls._strict_average(current_capital, previous_capital)
            annual_roic[period] = (
                ebit * (1 - normalized_tax_rate) / avg_capital
                if ebit is not None and avg_capital is not None and avg_capital > 0 else None
            )
            adjusted_ni = cls._number(inc.get("NET_PRO_AFTER_DED_NR_GL"))
            current_equity = cls._number(bal.get("TOT_SHARE_EQUITY_EXCL_MIN_INT"))
            previous_equity = cls._number(prev_bal.get("TOT_SHARE_EQUITY_EXCL_MIN_INT"))
            avg_equity = cls._strict_average(current_equity, previous_equity)
            annual_roe[period] = (
                adjusted_ni / avg_equity
                if adjusted_ni is not None and avg_equity is not None and avg_equity > 0 else None
            )

        roic_values = [annual_roic[p] for p in recent_five if annual_roic.get(p) is not None]
        roe_values = [annual_roe[p] for p in recent_five if annual_roe.get(p) is not None]
        adjusted_values = [
            cls._number(income.get(p, {}).get("NET_PRO_AFTER_DED_NR_GL")) for p in recent_five
        ]
        cfo_values = [
            cls._number(cashflow.get(p, {}).get("NET_CASH_FLOW_OPERA_ACT")) for p in recent_five
        ]
        cfo_ratio = None
        if len(recent_five) == 5 and all(v is not None for v in adjusted_values + cfo_values):
            adjusted_sum = sum(v for v in adjusted_values if v is not None)
            if adjusted_sum > 0:
                cfo_ratio = sum(v for v in cfo_values if v is not None) / adjusted_sum

        revenue_cagr = None
        contiguous = len(periods) == 6 and all(int(b[:4]) - int(a[:4]) == 1 for a, b in zip(periods, periods[1:]))
        if contiguous:
            start = cls._revenue(income.get(periods[0], {}))
            end = cls._revenue(income.get(periods[-1], {}))
            if start is not None and end is not None and start > 0 and end > 0:
                revenue_cagr = (end / start) ** (1 / 5) - 1

        current_ratios: List[float] = []
        liabilities_to_assets: List[float] = []
        for period in recent_five:
            bal = balance.get(period, {})
            current_assets = cls._number(bal.get("TOTAL_CUR_ASSETS"))
            current_liabilities = cls._number(bal.get("TOTAL_CUR_LIAB"))
            total_assets = cls._number(bal.get("TOTAL_ASSETS"))
            total_liabilities = cls._number(bal.get("TOTAL_LIAB"))
            if current_assets is not None and current_liabilities is not None and current_liabilities > 0:
                current_ratios.append(current_assets / current_liabilities)
            if total_assets is not None and total_assets > 0 and total_liabilities is not None:
                liabilities_to_assets.append(total_liabilities / total_assets)

        cash_to_short_debt = None
        if periods:
            latest_balance = balance.get(periods[-1], {})
            cash = cls._number(latest_balance.get("CURRENCY_CAP"))
            short_debt_parts = [
                cls._number(latest_balance.get("ST_BORROWING")),
                cls._number(latest_balance.get("NONCUR_LIAB_DUE_WITHIN_1Y")),
            ]
            # At least one raw debt field must exist: missing debt is never
            # silently reclassified as zero for the health metric.
            if cash is not None and all(value is not None for value in short_debt_parts):
                short_debt = sum(short_debt_parts)
                cash_to_short_debt = cash / short_debt if short_debt > 0 else 5.0

        values: Dict[str, Optional[float]] = {
            "roic_5y_median": statistics.median(roic_values) if len(roic_values) == 5 else None,
            "adjusted_roe_5y_median": statistics.median(roe_values) if len(roe_values) == 5 else None,
            "cfo_to_adjusted_ni_5y_aggregate": cfo_ratio,
            "revenue_cagr_5y": revenue_cagr,
            "current_ratio_5y_median": (
                statistics.median(current_ratios) if len(current_ratios) == 5 else None
            ),
            "liabilities_to_assets_5y_median": (
                statistics.median(liabilities_to_assets) if len(liabilities_to_assets) == 5 else None
            ),
            "cash_to_short_debt_latest": cash_to_short_debt,
        }
        extra_values, missing_reasons, annual_evidence = complete_annual_metrics(cls, periods, income, balance, cashflow)
        values.update(extra_values)
        if not contiguous:
            values = {code: None for code in values}
            missing_reasons = {code: "requires_6_consecutive_annual_periods" for code in values}
        if values.get("roic_5y_median") is None and contiguous:
            missing_reasons["roic_5y_median"] = "debt_components_missing_or_invalid_invested_capital"
        if values.get("cash_to_short_debt_latest") is None:
            missing_reasons.setdefault("cash_to_short_debt_latest", "short_debt_components_missing")
        metrics: Dict[str, Dict[str, Any]] = {}
        for code, cfg in METRICS.items():
            value = values[code]
            metrics[code] = {
                "code": code,
                "label": cfg["label"],
                "module": cfg["module"],
                "weight": cfg["weight"],
                "unit": cfg["unit"],
                "status": "valid" if value is not None and math.isfinite(value) else "missing",
                "reason_code": None if value is not None else missing_reasons.get(code, cls._metric_missing_reason(code, periods)),
                "raw_value": round(value, 8) if value is not None and math.isfinite(value) else None,
                "absolute_score": cls._absolute_score(value, cfg["anchors"]) if value is not None else None,
                "relative_score": None,
                "metric_score": None,
                "contribution": None,
                "peer": None,
                "calculation_flags": (["normalized_tax_rate_default_25_percent"] if code == "roic_5y_median" and not tax_rates else []),
                "reporting_periods": list(recent_five),
                "source_fields": cls._metric_source_fields(code),
                "source_max_available_at": max((cls._available_date(row) or "" for table in (income, balance, cashflow)
                    for p, row in table.items() if p in periods), default="") or None,
            }

        metrics["roic_5y_median"]["data_gaps"] = cls._roic_data_gaps(
            recent_five, income, balance,
        )

        trend: List[Dict[str, Any]] = []
        for index, period in enumerate(periods):
            bal = balance.get(period, {})
            current_assets = cls._number(bal.get("TOTAL_CUR_ASSETS"))
            current_liabilities = cls._number(bal.get("TOTAL_CUR_LIAB"))
            total_assets = cls._number(bal.get("TOTAL_ASSETS"))
            total_liabilities = cls._number(bal.get("TOTAL_LIAB"))
            short_parts = [
                cls._number(bal.get("ST_BORROWING")),
                cls._number(bal.get("NONCUR_LIAB_DUE_WITHIN_1Y")),
            ]
            short_debt = sum(short_parts) if all(v is not None for v in short_parts) else None
            cash = cls._number(bal.get("CURRENCY_CAP"))
            previous_period = periods[index - 1] if index > 0 else None
            previous_income = income.get(previous_period, {}) if previous_period else {}
            previous_cashflow = cashflow.get(previous_period, {}) if previous_period else {}
            trend.append({
                **annual_evidence.get(period, {}),
                "source_periods": [period],
                "source_max_available_at": max((cls._available_date(t.get(period, {})) or "" for t in (income, balance, cashflow)), default="") or None,
                "adjusted_net_margin": (
                    cls._number(income.get(period, {}).get("NET_PRO_AFTER_DED_NR_GL")) / cls._revenue(income.get(period, {}))
                    if cls._number(income.get(period, {}).get("NET_PRO_AFTER_DED_NR_GL")) is not None
                    and cls._revenue(income.get(period, {})) is not None and cls._revenue(income.get(period, {})) > 0 else None
                ),
                "period": period,
                "revenue": cls._revenue(income.get(period, {})),
                "adjusted_net_profit": cls._number(income.get(period, {}).get("NET_PRO_AFTER_DED_NR_GL")),
                "operating_cashflow": cls._number(cashflow.get(period, {}).get("NET_CASH_FLOW_OPERA_ACT")),
                "revenue_yoy": cls._growth_rate(
                    cls._revenue(income.get(period, {})), cls._revenue(previous_income),
                ),
                "adjusted_net_profit_yoy": cls._growth_rate(
                    cls._number(income.get(period, {}).get("NET_PRO_AFTER_DED_NR_GL")),
                    cls._number(previous_income.get("NET_PRO_AFTER_DED_NR_GL")),
                ),
                "operating_cashflow_yoy": cls._growth_rate(
                    cls._number(cashflow.get(period, {}).get("NET_CASH_FLOW_OPERA_ACT")),
                    cls._number(previous_cashflow.get("NET_CASH_FLOW_OPERA_ACT")),
                ),
                "roic": annual_roic.get(period),
                "adjusted_roe": annual_roe.get(period),
                "current_ratio": (
                    current_assets / current_liabilities
                    if current_assets is not None and current_liabilities is not None and current_liabilities > 0
                    else None
                ),
                "liabilities_to_assets": (
                    total_liabilities / total_assets
                    if total_assets is not None and total_assets > 0 and total_liabilities is not None
                    else None
                ),
                "cash_to_short_debt": (
                    cash / short_debt if cash is not None and short_debt is not None and short_debt > 0
                    else 5.0 if cash is not None and short_debt == 0
                    else None
                ),
            })
        return metrics, trend

    @classmethod
    def _attach_cross_section_scores(cls, records: List[Dict[str, Any]]) -> None:
        eligible = [row for row in records if not row["exclusion_reasons"]
                    and all(row["metrics"][code]["absolute_score"] is not None for code in CORE_METRICS)]
        for metric_code in CORE_METRICS:
            for row in eligible:
                metric = row["metrics"][metric_code]
                if metric["status"] == "risk":
                    metric.update(relative_score=0.0, metric_score=0.0)
            def comparison(row):
                metric = row["metrics"][metric_code]
                return metric["absolute_score"] if metric_code == "current_ratio_recent" else metric["raw_value"]
            valid_records = [
                row for row in eligible if row["metrics"][metric_code]["status"] == "valid" and comparison(row) is not None
            ]
            market_values = [comparison(row) for row in valid_records]
            by_industry: Dict[int, List[Dict[str, Any]]] = {}
            for row in valid_records:
                category_id = (row.get("industry") or {}).get("category_id")
                if category_id is not None:
                    by_industry.setdefault(int(category_id), []).append(row)
            sorted_market = sorted(market_values)
            sorted_industries = {key: sorted(comparison(peer) for peer in peers)
                                 for key, peers in by_industry.items()}
            bounds_market = cls._winsor_bounds(sorted_market)
            bounds_industries = {key: cls._winsor_bounds(values) for key, values in sorted_industries.items()}
            clipped_market = [max(bounds_market[0], min(v, bounds_market[1])) for v in sorted_market] if sorted_market else []
            clipped_industries = {key: [max(bounds_industries[key][0], min(v, bounds_industries[key][1])) for v in values]
                                  for key, values in sorted_industries.items()}
            for row in valid_records:
                category_id = (row.get("industry") or {}).get("category_id")
                peer_rows = by_industry.get(int(category_id), []) if category_id is not None else []
                fallback = len(peer_rows) < MIN_INDUSTRY_PEERS
                if fallback:
                    peer_rows = valid_records
                values = clipped_market if fallback else clipped_industries[int(category_id)]
                bounds = bounds_market if fallback else bounds_industries[int(category_id)]
                raw = comparison(row)
                clipped = max(bounds[0], min(raw, bounds[1]))
                relative = cls._sorted_percentile(clipped, values)
                if CORE_METRICS[metric_code].get("lower_is_better"):
                    relative = 100.0 - relative
                # Receivables/inventory intensity are industry-specific; do
                # not silently rank them against unrelated market peers.
                absolute = row["metrics"][metric_code]["absolute_score"]
                score = math.sqrt(max(relative, 0.0) * max(absolute, 0.0))
                metric = row["metrics"][metric_code]
                metric["relative_score"] = round(relative, 4)
                metric["metric_score"] = round(score, 4)
                metric["winsorized_value"] = clipped
                basis = "absolute_score" if metric_code == "current_ratio_recent" else "raw_value"
                unit = "score" if basis == "absolute_score" else metric["unit"]
                metric["comparison"] = {
                    "basis": basis, "unit": unit, "value": raw,
                    "winsorized_value": clipped, "winsor_lower": bounds[0], "winsor_upper": bounds[1],
                }
                metric["winsorized_value_unit"] = unit
                metric["peer"] = {
                    "scope": "market" if fallback else "swhy_l2",
                    "category_id": None if fallback else category_id,
                    "sample_size": len(values),
                    "fallback": fallback,
                    "comparison_basis": basis,
                    "comparison_unit": unit,
                    "winsor_lower": bounds[0],
                    "winsor_upper": bounds[1],
                }

    @classmethod
    def _attach_company_scores(cls, records: List[Dict[str, Any]]) -> None:
        for row in records:
            available_metrics = [metric for metric in row["metrics"].values() if metric.get("absolute_score") is not None]
            valid_metrics = [
                metric for metric in row["metrics"].values()
                if metric.get("metric_score") is not None
            ]
            valid_weight = sum(float(metric["weight"]) for metric in valid_metrics)
            coverage = sum(float(metric["weight"]) for metric in available_metrics) / PILOT_WEIGHT_TOTAL
            pilot_score = (sum(float(metric["weight"]) * float(metric["metric_score"]) for metric in valid_metrics) / 100
                           if len(valid_metrics) == len(CORE_METRICS) else None)
            for metric in valid_metrics:
                metric["contribution"] = round(float(metric["weight"]) * float(metric["metric_score"]) / 100, 4)
            row["coverage"] = round(coverage, 4)
            row["pilot_score"] = round(pilot_score, 2) if pilot_score is not None else None
            row["pilot_band"] = cls._pilot_band(pilot_score)
            row["confidence"] = cls._confidence(coverage)
            if row.get("report_revision_warnings") and row["confidence"] == "high":
                row["confidence"] = "medium"
            if "reconstructed_total_share_eps_not_reported_eps" in row.get("warnings", []) and row["confidence"] == "high":
                row["confidence"] = "medium"
            row["modules"] = cls._module_scores(row["metrics"])
            row["metric_count"] = len(CORE_METRICS)
            row["valid_metric_count"] = len(available_metrics)
            row["missing_metrics"] = [
                {"code": m["code"], "label": m["label"], "weight": m["weight"],
                 "reason_code": m.get("reason_code")}
                for m in row["metrics"].values() if m.get("absolute_score") is None
            ]
            if coverage < 1 and "missing_core_metrics" not in row["exclusion_reasons"]:
                row["exclusion_reasons"].append("missing_core_metrics")
            row["score_unpublished_reasons"] = list(row["exclusion_reasons"])
            row["company_score"] = row["pilot_score"] if not row["score_unpublished_reasons"] else None
            row["score_status"] = "published" if row["company_score"] is not None else "withheld"
            if not row.get("publication_dates_complete", False):
                row["warnings"].append("publication_date_missing_current_snapshot_only")
                if row["confidence"] == "high":
                    row["confidence"] = "medium"
            has_peer_fallback = any((m.get("peer") or {}).get("fallback") for m in valid_metrics)
            if has_peer_fallback:
                row["warnings"].append("industry_peer_fallback")
                if row["confidence"] == "high":
                    row["confidence"] = "medium"
            row["elite_95_annual_eligible"] = False
            row["eligible_for_pilot_watchlist"] = row["company_score"] is not None
            row["core_exclusion_reasons"] = list(row["score_unpublished_reasons"])

        by_industry: Dict[Optional[int], List[Dict[str, Any]]] = {}
        coverage_by_industry = {item["category_id"]: item for item in cls._ranking_coverage(records)["industries"]}
        scored = [row for row in records if row.get("company_score") is not None]
        for row in scored:
            category_id = (row.get("industry") or {}).get("category_id")
            by_industry.setdefault(category_id, []).append(row)
        for row in scored:
            category_id = (row.get("industry") or {}).get("category_id")
            peers = by_industry.get(category_id, [])
            if category_id is None or len(peers) < MIN_INDUSTRY_PEERS:
                peers = scored
            row["industry_percentile"] = round(
                cls._midrank_percentile(row["pilot_score"], [peer["pilot_score"] for peer in peers]),
                2,
            )
            row["industry_rank_scope"] = "market" if category_id is None or len(by_industry.get(category_id, [])) < MIN_INDUSTRY_PEERS else "swhy_l2"
            row["industry_rank_coverage"] = coverage_by_industry.get(category_id)

    @staticmethod
    def _ranking_coverage(records):
        buckets = {}
        for row in records:
            industry = row.get("industry") or {}
            key = industry.get("category_id")
            item = buckets.setdefault(key, {"category_id": key, "name": industry.get("name") or "未映射行业",
                                            "universe": 0, "ranked": 0})
            item["universe"] += 1
            item["ranked"] += int(row.get("company_score") is not None)
        for item in buckets.values():
            item["coverage"] = round(item["ranked"] / item["universe"], 4)
        return {"universe": len(records), "ranked": sum(r.get("company_score") is not None for r in records),
                "scope": "PhoenixA可查询的非ST沪深非金融公司；不是全部A股",
                "industries": sorted(buckets.values(), key=lambda item: item["name"])}

    @staticmethod
    def _module_scores(metrics: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
        definitions = [
            ("profitability", "盈利能力", 30.0),
            ("earnings_quality", "盈利质量", 25.0),
            ("growth", "成长能力", 25.0),
            ("financial_health", "财务健康", 20.0),
        ]
        result: List[Dict[str, Any]] = []
        for code, label, final_weight in definitions:
            items = [metric for metric in metrics.values() if metric["module"] == code and metric.get("metric_score") is not None]
            pilot_weight = sum(float(metric["weight"]) for metric in items)
            score = (sum(float(metric["weight"]) * float(metric["metric_score"]) for metric in items) / final_weight
                     if pilot_weight == final_weight else None)
            result.append({
                "code": code,
                "label": label,
                "final_weight": final_weight,
                "pilot_metric_weight": pilot_weight,
                "score": round(score, 2) if score is not None else None,
                "status": "computed" if score is not None else "pending",
                "coverage": round(pilot_weight / final_weight, 4),
            })
        return result

    @staticmethod
    def _build_industry_stats(records: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
        buckets: Dict[int, Dict[str, Any]] = {}
        for row in records:
            industry = row.get("industry")
            if not industry:
                continue
            bucket = buckets.setdefault(int(industry["category_id"]), {**industry, "scores": [], "company_count": 0})
            bucket["company_count"] += 1
            if row.get("company_score") is not None:
                bucket["scores"].append(row["company_score"])
        result: List[Dict[str, Any]] = []
        for bucket in buckets.values():
            scores = bucket.pop("scores")
            bucket["scored_count"] = len(scores)
            bucket["ranking_coverage"] = round(len(scores) / bucket["company_count"], 4)
            bucket["average_score"] = round(sum(scores) / len(scores), 2) if scores else None
            bucket["max_score"] = round(max(scores), 2) if scores else None
            result.append(bucket)
        return sorted(result, key=lambda item: (item.get("name") or "", item["category_id"]))

    @staticmethod
    def _index_annual_rows(rows: Iterable[Dict[str, Any]]) -> Dict[int, Dict[str, Dict[str, Any]]]:
        grouped = {}
        for row in rows:
            sid = CompanyQualityMixin._to_int(row.get("security_id"))
            period = str(row.get("reporting_period") or "")
            if not sid or not period.endswith("12-31") or str(row.get("statement_code") or "1") not in {"1", "4"}:
                continue
            grouped.setdefault(sid, {}).setdefault(period, []).append(row)
        result = {sid: {period: CompanyQualityMixin._choose_report_revision(candidates)
                        for period, candidates in tables.items()} for sid, tables in grouped.items()}
        return result

    @staticmethod
    def _index_period_rows(rows: Iterable[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
        grouped = {}
        for row in rows:
            period = str(row.get("reporting_period") or "")
            if not period or str(row.get("statement_code") or "1") not in {"1", "4"}:
                continue
            grouped.setdefault(period, []).append(row)
        return {period: CompanyQualityMixin._choose_report_revision(candidates)
                for period, candidates in grouped.items()}

    @classmethod
    def _choose_report_revision(cls, rows):
        latest = max(rows, key=cls._row_revision_key)
        originals = [r for r in rows if str(r.get("statement_code") or "1") == "1"]
        if str(latest.get("statement_code")) != "4" or not originals:
            return latest
        original = max(originals, key=cls._row_revision_key)
        # Only core fields gate the latest report selection. Optional precision
        # gaps must not force an older report; never splice report versions.
        fields = {source.split('.')[1] for cfg in CORE_METRICS.values() for source in cfg['source_fields']}
        def value(row, field):
            return cls._revenue(row) if field == 'OPERA_REV' else cls._number(row.get(field))
        dropped = sorted(f for f in fields if value(original, f) is not None and value(latest, f) is None)
        if not dropped:
            return latest
        return {**original, "_revision_warning": {
            "reason_code": "adjusted_revision_missing_score_fields",
            "missing_fields": dropped, "retained_statement_code": "1",
            "retained_available_at": cls._available_date(original),
            "adjusted_available_at": cls._available_date(latest),
        }}

    @staticmethod
    def _previous_year_period(period: str) -> str:
        try:
            return f"{int(period[:4]) - 1}{period[4:]}"
        except (TypeError, ValueError):
            return ""

    @classmethod
    def _ttm_value(
        cls,
        rows: Dict[str, Dict[str, Any]],
        period: str,
        getter,
    ) -> Optional[float]:
        current = getter(rows.get(period, {}))
        if current is None:
            return None
        if period.endswith("12-31"):
            return current
        try:
            year = int(period[:4])
        except (TypeError, ValueError):
            return None
        prior_annual = getter(rows.get(f"{year - 1}-12-31", {}))
        prior_same = getter(rows.get(f"{year - 1}{period[4:]}", {}))
        if prior_annual is None or prior_same is None:
            return None
        return current + prior_annual - prior_same

    @classmethod
    def _yoy_value(
        cls,
        rows: Dict[str, Dict[str, Any]],
        period: str,
        getter,
    ) -> Optional[Dict[str, Optional[float]]]:
        current = getter(rows.get(period, {}))
        previous = getter(rows.get(cls._previous_year_period(period), {}))
        if current is None or previous is None:
            return None
        growth = (current - previous) / abs(previous) if previous != 0 else None
        return {"current": current, "previous": previous, "delta": current - previous, "growth": growth}

    @staticmethod
    def _growth_signal(value: Optional[float]) -> int:
        if value is None:
            return 0
        if value >= 0.05:
            return 1
        if value <= -0.05:
            return -1
        return 0

    @staticmethod
    def _growth_rate(current: Optional[float], previous: Optional[float]) -> Optional[float]:
        if current is None or previous is None or previous == 0:
            return None
        return (current - previous) / abs(previous)

    @staticmethod
    def _level_signal(current: Optional[float], baseline: Optional[float]) -> int:
        if current is None or baseline is None:
            return 0
        tolerance = max(abs(baseline) * 0.05, 0.005)
        if current >= baseline + tolerance:
            return 1
        if current <= baseline - tolerance:
            return -1
        return 0

    @staticmethod
    def _row_revision_key(row: Dict[str, Any]) -> Tuple[str, int, str]:
        return (
            CompanyQualityMixin._available_date(row) or "",
            1 if str(row.get("statement_code")) == "4" else 0,
            str(row.get("updated_at") or row.get("created_at") or ""),
        )

    @staticmethod
    def _available_date(row: Dict[str, Any]) -> Optional[str]:
        value = str(row.get("actual_ann_date") or row.get("ann_date") or "").strip()
        if not value:
            return None
        if len(value) >= 8 and value[:8].isdigit():
            return f"{value[:4]}-{value[4:6]}-{value[6:8]}"
        return value[:10]

    @classmethod
    def _row_is_visible(cls, row: Dict[str, Any], cutoff: str) -> bool:
        period = str(row.get("reporting_period") or "")[:10]
        available = cls._available_date(row)
        return bool(period and period <= cutoff and (available is None or available <= cutoff))

    @classmethod
    def _known_debt(cls, row: Dict[str, Any]) -> Optional[float]:
        parts = [cls._number(row.get(field)) for field in DEBT_FIELDS]
        if any(v is None or v < 0 for v in parts):
            return None
        return sum(parts)

    @classmethod
    def _roic_data_gaps(cls, periods, income, balance) -> List[Dict[str, Any]]:
        """Locate failures without inventing zeros or inferring adoption dates.

        A historical missing lease line is a verification hint, NOT proof of
        zero debt. Annual closing and adjusted opening balances are distinct.
        """
        gaps = []
        for period in periods:
            opening = cls._previous_year_period(period)
            year_gaps = []
            inc = income.get(period, {})
            if cls._number(inc.get("EBIT")) is None:
                year_gaps.append(("income", period, "EBIT", inc, "missing_or_invalid_raw_field"))
            for role, source_period in (("opening_balance", opening), ("closing_balance", period)):
                row = balance.get(source_period, {})
                fields = ["CURRENCY_CAP", *DEBT_FIELDS]
                if cls._number(row.get("TOT_SHARE_EQUITY_INCL_MIN_INT")) is None:
                    fields.append("TOT_SHARE_EQUITY_EXCL_MIN_INT")
                for field in fields:
                    value = cls._number(row.get(field))
                    if value is None or (field in DEBT_FIELDS and value < 0):
                        reason = ("historical_lease_opening_balance_requires_verification"
                                  if field == "LEASE_LIABILITY" and value is None and source_period < "2021-01-01"
                                  else "missing_or_invalid_raw_field")
                        year_gaps.append((role, source_period, field, row, reason))
            if not year_gaps:
                average = cls._strict_average(cls._invested_capital(balance.get(opening, {})),
                                              cls._invested_capital(balance.get(period, {})))
                if average is not None and average <= 0:
                    year_gaps.append(("average_capital", period, "INVESTED_CAPITAL", {},
                                      "non_positive_average_invested_capital"))
            for role, source_period, field, row, reason in year_gaps:
                gaps.append({"affected_period": period, "source_period": source_period,
                             "role": role, "statement_type": "income" if role == "income" else "balance_sheet",
                             "statement_code": row.get("statement_code"), "field": field,
                             "raw_value": row.get(field), "reason_code": reason,
                             "source_available_at": cls._available_date(row)})
        return gaps

    @staticmethod
    def _strict_average(left: Optional[float], right: Optional[float]) -> Optional[float]:
        return (left + right) / 2 if left is not None and right is not None else None

    @staticmethod
    def _cagr(start: Optional[float], end: Optional[float], years: int) -> Optional[float]:
        return (end / start) ** (1 / years) - 1 if start is not None and end is not None and start > 0 and end > 0 else None

    @staticmethod
    def _metric_source_fields(code: str) -> List[str]:
        return {
            "roic_5y_median": ["EBIT", "TOTAL_PROFIT", "INCOME_TAX", "TOT_SHARE_EQUITY_INCL_MIN_INT", "CURRENCY_CAP", *DEBT_FIELDS],
            "adjusted_roe_5y_median": ["NET_PRO_AFTER_DED_NR_GL", "TOT_SHARE_EQUITY_EXCL_MIN_INT"],
            "gross_margin_5y_median": ["OPERA_REV", "LESS_OPERA_COST"],
            "ebit_margin_5y_median": ["EBIT", "OPERA_REV"],
            "cfo_to_adjusted_ni_5y_aggregate": ["NET_CASH_FLOW_OPERA_ACT", "NET_PRO_AFTER_DED_NR_GL"],
            "fcf_margin_5y_median": ["FREE_CASH_FLOW", "OPERA_REV"],
            "accruals_to_assets_5y_median": ["NET_PRO_AFTER_DED_NR_GL", "NET_CASH_FLOW_OPERA_ACT", "TOTAL_ASSETS"],
            "receivable_intensity_trend_5y": ["ACCT_RECEIVABLE", "OPERA_REV"],
            "inventory_intensity_trend_5y": ["INV", "LESS_OPERA_COST"],
            "positive_cfo_year_ratio_5y": ["NET_CASH_FLOW_OPERA_ACT"],
            "revenue_cagr_5y": ["OPERA_REV"],
            "adjusted_ni_cagr_5y": ["NET_PRO_AFTER_DED_NR_GL"],
            "adjusted_eps_cagr_5y": ["NET_PRO_AFTER_DED_NR_GL", "TOT_SHARE", "validated_corporate_actions"],
            "positive_growth_year_ratio_5y": ["OPERA_REV", "NET_PRO_AFTER_DED_NR_GL"],
            "growth_stability_5y": ["OPERA_REV", "NET_PRO_AFTER_DED_NR_GL"],
            "net_debt_to_ebitda_5y_median": [*DEBT_FIELDS, "CURRENCY_CAP", "EBITDA"],
            "interest_coverage_5y_median": ["EBIT", "FIN_EXP_INT_EXP"],
            "cash_to_short_debt_latest": ["CURRENCY_CAP", "ST_BORROWING", "NONCUR_LIAB_DUE_WITHIN_1Y"],
            "current_ratio_5y_median": ["TOTAL_CUR_ASSETS", "TOTAL_CUR_LIAB"],
            "goodwill_to_equity_latest": ["GOODWILL", "TOT_SHARE_EQUITY_EXCL_MIN_INT"],
            "liabilities_to_assets_5y_median": ["TOTAL_LIAB", "TOTAL_ASSETS"],
        }.get(code, [])

    @classmethod
    def _build_trend_views(cls, income, balance, cashflow) -> Dict[str, Any]:
        """Independent annual/H1-H2/quarterly/TTM series; never subtract stocks or ratios."""
        flow_fields = {"revenue": (income, cls._revenue),
                       "adjusted_net_profit": (income, lambda r: cls._number(r.get("NET_PRO_AFTER_DED_NR_GL"))),
                       "operating_cashflow": (cashflow, lambda r: cls._number(r.get("NET_CASH_FLOW_OPERA_ACT"))),
                       "operating_cost": (income, lambda r: cls._number(r.get("LESS_OPERA_COST")))}
        views = {"annual": [], "half_yearly": [], "quarterly": [], "ttm": []}
        periods = sorted(p for p in income if p[5:] in {"03-31", "06-30", "09-30", "12-31"})
        annual_periods = [p for p in periods if p.endswith("12-31")]
        _, annual = cls._calculate_raw_metrics(periods=annual_periods, income=income, balance=balance, cashflow=cashflow)
        views["annual"] = annual
        for p in periods:
            year, suffix = p[:4], p[5:]
            quarter = {"03-31": 1, "06-30": 2, "09-30": 3, "12-31": 4}[suffix]
            prior_suffix = {2: "03-31", 3: "06-30", 4: "09-30"}.get(quarter)
            for frequency in ("quarterly", "half_yearly", "ttm"):
                if frequency == "half_yearly" and suffix not in {"06-30", "12-31"}:
                    continue
                baseline = f"{year}-{prior_suffix}" if frequency == "quarterly" and prior_suffix else None
                if frequency == "half_yearly" and suffix == "12-31":
                    baseline = f"{year}-06-30"
                used_periods = [p] + ([baseline] if baseline else [])
                if frequency == "ttm" and suffix != "12-31":
                    used_periods = [p, f"{int(year) - 1}-12-31", cls._previous_year_period(p)]
                point = {"period": p, "label": f"{year} Q{quarter}" if frequency == "quarterly" else
                         f"{year} H{1 if suffix == '06-30' else 2}" if frequency == "half_yearly" else p,
                         "source_periods": used_periods,
                         "source_max_available_at": max((cls._available_date(row) or "" for table in (income, cashflow)
                             for period in used_periods for row in [table.get(period, {})]), default="") or None}
                for name, (rows, getter) in flow_fields.items():
                    if frequency == "ttm":
                        value = cls._ttm_value(rows, p, getter)
                    else:
                        value = getter(rows.get(p, {}))
                        if baseline:
                            prior_value = getter(rows.get(baseline, {}))
                            value = value - prior_value if value is not None and prior_value is not None else None
                    point[name] = value
                rev, cost, profit = point["revenue"], point["operating_cost"], point["adjusted_net_profit"]
                point["gross_margin"] = (rev - cost) / rev if rev is not None and rev > 0 and cost is not None else None
                point["adjusted_net_margin"] = profit / rev if profit is not None and rev is not None and rev > 0 else None
                point["missing_fields"] = [name for name in flow_fields if point[name] is None]
                point["derivation"] = "YTD + prior FY - prior same YTD" if frequency == "ttm" else "YTD - prior cumulative" if baseline else "reported cumulative"
                views[frequency].append(point)
        for name, series in views.items():
            indexed = {p["period"]: p for p in series}
            for point in series:
                prior = indexed.get(cls._previous_year_period(point["period"]), {})
                for field in ("revenue", "adjusted_net_profit", "operating_cashflow"):
                    point[field + "_yoy"] = cls._growth_rate(point.get(field), prior.get(field))
                    point[field + "_yoy_base_non_positive"] = prior.get(field) is not None and prior[field] <= 0
        views["metadata"] = {
            "history_start": periods[0] if periods else None,
            "history_end": periods[-1] if periods else None,
            "score_window_years": 5,
            "score_growth_years": 4,
            "score_window": cls._core_window(),
            "history_scope": "all available raw history; pre-listing rows are not investable PIT history",
            "methods": {"quarterly": "Q1=Q1; Q2=H1-Q1; Q3=9M-H1; Q4=FY-9M",
                        "half_yearly": "H1=H1; H2=FY-H1", "ttm": "current YTD + prior FY - prior same YTD"},
        }
        annual_by_period = {p["period"]: p for p in annual}
        end = annual[-1]["period"] if annual else None
        views["growth_horizons"] = []
        for years in (3, 5, 10):
            start = f"{int(end[:4]) - years}-12-31" if end else None
            a, b = annual_by_period.get(start, {}), annual_by_period.get(end, {})
            views["growth_horizons"].append({"years": years, "start_period": start, "end_period": end,
                "revenue_cagr": cls._cagr(a.get("revenue"), b.get("revenue"), years),
                "adjusted_profit_cagr": cls._cagr(a.get("adjusted_net_profit"), b.get("adjusted_net_profit"), years)})
        return views

    @staticmethod
    def _extract_rows(payload: Any) -> List[Dict[str, Any]]:
        def normalize(rows: Iterable[Any]) -> List[Dict[str, Any]]:
            normalized: List[Dict[str, Any]] = []
            for value in rows:
                if not isinstance(value, dict):
                    continue
                row = dict(value)
                if isinstance(row.get("top_level"), dict):
                    row.update(row["top_level"])
                data_json = row.get("data_json")
                if isinstance(data_json, str):
                    try:
                        data_json = json.loads(data_json)
                    except (TypeError, ValueError, json.JSONDecodeError):
                        data_json = None
                if isinstance(data_json, dict):
                    row.update(data_json)
                normalized.append(row)
            return normalized

        if isinstance(payload, list):
            return normalize(payload)
        if not isinstance(payload, dict):
            return []
        for key in ("rows", "data", "list", "items"):
            value = payload.get(key)
            if isinstance(value, list):
                return normalize(value)
            if isinstance(value, dict):
                for nested in ("rows", "items", "list"):
                    nested_value = value.get(nested)
                    if isinstance(nested_value, list):
                        return normalize(nested_value)
        return []

    @staticmethod
    def _extract_total(payload: Any) -> Optional[int]:
        if not isinstance(payload, dict):
            return None
        for candidate in (payload.get("total"), (payload.get("data") or {}).get("total") if isinstance(payload.get("data"), dict) else None):
            try:
                return int(candidate) if candidate is not None else None
            except (TypeError, ValueError):
                continue
        return None

    @staticmethod
    def _number(value: Any) -> Optional[float]:
        if value is None or value == "":
            return None
        try:
            number = float(value)
            return number if math.isfinite(number) else None
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _to_int(value: Any) -> Optional[int]:
        try:
            parsed = int(value)
            return parsed if parsed > 0 else None
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _average(left: Optional[float], right: Optional[float]) -> Optional[float]:
        if left is None and right is None:
            return None
        if left is None:
            return right
        if right is None:
            return left
        return (left + right) / 2

    @classmethod
    def _invested_capital(cls, row: Dict[str, Any]) -> Optional[float]:
        if not row:
            return None
        equity = cls._number(row.get("TOT_SHARE_EQUITY_INCL_MIN_INT"))
        if equity is None:
            equity = cls._number(row.get("TOT_SHARE_EQUITY_EXCL_MIN_INT"))
        cash = cls._number(row.get("CURRENCY_CAP"))
        if equity is None or cash is None:
            return None
        debt = cls._known_debt(row)
        if debt is None:
            return None
        return equity + debt - cash

    @classmethod
    def _revenue(cls, row: Dict[str, Any]) -> Optional[float]:
        value = cls._number(row.get("OPERA_REV"))
        return value if value is not None else cls._number(row.get("TOT_OPERA_REV"))

    @staticmethod
    def _absolute_score(value: Optional[float], anchors: Sequence[Tuple[float, float]]) -> Optional[float]:
        if value is None or not math.isfinite(value):
            return None
        ordered = sorted(anchors, key=lambda pair: pair[0])
        if value <= ordered[0][0]:
            return ordered[0][1]
        if value >= ordered[-1][0]:
            return ordered[-1][1]
        for (x0, y0), (x1, y1) in zip(ordered, ordered[1:]):
            if x0 <= value <= x1:
                ratio = (value - x0) / (x1 - x0) if x1 != x0 else 0.0
                return round(y0 + ratio * (y1 - y0), 4)
        return None

    @staticmethod
    def _midrank_percentile(value: float, values: Sequence[float]) -> float:
        if not values:
            return 0.0
        less = sum(1 for candidate in values if candidate < value)
        equal = sum(1 for candidate in values if candidate == value)
        return 100.0 * (less + equal / 2) / len(values)

    @staticmethod
    def _sorted_percentile(value: float, values: Sequence[float]) -> float:
        return 50.0 * (bisect_left(values, value) + bisect_right(values, value)) / len(values) if values else 0.0

    @staticmethod
    def _winsor_bounds(values: Sequence[float]) -> Tuple[float, float]:
        if not values:
            return (0.0, 0.0)
        def quantile(q):
            index = (len(values) - 1) * q
            lo, hi = math.floor(index), math.ceil(index)
            return values[lo] + (values[hi] - values[lo]) * (index - lo)
        lower, upper = quantile(.025), quantile(.975)
        median = statistics.median(values)
        mad = statistics.median(abs(v - median) for v in values)
        if mad > 0 and len(values) >= MIN_INDUSTRY_PEERS:
            lower = max(lower, median - 3 * 1.4826 * mad)
            upper = min(upper, median + 3 * 1.4826 * mad)
        return (lower, upper)

    @staticmethod
    def _metric_missing_reason(code: str, periods: Sequence[str]) -> str:
        if code == "revenue_cagr_5y" and len(periods) < 6:
            return "requires_6_annual_periods"
        return "insufficient_or_invalid_raw_fields"

    @staticmethod
    def _confidence(coverage: float) -> str:
        if coverage >= 0.95:
            return "high"
        if coverage >= 0.90:
            return "medium"
        if coverage >= 0.80:
            return "low"
        return "excluded"

    @staticmethod
    def _pilot_band(score: Optional[float]) -> str:
        if score is None:
            return "unscored"
        if score >= 95:
            return "95+ pilot"
        if score >= 90:
            return "90-94 pilot"
        if score >= 80:
            return "80-89 pilot"
        if score >= 70:
            return "70-79 pilot"
        return "below-70 pilot"

    @staticmethod
    def _is_st_name(name: str) -> bool:
        return bool(re.search(r"(^|\s)\*?ST|退$|退市", name.strip(), flags=re.IGNORECASE))
