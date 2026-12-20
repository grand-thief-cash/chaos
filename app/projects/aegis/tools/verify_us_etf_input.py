"""Offline preflight for one licensed ETF CSV. Never writes data or calls providers."""
import argparse
import csv
from datetime import date, datetime, time, timezone
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path

from aegis.application.us_research import ETF_POOL
from aegis.domain.macro_release import utc_time
from aegis.domain.us_cash_calendar import NY, close_hour, is_cash_session, previous_cash_session

COLUMNS = ("session", "symbol", "currency", "price_type", "close", "split_factor",
           "cash_per_new_share", "source", "version", "obtained_at", "license_id")


def amount(text):
    if not text or len(text) > 30 or any(c not in "0123456789." for c in text):
        raise ValueError("invalid decimal")
    try:
        return Decimal(text)
    except InvalidOperation as exc:
        raise ValueError("invalid decimal") from exc


def check_csv(file, *, source, license_id, as_of):
    """Review a single vintage. Cash and split factors must be explicitly supplied."""
    cutoff = utc_time(as_of)
    reader = csv.DictReader(file, strict=True)
    if reader.fieldnames != list(COLUMNS):
        raise ValueError("unexpected columns")
    if not source.strip() or not license_id.strip():
        raise ValueError("approve source and licence before use")
    prices = {}
    version = None
    for raw in reader:
        try:
            if None in raw or any(x is None for x in raw.values()):
                raise ValueError("wrong field count")
            row = {key: value.strip() for key, value in raw.items()}
            if row["source"] != source or row["license_id"] != license_id:
                raise ValueError("source or licence mismatch")
            if not row["version"] or version not in (None, row["version"]):
                raise ValueError("missing or mixed file versions")
            version = row["version"]
            day = date.fromisoformat(row["session"])
            symbol = row["symbol"]
            if symbol not in ETF_POOL or row["currency"] != "USD":
                raise ValueError("not a supported USD ETF")
            if not is_cash_session(day):
                raise ValueError("not a trading day")
            observed = utc_time(row["obtained_at"])
            if not datetime.combine(day, time(close_hour(day)), NY) <= observed <= cutoff:
                raise ValueError("outside visibility window")
            if row["price_type"] != "RAW_CLOSE":
                raise ValueError("only unadjusted market close is accepted")
            close = amount(row["close"])
            split = amount(row["split_factor"]) if row["split_factor"] else None
            cash = amount(row["cash_per_new_share"]) if row["cash_per_new_share"] else None
            if close <= 0 or (split is not None and split <= 0):
                raise ValueError("invalid price or split")
            key = symbol, day
            point = close, split, cash, observed
            if prices.setdefault(key, point) != point:
                raise ValueError("conflicting duplicate")
        except ValueError as exc:
            raise ValueError(f"line {reader.line_num}: {exc}") from exc
    if not prices:
        raise ValueError("empty input")
    checks = []
    for (symbol, day), (close, split, cash, _) in sorted(prices.items()):
        prior = prices.get((symbol, previous_cash_session(day)))
        factor = None
        if split is None or cash is None:
            status = "UNKNOWN_ACTION"
        elif not prior:
            status = "NO_PREVIOUS_CLOSE"
        else:
            status = "COMPARABLE"
            factor = str(split * (close + cash) / prior[0])
        checks.append(dict(symbol=symbol, session=day.isoformat(), status=status, factor=factor))
    return dict(mode="DRY_RUN", version=version, checks=checks, rows=len(checks),
                comparable=sum(r["status"] == "COMPARABLE" for r in checks))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    parser.add_argument("--source", required=True)
    parser.add_argument("--license-id", required=True)
    args = parser.parse_args()
    try:
        with args.csv.open(encoding="utf-8-sig", newline="") as file:
            result = check_csv(file, source=args.source, license_id=args.license_id,
                               as_of=datetime.now(timezone.utc))
    except (OSError, ValueError, csv.Error) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
