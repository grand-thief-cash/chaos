#!/usr/bin/env python3
"""Read-only production acceptance for the chaos risk-data reservoir.

The runner uses the system SSH client, reads PostgreSQL connection metadata from
PhoenixA config, streams the database password to a read-only remote psql
process, and writes Markdown plus JSON evidence. It never mutates task or data
state.
"""

from __future__ import annotations

import argparse
import ast
import base64
import json
import os
import shlex
import shutil
import subprocess
import sys
import textwrap
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable


DEFAULT_APP_HOST = os.environ.get("RISK_DATA_APP_HOST", "machine@192.168.31.72")
DEFAULT_DB_SSH_HOST = os.environ.get("RISK_DATA_DB_SSH_HOST", "machine@192.168.31.35")
DEFAULT_CRONJOB_URL = "http://127.0.0.1:8082"
DEFAULT_CONFIG = "/home/machine/data_volume/phoenixA/config/config.yaml"
DEFAULT_OUTPUT_DIR = Path(".codex-tmp/risk-data-acceptance")

CORE_A_INDICES = {
    "000001", "000016", "000300", "000688",
    "000852", "000905", "399001", "399006",
}
CORE_GLOBAL_INDICES = {"SPX", "NDX", "HSI", "HSTECH", "KS11", "TWII", "N225", "SOX", "VIX"}
CORE_FX = {"USDCNY", "USDCNH", "USDJPY", "USDKRW"}
CORE_FUTURES = {"CL00Y", "GC00Y", "HG00Y"}
CURRENT_QVIX = {"50ETF", "300ETF", "500ETF", "CYB", "KCB", "100ETF"}
SOURCE_LIMITED_QVIX = {"50INDEX", "300INDEX", "1000INDEX"}
PHASE0_MACRO = {
    "CN_GDP_YOY", "CN_GOVT_2Y", "CN_GOVT_5Y", "CN_GOVT_10Y", "CN_GOVT_30Y", "CN_GOVT_10Y_2Y",
    "US_GDP_YOY", "US_GOVT_2Y", "US_GOVT_5Y", "US_GOVT_10Y", "US_GOVT_30Y", "US_GOVT_10Y_2Y",
}
REQUIRED_TASKS = {
    "eastmoney_research_report_stock",
    "stock_zh_a_registry_daily",
    "stock_zh_a_daily",
    "stock_zh_a_swhy_category_weekly",
    "stock_zh_a_swhy_constituent_weekly",
    "stock_zh_a_swhy_weight_daily",
    "stock_zh_a_swhy_market_daily",
    "stock_zh_a_balance_sheet",
    "stock_zh_a_cash_flow",
    "stock_zh_a_income",
    "stock_zh_a_profit_express",
    "stock_zh_a_profit_notice",
    "stock_zh_a_dividend",
    "stock_zh_a_right_issue",
    "eastmoney_research_report_industry",
    "eastmoney_research_report_macro",
    "eastmoney_research_report_new_stock",
    "eastmoney_research_report_strategy",
    "eastmoney_research_report_morning",
    "index_zh_a_daily",
    "stock_zh_a_margin_summary_daily",
    "stock_zh_a_northbound_daily",
    "index_zh_a_qvix_daily",
    "option_zh_a_daily_stats_sse",
    "option_zh_a_daily_stats_szse",
    "global_security_registry_daily",
    "stock_us_registry_daily",
    "stock_hk_registry_daily",
    "global_index_daily",
    "global_rate_daily",
    "global_fx_daily",
    "global_commodity_daily",
    "stock_us_daily",
    "stock_hk_daily",
    "stock_zh_a_notice_daily",
    "stock_zh_a_disclosure_schedule_weekly",
    "stock_zh_a_adjust_factor_weekly",
    "stock_zh_a_long_hu_bang_weekly",
    "cffex_index_option_qvix_daily",
}
SUCCESS_LIKE = {"SUCCESS", "RUNNING", "SCHEDULED", "CALLBACK_PENDING"}
STATUS_ORDER = {"INFO": -1, "PASS": 0, "WARN": 1, "FAIL": 2}


class AuditError(RuntimeError):
    """Collection or rendering failure, distinct from a failed data gate."""


def _run(
    command: list[str],
    *,
    input_text: str | None = None,
    timeout: int = 300,
    secret_values: Iterable[str] = (),
    env: dict[str, str] | None = None,
) -> str:
    try:
        completed = subprocess.run(
            command,
            input=input_text.encode("utf-8") if input_text is not None else None,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            check=False,
            env=env,
        )
    except FileNotFoundError as exc:
        raise AuditError(f"required executable not found: {command[0]}") from exc
    except subprocess.TimeoutExpired as exc:
        raise AuditError(f"command timed out after {timeout}s: {command[0]}") from exc

    stdout = completed.stdout.decode("utf-8", errors="replace")
    stderr = completed.stderr.decode("utf-8", errors="replace")
    if completed.returncode != 0:
        detail = (stderr or stdout or "no output").strip()
        for secret in secret_values:
            if secret:
                detail = detail.replace(secret, "***REDACTED***")
        raise AuditError(f"command failed ({completed.returncode}): {detail[-2000:]}")
    return stdout


def _ssh(host: str, remote_command: str, *, input_text: str | None = None, timeout: int = 300,
         secret_values: Iterable[str] = ()) -> str:
    command = ["ssh"]
    command_env = None
    infrastructure_password = os.environ.get("CHAOS_SSH_PASSWORD", "")
    if infrastructure_password and shutil.which("sshpass"):
        command = ["sshpass", "-e", "ssh"]
        command_env = os.environ.copy()
        command_env["SSHPASS"] = infrastructure_password
        secret_values = tuple(secret_values) + (infrastructure_password,)
    return _run(
        command + [
            "-o", "StrictHostKeyChecking=accept-new",
            "-o", "ConnectTimeout=15",
            host,
            remote_command,
        ],
        input_text=input_text,
        timeout=timeout,
        secret_values=secret_values,
        env=command_env,
    )


def _remote_python(code: str) -> str:
    encoded = base64.b64encode(code.encode("utf-8")).decode("ascii")
    expression = f"import base64;exec(base64.b64decode({encoded!r}))"
    return "python3 -c " + shlex.quote(expression)


def _read_database_config(app_host: str, config_path: str) -> dict[str, Any]:
    code = textwrap.dedent(
        f"""
        import ast
        import json

        path = {config_path!r}
        lines = open(path, encoding="utf-8").read().splitlines()
        in_postgres = False
        in_data_sources = False
        in_security = False
        values = {{}}

        def clean(raw):
            raw = raw.strip()
            if not raw:
                return raw
            if raw[0:1] in ("'", '"'):
                try:
                    return str(ast.literal_eval(raw))
                except Exception:
                    return raw[1:-1]
            return raw.split(" #", 1)[0].strip()

        for line in lines:
            stripped = line.strip()
            indent = len(line) - len(line.lstrip(" "))
            if indent == 0 and stripped == "postgres_gorm:":
                in_postgres = True
                in_data_sources = False
                in_security = False
                continue
            if in_postgres and indent == 0 and stripped and stripped != "postgres_gorm:":
                break
            if not in_postgres:
                continue
            if indent == 2 and stripped == "data_sources:":
                in_data_sources = True
                continue
            if in_data_sources and indent == 4 and stripped == "security:":
                in_security = True
                continue
            if in_security and stripped and indent <= 4:
                break
            if in_security and indent == 6 and ":" in stripped:
                key, raw = stripped.split(":", 1)
                if key in {{"host", "port", "user", "password", "database"}}:
                    values[key] = clean(raw)

        missing = [key for key in ("host", "port", "user", "password", "database") if not values.get(key)]
        if missing:
            raise SystemExit("missing PostgreSQL config keys: " + ",".join(missing))
        values["port"] = int(values["port"])
        print(json.dumps(values, ensure_ascii=False))
        """
    )
    raw = _ssh(app_host, _remote_python(code), timeout=60)
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise AuditError("could not parse PostgreSQL metadata returned by application host") from exc


def _query_database(db_ssh_host: str, db_config: dict[str, Any], sql: str) -> list[dict[str, Any]]:
    remote = " ".join(
        [
            "IFS= read -r PGPASSWORD || exit 91;",
            "export PGPASSWORD;",
            "export PGOPTIONS=" + shlex.quote("-c default_transaction_read_only=on -c statement_timeout=180000" ) + ";",
            "exec psql",
            "-h", "127.0.0.1",
            "-p", shlex.quote(str(db_config["port"])),
            "-U", shlex.quote(str(db_config["user"])),
            "-d", shlex.quote(str(db_config["database"])),
            "-X -qAt -v ON_ERROR_STOP=1 -f -",
        ]
    )
    password = str(db_config["password"])
    raw = _ssh(
        db_ssh_host,
        remote,
        input_text=password + "\n" + sql,
        timeout=900,
        secret_values=(password,),
    )
    rows: list[dict[str, Any]] = []
    for line_number, line in enumerate(raw.splitlines(), start=1):
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError as exc:
            raise AuditError(f"psql output line {line_number} is not JSON: {line[:200]}") from exc
        if not isinstance(item, dict) or "kind" not in item:
            raise AuditError(f"psql output line {line_number} lacks metric kind")
        rows.append(item)
    if not rows:
        raise AuditError("database audit returned no metrics")
    return rows


def _collect_operations(
    app_host: str,
    cronjob_url: str,
    minio_container: str,
    minio_bucket: str,
) -> dict[str, Any]:
    code = textwrap.dedent(
        f"""
        import datetime
        import json
        import subprocess
        import urllib.request

        cronjob_url = {cronjob_url.rstrip('/')!r}
        minio_container = {minio_container!r}
        minio_bucket = {minio_bucket!r}

        def get_json(url):
            with urllib.request.urlopen(url, timeout=20) as response:
                return json.load(response)

        task_payload = get_json(cronjob_url + "/api/v1/tasks?page=1&page_size=500")
        tasks = task_payload.get("items", [])
        for task in tasks:
            try:
                runs = get_json(
                    cronjob_url + "/api/v1/tasks/%s/runs?limit=5" % task["id"]
                ).get("items", [])
            except Exception as exc:
                runs = [{{"status": "COLLECTION_ERROR", "error": str(exc)}}]
            task["recent_runs"] = runs

        services = {{}}
        for name in ("artemis", "phoenixa", "cronjob"):
            result = subprocess.run(
                ["docker", "inspect", "--format", "{{{{.Config.Image}}}}", name],
                text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )
            services[name] = {{
                "image": result.stdout.strip(),
                "error": result.stderr.strip(),
                "ok": result.returncode == 0,
            }}

        minio = {{"ok": False}}
        result = subprocess.run(
            [
                "docker", "exec", minio_container, "sh", "-lc",
                "mc alias list local >/dev/null 2>&1 && mc du --json local/" + minio_bucket,
            ],
            text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=240,
        )
        if result.returncode == 0:
            candidates = [line for line in result.stdout.splitlines() if line.strip()]
            if candidates:
                try:
                    minio = json.loads(candidates[-1])
                    minio["ok"] = minio.get("status") == "success"
                except Exception as exc:
                    minio = {{"ok": False, "error": "invalid mc JSON: " + str(exc)}}
        else:
            minio = {{"ok": False, "error": result.stderr.strip()[-1000:]}}

        print(json.dumps({{
            "remote_date": datetime.date.today().isoformat(),
            "tasks": tasks,
            "services": services,
            "minio": minio,
        }}, ensure_ascii=False))
        """
    )
    raw = _ssh(app_host, _remote_python(code), timeout=360)
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise AuditError("could not parse operational metadata returned by application host") from exc


def _parse_date(value: Any) -> date | None:
    if value in (None, ""):
        return None
    text = str(value)[:10]
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _days_old(value: Any, as_of: date) -> int | None:
    parsed = _parse_date(value)
    return None if parsed is None else (as_of - parsed).days


def _num(row: dict[str, Any] | None, key: str) -> int:
    if not row:
        return 0
    value = row.get(key)
    return 0 if value is None else int(value)


def _format_count(value: Any) -> str:
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return str(value or 0)


def _evaluate(metrics: list[dict[str, Any]], operations: dict[str, Any], as_of: date) -> list[dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for metric in metrics:
        grouped[str(metric["kind"])].append(metric)

    checks: list[dict[str, Any]] = []

    def add(check_id: str, group: str, status: str, summary: str, evidence: str,
            remediation: str = "") -> None:
        checks.append({
            "id": check_id,
            "group": group,
            "status": status,
            "summary": summary,
            "evidence": evidence,
            "remediation": remediation,
        })

    services = operations.get("services", {})
    missing_services = [name for name in ("artemis", "phoenixa", "cronjob") if not services.get(name, {}).get("ok")]
    images = ", ".join(f"{name}={services.get(name, {}).get('image') or 'missing'}" for name in ("artemis", "phoenixa", "cronjob"))
    add(
        "runtime",
        "operations",
        "FAIL" if missing_services else "PASS",
        "生产数据服务运行时可识别" if not missing_services else "生产数据服务容器缺失",
        images,
        "恢复缺失容器并确认部署版本。" if missing_services else "",
    )

    tasks = operations.get("tasks", [])
    task_by_name = {str(task.get("name")): task for task in tasks}
    missing_tasks = sorted(REQUIRED_TASKS - set(task_by_name))
    disabled_tasks = sorted(name for name in REQUIRED_TASKS if task_by_name.get(name, {}).get("status") != "ENABLED")
    add(
        "scheduler_continuity",
        "operations",
        "INFO",
        "任务状态仅记录，不参与数据充分性判定",
        f"required={len(REQUIRED_TASKS)}, missing={len(missing_tasks)}, not_enabled={len(disabled_tasks)}"
        + (f"; not_enabled={','.join(disabled_tasks[:12])}" if disabled_tasks else ""),
        "",
    )

    bad_latest_runs: list[str] = []
    no_runs: list[str] = []
    for name in sorted(REQUIRED_TASKS & set(task_by_name)):
        runs = task_by_name[name].get("recent_runs") or []
        if not runs:
            no_runs.append(name)
            continue
        latest_status = str(runs[0].get("status") or "UNKNOWN")
        if latest_status not in SUCCESS_LIKE:
            bad_latest_runs.append(f"{name}:{latest_status}")
    add(
        "recent_run_health",
        "operations",
        "INFO",
        "最近任务运行状态仅作运行证据",
        f"bad_latest={len(bad_latest_runs)}, no_runs={len(no_runs)}"
        + (f"; bad={','.join(bad_latest_runs[:10])}" if bad_latest_runs else ""),
        "",
    )

    registry = (grouped.get("a_registry") or [{}])[0]
    registry_ok = (
        _num(registry, "active_count") >= 5000
        and _num(registry, "exchange_count") == 2
        and _num(registry, "natural_key_duplicates") == 0
        and _num(registry, "invalid_identity_count") == 0
    )
    add(
        "a_registry",
        "a_share_core",
        "PASS" if registry_ok else "FAIL",
        "沪深 A 股身份清单通过" if registry_ok else "沪深 A 股身份清单不完整",
        f"active={_format_count(registry.get('active_count'))}, exchanges={registry.get('exchange_count')}, "
        f"duplicates={registry.get('natural_key_duplicates')}, invalid={registry.get('invalid_identity_count')}",
        "修复 SH/SZ 身份清单后再继续核心数据验收。" if not registry_ok else "",
    )

    daily = (grouped.get("a_stock_daily") or [{}])[0]
    extension = (grouped.get("a_stock_extension") or [{}])[0]
    daily_age = _days_old(daily.get("max_date"), as_of)
    daily_ok = (
        _num(daily, "security_count") == _num(registry, "active_count")
        and daily_age is not None and daily_age <= 4
        and _num(daily, "invalid_ohlc_count") == 0
        and _num(extension, "base_count") == _num(extension, "extension_count")
    )
    add(
        "a_stock_daily",
        "a_share_core",
        "PASS" if daily_ok else "FAIL",
        "A 股日线核心门禁通过" if daily_ok else "A 股日线核心门禁失败",
        f"rows={_format_count(daily.get('row_count'))}, securities={daily.get('security_count')}, "
        f"range={daily.get('min_date')}..{daily.get('max_date')} (age={daily_age}), invalid_ohlc={daily.get('invalid_ohlc_count')}, "
        f"ext={extension.get('extension_count')}/{extension.get('base_count')}",
        "补齐身份覆盖、水位或 OHLC/扩展表一致性。" if not daily_ok else "",
    )

    a_indices = {str(row.get("symbol")): row for row in grouped.get("a_index", [])}
    missing = sorted(CORE_A_INDICES - set(a_indices))
    stale = sorted(symbol for symbol in CORE_A_INDICES if symbol in a_indices and (_days_old(a_indices[symbol].get("max_date"), as_of) or 9999) > 4)
    invalid = sorted(symbol for symbol in CORE_A_INDICES if _num(a_indices.get(symbol), "invalid_ohlc_count") > 0)
    short_history = sorted(symbol for symbol in CORE_A_INDICES if _num(a_indices.get(symbol), "row_count") < 250)
    if missing or stale or invalid:
        index_status = "FAIL"
    elif short_history:
        index_status = "WARN"
    else:
        index_status = "PASS"
    add(
        "a_core_indices",
        "a_share_core",
        index_status,
        "8 个核心指数新鲜度通过" if not (missing or stale or invalid) else "核心指数新鲜度或质量失败",
        f"present={len(CORE_A_INDICES) - len(missing)}/8, missing={missing}, stale={stale}, invalid={invalid}, short_history={short_history}",
        "补齐缺失/陈旧核心指数；短历史单独回补，不把接近最新的水位误判为失败。" if index_status != "PASS" else "",
    )

    adjust = (grouped.get("adjust_factor") or [{}])[0]
    active_count = max(_num(adjust, "active_security_count"), 1)
    coverage = _num(adjust, "security_count") / active_count
    if coverage >= 1 and _num(adjust, "invalid_factor_count") == 0:
        adjust_status = "PASS"
    elif coverage >= 0.995 and _num(adjust, "invalid_factor_count") == 0:
        adjust_status = "WARN"
    else:
        adjust_status = "FAIL"
    missing_examples = [f"{row.get('exchange')}.{row.get('symbol')}" for row in grouped.get("adjust_factor_missing", [])[:12]]
    add(
        "adjust_factor",
        "a_share_core",
        adjust_status,
        "复权因子覆盖通过" if adjust_status == "PASS" else "复权因子仍有活跃股票缺口",
        f"rows={_format_count(adjust.get('row_count'))}, covered={adjust.get('security_count')}/{active_count} "
        f"({coverage:.2%}), missing={adjust.get('missing_active_count')}, invalid={adjust.get('invalid_factor_count')}, "
        f"examples={missing_examples}",
        "重跑缺失 symbol 并验证 BaoStock 返回；若确属上游无记录，建立显式例外/质量状态。" if adjust_status != "PASS" else "",
    )

    taxonomy = {int(row.get("level")): _num(row, "category_count") for row in grouped.get("industry_taxonomy", [])}
    constituent = (grouped.get("industry_constituent") or [{}])[0]
    industry_daily = (grouped.get("industry_daily") or [{}])[0]
    industry_age = _days_old(industry_daily.get("max_date"), as_of)
    industry_ok = (
        taxonomy.get(1, 0) >= 31
        and _num(constituent, "category_count") >= 400
        and _num(industry_daily, "latest_category_count") >= 400
        and industry_age is not None and industry_age <= 4
        and _num(industry_daily, "invalid_ohlc_count") == 0
    )
    add(
        "industry_structure_bars",
        "industry",
        "PASS" if industry_ok else "FAIL",
        "申万分类、成分和行业行情通过" if industry_ok else "申万分类或行业行情不完整",
        f"taxonomy=L1:{taxonomy.get(1,0)},L2:{taxonomy.get(2,0)},L3:{taxonomy.get(3,0)}; "
        f"constituent_categories={constituent.get('category_count')}; bars={_format_count(industry_daily.get('row_count'))}, "
        f"latest_categories={industry_daily.get('latest_category_count')}, max_date={industry_daily.get('max_date')}, invalid={industry_daily.get('invalid_ohlc_count')}",
        "补齐分类/成分/行业日线并复验最新日覆盖。" if not industry_ok else "",
    )

    weights = (grouped.get("industry_weight") or [{}])[0]
    weight_age = _days_old(weights.get("max_date"), as_of)
    weights_ok = (
        _num(weights, "level1_category_count") >= 31
        and _num(weights, "latest_level1_category_count") >= 31
        and weight_age is not None and weight_age <= 4
        and _num(weights, "invalid_weight_count") == 0
    )
    add(
        "industry_weights",
        "industry",
        "PASS" if weights_ok else "FAIL",
        "申万权重覆盖通过" if weights_ok else "申万权重仍是局部下载",
        f"rows={_format_count(weights.get('row_count'))}, categories={weights.get('category_count')}, "
        f"L1={weights.get('level1_category_count')}/31, latest_categories={weights.get('latest_category_count')}, "
        f"latest_L1={weights.get('latest_level1_category_count')}/31, range={weights.get('min_date')}..{weights.get('max_date')}",
        "从失败行业继续断点下载，至少覆盖 31 个一级行业，再逐步补齐二三级。" if not weights_ok else "",
    )

    global_indices = {str(row.get("symbol")): row for row in grouped.get("global_index", [])}
    global_missing = sorted(CORE_GLOBAL_INDICES - set(global_indices))
    global_stale = sorted(symbol for symbol in CORE_GLOBAL_INDICES if symbol in global_indices and (_days_old(global_indices[symbol].get("max_date"), as_of) or 9999) > 7)
    global_short = sorted(symbol for symbol in CORE_GLOBAL_INDICES if _num(global_indices.get(symbol), "row_count") < 250)
    global_invalid = sorted(symbol for symbol in CORE_GLOBAL_INDICES if _num(global_indices.get(symbol), "invalid_ohlc_count") > 0)
    global_ok = not (global_missing or global_stale or global_short or global_invalid)
    add(
        "global_indices",
        "global_market",
        "PASS" if global_ok else "FAIL",
        "全球核心指数通过" if global_ok else "全球核心指数仍不完整",
        f"missing={global_missing}, stale={global_stale}, short_history={global_short}, invalid={global_invalid}; "
        + ", ".join(f"{s}:{global_indices[s].get('row_count')}@{global_indices[s].get('max_date')}" for s in sorted(CORE_GLOBAL_INDICES & set(global_indices))),
        "补齐 HSTECH 等短历史标的；不能仅以父任务 SUCCESS 代替逐标的验收。" if not global_ok else "",
    )

    fx = {str(row.get("symbol")): row for row in grouped.get("global_fx", [])}
    futures = {str(row.get("symbol")): row for row in grouped.get("global_futures", [])}
    fx_missing = sorted(CORE_FX - set(fx))
    futures_missing = sorted(CORE_FUTURES - set(futures))
    fx_stale = sorted(symbol for symbol in CORE_FX if symbol in fx and (_days_old(fx[symbol].get("max_date"), as_of) or 9999) > 7)
    fx_short = sorted(symbol for symbol in CORE_FX if symbol in fx and _num(fx[symbol], "row_count") < 2500)
    futures_stale = sorted(symbol for symbol in CORE_FUTURES if symbol in futures and (_days_old(futures[symbol].get("max_date"), as_of) or 9999) > 7)
    fx_invalid_count = sum(_num(row, "invalid_ohlc_count") for row in fx.values())
    futures_invalid_count = sum(_num(row, "invalid_ohlc_count") for row in futures.values())
    global_quality_ok = not (fx_missing or fx_short or futures_missing or fx_stale or futures_stale or fx_invalid_count or futures_invalid_count)
    add(
        "global_fx_futures",
        "global_market",
        "PASS" if global_quality_ok else "FAIL",
        "全球外汇和商品质量通过" if global_quality_ok else "全球外汇或商品仍有结构质量问题",
        f"fx_missing={fx_missing}, fx_short={fx_short}, fx_stale={fx_stale}, fx_invalid_ohlc={fx_invalid_count}; "
        + ", ".join(f"{symbol}:{fx[symbol].get('row_count')}@{fx[symbol].get('max_date')}" for symbol in sorted(CORE_FX & set(fx)))
        + "; "
        f"futures_missing={futures_missing}, futures_stale={futures_stale}, futures_invalid_ohlc={futures_invalid_count}",
        "对存量异常执行可审计的重算/隔离并重新统计；仅修复新增写入逻辑不等于历史数据已修复。" if not global_quality_ok else "",
    )

    market_stocks = {str(row.get("market")): row for row in grouped.get("market_stock", [])}
    us = market_stocks.get("us", {})
    hk = market_stocks.get("hk", {})
    stock_market_ok = (
        _num(us, "security_count") >= 6
        and (_days_old(us.get("max_date"), as_of) or 9999) <= 7
        and _num(us, "invalid_ohlc_count") == 0
        and _num(hk, "security_count") >= 5
        and (_days_old(hk.get("max_date"), as_of) or 9999) <= 7
        and _num(hk, "invalid_ohlc_count") == 0
    )
    add(
        "us_hk_pilot_stocks",
        "global_market",
        "PASS" if stock_market_ok else "FAIL",
        "美股和港股试点行情通过" if stock_market_ok else "美股或港股试点行情失败",
        f"US={us.get('security_count')} securities/{_format_count(us.get('row_count'))} rows@{us.get('max_date')}; "
        f"HK={hk.get('security_count')} securities/{_format_count(hk.get('row_count'))} rows@{hk.get('max_date')}",
        "补齐试点标的水位和 OHLC 质量。" if not stock_market_ok else "",
    )

    stress = {str(row.get("dataset")): row for row in grouped.get("domestic_stress", [])}
    qvix = {str(row.get("symbol")): row for row in grouped.get("qvix", [])}
    option_stats = {str(row.get("exchange")): row for row in grouped.get("option_stats", [])}
    qvix_missing = sorted(CURRENT_QVIX - set(qvix))
    qvix_stale = sorted(symbol for symbol in CURRENT_QVIX if symbol in qvix and (_days_old(qvix[symbol].get("max_date"), as_of) or 9999) > 7)
    qvix_invalid = sum(_num(qvix.get(symbol), "invalid_ohlc_count") for symbol in CURRENT_QVIX)
    qvix_partial = sum(_num(qvix.get(symbol), "partial_ohlc_count") for symbol in CURRENT_QVIX)
    stress_stale = [name for name in ("margin_summary", "hsgt") if name not in stress or (_days_old(stress.get(name, {}).get("max_date"), as_of) or 9999) > 7]
    option_missing = sorted({"SSE", "SZSE"} - set(option_stats))
    option_stale = sorted(exchange for exchange in ("SSE", "SZSE") if exchange in option_stats and (_days_old(option_stats[exchange].get("max_date"), as_of) or 9999) > 7)
    stress_ok = not (qvix_missing or qvix_stale or qvix_invalid or stress_stale or option_missing or option_stale)
    limited_ranges = ", ".join(f"{s}@{qvix.get(s, {}).get('max_date')}" for s in sorted(SOURCE_LIMITED_QVIX))
    add(
        "domestic_stress",
        "stress",
        "PASS" if stress_ok else "FAIL",
        "国内压力数据通过" if stress_ok else "国内压力数据存在缺口",
        f"qvix_missing={qvix_missing}, qvix_stale={qvix_stale}, qvix_invalid={qvix_invalid}, qvix_close_only={qvix_partial}; "
        f"stress_stale={stress_stale}; option_missing={option_missing}, option_stale={option_stale}; source_limited={limited_ranges}",
        "补齐当前六类 QVIX/两融/北向/交易所期权统计；源头停更系列保持显式降级。" if not stress_ok else "",
    )

    cffex = {str(row.get("product_code")): row for row in grouped.get("cffex_option", [])}
    cffex_missing = sorted({"IO", "MO", "HO"} - set(cffex))
    cffex_short = sorted(code for code, row in cffex.items() if _num(row, "trade_date_count") < 250)
    cffex_stale = sorted(code for code, row in cffex.items() if (_days_old(row.get("max_date"), as_of) or 9999) > 31)
    cffex_invalid = sum(_num(row, "invalid_traded_ohlc_count") for row in cffex.values())
    cffex_history_complete = not (cffex_missing or cffex_short or cffex_stale)
    cffex_status = "PASS" if cffex_history_complete and not cffex_invalid else ("WARN" if cffex else "FAIL")
    if cffex_history_complete and cffex_invalid:
        cffex_summary = "中金所 IO/MO/HO 历史已覆盖，仍有少量交易行 OHLC 待核实"
    elif cffex_history_complete:
        cffex_summary = "中金所替代路径历史可用"
    else:
        cffex_summary = "中金所任务目前仅达到 Canary/局部回补"
    add(
        "cffex_replacement",
        "stress",
        cffex_status,
        cffex_summary,
        f"products={sorted(cffex)}, missing={cffex_missing}, short={cffex_short}, stale={cffex_stale}, traded_invalid={cffex_invalid}; "
        + ", ".join(f"{code}:{row.get('trade_date_count')}d {row.get('min_date')}..{row.get('max_date')}" for code, row in sorted(cffex.items())),
        ("核实并隔离少量交易行 OHLC 异常。" if cffex_history_complete else "按月继续 IO/MO/HO 回补；完成前不要称为完整替代历史。") if cffex_status != "PASS" else "",
    )

    statements = {str(row.get("statement_type")): row for row in grouped.get("financial_statement", [])}
    statement_failures: list[str] = []
    for statement_type in ("balance_sheet", "cashflow", "income"):
        coverage_value = _num(statements.get(statement_type), "security_count") / max(_num(registry, "active_count"), 1)
        if coverage_value < 0.99:
            statement_failures.append(f"{statement_type}:{coverage_value:.2%}")
    notice_coverage = _num(statements.get("profit_notice"), "security_count") / max(_num(registry, "active_count"), 1)
    if notice_coverage < 0.95:
        statement_failures.append(f"profit_notice:{notice_coverage:.2%}")
    financial_ok = not statement_failures
    add(
        "financial_statements",
        "fundamental",
        "PASS" if financial_ok else "FAIL",
        "核心财务报表覆盖通过" if financial_ok else "核心财务报表覆盖不足",
        "; ".join(f"{name}={_format_count(row.get('row_count'))} rows/{row.get('security_count')} securities" for name, row in sorted(statements.items())),
        "继续分批回补失败的报表类型并复验证券覆盖。" if not financial_ok else "",
    )

    actions = {str(row.get("action_type")): row for row in grouped.get("corporate_action", [])}
    action_missing = sorted({"dividend", "right_issue"} - set(actions))
    long_hu = (grouped.get("long_hu_bang") or [{}])[0]
    events = grouped.get("security_event", [])
    corp_status = "FAIL" if action_missing or _num(long_hu, "row_count") == 0 or not events else "PASS"
    action_summary = ", ".join(
        f"{name}:{_format_count(row.get('row_count'))}"
        for name, row in sorted(actions.items())
    )
    add(
        "corporate_events",
        "fundamental",
        corp_status,
        "公司行为和事件型数据已落库" if corp_status == "PASS" else "公司行为或事件型数据缺失",
        f"actions={{{action_summary}}}; "
        f"long_hu={_format_count(long_hu.get('row_count'))}@{long_hu.get('max_date')}; security_event_rows={sum(_num(row, 'row_count') for row in events)}",
        "补齐分红、配股、龙虎榜或公告事件 Canary。" if corp_status == "FAIL" else "",
    )

    macro = {str(row.get("series_code")): row for row in grouped.get("macro", [])}
    macro_missing = sorted(PHASE0_MACRO - set(macro))
    macro_empty = sorted(code for code in PHASE0_MACRO if _num(macro.get(code), "row_count") == 0)
    macro_null = sum(_num(macro.get(code), "null_value_count") for code in PHASE0_MACRO)
    macro_stale = sorted(
        code for code in PHASE0_MACRO
        if "GDP" not in code and code in macro and (_days_old(macro[code].get("max_date"), as_of) or 9999) > 7
    )
    macro_ok = not (macro_missing or macro_empty or macro_null or macro_stale)
    add(
        "phase0_macro",
        "macro",
        "PASS" if macro_ok else "FAIL",
        "Phase-0 宏观利率序列通过" if macro_ok else "Phase-0 宏观利率序列缺失或陈旧",
        f"present={len(PHASE0_MACRO)-len(macro_missing)}/{len(PHASE0_MACRO)}, empty={macro_empty}, stale={macro_stale}, null={macro_null}",
        "补齐 12 个 GDP/国债收益率及利差序列。" if not macro_ok else "",
    )

    reports = {str(row.get("status")): row for row in grouped.get("research_report_status", [])}
    downloaded = reports.get("downloaded", {})
    object_keys = _num(downloaded, "object_key_count")
    minio = operations.get("minio", {})
    minio_objects = int(minio.get("objects") or 0)
    research_ok = bool(minio.get("ok")) and object_keys > 0 and object_keys == minio_objects
    add(
        "research_objects",
        "documents",
        "PASS" if research_ok else "FAIL",
        "研报元数据与 MinIO 对象一致" if research_ok else "研报元数据与 MinIO 对象不一致或无法核验",
        f"downloaded_rows={_format_count(downloaded.get('row_count'))}, object_keys={_format_count(object_keys)}, "
        f"minio_objects={_format_count(minio_objects)}, pending={_format_count(reports.get('pending', {}).get('row_count'))}, "
        f"errors={_format_count(_num(reports.get('pdf_error'), 'row_count') + _num(reports.get('no_pdf'), 'row_count'))}",
        "恢复只读对象统计或修复元数据/对象孤儿后复验。" if not research_ok else "",
    )

    return checks


def _overall_verdict(checks: list[dict[str, Any]]) -> str:
    return max((str(check["status"]) for check in checks), key=lambda value: STATUS_ORDER[value])


def _escape_md(value: Any) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def _render_markdown(snapshot: dict[str, Any]) -> str:
    checks = snapshot["checks"]
    verdict = snapshot["verdict"]
    counts = {status: sum(check["status"] == status for check in checks) for status in STATUS_ORDER}
    lines = [
        "# 风控数据生产验收报告",
        "",
        f"- 验收时间：`{snapshot['generated_at']}`",
        f"- 数据判定日：`{snapshot['as_of_date']}`",
        f"- 总体结论：**{verdict}**",
        f"- 门禁统计：INFO {counts['INFO']} / PASS {counts['PASS']} / WARN {counts['WARN']} / FAIL {counts['FAIL']}",
        "",
        "## 阶段结论",
        "",
        "可以进入 Phase 1；保留所有 WARN 作为显式技术债。" if verdict != "FAIL" else "暂不建议进入 Phase 1。先清零硬门禁 FAIL，再复跑同一技能生成可比较报告。",
        "",
        "## 验收门禁",
        "",
        "| 状态 | 分组 | 门禁 | 结论 | 证据 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for check in checks:
        lines.append(
            f"| {check['status']} | {_escape_md(check['group'])} | {_escape_md(check['id'])} | "
            f"{_escape_md(check['summary'])} | {_escape_md(check['evidence'])} |"
        )

    failures = [check for check in checks if check["status"] == "FAIL"]
    warnings = [check for check in checks if check["status"] == "WARN"]
    if failures:
        lines.extend(["", "## 必须修复", ""])
        for check in failures:
            lines.append(f"- `{check['id']}`：{check['remediation'] or check['summary']}")
    if warnings:
        lines.extend(["", "## 已知限制", ""])
        for check in warnings:
            lines.append(f"- `{check['id']}`：{check['remediation'] or check['summary']}")

    operations = snapshot.get("operations", {})
    tasks = operations.get("tasks", [])
    enabled = sum(task.get("status") == "ENABLED" for task in tasks)
    lines.extend([
        "",
        "## 运行证据摘要",
        "",
        f"- Cronjob：共 {len(tasks)} 个任务，ENABLED {enabled}，DISABLED {len(tasks)-enabled}。",
        f"- MinIO：{_format_count(operations.get('minio', {}).get('objects'))} objects，"
        f"{_format_count(operations.get('minio', {}).get('size'))} bytes。",
        f"- 原始数据库指标：{len(snapshot.get('metrics', []))} 条；完整内容见同名 JSON。",
        "",
        "## 复验命令",
        "",
        "```text",
        "python app/tools/py/skills/risk-data-production-acceptance/scripts/validate_risk_data.py",
        "```",
        "",
    ])
    return "\n".join(lines)


def _load_sql() -> str:
    sql_path = Path(__file__).with_name("risk_data_acceptance.sql")
    try:
        return sql_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise AuditError(f"cannot read SQL contract: {sql_path}") from exc


def _write_reports(snapshot: dict[str, Any], output_dir: Path) -> tuple[Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().astimezone().strftime("%Y%m%dT%H%M%S%z")
    base = output_dir / f"risk-data-acceptance-{stamp}"
    json_path = base.with_suffix(".json")
    md_path = base.with_suffix(".md")
    json_path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    md_path.write_text(_render_markdown(snapshot), encoding="utf-8")
    return md_path.resolve(), json_path.resolve()


def _self_test() -> None:
    assert _days_old("2026-09-03", date(2026, 9, 5)) == 2
    assert _days_old(None, date(2026, 9, 5)) is None
    assert _overall_verdict([{"status": "INFO"}, {"status": "PASS"}]) == "PASS"
    assert _overall_verdict([{"status": "PASS"}, {"status": "WARN"}]) == "WARN"
    assert _overall_verdict([{"status": "PASS"}, {"status": "FAIL"}]) == "FAIL"
    sample = {"generated_at": "x", "as_of_date": "2026-09-05", "verdict": "PASS", "checks": [], "operations": {}, "metrics": []}
    assert "风控数据生产验收报告" in _render_markdown(sample)
    print("self-test: PASS")


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app-host", default=DEFAULT_APP_HOST, help="Production application SSH destination")
    parser.add_argument("--db-ssh-host", default=DEFAULT_DB_SSH_HOST, help="Production database SSH destination")
    parser.add_argument("--cronjob-url", default=DEFAULT_CRONJOB_URL, help="Cronjob base URL as seen from app host")
    parser.add_argument("--phoenix-config", default=DEFAULT_CONFIG, help="PhoenixA production config path on app host")
    parser.add_argument("--minio-container", default="minio-server")
    parser.add_argument("--minio-bucket", default="chaos-prod")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--as-of-date", type=date.fromisoformat, help="Override YYYY-MM-DD used by freshness rules")
    parser.add_argument("--offline-input", type=Path, help="Re-evaluate an existing JSON snapshot without SSH")
    parser.add_argument("--self-test", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv or sys.argv[1:])
    if args.self_test:
        _self_test()
        return 0

    try:
        if args.offline_input:
            snapshot = json.loads(args.offline_input.read_text(encoding="utf-8"))
            metrics = snapshot["metrics"]
            operations = snapshot["operations"]
            as_of = args.as_of_date or _parse_date(snapshot.get("as_of_date")) or date.today()
        else:
            db_config = _read_database_config(args.app_host, args.phoenix_config)
            metrics = _query_database(args.db_ssh_host, db_config, _load_sql())
            operations = _collect_operations(args.app_host, args.cronjob_url, args.minio_container, args.minio_bucket)
            as_of = args.as_of_date or _parse_date(operations.get("remote_date")) or date.today()

        checks = _evaluate(metrics, operations, as_of)
        snapshot = {
            "schema_version": 1,
            "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "as_of_date": as_of.isoformat(),
            "verdict": _overall_verdict(checks),
            "checks": checks,
            "operations": operations,
            "metrics": metrics,
        }
        md_path, json_path = _write_reports(snapshot, args.output_dir)
        print(f"verdict: {snapshot['verdict']}")
        print(f"markdown: {md_path}")
        print(f"json: {json_path}")
        return 2 if snapshot["verdict"] == "FAIL" else 0
    except (AuditError, OSError, KeyError, ValueError, json.JSONDecodeError) as exc:
        print(f"audit error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
