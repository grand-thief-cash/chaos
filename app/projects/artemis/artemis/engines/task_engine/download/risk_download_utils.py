from __future__ import annotations

import multiprocessing
import os
import random
import time
from datetime import timedelta
from typing import Any, Callable, Dict
from urllib.parse import urlparse

import pandas as pd
import requests

from artemis.core import TaskContext


def optional_number(value: Any) -> float | None:
    parsed = pd.to_numeric(value, errors="coerce")
    return None if pd.isna(parsed) else float(parsed)


def date_string(value: Any) -> str:
    parsed = pd.to_datetime(value, errors="coerce")
    return "" if pd.isna(parsed) else parsed.strftime("%Y-%m-%d")


def within_date_range(date: str, params: Dict[str, Any]) -> bool:
    start = start_date_for_run(params, "")
    end = str(params.get("end_date") or "")
    return bool(date) and (not start or date >= start) and (not end or date <= end)


def start_date_for_run(params: Dict[str, Any], default: str) -> str:
    if str(params.get("mode", "")).lower() == "incremental":
        lookback_days = max(int(params.get("lookback_days", 10)), 1)
        return (pd.Timestamp.now().normalize() - pd.Timedelta(days=lookback_days)).strftime("%Y-%m-%d")
    return str(params.get("start_date") or default)


def incremental_start_date(
    configured_start: Any,
    last_update: Any,
    default: str,
) -> str:
    """Return max(configured/default start, last persisted date + one day)."""
    base = date_string(configured_start or default)
    latest = pd.to_datetime(last_update, errors="coerce")
    if pd.isna(latest):
        return base
    next_date = (latest + timedelta(days=1)).strftime("%Y-%m-%d")
    return max(base, next_date) if base else next_date


def rate_limited_call(
    ctx: TaskContext,
    label: str,
    func,
    *,
    attempts_override: int | None = None,
):
    """Call a public data source conservatively.

    Free endpoints are deliberately single-threaded. Every attempt is followed
    by a minimum delay plus jitter; transient failures use exponential backoff.
    All knobs are task parameters so production can slow a provider without a
    code release. A caller still receives ``None`` after the final failure,
    preserving the download-task partial-progress contract.
    """
    params = ctx.params or {}
    seconds = max(float(params.get("request_interval_seconds", 2.0)), 0.0)
    jitter = max(float(params.get("request_jitter_seconds", 0.8)), 0.0)
    retries = min(max(int(
        attempts_override
        if attempts_override is not None
        else params.get("request_retry_attempts", 3)
    ), 1), 6)
    max_backoff = max(float(params.get("request_max_backoff_seconds", 30.0)), seconds)

    for attempt in range(1, retries + 1):
        failed = False
        try:
            return func()
        except Exception as exc:
            failed = True
            ctx.logger.warning({
                "event": "risk_download_source_call_failed",
                "label": label,
                "attempt": attempt,
                "max_attempts": retries,
                "error": str(exc),
                "run_id": ctx.run_id,
            })
        finally:
            delay = seconds + (random.uniform(0.0, jitter) if jitter else 0.0)
            if failed:
                delay += min(seconds * (2 ** (attempt - 1)), max_backoff)
            if delay:
                time.sleep(delay)
    return None


def _proxy_candidates(params: Dict[str, Any]) -> list[str]:
    configured = params.get("vpn_proxy_urls")
    if configured is None:
        configured = os.environ.get("ARTEMIS_OPTIONAL_VPN_PROXIES", "")
    if isinstance(configured, str):
        raw = configured.split(",")
    elif isinstance(configured, (list, tuple, set)):
        raw = configured
    else:
        raw = []
    candidates: list[str] = []
    for value in raw:
        url = str(value).strip()
        parsed = urlparse(url)
        if (
            url
            and parsed.scheme in {"http", "https"}
            and parsed.hostname
            and url not in candidates
        ):
            candidates.append(url)
    return candidates


def _proxy_label(proxy_url: str) -> str:
    parsed = urlparse(proxy_url)
    return f"{parsed.hostname}:{parsed.port or 80}"


def _has_rows(value: Any) -> bool:
    return isinstance(value, pd.DataFrame) and not value.empty


def _has_http_payload(value: Any) -> bool:
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (dict, list, tuple)):
        return bool(value)
    return value is not None


def _request_http_payload(
    url: str,
    *,
    params: Dict[str, Any] | None,
    headers: Dict[str, str] | None,
    proxy_url: str | None,
    timeout_seconds: float,
    response_type: str,
    validator: Callable[[Any], bool] | None,
) -> Any:
    """Fetch one HTTP payload without mutating process proxy environment."""
    session = requests.Session()
    session.trust_env = False
    proxies = None
    if proxy_url:
        proxies = {"http": proxy_url, "https": proxy_url}
    response = session.get(
        url,
        params=params,
        headers=headers,
        proxies=proxies,
        timeout=timeout_seconds,
        allow_redirects=True,
    )
    response.raise_for_status()
    payload = response.json() if response_type == "json" else response.text
    if validator is not None and not validator(payload):
        raise ValueError("source response failed payload validation")
    if not _has_http_payload(payload):
        raise ValueError("source returned an empty payload")
    return payload


def optional_vpn_http_get(
    ctx: TaskContext,
    label: str,
    url: str,
    *,
    params: Dict[str, Any] | None = None,
    headers: Dict[str, str] | None = None,
    response_type: str = "text",
    validator: Callable[[Any], bool] | None = None,
) -> Any:
    """Try one HTTP source directly, then through per-request VPN proxies.

    Unlike the AKShare fallback, a raw HTTP request accepts an explicit proxy,
    so no subprocess or process-wide environment mutation is required.
    """
    task_params = ctx.params or {}
    proxy_timeout_seconds = min(max(float(
        task_params.get("vpn_call_timeout_seconds", 120),
    ), 5.0), 600.0)
    direct_timeout_seconds = min(max(float(
        task_params.get(
            "vpn_direct_timeout_seconds",
            min(proxy_timeout_seconds, 12.0),
        ),
    ), 3.0), proxy_timeout_seconds)

    def fetch(proxy_url: str | None = None) -> Any:
        return _request_http_payload(
            url,
            params=params,
            headers=headers,
            proxy_url=proxy_url,
            timeout_seconds=(
                proxy_timeout_seconds
                if proxy_url
                else direct_timeout_seconds
            ),
            response_type=response_type,
            validator=validator,
        )

    routes = ctx.stats.setdefault("network_routes", {})
    direct_attempts = min(max(int(
        task_params.get("vpn_direct_attempts", 1),
    ), 0), 3)
    if direct_attempts:
        result = rate_limited_call(
            ctx,
            label,
            fetch,
            attempts_override=direct_attempts,
        )
        if _has_http_payload(result):
            routes[label] = "direct"
            return result

    proxy_attempts = min(max(int(
        task_params.get("vpn_proxy_attempts", 1),
    ), 1), 3)
    for proxy_url in _proxy_candidates(task_params):
        result = rate_limited_call(
            ctx,
            label,
            lambda proxy_url=proxy_url: fetch(proxy_url),
            attempts_override=proxy_attempts,
        )
        if _has_http_payload(result):
            routes[label] = f"proxy:{_proxy_label(proxy_url)}"
            return result
        if ctx.logger:
            ctx.logger.warning({
                "event": "optional_vpn_http_call_failed",
                "label": label,
                "proxy": _proxy_label(proxy_url),
                "run_id": ctx.run_id,
            })

    routes[label] = "unavailable"
    ctx.stats["vpn_unavailable"] = True
    return None


YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
YAHOO_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 Chrome/124 Safari/537.36"
    ),
    "Accept": "application/json,text/plain,*/*",
}


def _valid_yahoo_chart(payload: Any) -> bool:
    if not isinstance(payload, dict):
        return False
    chart = payload.get("chart") or {}
    if chart.get("error"):
        return False
    result = chart.get("result") or []
    if not result or not result[0].get("timestamp"):
        return False
    indicators = result[0].get("indicators") or {}
    return bool(indicators.get("quote"))


def yahoo_chart_daily(
    ctx: TaskContext,
    label: str,
    symbol: str,
    start_date: str,
    end_date: str,
) -> pd.DataFrame | None:
    """Download Yahoo daily OHLCV and normalize it to Artemis source columns."""
    start = pd.Timestamp(start_date).normalize().tz_localize("UTC")
    end_exclusive = (
        pd.Timestamp(end_date).normalize() + pd.Timedelta(days=1)
    ).tz_localize("UTC")
    payload = optional_vpn_http_get(
        ctx,
        label,
        YAHOO_CHART_URL.format(symbol=symbol),
        params={
            "period1": int(start.timestamp()),
            "period2": int(end_exclusive.timestamp()),
            "interval": "1d",
            "events": "div,splits",
        },
        headers=YAHOO_HEADERS,
        response_type="json",
        validator=_valid_yahoo_chart,
    )
    if not isinstance(payload, dict):
        return None

    result = payload["chart"]["result"][0]
    timestamps = result.get("timestamp") or []
    quote = (result.get("indicators") or {}).get("quote", [{}])[0]
    count = len(timestamps)

    def values(name: str) -> list[Any]:
        raw = list(quote.get(name) or [])
        return (raw + [None] * count)[:count]

    utc_dates = pd.to_datetime(timestamps, unit="s", utc=True)
    timezone = (result.get("meta") or {}).get("exchangeTimezoneName")
    try:
        trade_dates = utc_dates.tz_convert(timezone) if timezone else utc_dates
    except (KeyError, TypeError, ValueError):
        trade_dates = utc_dates
    frame = pd.DataFrame({
        "日期": trade_dates.strftime("%Y-%m-%d"),
        "开盘": values("open"),
        "最高": values("high"),
        "最低": values("low"),
        "收盘": values("close"),
        "成交量": values("volume"),
    })
    close = pd.to_numeric(frame["收盘"], errors="coerce")
    preclose = close.shift(1)
    chart_previous_close = optional_number(
        (result.get("meta") or {}).get("chartPreviousClose")
    )
    if not preclose.empty and chart_previous_close is not None:
        preclose.iloc[0] = chart_previous_close
    frame["昨收"] = preclose
    frame["涨跌幅"] = (close / preclose - 1.0) * 100.0
    frame["成交额"] = None
    return frame


QUANTCODA_DEFAULT_BASE_URL = "https://quantcoda.com"
QUANTCODA_FX_COLUMNS = [
    "日期",
    "开盘",
    "最高",
    "最低",
    "收盘",
    "昨收",
    "涨跌幅",
    "成交量",
    "成交额",
]


def quantcoda_fx_daily(
    ctx: TaskContext,
    label: str,
    symbol: str,
    start_date: str,
    end_date: str,
    *,
    price_side: str = "bid",
    min_tick_qty: int = 0,
    base_url: str = QUANTCODA_DEFAULT_BASE_URL,
) -> pd.DataFrame | None:
    """Download one QuantCoda FX range and normalize it to bar columns.

    The provider exposes bid and ask candles independently. The selected side
    is persisted verbatim; this function never widens or fabricates extrema.
    Provider ``trade_date`` is retained as documented. ``tick_qty`` is used
    only to exclude configured low-activity micro-sessions; it is a quote
    count rather than traded volume and is deliberately not mapped to the
    canonical volume field.
    """
    token = os.environ.get("QUANTCODA_TOKEN", "").strip()
    routes = ctx.stats.setdefault("network_routes", {})
    if not token:
        routes[label] = "configuration-error"
        ctx.logger.warning({
            "event": "quantcoda_token_missing",
            "label": label,
            "run_id": ctx.run_id,
        })
        return None

    selected_side = str(price_side).strip().lower()
    if selected_side not in {"bid", "ask"}:
        routes[label] = "configuration-error"
        ctx.logger.warning({
            "event": "quantcoda_price_side_invalid",
            "label": label,
            "price_side": selected_side,
            "run_id": ctx.run_id,
        })
        return None
    minimum_tick_qty = max(int(min_tick_qty), 0)

    params = ctx.params or {}
    timeout_seconds = min(max(float(
        params.get("quantcoda_timeout_seconds", 30),
    ), 3.0), 120.0)
    attempts = min(max(int(
        params.get("quantcoda_retry_attempts", 3),
    ), 1), 3)
    preclose_lookback_days = min(max(int(
        params.get("quantcoda_preclose_lookback_days", 7),
    ), 1), 31)
    request_start = (
        pd.Timestamp(start_date).normalize()
        - pd.Timedelta(days=preclose_lookback_days)
    ).strftime("%Y%m%d")
    request_end = pd.Timestamp(end_date).normalize().strftime("%Y%m%d")

    def fetch() -> pd.DataFrame:
        from quantcoda.client import QuantCoda

        client = QuantCoda(
            token=token,
            base_url=base_url,
            timeout=timeout_seconds,
        )
        source = client.fx_daily(
            symbol=symbol,
            start_date=request_start,
            end_date=request_end,
        )
        if not isinstance(source, pd.DataFrame):
            raise TypeError("QuantCoda fx_daily did not return a DataFrame")
        if source.empty:
            return pd.DataFrame(columns=QUANTCODA_FX_COLUMNS)

        price_columns = {
            "open": f"{selected_side}_open",
            "high": f"{selected_side}_high",
            "low": f"{selected_side}_low",
            "close": f"{selected_side}_close",
        }
        required = {"symbol", "trade_date", "tick_qty", *price_columns.values()}
        missing = sorted(required - set(source.columns))
        if missing:
            raise ValueError(
                f"QuantCoda fx_daily missing required columns: {missing}"
            )
        unexpected_symbols = source.loc[
            source["symbol"].astype(str).str.upper() != symbol.upper(),
            "symbol",
        ]
        if not unexpected_symbols.empty:
            raise ValueError("QuantCoda fx_daily returned an unexpected symbol")
        tick_qty = pd.to_numeric(source["tick_qty"], errors="coerce")
        if tick_qty.isna().any():
            raise ValueError("QuantCoda fx_daily returned an invalid tick_qty")
        active_session = tick_qty >= minimum_tick_qty
        dropped = int((~active_session).sum())
        if dropped:
            ctx.stats["quantcoda_low_activity_rows_dropped"] = dropped
            ctx.logger.info({
                "event": "quantcoda_low_activity_rows_dropped",
                "label": label,
                "minimum_tick_qty": minimum_tick_qty,
                "dropped_rows": dropped,
                "run_id": ctx.run_id,
            })
        source = source.loc[active_session].copy()
        if source.empty:
            return pd.DataFrame(columns=QUANTCODA_FX_COLUMNS)

        trade_dates = pd.to_datetime(
            source["trade_date"].astype(str),
            format="%Y%m%d",
            errors="coerce",
        )
        if trade_dates.isna().any():
            raise ValueError("QuantCoda fx_daily returned an invalid trade_date")
        normalized = pd.DataFrame({
            "日期": trade_dates,
            "开盘": pd.to_numeric(source[price_columns["open"]], errors="coerce"),
            "最高": pd.to_numeric(source[price_columns["high"]], errors="coerce"),
            "最低": pd.to_numeric(source[price_columns["low"]], errors="coerce"),
            "收盘": pd.to_numeric(source[price_columns["close"]], errors="coerce"),
        }).sort_values("日期").reset_index(drop=True)
        normalized["日期"] = normalized["日期"].dt.strftime("%Y-%m-%d")
        close = normalized["收盘"]
        preclose = close.shift(1)
        normalized["昨收"] = preclose
        normalized["涨跌幅"] = (close / preclose - 1.0) * 100.0
        normalized["成交量"] = None
        normalized["成交额"] = None
        return normalized[QUANTCODA_FX_COLUMNS]

    frame = rate_limited_call(
        ctx,
        label,
        fetch,
        attempts_override=attempts,
    )
    if not isinstance(frame, pd.DataFrame):
        routes[label] = "unavailable"
        return None
    routes[label] = "direct"
    ctx.stats.setdefault("source_row_counts", {})[label] = len(frame)
    return frame


def _akshare_proxy_worker(
    conn,
    function_name: str,
    kwargs: Dict[str, Any],
    proxy_url: str,
) -> None:
    try:
        for name in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"):
            os.environ[name] = proxy_url
        import akshare as ak

        function = getattr(ak, function_name)
        conn.send(("ok", function(**kwargs)))
    except BaseException as exc:
        conn.send(("error", f"{type(exc).__name__}: {exc}"))
    finally:
        conn.close()


def _call_akshare_in_subprocess(
    function_name: str,
    kwargs: Dict[str, Any],
    proxy_url: str,
    timeout_seconds: float,
) -> tuple[Any, str | None]:
    """Run one AKShare call with process-local proxy environment.

    ``requests`` honours proxy environment variables but AKShare APIs do not
    consistently accept a per-call proxy argument. A spawned process keeps the
    optional route isolated from the Uvicorn process and all direct-only tasks.
    """
    mp = multiprocessing.get_context("spawn")
    parent_conn, child_conn = mp.Pipe(duplex=False)
    process = mp.Process(
        target=_akshare_proxy_worker,
        args=(child_conn, function_name, kwargs, proxy_url),
        daemon=True,
    )
    process.start()
    child_conn.close()
    try:
        if not parent_conn.poll(timeout_seconds):
            process.terminate()
            process.join(timeout=5)
            return None, f"proxy source call timed out after {timeout_seconds:g}s"
        status, payload = parent_conn.recv()
        process.join(timeout=5)
        if status == "ok":
            return payload, None
        return None, str(payload)
    except (EOFError, OSError) as exc:
        return None, f"proxy worker failed: {exc}"
    finally:
        parent_conn.close()
        if process.is_alive():
            process.terminate()
            process.join(timeout=5)


def optional_vpn_akshare_call(
    ctx: TaskContext,
    label: str,
    function_name: str,
    kwargs: Dict[str, Any] | None = None,
    *,
    direct_func: Callable[[], Any] | None = None,
) -> Any:
    """Prefer direct access, then try optional process-scoped VPN proxies.

    The actual source call is the availability probe. No Google-only health
    check can produce a false positive for a blocked data endpoint. When every
    route is unavailable the caller receives ``None`` and may mark the task as
    ``SKIPPED`` rather than persisting an empty result.
    """
    params = ctx.params or {}
    call_kwargs = dict(kwargs or {})
    direct = direct_func
    if direct is None:
        import akshare as ak

        direct = lambda: getattr(ak, function_name)(**call_kwargs)

    result = rate_limited_call(
        ctx,
        label,
        direct,
        attempts_override=int(params.get("vpn_direct_attempts", 1)),
    )
    routes = ctx.stats.setdefault("network_routes", {})
    if _has_rows(result):
        routes[label] = "direct"
        return result

    timeout_seconds = min(max(float(
        params.get("vpn_call_timeout_seconds", 120),
    ), 5.0), 600.0)
    for proxy_url in _proxy_candidates(params):
        result, error = _call_akshare_in_subprocess(
            function_name,
            call_kwargs,
            proxy_url,
            timeout_seconds,
        )
        if _has_rows(result):
            routes[label] = f"proxy:{_proxy_label(proxy_url)}"
            return result
        if ctx.logger:
            ctx.logger.warning({
                "event": "optional_vpn_source_call_failed",
                "label": label,
                "proxy": _proxy_label(proxy_url),
                "error": error or "source returned no rows",
                "run_id": ctx.run_id,
            })

    routes[label] = "unavailable"
    ctx.stats["vpn_unavailable"] = True
    return None


def skip_if_optional_vpn_unavailable(
    ctx: TaskContext,
    reason: str,
    *,
    phase: str,
) -> bool:
    if not ctx.stats.get("vpn_unavailable"):
        return False
    ctx.skip(reason, phase=phase)
    return True
