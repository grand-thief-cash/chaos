"""Offline preflight for one licensed ETF CSV. Never writes data or calls providers."""
import argparse
import csv
from datetime import datetime, timezone
import json
from pathlib import Path

from aegis.domain.us_etf_input import COLUMNS, check_csv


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
