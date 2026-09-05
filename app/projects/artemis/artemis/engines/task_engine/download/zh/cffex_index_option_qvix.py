from __future__ import annotations

import csv
import io
import math
import re
import zipfile
from calendar import FRIDAY, monthcalendar
from datetime import date
from typing import Any, Dict, Iterable, List, cast

import pandas as pd
import requests

from artemis.consts import DeptServices, TaskCode
from artemis.core import TaskContext
from artemis.core.clients.phoenixA_client import PhoenixAClient
from artemis.engines.task_engine.download.risk_download_utils import (
    date_string,
    incremental_start_date,
    rate_limited_call,
)
from artemis.engines.task_engine.fanout_unit import FanoutOrchestratorUnit
from artemis.engines.task_engine.worker_unit import WorkerUnit


PRODUCTS: Dict[str, Dict[str, str]] = {
    "IO": {"symbol": "300INDEX", "launch_date": "2019-12-23"},
    "MO": {"symbol": "1000INDEX", "launch_date": "2022-07-22"},
    "HO": {"symbol": "50INDEX", "launch_date": "2022-12-19"},
}
DEFAULT_ARCHIVE_URL = (
    "http://www.cffex.com.cn/sj/historysj/{month}/zip/{month}.zip"
)
QVIX_METHODOLOGY = "CFFEX_QVIX_EOD_V1"
CONTRACT_PATTERN = re.compile(
    r"^(IO|MO|HO)(\d{4})-([CP])-(\d+(?:\.\d+)?)$"
)
ARCHIVE_MEMBER_PATTERN = re.compile(r"^(\d{8})_1\.csv$")
REQUIRED_COLUMNS = {
    "合约代码", "今开盘", "最高价", "最低价", "成交量", "成交金额",
    "持仓量", "持仓变化", "今收盘", "今结算", "前结算", "涨跌1",
    "涨跌2", "Delta",
}


class QVIXTenorUnavailable(ValueError):
    """Official listings cannot support the configured constant tenor."""


def _products(value: Any) -> List[str]:
    if isinstance(value, str):
        result = [item.strip().upper() for item in value.split(",") if item.strip()]
    elif isinstance(value, (list, tuple, set)):
        result = [str(item).strip().upper() for item in value if str(item).strip()]
    else:
        result = []
    return list(dict.fromkeys(result or PRODUCTS.keys()))


def _month_keys(start_date: str, end_date: str) -> List[str]:
    start = pd.Timestamp(start_date).normalize().replace(day=1)
    end = pd.Timestamp(end_date).normalize().replace(day=1)
    if start > end:
        return []
    return [stamp.strftime("%Y%m") for stamp in pd.date_range(start, end, freq="MS")]


def _month_bounds(month: str) -> tuple[str, str]:
    start = pd.Timestamp(f"{month[:4]}-{month[4:]}-01")
    end = start + pd.offsets.MonthEnd(0)
    return start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d")


def _optional_number(value: Any) -> float | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() in {"null", "none", "--", "nan"}:
        return None
    number = pd.to_numeric(text, errors="coerce")
    return None if pd.isna(number) else float(number)


def _optional_int(value: Any) -> int | None:
    number = _optional_number(value)
    return None if number is None else int(round(number))


def _download_archive(ctx: TaskContext, month: str) -> bytes | None:
    template = str(ctx.params.get("archive_url_template") or DEFAULT_ARCHIVE_URL)
    url = template.format(month=month, year=month[:4])
    timeout = min(max(float(ctx.params.get("source_timeout_seconds", 60)), 5.0), 300.0)
    max_bytes = max(int(ctx.params.get("max_archive_bytes", 20_000_000)), 1_000_000)

    def fetch() -> bytes:
        session = requests.Session()
        session.trust_env = False
        response = session.get(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 Artemis-CFFEX/1.0",
                "Referer": "http://www.cffex.com.cn/",
                "Accept": "application/zip,application/octet-stream,*/*",
            },
            timeout=timeout,
            allow_redirects=True,
        )
        response.raise_for_status()
        payload = response.content
        if len(payload) > max_bytes:
            raise ValueError(
                f"CFFEX archive {month} exceeds max_archive_bytes: {len(payload)}"
            )
        if not zipfile.is_zipfile(io.BytesIO(payload)):
            raise ValueError(f"CFFEX archive {month} is not a ZIP payload")
        return payload

    return rate_limited_call(ctx, f"cffex_archive:{month}", fetch)


def _normalize_csv_row(row: Dict[Any, Any]) -> Dict[str, Any]:
    return {
        str(key).lstrip("\ufeff").strip(): value
        for key, value in row.items()
        if key is not None
    }


def _parse_archive(payload: bytes, request: Dict[str, Any]) -> List[Dict[str, Any]]:
    products = set(_products(request.get("products")))
    start_dates = request.get("start_dates") or {}
    end_dates = request.get("end_dates") or {}
    rows: List[Dict[str, Any]] = []

    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        members = sorted(
            name for name in archive.namelist()
            if ARCHIVE_MEMBER_PATTERN.fullmatch(name.rsplit("/", 1)[-1])
        )
        if not members:
            raise ValueError(f"CFFEX archive {request.get('month')} has no daily CSV")
        for member in members:
            filename = member.rsplit("/", 1)[-1]
            match = ARCHIVE_MEMBER_PATTERN.fullmatch(filename)
            if match is None:
                continue
            trade_date = pd.Timestamp(match.group(1)).strftime("%Y-%m-%d")
            text = archive.read(member).decode("gb18030")
            reader = csv.DictReader(io.StringIO(text))
            fieldnames = {
                str(name).lstrip("\ufeff").strip()
                for name in (reader.fieldnames or [])
            }
            missing = REQUIRED_COLUMNS - fieldnames
            if missing:
                raise ValueError(
                    f"CFFEX {filename} missing columns: {sorted(missing)}"
                )
            for source_row in reader:
                source = _normalize_csv_row(source_row)
                contract_code = str(source.get("合约代码") or "").strip().upper()
                contract = CONTRACT_PATTERN.fullmatch(contract_code)
                if contract is None:
                    continue
                product = contract.group(1)
                if product not in products:
                    continue
                if trade_date < str(start_dates.get(product) or ""):
                    continue
                if trade_date > str(end_dates.get(product) or "9999-12-31"):
                    continue
                rows.append({
                    "contract_code": contract_code,
                    "trade_date": trade_date,
                    "product_code": product,
                    "contract_month": f"20{contract.group(2)}",
                    "option_type": contract.group(3),
                    "strike_price": float(contract.group(4)),
                    "open": _optional_number(source.get("今开盘")),
                    "high": _optional_number(source.get("最高价")),
                    "low": _optional_number(source.get("最低价")),
                    "volume": _optional_int(source.get("成交量")) or 0,
                    "turnover": _optional_number(source.get("成交金额")),
                    "open_interest": _optional_int(source.get("持仓量")) or 0,
                    "open_interest_change": _optional_int(source.get("持仓变化")),
                    "close": _optional_number(source.get("今收盘")),
                    "settlement_price": _optional_number(source.get("今结算")),
                    "previous_settlement_price": _optional_number(source.get("前结算")),
                    "change1": _optional_number(source.get("涨跌1")),
                    "change2": _optional_number(source.get("涨跌2")),
                    "delta": _optional_number(source.get("Delta")),
                    "source_file": filename,
                })
    rows.sort(key=lambda row: (row["trade_date"], row["product_code"], row["contract_code"]))
    return rows


def _third_friday(contract_month: str) -> date:
    year = int(contract_month[:4])
    month = int(contract_month[4:])
    fridays = [week[FRIDAY] for week in monthcalendar(year, month) if week[FRIDAY]]
    return date(year, month, fridays[2])


def _expiration_date(contract_month: str, overrides: Dict[str, Any]) -> date:
    override = overrides.get(contract_month)
    if override:
        parsed = pd.to_datetime(override, errors="coerce")
        if pd.isna(parsed):
            raise ValueError(
                f"invalid expiration_overrides[{contract_month}]={override!r}"
            )
        return parsed.date()
    return _third_friday(contract_month)


def _is_active(row: Dict[str, Any], min_volume: int, min_open_interest: int) -> bool:
    volume_ok = min_volume > 0 and int(row.get("volume") or 0) >= min_volume
    interest_ok = (
        min_open_interest > 0
        and int(row.get("open_interest") or 0) >= min_open_interest
    )
    return volume_ok or interest_ok


def _term_variance(
    rows: Iterable[Dict[str, Any]],
    trade_date: date,
    expiration: date,
    annual_rate: float,
    min_volume: int,
    min_open_interest: int,
    expiration_overrides: Dict[str, Any],
) -> float:
    term = (expiration - trade_date).days / 365.0
    if term <= 0:
        raise ValueError("option term must be positive")
    by_strike: Dict[float, Dict[str, Dict[str, Any]]] = {}
    for row in rows:
        if _expiration_date(
            str(row["contract_month"]), expiration_overrides,
        ) != expiration:
            continue
        price = _optional_number(row.get("settlement_price"))
        if price is None or price <= 0:
            continue
        by_strike.setdefault(float(row["strike_price"]), {})[
            str(row["option_type"])
        ] = row

    paired = [
        (strike, sides["C"], sides["P"])
        for strike, sides in by_strike.items()
        if "C" in sides and "P" in sides
    ]
    paired.sort(key=lambda item: item[0])
    if len(paired) < 3:
        raise ValueError("fewer than three paired strikes")

    forward_strike, call_row, put_row = min(
        paired,
        key=lambda item: abs(
            float(item[1]["settlement_price"])
            - float(item[2]["settlement_price"])
        ),
    )
    discount = math.exp(annual_rate * term)
    forward = forward_strike + discount * (
        float(call_row["settlement_price"])
        - float(put_row["settlement_price"])
    )
    eligible_k0 = [strike for strike, _, _ in paired if strike <= forward]
    if not eligible_k0:
        raise QVIXTenorUnavailable("no strike at or below the forward level")
    k0 = max(eligible_k0)

    strip: List[tuple[float, float]] = []
    for strike, call, put in paired:
        if strike < k0:
            price = float(put["settlement_price"])
            active = _is_active(put, min_volume, min_open_interest)
        elif strike > k0:
            price = float(call["settlement_price"])
            active = _is_active(call, min_volume, min_open_interest)
        else:
            price = (
                float(call["settlement_price"])
                + float(put["settlement_price"])
            ) / 2.0
            active = _is_active(call, min_volume, min_open_interest) or _is_active(
                put, min_volume, min_open_interest,
            )
        if active and price > 0:
            strip.append((strike, price))
    if len(strip) < 3:
        raise ValueError("fewer than three active OTM strikes")

    contribution = 0.0
    for index, (strike, price) in enumerate(strip):
        if index == 0:
            delta_k = strip[1][0] - strike
        elif index == len(strip) - 1:
            delta_k = strike - strip[index - 1][0]
        else:
            delta_k = (strip[index + 1][0] - strip[index - 1][0]) / 2.0
        contribution += delta_k / (strike * strike) * discount * price
    variance = (
        2.0 / term * contribution
        - (forward / k0 - 1.0) ** 2 / term
    )
    if not math.isfinite(variance) or variance <= 0:
        raise ValueError(f"non-positive term variance: {variance}")
    return variance


def _calculate_qvix(
    rows: List[Dict[str, Any]],
    trade_date_text: str,
    product: str,
    params: Dict[str, Any],
) -> float:
    trade_date = pd.Timestamp(trade_date_text).date()
    overrides = dict(params.get("expiration_overrides") or {})
    expirations = sorted({
        _expiration_date(str(row["contract_month"]), overrides)
        for row in rows
        if row["product_code"] == product
    })
    min_days = max(int(params.get("minimum_days_to_expiry", 1)), 1)
    expirations = [
        expiration for expiration in expirations
        if (expiration - trade_date).days >= min_days
    ]
    if not expirations:
        raise ValueError("no eligible expirations")
    target_days = max(float(params.get("target_days", 30)), 1.0)
    before_target = [
        expiration for expiration in expirations
        if (expiration - trade_date).days <= target_days
    ]
    after_target = [
        expiration for expiration in expirations
        if (expiration - trade_date).days >= target_days
    ]
    if before_target and after_target:
        near, next_term = before_target[-1], after_target[0]
    elif len(expirations) >= 2 and not before_target:
        near, next_term = expirations[:2]
    elif len(expirations) >= 2:
        near, next_term = expirations[-2:]
    else:
        near = next_term = expirations[0]
    annual_rate = float(params.get("risk_free_rate", 0.0))
    min_volume = max(int(params.get("minimum_volume", 1)), 0)
    min_open_interest = max(int(params.get("minimum_open_interest", 1)), 0)
    product_rows = [row for row in rows if row["product_code"] == product]
    near_variance = _term_variance(
        product_rows, trade_date, near, annual_rate, min_volume, min_open_interest,
        overrides,
    )
    if near == next_term:
        if abs((near - trade_date).days - target_days) > 1e-9:
            raise QVIXTenorUnavailable(
                "one eligible expiration does not match target tenor"
            )
        return round(100.0 * math.sqrt(near_variance), 6)
    next_variance = _term_variance(
        product_rows,
        trade_date,
        next_term,
        annual_rate,
        min_volume,
        min_open_interest,
        overrides,
    )
    near_time = (near - trade_date).days / 365.0
    next_time = (next_term - trade_date).days / 365.0
    target_time = target_days / 365.0
    if near_time == next_time:
        raise ValueError("selected expirations are identical")
    if not near_time <= target_time <= next_time:
        extrapolation_days = min(
            abs((near_time - target_time) * 365.0),
            abs((next_time - target_time) * 365.0),
        )
        max_extrapolation_days = max(
            float(params.get("max_target_extrapolation_days", 7)), 0.0,
        )
        if extrapolation_days > max_extrapolation_days:
            raise QVIXTenorUnavailable(
                "target tenor not bracketed and extrapolation exceeds limit: "
                f"distance={extrapolation_days}, limit={max_extrapolation_days}"
            )
    if near_time <= 0 or next_time <= 0:
        raise ValueError(
            f"non-positive term: near={near_time}, next={next_time}"
        )
    variance = (
        near_time * near_variance * (next_time - target_time) / (next_time - near_time)
        + next_time * next_variance * (target_time - near_time) / (next_time - near_time)
    ) / target_time
    if not math.isfinite(variance) or variance <= 0:
        raise ValueError(f"non-positive interpolated variance: {variance}")
    return round(100.0 * math.sqrt(variance), 6)


class CFFEXIndexOptionQVIXChild(WorkerUnit):
    """One CFFEX monthly archive: raw IO/MO/HO ODS plus calculated EOD QVIX."""

    def execute(self, ctx: TaskContext) -> Dict[str, Any]:
        requests_to_run = list(ctx.params.get("requests") or [])
        if len(requests_to_run) != 1:
            raise ValueError("CFFEX child requires exactly one monthly request")
        request = requests_to_run[0]
        month = str(request["month"])
        payload = _download_archive(ctx, month)
        if payload is None:
            raise RuntimeError(f"CFFEX archive {month} exhausted retries")
        raw_rows = _parse_archive(payload, request)
        by_day_product: Dict[tuple[str, str], List[Dict[str, Any]]] = {}
        for row in raw_rows:
            by_day_product.setdefault(
                (str(row["trade_date"]), str(row["product_code"])),
                [],
            ).append(row)

        qvix_rows: List[Dict[str, Any]] = []
        calculation_skips: List[str] = []
        calculation_errors: List[str] = []
        for (trade_date, product), day_rows in sorted(by_day_product.items()):
            try:
                value = _calculate_qvix(day_rows, trade_date, product, ctx.params)
            except QVIXTenorUnavailable as exc:
                calculation_skips.append(
                    f"CFFEX {product} QVIX unavailable for {trade_date}: {exc}"
                )
                continue
            except Exception as exc:
                calculation_errors.append(
                    f"CFFEX {product} QVIX failed for {trade_date}: {exc}"
                )
                continue
            qvix_rows.append({
                "symbol": PRODUCTS[product]["symbol"],
                "trade_date": trade_date,
                "open": None,
                "high": None,
                "low": None,
                "close": value,
                "source": "CFFEX",
                "methodology": QVIX_METHODOLOGY,
            })
        if calculation_errors:
            # Do not advance a derived watermark past a failed date. Raw ODS is
            # still persisted first so the next run can replay calculation.
            qvix_rows = []
        return {
            "raw_rows": raw_rows,
            "qvix_rows": qvix_rows,
            "month": month,
            "calculation_skips": calculation_skips,
            "calculation_errors": calculation_errors,
        }

    def post_process(self, ctx: TaskContext, result: Any) -> Dict[str, Any]:
        if not isinstance(result, dict):
            raise ValueError("CFFEX child returned an invalid result")
        raw_rows = list(result.get("raw_rows") or [])
        qvix_rows = list(result.get("qvix_rows") or [])
        raw_keys = [(row["contract_code"], row["trade_date"]) for row in raw_rows]
        qvix_keys = [(row["symbol"], row["trade_date"]) for row in qvix_rows]
        if len(raw_keys) != len(set(raw_keys)):
            raise ValueError("CFFEX archive produced duplicate contract/date rows")
        if len(qvix_keys) != len(set(qvix_keys)):
            raise ValueError("CFFEX archive produced duplicate QVIX symbol/date rows")
        ctx.logger.info({
            "event": "cffex_index_option_qvix_post_process",
            "month": result.get("month"),
            "raw_row_count": len(raw_rows),
            "qvix_row_count": len(qvix_rows),
            "qvix_skip_count": len(result.get("calculation_skips") or []),
            "qvix_skip_samples": list(result.get("calculation_skips") or [])[:10],
            "run_id": ctx.run_id,
        })
        return result

    def sink(self, ctx: TaskContext, result: Dict[str, Any]) -> None:
        raw_rows = list(result.get("raw_rows") or [])
        qvix_rows = list(result.get("qvix_rows") or [])
        if not raw_rows and not qvix_rows:
            return
        phoenix = cast(PhoenixAClient, ctx.dept_http[DeptServices.PHOENIXA])
        batch_size = max(int(ctx.params.get("sink_batch_size", 5000)), 1)
        for offset in range(0, len(raw_rows), batch_size):
            batch = raw_rows[offset:offset + batch_size]
            if not phoenix.upsert_cffex_index_option_daily(
                rows=batch, run_id=ctx.run_id,
            ):
                ctx.fail("failed to sink CFFEX index-option ODS rows", phase="sink")
                return
        calculation_errors = list(result.get("calculation_errors") or [])
        if calculation_errors:
            ctx.fail(
                "; ".join(calculation_errors[:10]),
                phase="calculate_qvix",
            )
            return
        if qvix_rows and not phoenix.upsert_qvix_daily(
            rows=qvix_rows, run_id=ctx.run_id,
        ):
            ctx.fail("failed to sink calculated CFFEX QVIX rows", phase="sink")


class CFFEXIndexOptionQVIX(FanoutOrchestratorUnit):
    worker_cls = CFFEXIndexOptionQVIXChild
    child_task_code = TaskCode.CFFEX_INDEX_OPTION_QVIX_CHILD
    fanout_param = "requests"

    def load_dynamic_parameters(self, ctx: TaskContext) -> None:
        products = _products(ctx.params.get("products"))
        unsupported = [product for product in products if product not in PRODUCTS]
        if unsupported:
            ctx.fail(
                f"unsupported CFFEX index-option products: {unsupported}",
                phase="load_dynamic_parameters",
            )
            return
        phoenix = cast(PhoenixAClient, ctx.dept_http[DeptServices.PHOENIXA])
        raw_updates = phoenix.get_cffex_index_option_last_updates(products)
        symbols = [PRODUCTS[product]["symbol"] for product in products]
        qvix_updates = phoenix.get_qvix_last_updates(symbols, source="CFFEX")
        end_date = date_string(ctx.params.get("end_date") or pd.Timestamp.now())
        replay_start = date_string(ctx.params.get("replay_start_date"))
        effective_starts: Dict[str, str] = {}
        for product in products:
            launch = PRODUCTS[product]["launch_date"]
            configured = max(date_string(ctx.params.get("start_date") or launch), launch)
            if replay_start:
                effective_starts[product] = max(configured, replay_start)
                continue
            raw_start = incremental_start_date(
                configured, raw_updates.get(product), launch,
            )
            qvix_start = incremental_start_date(
                configured, qvix_updates.get(PRODUCTS[product]["symbol"]), launch,
            )
            effective_starts[product] = min(raw_start, qvix_start)

        pending_months = sorted({
            month
            for product in products
            for month in _month_keys(effective_starts[product], end_date)
        })
        max_months = max(int(ctx.params.get("max_months_per_run", 120)), 1)
        pending_months = pending_months[:max_months]
        requests_to_run: List[Dict[str, Any]] = []
        for month in pending_months:
            month_start, month_end = _month_bounds(month)
            month_products = [
                product for product in products
                if effective_starts[product] <= month_end and end_date >= month_start
            ]
            if not month_products:
                continue
            requests_to_run.append({
                "month": month,
                "products": month_products,
                "start_dates": {
                    product: max(effective_starts[product], month_start)
                    for product in month_products
                },
                "end_dates": {
                    product: min(end_date, month_end)
                    for product in month_products
                },
            })
        ctx.params["products"] = products
        ctx.params["effective_start_dates"] = effective_starts
        ctx.params["requests"] = requests_to_run
