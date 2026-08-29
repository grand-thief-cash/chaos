from __future__ import annotations

from io import StringIO
from typing import Any, Dict, List

import pandas as pd

from artemis.consts import DeptServices
from artemis.core import TaskContext
from artemis.engines.task_engine.download.risk_download_utils import (
    optional_vpn_http_get,
    skip_if_optional_vpn_unavailable,
)
from artemis.engines.task_engine.worker_unit import WorkerUnit


NASDAQ_DIRECTORY_SPECS = {
    "nasdaq": {
        "url": "https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqlisted.txt",
        "symbol_field": "Symbol",
        "exchange": "NASDAQ",
    },
    "other": {
        "url": "https://www.nasdaqtrader.com/dynamic/SymDir/otherlisted.txt",
        "symbol_field": "ACT Symbol",
        "exchange_field": "Exchange",
    },
}

OTHER_EXCHANGE_NAMES = {
    "A": "AMEX",
    "N": "NYSE",
    "P": "NYSEARCA",
    "Z": "BATS",
    "V": "IEX",
}


class StockUSList(WorkerUnit):
    """Refresh US identities from Nasdaq Trader's official symbol directories."""

    def execute(self, ctx: TaskContext):
        result: Dict[str, str | None] = {}
        for name, spec in NASDAQ_DIRECTORY_SPECS.items():
            result[name] = optional_vpn_http_get(
                ctx,
                f"nasdaq_symbol_directory:{name}",
                str(spec["url"]),
                headers={"User-Agent": "ArtemisRiskData/1.0"},
            )
        failed = [name for name, value in result.items() if not value]
        ctx.stats["requested_directory_count"] = len(result)
        ctx.stats["failed_directory_count"] = len(failed)
        if len(failed) == len(result):
            reason = (
                "US security directories unavailable; optional VPN routes "
                "exhausted"
            )
            if not skip_if_optional_vpn_unavailable(
                ctx,
                reason,
                phase="execute",
            ):
                ctx.fail(
                    "US security directories returned no data",
                    phase="execute",
                )
        return result

    @staticmethod
    def _directory_rows(name: str, text: str) -> List[Dict[str, Any]]:
        spec = NASDAQ_DIRECTORY_SPECS[name]
        frame = pd.read_csv(StringIO(text), sep="|", dtype=str)
        rows: List[Dict[str, Any]] = []
        for record in frame.to_dict("records"):
            if str(record.get("Test Issue") or "N").strip().upper() == "Y":
                continue
            symbol = str(record.get(spec["symbol_field"]) or "").strip().upper()
            security_name = str(record.get("Security Name") or "").strip()
            if not symbol or not security_name or symbol.startswith("FILE CREATION TIME"):
                continue
            exchange = str(spec.get("exchange") or "")
            if not exchange:
                exchange = OTHER_EXCHANGE_NAMES.get(
                    str(record.get(spec["exchange_field"]) or "").strip().upper(),
                    "",
                )
            if not exchange:
                continue
            rows.append({
                "symbol": symbol,
                "name": security_name[:128],
                "full_name": security_name[:256],
                "exchange": exchange,
                "asset_type": "stock",
                "market": "us",
                "status": "active",
            })
        return rows

    def post_process(
        self,
        ctx: TaskContext,
        result: Any,
    ) -> List[Dict[str, Any]]:
        if not isinstance(result, dict):
            return []
        rows: List[Dict[str, Any]] = []
        for name, text in result.items():
            if name not in NASDAQ_DIRECTORY_SPECS or not isinstance(text, str):
                continue
            rows.extend(self._directory_rows(name, text))
        return list({
            (row["exchange"], row["symbol"]): row
            for row in rows
        }.values())

    @staticmethod
    def _changed_rows(
        downloaded: List[Dict[str, Any]],
        existing: Dict[tuple[str, str], Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        changed: List[Dict[str, Any]] = []
        for row in downloaded:
            current = existing.get((row["exchange"], row["symbol"]))
            if current is None or any(
                str(current.get(field, "")) != str(row[field])
                for field in ("name", "full_name", "status")
            ):
                changed.append(row)
        return changed

    def sink(self, ctx: TaskContext, rows: List[Dict[str, Any]]) -> None:
        phoenix = ctx.dept_http[DeptServices.PHOENIXA]
        registry = phoenix.get_securities(
            asset_type="stock",
            market="us",
            limit=20000,
        )
        existing = {
            (row["exchange"], row["symbol"]): row
            for row in registry.values()
        }
        changed = self._changed_rows(rows, existing)
        ctx.stats["downloaded_identity_count"] = len(rows)
        ctx.stats["changed_identity_count"] = len(changed)
        if changed and not phoenix.upsert_securities(
            changed,
            run_id=ctx.run_id,
        ):
            ctx.fail(
                "failed to incrementally update US security registry",
                phase="sink",
            )
