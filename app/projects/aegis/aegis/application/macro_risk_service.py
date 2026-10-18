from __future__ import annotations
import asyncio, logging
from datetime import datetime, timedelta, timezone
import httpx
from aegis.domain.macro_risk import evaluate, chart_series

log = logging.getLogger(__name__)


class MacroRiskService:
    def __init__(self, url, interval=60):
        self.url = url.rstrip("/")
        self.interval = interval
        self.last_error = None
        self.last_success = None

    async def request(self, method, path, body=None):
        async with httpx.AsyncClient(base_url=self.url, timeout=20) as c:
            r = await c.request(method, path, json=body)
            r.raise_for_status()
            d = r.json()
            return d.get("data", d)

    async def rows(self):
        return await self.request(
            "GET",
            "/api/v2/macro-risk/observations?start_date="
            + (datetime.now(timezone.utc) - timedelta(days=550)).date().isoformat(),
        )

    async def tick(self):
        rows = await self.rows()
        if not rows:
            raise RuntimeError("macro observations not initialized")
        result = evaluate(rows)
        await self.request(
            "POST",
            "/api/v2/macro-risk/snapshots",
            dict(
                snapshot_id=result["snapshot_id"],
                evaluated_at=result["evaluated_at"],
                ruleset_version=result["ruleset_version"],
                payload=result,
            ),
        )
        self.last_success = datetime.now(timezone.utc).isoformat()
        self.last_error = None

    async def run(self):
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                self.last_error = type(e).__name__
                log.warning("macro evaluation failed: %s", self.last_error)
            await asyncio.sleep(self.interval)

    async def overview(self):
        snap, rows, alerts = await asyncio.gather(
            self.request("GET", "/api/v2/macro-risk/snapshots/latest"),
            self.rows(),
            self.request("GET", "/api/v2/macro-risk/alerts?limit=50"),
        )
        result = snap["payload"] if snap else evaluate(rows)
        return {
            **result,
            "series": chart_series(rows),
            "alerts": alerts,
            "worker": {
                "last_success": self.last_success,
                "last_error": self.last_error,
            },
        }
