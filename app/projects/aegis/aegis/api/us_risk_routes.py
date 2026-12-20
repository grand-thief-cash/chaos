import asyncio
from contextlib import asynccontextmanager, suppress
from datetime import date, datetime, timezone
from typing import Literal
from fastapi import HTTPException, Query, Request, Response
import httpx
from aegis.application.us_risk_series import series as load_series
from aegis.application.us_risk_service import USRiskService
from aegis.application.us_daily_worker import USDailyWorker
from aegis.application.us_event_worker import USFactEventWorker

LEGACY_NOTICE_KINDS = {'DAILY_CLOSE', 'INTRADAY', 'CPI_PREPARE', 'CPI_RELEASE', 'CPI_UPDATE'}


def notice_payload(result, macro_events, policy_events=False):
    # Existing browser tabs cannot interpret payroll count units or macro
    # direction. New clients opt in; the immutable journal retains every fact.
    return {**result, 'notices': [row for row in result.get('notices', [])
                                 if ((row.get('kind') or 'DAILY_CLOSE') in LEGACY_NOTICE_KINDS
                                     or (macro_events and row.get('kind') in {'MACRO_CHANGE','ECON_PREPARE','ECON_RELEASE','ECON_UPDATE'})
                                     or (policy_events and row.get('kind') in {'POLICY_RELEASE','POLICY_UPDATE'}))]}


def install_us_risk_routes(app, config):
    app.state.us_risk_service = USRiskService(config.macro_phoenixa_url)
    worker = USDailyWorker(config.macro_phoenixa_url, interval=config.us_daily_interval_seconds)
    app.state.us_daily_worker = worker
    events = USFactEventWorker(config.macro_phoenixa_url, interval=config.us_events_interval_seconds)
    app.state.us_event_worker = events
    previous_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(application):
        async with previous_lifespan(application):
            task = asyncio.create_task(worker.run()) if config.us_daily_enabled else None
            event_task = asyncio.create_task(events.run()) if config.us_events_enabled else None
            try:
                yield
            finally:
                for running in (task,event_task):
                    if running:
                        running.cancel()
                        with suppress(asyncio.CancelledError):
                            await running
    app.router.lifespan_context = lifespan

    from aegis.application.us_operator import operator
    app.add_api_route('/api/v1/research/us/operator', operator, methods=['POST'])

    @app.get('/api/v1/research/us/credit-example')
    def us_credit_example(response: Response):
        from aegis.domain.us_credit_lab import example
        response.headers['Cache-Control'] = 'no-store'
        return example()

    @app.get('/api/v1/research/us/annual')
    def us_annual(response: Response, year: int | None = None):
        from aegis.application.us_annual import annual
        response.headers['Cache-Control'] = 'no-store'
        try:
            return annual(datetime.now(timezone.utc),year)
        except ValueError as exc:
            raise HTTPException(422, "Unavailable archive year") from exc

    @app.get('/api/v1/research/us/evaluations')
    def us_evaluations(response: Response):
        from aegis.application.us_journal import journal
        response.headers['Cache-Control'] = 'no-store'
        return journal(datetime.now(timezone.utc))

    @app.get('/api/v1/research/us/trial')
    def us_trial(response: Response):
        from datetime import timezone
        from aegis.application.us_trial import trial
        response.headers['Cache-Control'] = 'no-store'
        return trial(datetime.now(timezone.utc))

    @app.get('/api/v1/research/us/snapshot')
    def us_snapshot(response: Response, session: date, edition: Literal["preliminary", "archive", "revision"],
                    fingerprint: str | None = None):
        from aegis.application.us_trial import home
        from aegis.application.us_reading import reading, snapshot
        response.headers['Cache-Control'] = 'no-store'
        base = home()
        if base is None:
            raise HTTPException(404, "Trial disabled")
        try:
            from aegis.application.us_brief import with_brief
            entry = snapshot(base / "reports" / session.isoformat(), edition, fingerprint)
            return dict(with_brief(base, entry), research=reading(base, entry))
        except FileNotFoundError as exc:
            raise HTTPException(404, "Snapshot missing") from exc
        except (ValueError, KeyError, TypeError, OSError) as exc:
            raise HTTPException(503, "Snapshot unavailable") from exc

    @app.get('/api/v1/research/us/opportunities')
    async def us_opportunities(response: Response, session: date | None = None,
                               case: Literal["duplicate", "limit", "conflict", "restored"] | None = None):
        from aegis.domain.us_opportunity import scenario
        from aegis.application.us_price_report import price_report
        response.headers["Cache-Control"] = "no-store"
        if case:
            return dict(mode="SIMULATED", targets=scenario(case))
        try:
            report = await price_report(app.state.us_risk_service, session)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return dict(mode=report["mode"], cutoff=report["cutoff"], targets=report["opportunities"])

    @app.get('/api/v1/research/us/cycle-example')
    def us_cycle_example(case: Literal["rebound", "failure", "divergence"]):
        from aegis.application.us_examples import example
        return example(case)

    @app.get('/api/v1/research/us/benchmark')
    async def us_benchmark(response: Response):
        from aegis.application.us_benchmark import benchmark
        response.headers['Cache-Control'] = 'no-store'
        try:
            return await benchmark(app.state.us_risk_service)
        except (ValueError, RuntimeError) as error:
            raise HTTPException(503, str(error)) from error

    @app.post('/api/v1/research/us/etf-preview')
    async def preview(request: Request, response: Response):
        from aegis.application.us_structure import analyze
        import json
        response.headers['Cache-Control'] = 'no-store'
        if request.headers.get('content-type', '').split(';')[0] != 'application/json':
            raise HTTPException(415, 'Expected JSON')
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > 3_000_000:
                raise HTTPException(413, 'Preview too large')
            body.extend(chunk)
        try:
            args = json.loads(body)
            if not isinstance(args, dict) or args.get('approved') is not True:
                raise ValueError('Confirm processing rights first')
            if not all(isinstance(args.get(k), str) for k in ('csv', 'source', 'license_id')):
                raise ValueError('Expected csv, source and license_id')
            return await asyncio.to_thread(analyze, args['csv'], args['source'], args['license_id'])
        except (RecursionError, UnicodeError) as error:
            raise HTTPException(422, 'Invalid input') from error
        except ValueError as error:
            raise HTTPException(422, str(error)) from error

    @app.get('/api/v1/research/us/etf-inventory')
    async def us_etf_inventory(response: Response):
        from aegis.application.us_etf_inventory import inventory
        response.headers['Cache-Control'] = 'no-store'
        try:
            return await inventory(app.state.us_risk_service)
        except RuntimeError as error:
            raise HTTPException(503, str(error)) from error

    @app.get('/api/v1/research/us/report')
    async def us_report(response: Response, session: date | None = None,
                        edition: Literal["preliminary", "archive", "latest"] = "latest",
                        as_of: datetime | None = None):
        from aegis.application.us_price_report import price_report
        response.headers['Cache-Control'] = 'no-store'
        try:
            return await price_report(app.state.us_risk_service, session, edition, as_of)
        except (ValueError, OverflowError) as error:
            raise HTTPException(422, str(error)) from error

    @app.get('/api/v1/research/us/capabilities')
    async def us_capabilities(response: Response, days: int = Query(20, ge=1, le=20),
                              as_of: datetime | None = None):
        from aegis.application.us_research import capabilities
        response.headers['Cache-Control'] = 'no-store'
        try:
            return await capabilities(app.state.us_risk_service, as_of, days)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error

    @app.get('/api/v1/risk/us/overview')
    async def us_overview(as_of: datetime | None = None, macro_events: bool = False, policy_events: bool = False,
                          macro_context: bool = False):
        try:
            result = await app.state.us_risk_service.overview(as_of, include_macro_context=macro_context)
            result['daily_worker'] = {'enabled': config.us_daily_enabled,
                                      'last_success': worker.last_success,
                                      'errors': dict(worker.errors)}
            result['event_worker'] = {'enabled': config.us_events_enabled, 'last_success': events.last_success, 'errors': dict(events.errors)}
            return notice_payload(result, macro_events, policy_events)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error



    @app.get('/api/v1/risk/us/pressure-history')
    async def pressure_history(response: Response, days: int = Query(30, ge=7, le=120), as_of: datetime | None = None):
        from aegis.application.pressure_history import history
        response.headers['Cache-Control']='no-store'
        try:return await history(app.state.us_risk_service,days,as_of)
        except ValueError as error:raise HTTPException(422,str(error)) from error

    @app.get('/api/v1/risk/us/signal')
    async def us_signal(response: Response, as_of: datetime | None = None):
        response.headers['Cache-Control']='no-store'
        try:return await app.state.us_risk_service.signal(as_of)
        except ValueError as error:raise HTTPException(422,str(error)) from error

    @app.get('/api/v1/risk/us/notices')
    async def us_notices(response: Response, as_of: datetime | None = None, macro_events: bool = False, policy_events: bool = False, risk_signal: bool = False):
        response.headers['Cache-Control'] = 'no-store'
        try:
            return notice_payload(await app.state.us_risk_service.notice_feed(as_of, include_signal=risk_signal), macro_events, policy_events)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error

    @app.get('/api/v1/risk/us/series')
    async def us_series(metric: str, frequency: str = Query('daily', pattern='^(daily|quote)$'),
                        days: int = Query(90, ge=1, le=3660), as_of: datetime | None = None):
        try:
            return await load_series(app.state.us_risk_service, metric, frequency, days, as_of)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        except (httpx.HTTPError, RuntimeError) as error:
            raise HTTPException(503, '趋势数据暂未读取成功') from error
