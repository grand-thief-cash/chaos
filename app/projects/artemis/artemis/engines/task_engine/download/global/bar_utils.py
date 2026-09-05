from __future__ import annotations

from collections import defaultdict
import math
from typing import Any, Dict, Iterable, List

import pandas as pd

from artemis.consts import DeptServices
from artemis.engines.task_engine.download.risk_download_utils import (
    date_string,
    incremental_start_date,
)


def configured_specs(params: Dict[str, Any], key: str) -> List[Dict[str, Any]]:
    value = params.get(key)
    if not isinstance(value, (list, tuple)):
        return []
    result: List[Dict[str, Any]] = []
    for item in value:
        if isinstance(item, str):
            spec = {"symbol": item.strip().upper()}
        elif isinstance(item, dict):
            spec = dict(item)
            spec["symbol"] = str(spec.get("symbol", "")).strip().upper()
        else:
            continue
        if spec["symbol"]:
            result.append(spec)
    return list({
        (str(spec.get("asset_type", "")), spec["symbol"]): spec
        for spec in result
    }.values())


def resolve_bar_specs(
    ctx,
    specs: Iterable[Dict[str, Any]],
    *,
    default_asset_type: str,
    market: str = "global",
) -> List[Dict[str, Any]]:
    """Resolve configured whitelist entries and their per-security bar cursors."""
    phoenix = ctx.dept_http[DeptServices.PHOENIXA]
    grouped: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for raw in specs:
        spec = dict(raw)
        spec["asset_type"] = str(
            spec.get("asset_type") or default_asset_type,
        ).strip()
        grouped[spec["asset_type"]].append(spec)

    resolved: List[Dict[str, Any]] = []
    missing: List[str] = []
    backfill_start = date_string(
        (ctx.params or {}).get("backfill_start_date")
    )
    for asset_type, asset_specs in grouped.items():
        symbols = [spec["symbol"] for spec in asset_specs]
        registry = phoenix.get_securities(
            symbols=symbols,
            asset_type=asset_type,
            market=market,
            limit=max(100, len(symbols) * 2),
        )
        by_symbol: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for row in registry.values():
            by_symbol[str(row["symbol"]).upper()].append(row)
        available = []
        ambiguous: List[str] = []
        for spec in asset_specs:
            symbol = str(spec["symbol"]).upper()
            candidates = by_symbol.get(symbol, [])
            exchange = str(spec.get("exchange") or "").strip().upper()
            if exchange:
                candidates = [
                    row
                    for row in candidates
                    if str(row.get("exchange") or "").strip().upper() == exchange
                ]
            if len(candidates) > 1:
                exchanges = sorted(
                    str(row.get("exchange") or "") for row in candidates
                )
                ambiguous.append(
                    f"{asset_type}:{symbol} exchanges={exchanges}; configure exchange"
                )
                available.append((spec, None))
            else:
                available.append((spec, candidates[0] if candidates else None))
        if ambiguous:
            ctx.fail(
                "ambiguous identities in security_registry: " + "; ".join(ambiguous),
                phase="load_dynamic_parameters",
            )
            return []
        security_ids = [
            int(row["security_id"])
            for _, row in available
            if row is not None
        ]
        last_updates = phoenix.get_bars_last_update(
            asset_type=asset_type,
            market=market,
            period="daily",
            adjust="nf",
            security_ids=security_ids,
        ) if security_ids else {}
        for spec, security in available:
            if security is None:
                missing.append(f"{asset_type}:{spec['symbol']}")
                continue
            item = {
                **spec,
                "security_id": int(security["security_id"]),
                "name": security["name"],
                "exchange": security["exchange"],
            }
            item["effective_start_date"] = backfill_start or incremental_start_date(
                (ctx.params or {}).get("start_date"),
                last_updates.get(item["security_id"]),
                "2015-01-01",
            )
            resolved.append(item)
    if missing:
        ctx.fail(
            "identities missing from security_registry; "
            f"run the registry task first: {missing}",
            phase="load_dynamic_parameters",
        )
        return []

    end_date = date_string(
        (ctx.params or {}).get("end_date") or pd.Timestamp.now(),
    )
    return [
        spec for spec in resolved
        if spec["effective_start_date"] <= end_date
    ]


def _valid_ohlc(row: Dict[str, Any]) -> bool:
    try:
        open_value = float(row["open"])
        high_value = float(row["high"])
        low_value = float(row["low"])
        close_value = float(row["close"])
    except (KeyError, TypeError, ValueError):
        return False
    if not all(math.isfinite(value) for value in (
        open_value, high_value, low_value, close_value,
    )):
        return False
    return high_value >= max(open_value, close_value, low_value) and low_value <= min(
        open_value, close_value, high_value,
    )


def sink_bars_by_asset_type(
    ctx,
    rows: List[Dict[str, Any]],
    *,
    market: str = "global",
) -> None:
    by_asset_type: Dict[
        str,
        Dict[tuple[int, str], Dict[str, Any]],
    ] = defaultdict(dict)
    duplicate_count = 0
    invalid_ohlc: List[Dict[str, Any]] = []
    for row in rows:
        asset_type = row["asset_type"]
        if not _valid_ohlc(row):
            invalid_ohlc.append({
                "asset_type": asset_type,
                "security_id": row.get("security_id"),
                "trade_date": row.get("trade_date"),
            })
            continue
        bar = {
            key: value
            for key, value in row.items()
            if key != "asset_type"
        }
        identity = (int(bar["security_id"]), str(bar["trade_date"]))
        if identity in by_asset_type[asset_type]:
            duplicate_count += 1
        by_asset_type[asset_type][identity] = bar
    if invalid_ohlc:
        ctx.stats["rejected_invalid_ohlc_count"] = len(invalid_ohlc)
        if ctx.logger:
            ctx.logger.warning({
                "event": "invalid_global_bars_rejected",
                "count": len(invalid_ohlc),
                "samples": invalid_ohlc[:20],
                "sample_truncated": len(invalid_ohlc) > 20,
                "run_id": ctx.run_id,
            })
    if duplicate_count:
        ctx.stats["deduplicated_bar_count"] = duplicate_count
        if ctx.logger:
            ctx.logger.warning({
                "event": "duplicate_global_bars_deduplicated",
                "duplicate_count": duplicate_count,
                "run_id": ctx.run_id,
            })
    phoenix = ctx.dept_http[DeptServices.PHOENIXA]
    for asset_type, unique_bars in by_asset_type.items():
        bars = [unique_bars[key] for key in sorted(unique_bars)]
        if not phoenix.upsert_bars(
            asset_type=asset_type,
            market=market,
            period="daily",
            adjust="nf",
            bars=bars,
            run_id=ctx.run_id,
        ):
            ctx.fail(
                f"failed to sink {asset_type}/{market} bars",
                phase="sink",
            )
            return
