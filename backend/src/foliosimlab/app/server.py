"""FastAPI application factory."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse, Response
from starlette.types import Scope

from foliosimlab import __version__
from foliosimlab.api.alternatives import router as alternatives_router
from foliosimlab.api.backups import router as backups_router
from foliosimlab.api.comparison import router as comparison_router
from foliosimlab.api.data import router as data_router
from foliosimlab.api.explain import router as explain_router
from foliosimlab.api.fred import router as fred_router
from foliosimlab.api.instruments import router as instruments_router
from foliosimlab.api.knowledge import router as knowledge_router
from foliosimlab.api.llm import router as llm_router
from foliosimlab.api.notifications import router as notifications_router
from foliosimlab.api.onboarding import router as onboarding_router
from foliosimlab.api.performance import router as performance_router
from foliosimlab.api.portfolios import Jobs
from foliosimlab.api.portfolios import router as portfolios_router
from foliosimlab.api.research import router as research_router
from foliosimlab.api.scheduler import router as scheduler_router
from foliosimlab.api.settings import router as settings_router
from foliosimlab.api.updatecheck import router as update_router
from foliosimlab.app.backup import migrate_with_backup
from foliosimlab.app.db import make_engine
from foliosimlab.app.dividend_expectations import reverse_all
from foliosimlab.app.ledger_service import LedgerService
from foliosimlab.app.paths import bundled_static_dir, resolve_data_dir
from foliosimlab.app.scheduler import Scheduler
from foliosimlab.app.shadows import rebuild_once
from foliosimlab.app.updater import Updater, confirm_started
from foliosimlab.data.listings import Lookup
from foliosimlab.data.store import MarketStore
from foliosimlab.data.update import UpdateProgress, default_providers
from foliosimlab.sim.engine import Simulator

ENV_STATIC_DIR = "FOLIOSIMLAB_STATIC_DIR"


# First path segments that belong to the backend: unknown paths below them stay 404.
BACKEND_PREFIXES = ("api", "mcp")


class SpaStaticFiles(StaticFiles):
    """The built UI; a GET/HEAD for a client-side route (no such file) gets ``index.html``."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        try:
            return await super().get_response(path, scope)
        except HTTPException as exc:
            # ``path`` is OS-normalised (backslashes on Windows), hence ``Path.parts``.
            if exc.status_code != 404 or Path(path).parts[:1] in [(p,) for p in BACKEND_PREFIXES]:
                raise
            return await super().get_response("index.html", scope)


class Health(BaseModel):
    version: str
    data_dir: str


async def _invalid_request(request: Request, exc: Exception) -> Response:
    """FastAPI's 422, also for a bare ``NaN`` or ``Infinity`` in the body (#317).

    The default answer repeats the input, which is not valid JSON then and ends in a 500.
    """
    assert isinstance(exc, RequestValidationError)
    try:
        return await request_validation_exception_handler(request, exc)
    except ValueError:
        errors = [{k: e[k] for k in ("type", "loc", "msg")} for e in exc.errors()]
        return JSONResponse({"detail": errors}, status_code=422)


def create_app(
    data_dir: Path | None = None, static_dir: Path | None = None, *, mcp_http: bool = False
) -> FastAPI:
    data_dir = resolve_data_dir() if data_dir is None else data_dir
    if static_dir is None:
        env_dir = os.environ.get(ENV_STATIC_DIR)
        static_dir = Path(env_dir) if env_dir else bundled_static_dir()
    engine = make_engine(data_dir)
    migrate_with_backup(engine, data_dir)
    # Estimated dividends a real depot booked before #401 become expected ones.
    reverse_all(Simulator(LedgerService(engine), MarketStore(data_dir), engine))
    rebuild_once(engine)  # alternatives that may hold values of another run (#432)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # Only runs under a real server (or ``with TestClient``), never for plain test clients.
        app.state.scheduler.start()
        confirm_started(data_dir, __version__)  # an update only counts once the server is up
        try:
            if mcp_http:
                async with app.state.mcp.session_manager.run():
                    yield
            else:
                yield
        finally:
            await app.state.scheduler.stop()
            engine.dispose()  # folds the WAL into the database

    app = FastAPI(title="FolioSimLab", version=__version__, lifespan=lifespan)
    app.add_exception_handler(RequestValidationError, _invalid_request)
    app.state.engine = engine
    app.state.data_dir = data_dir
    app.state.jobs = Jobs()
    app.state.update_progress = UpdateProgress()
    app.state.provider_factory = lambda: default_providers(engine)  # tests swap these
    app.state.instrument_lookup = Lookup()  # tests swap in offline lookups
    app.state.scheduler = Scheduler(
        engine, data_dir, lambda: app.state.provider_factory(), app.state.update_progress
    )
    app.state.updater = Updater(engine, data_dir)  # tests swap transports and target
    app.state.scheduler.auto_update = lambda: app.state.updater.auto_if_due()
    app.include_router(data_router)
    app.include_router(instruments_router)
    app.include_router(scheduler_router)
    app.include_router(notifications_router)
    app.include_router(fred_router)
    app.include_router(portfolios_router)
    app.include_router(alternatives_router)
    app.include_router(performance_router)
    app.include_router(settings_router)
    app.include_router(onboarding_router)
    app.include_router(llm_router)
    app.include_router(update_router)
    app.include_router(backups_router)
    app.include_router(research_router)
    app.include_router(comparison_router)
    app.include_router(knowledge_router)
    app.include_router(explain_router)

    @app.get("/api/health")
    def health() -> Health:
        return Health(version=__version__, data_dir=str(data_dir))

    if mcp_http:
        from foliosimlab.mcp.server import make_mcp

        app.state.mcp = make_mcp(app)
        app.mount("/mcp", app.state.mcp.streamable_http_app())

    # Mounted last so /api routes win.
    if static_dir is not None and static_dir.is_dir():
        app.mount("/", SpaStaticFiles(directory=static_dir, html=True), name="static")
    return app
