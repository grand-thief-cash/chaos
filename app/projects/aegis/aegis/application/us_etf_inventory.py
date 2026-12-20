"""Current raw bar inventory only. PhoenixA nf bars have no point-in-time revision clock."""
import asyncio
from datetime import date, datetime, timezone
from math import isfinite

import httpx

from aegis.application.us_research import ETF_POOL, session_window


async def inventory(service):
    days = session_window(datetime.now(timezone.utc), 234)
    valid = set(days)
    gate = asyncio.Semaphore(3)
    async with httpx.AsyncClient(base_url=service.url, transport=service.transport,
                                 timeout=8, trust_env=False) as client:
        async def read(path, **params):
            async with gate:
                response = await client.get("/api/v2/"+path, params=params)
            response.raise_for_status()
            rows = response.json()["data"]
            if not isinstance(rows, list):
                raise ValueError("invalid data")
            return rows

        try:
            registry = await read("securities", symbols=",".join(ETF_POOL), asset_type="stock",
                                  market="us", status="active", limit=100)
        except (httpx.HTTPError, TypeError, KeyError, ValueError) as exc:
            raise RuntimeError("US registry unavailable") from exc

        async def coverage(symbol):
            identity = dict(symbol=symbol)
            try:
                matches = [r for r in registry if r["symbol"] == symbol and r["market"] == "us"
                           and r["asset_type"] == "stock" and r["status"] == "active"]
                if len(matches) != 1:
                    return dict(identity, status="AMBIGUOUS" if matches else "UNREGISTERED")
                sid = matches[0]["security_id"]
                identity.update(security_id=sid, exchange=matches[0]["exchange"])
                rows = await read("bars/stock/us", period="daily", adjust="nf", security_id=sid,
                                  start_date=days[-1].isoformat(), end_date=days[0].isoformat())
                prices = {}
                for row in rows:
                    day = date.fromisoformat(row["trade_date"])
                    price = row["close"]
                    if (row["security_id"] != sid or row["symbol"] != symbol or day not in valid
                            or day in prices or not isfinite(price) or price <= 0):
                        raise ValueError("invalid bar")
                    prices[day] = price
                last = max(prices, default=None)
                contiguous = next((i for i, d in enumerate(days) if d not in prices), len(days))
                return dict(identity, status="RAW_ONLY" if prices else "EMPTY", count=len(prices),
                            contiguous=contiguous, last=last.isoformat() if last else None,
                            close=prices.get(last))
            except httpx.HTTPStatusError as exc:
                return dict(identity, status="RATE_LIMITED" if exc.response.status_code == 429 else "UNAVAILABLE")
            except httpx.HTTPError:
                return dict(identity, status="UNAVAILABLE")
            except (TypeError, ValueError, KeyError, OverflowError):
                return dict(identity, status="INVALID")

        return dict(session=days[0].isoformat(), window=len(days), adjustment="nf",
                    total_return=False, rows=await asyncio.gather(*(coverage(s) for s in ETF_POOL)))
