from __future__ import annotations

from datetime import date

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from aegis import __version__
from aegis.application import DomesticMarketRiskService
from aegis.clients import PhoenixAReadClient, PhoenixAUpstreamError
from aegis.config import AppConfig
from aegis.models import DomesticMarketAssessment, SnapshotType


def create_app(
    config: AppConfig,
    service: DomesticMarketRiskService | None = None,
) -> FastAPI:
    app = FastAPI(
        title="Chaos Aegis Risk Intelligence",
        version=__version__,
        description="Explainable, non-trading risk assessments for Chaos.",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["GET"],
        allow_headers=["*"],
    )
    if service is None:
        endpoint = config.input_phoenixa
        client = PhoenixAReadClient(
            endpoint.base_url,
            timeout_seconds=endpoint.timeout_seconds,
            verify_ssl=endpoint.verify_ssl,
        )
        service = DomesticMarketRiskService(client, config.domestic_market)
    app.state.risk_service = service
    app.state.config = config

    @app.exception_handler(PhoenixAUpstreamError)
    async def upstream_error_handler(
        _: Request,
        exc: PhoenixAUpstreamError,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=503,
            content={
                "error_code": "RISK_INPUT_UNAVAILABLE",
                "detail": str(exc),
            },
        )

    @app.get("/health")
    async def health() -> dict[str, str | bool]:
        return {
            "status": "ok",
            "service": "aegis",
            "version": __version__,
            "environment": config.env,
            "input_access_mode": "READ_ONLY_GET",
            "supports_post_close": True,
        }

    @app.get(
        "/api/v1/risk/domestic-market/assessments/latest",
        response_model=DomesticMarketAssessment,
    )
    async def latest_domestic_market_assessment(
        snapshot_type: SnapshotType = Query(default=SnapshotType.POST_CLOSE),
        as_of_date: date | None = Query(default=None),
    ) -> DomesticMarketAssessment:
        try:
            return await app.state.risk_service.latest_assessment(
                snapshot_type=snapshot_type,
                as_of_date=as_of_date,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    return app
