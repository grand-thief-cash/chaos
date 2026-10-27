from __future__ import annotations

from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, wait
import ipaddress
import json
import math
import operator
import re
import socket
import time
from urllib.parse import urlparse, urljoin
from functools import reduce

import httpx
from jsonschema import Draft202012Validator

from .periods import TZ

STATES = ("满足", "部分满足", "未满足", "数据不足")
REQUIRED = ("报告类型", "报告周期", "生成时间", "数据截止", "总体判断", "指标跟踪", "数据质量审计", "情景分析", "待验证清单", "口径与免责", "来源清单", "机会评估", "入场观察")


class ValidationError(ValueError):
    def __init__(self, errors: list[str], result: dict | None = None):
        super().__init__("; ".join(errors)[:3000])
        self.result = result or {"passed": False, "errors": errors}


def load_report(path) -> dict:
    def reject_constant(value):
        raise ValueError("non-finite JSON constant: " + value)
    def unique_keys(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise ValueError("duplicate JSON field: " + key)
            value[key] = item
        return value
    def finite_float(value):
        parsed = float(value)
        if not math.isfinite(parsed):
            raise ValueError("non-finite JSON number")
        return parsed
    value = json.loads(path.read_text(encoding="utf-8-sig"), parse_constant=reject_constant,
                       parse_float=finite_float, object_pairs_hook=unique_keys)
    if not isinstance(value, dict):
        raise ValueError("report must be a JSON object")
    return value


def source_url(source):
    return source.get("URL") or source.get("url") or source.get("原始来源URL") or source.get("原始URL") or source.get("来源链接")


def public_url(url: str):
    parsed = urlparse(url)
    if parsed.scheme not in ("https", "http") or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("invalid public source URL")
    addresses = socket.getaddrinfo(parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80))
    if any(not ipaddress.ip_address(item[4][0]).is_global for item in addresses):
        raise ValueError("source URL resolves to a non-public address")


def probe_source(url: str) -> dict:
    """Check reachability only; this never claims numerical facts were verified."""
    current = url
    try:
        deadline = time.monotonic() + 12
        with httpx.Client(timeout=4, trust_env=True, follow_redirects=False) as client:
            for _ in range(4):
                if time.monotonic() >= deadline:
                    raise ValueError("source-check deadline exceeded")
                public_url(current)
                with client.stream("GET", current, headers={"User-Agent": "ChaosResearch/0.1 source-audit"}) as response:
                    if response.is_redirect:
                        current = urljoin(current, response.headers["location"])
                        continue
                    return {"url": url, "status_code": response.status_code,
                            "reachable": 200 <= response.status_code < 300,
                            "scope": "HTTP reachability only; source contents and numeric claims require evidence"}
            raise ValueError("too many source redirects")
    except (ValueError, KeyError, OSError, httpx.HTTPError) as exc:
        return {"url": url, "reachable": False, "error": str(exc)[:250], "scope": "HTTP reachability only"}


def validate_report(report: dict, schema: dict, period: dict, *, generated_after: str,
                    check_urls: bool = True, probe=probe_source) -> dict:
    errors, warnings = [], []
    errors.extend("missing top-level field: " + key for key in REQUIRED if key not in report)
    errors.extend("schema: " + error.message for error in Draft202012Validator(schema).iter_errors(report))
    interval = report.get("报告周期", {})
    if not isinstance(interval, dict):
        errors.append("报告周期 must be an object")
        interval = {}
    for key, alias, expected in (("开始日期", "start_date", period["start_date"]), ("结束日期", "end_date", period["end_date"])):
        supplied = [interval[name] for name in (key, alias) if name in interval]
        if not supplied or any(value != expected for value in supplied):
            errors.append(key + "/" + alias + " must unambiguously match scheduled complete ISO week")
    for key in ("period", "iso_week"):
        if key in interval and interval[key] != period["period"]:
            errors.append(key + " must match scheduled ISO year and week")
    generated = str(report.get("生成时间", ""))
    try:
        parsed = datetime.fromisoformat(generated.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError("timezone offset is required")
        earliest = datetime.fromisoformat(generated_after)
        actual = datetime.now(TZ)
        if parsed < earliest or (parsed - actual).total_seconds() > 300:
            errors.append("report generation time is outside this execution")
    except (ValueError, TypeError):
        errors.append("生成时间 must be an actual ISO timestamp with timezone")
    cutoff = datetime.now(TZ).date().isoformat()
    sources = report.get("来源清单", [])
    if not isinstance(sources, list):
        errors.append("来源清单 must be an array")
        sources = []
    def date_value(value):
        if not value:
            return None
        try:
            return datetime.fromisoformat(str(value).replace("Z", "+00:00")).date().isoformat()
        except ValueError:
            return None

    for source in sources:
        if not isinstance(source, dict):
            errors.append("source must be an object")
            continue
        for key in ("发布日期", "来源发布日期", "published_at", "observation_date"):
            date = source.get(key)
            if date_value(date) and date_value(date) > cutoff:
                errors.append("future source publication date: " + str(date))
    conditions = report.get("六项条件明细", [])
    if conditions:
        if len(conditions) != 6:
            errors.append("六项条件明细 must contain six conditions")
        counts = {state: 0 for state in STATES}
        for condition in conditions:
            state = (condition.get("status") or condition.get("状态")) if isinstance(condition, dict) else None
            if state not in STATES:
                errors.append("invalid six-condition state")
            else:
                counts[state] += 1
        summary = report.get("总体判断", {})
        if isinstance(summary, dict):
            supplied = summary.get("六项条件汇总") or summary.get("六项命中数")
            if isinstance(supplied, dict):
                for state in STATES:
                    if state in supplied and supplied[state] != counts[state]:
                        errors.append("six-condition count disagrees: " + state)
            summary["六项条件汇总"] = {**counts, "总计": len(conditions), "统计方式": "服务端由六项明细计算"}
    known_sources = {source.get("source_id") for source in sources if isinstance(source, dict)}
    if None in known_sources or "" in known_sources or len(known_sources) != len(sources):
        errors.append("source_id must be present and unique")
    for condition in conditions if isinstance(conditions, list) else []:
        if isinstance(condition, dict) and any(source_id not in known_sources for source_id in condition.get("evidence_ids", [])):
            errors.append("condition refers to unknown evidence/source id")
        if isinstance(condition, dict) and condition.get("status") in ("满足", "部分满足") and not condition.get("evidence_ids"):
            errors.append("satisfied or partly satisfied condition has no source evidence")
    for section in ("指标跟踪", "原始数据台账", "计算结果"):
        rows = report.get(section, [])
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict):
                continue
            if any(source_id not in known_sources for source_id in row.get("source_ids", [])):
                errors.append(section + " refers to unknown source_id")
            if section == "原始数据台账" and row.get("evidence_type") == "事实" and row.get("value") is not None:
                if not row.get("source_ids"):
                    errors.append("factual ledger value has no source evidence")
                for date_key in ("published_at", "observation_date"):
                    date = row.get(date_key)
                    if date_value(date) and date_value(date) > cutoff:
                        errors.append("future ledger date cannot be an observed fact")
    calculations = report.get("计算结果", [])
    calculation_checks = []
    unknown_calculations = False
    for row in calculations if isinstance(calculations, list) else []:
        if isinstance(row, dict) and row.get("result") is None and row.get("operation") in ("pct_change", "add", "subtract", "multiply", "divide"):
            operation = row["operation"]
            operands = row.get("inputs")
            try:
                if operation == "pct_change":
                    params = operands if isinstance(operands, dict) else row
                    values = [float(params["current"]), float(params["previous"])]
                else:
                    if not isinstance(operands, list) or len(operands) < 2:
                        raise ValueError("missing ordered operands")
                    values = [float(value) for value in operands]
                missing = not all(math.isfinite(value) for value in values)
            except (ValueError, KeyError, TypeError):
                values, missing = [], True
            zero_denominator = bool(values and ((operation == "pct_change" and values[1] == 0) or
                                                (operation == "divide" and 0 in values[1:])))
            if missing or zero_denominator:
                unknown_calculations = True
                reason = "missing operands" if missing else "zero denominator"
                calculation_checks.append({"name": row.get("name"), "operation": operation, "checked": False, "reason": reason})
                warnings.append("calculation result is unknown due to " + reason + ": " + str(row.get("name", "unknown")))
            else:
                errors.append("null result hides a computable calculation: " + str(row.get("name", operation)))
            continue
        if isinstance(row, dict) and row.get("operation") == "pct_change":
            try:
                operands = row.get("inputs") if isinstance(row.get("inputs"), dict) else row
                current, previous, result = float(operands["current"]), float(operands["previous"]), float(row["result"])
                expected = (current / previous - 1) * 100
                if not all(math.isfinite(number) for number in (current, previous, result, expected)) or abs(expected - result) > max(0.02, abs(expected) * 0.001):
                    errors.append("calculation cannot be reproduced: " + str(row.get("name", "pct_change")))
                calculation_checks.append({"name": row.get("name"), "operation": "pct_change", "recomputed": expected})
            except (ValueError, KeyError, TypeError, ZeroDivisionError):
                errors.append("invalid calculation operands")
        elif isinstance(row, dict) and row.get("operation") in ("add", "subtract", "multiply", "divide"):
            try:
                operands = row["inputs"]
                if not isinstance(operands, list) or len(operands) < 2:
                    raise ValueError("arithmetic inputs must be an ordered array")
                values = [float(value) for value in operands]
                operation = {"add": operator.add, "subtract": operator.sub, "multiply": operator.mul, "divide": operator.truediv}[row["operation"]]
                expected = reduce(operation, values)
                result = float(row["result"])
                if not all(math.isfinite(value) for value in [*values, result, expected]) or abs(expected - result) > max(0.02, abs(expected) * 0.001):
                    errors.append("calculation cannot be reproduced: " + str(row.get("name", row["operation"])))
                calculation_checks.append({"name": row.get("name"), "operation": row["operation"], "recomputed": expected})
            except (ValueError, KeyError, TypeError, ZeroDivisionError):
                errors.append("invalid arithmetic operands")
        elif isinstance(row, dict) and row.get("公式类型") in ("环比", "同比", "变化率"):
            try:
                current, previous, result = float(row["本期值"]), float(row["基期值"]), float(row["结果"])
                expected = (current / previous - 1) * 100
                if abs(expected - result) > max(0.02, abs(expected) * 0.001):
                    errors.append("calculation cannot be reproduced: " + str(row.get("名称", "变化率")))
            except (ValueError, KeyError, TypeError, ZeroDivisionError):
                errors.append("invalid calculation operands")
        elif isinstance(row, dict):
            calculation_checks.append({"name": row.get("name"), "checked": False, "reason": "unsupported or unspecified deterministic operation"})
            warnings.append("calculation was not independently recomputed: " + str(row.get("name", "unknown")))
    probes = []
    urls = list(dict.fromkeys(source_url(source) for source in sources if isinstance(source, dict) and source_url(source)))
    if len(urls) > 15:
        warnings.append("source reachability checks limited to first 15 unique URLs")
    if check_urls:
        pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix="source-check")
        pending = {pool.submit(probe, str(url)): str(url) for url in urls[:15]}
        done, unfinished = wait(pending, timeout=40)
        probes = [future.result() for future in done]
        probes.extend({"url": pending[future], "reachable": False, "error": "source-check total deadline exceeded"} for future in unfinished)
        for future in unfinished:
            future.cancel()
        pool.shutdown(wait=False, cancel_futures=True)
        if any(not row.get("reachable") for row in probes):
            warnings.append("some source URLs were not reachable; source claims remain unverified")
    if not urls:
        warnings.append("no source URLs were supplied; report has insufficient evidence")
    if not check_urls:
        warnings.append("HTTP source reachability checks were not performed")
    if any(source.get("verification_status") != "已访问原文" for source in sources if isinstance(source, dict)):
        warnings.append("some cited sources have not been read in full by the model")
    audit = report.get("数据质量审计", {})
    quality_text = json.dumps(audit, ensure_ascii=False)
    incomplete = unknown_calculations or not urls or any(token in quality_text for token in ("数据不完整", "数据不足", "未核验", "无法访问")) or any(not row.get("reachable") for row in probes) or any(source.get("verification_status") != "已访问原文" for source in sources if isinstance(source, dict))
    result = {"passed": not errors, "errors": errors, "warnings": warnings,
              "quality_status": "data_incomplete" if incomplete else "review_required",
              "program_link_check": probes,
              "calculation_checks": calculation_checks,
              "limitations": ["Schema, dates, supplied calculation operands and condition counts are checked programmatically.",
                             "URL reachability does not prove a source supports the claim; numerical and textual evidence still require review."]}
    if errors:
        raise ValidationError(errors, result)
    return result
