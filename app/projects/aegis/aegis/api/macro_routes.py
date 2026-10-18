import asyncio
from contextlib import suppress, asynccontextmanager
from fastapi import HTTPException
from aegis.application.macro_risk_service import MacroRiskService


def install_macro_routes(app, config):
    service = MacroRiskService(config.macro_phoenixa_url, config.macro_interval_seconds)
    app.state.macro_service = service
    original_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(application):
        async with original_lifespan(application):
            task = asyncio.create_task(service.run()) if config.macro_enabled else None
            try:
                yield
            finally:
                if task:
                    task.cancel()
                    with suppress(asyncio.CancelledError):
                        await task

    app.router.lifespan_context = lifespan

    @app.get("/api/v1/risk/macro/overview")
    async def overview():
        try:
            return await service.overview()
        except Exception as exc:
            raise HTTPException(503, "宏观数据暂未读取成功") from exc
