"""The localhost server (M2, P6): FastAPI over the Python API.

One process owns the stores (LD-05): the app opens one ``GraphRAG`` in its lifespan, marks runs a
stopped process left ``running`` as failed, and closes everything (background ingests included) on
shutdown. Routes live under ``/api/v1``; OpenAPI at ``/api/docs``; the console (C06) everywhere else.
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request

from ailn_graphrag import __version__
from ailn_graphrag.config import Settings
from ailn_graphrag.telemetry import get_logger, record_stage, set_attributes, span

from . import errors
from .security import LocalOnly

logger = get_logger(__name__)
API = "/api/v1"


def create_app(
    settings: Settings,
    *,
    graphrag: Any = None,
    recover: bool = True,
    extra_hosts: tuple[str, ...] = (),
    console_gallery: bool = False,
) -> FastAPI:
    """The app. ``graphrag`` (tests: one with fake model clients) is opened and closed with the
    app; by default one is built from ``settings`` with the gateway clients."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        from ailn_graphrag.api import GraphRAG

        rag = graphrag or GraphRAG(settings)
        await rag.open()
        if recover:
            recovered = await rag.recover_interrupted()
            if recovered:
                logger.warning("server: %d runs left running by a stopped process are now failed", recovered)
        app.state.rag = rag
        app.state.started = time.time()
        app.state.cleanups = set()
        try:
            yield
        finally:
            await rag.close()
            import asyncio

            await asyncio.gather(*app.state.cleanups, return_exceptions=True)

    app = FastAPI(
        title="AILN GraphRAG",
        version=__version__,
        description="LightRAG knowledge graphs on Postgres, localhost only (no login).",
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        redoc_url=None,
        lifespan=lifespan,
    )
    app.state.settings = settings
    errors.install(app)

    @app.middleware("http")
    async def request_span(request: Request, call_next: Any) -> Any:
        """One span per request: the route's template (never the path's values), method, status."""
        started = time.monotonic()
        with span("http.request", method=request.method) as current:
            response = await call_next(request)
            template = _template(request)
            set_attributes(current, route=template, http_status=response.status_code)
        record_stage("http", time.monotonic() - started, f"{response.status_code // 100}xx")
        return response

    from .routes import documents, entities, graph, health, ingest, query, stores

    app.include_router(health.router, prefix=API)
    app.include_router(stores.router, prefix=API)
    app.include_router(ingest.router, prefix=API)
    app.include_router(documents.router, prefix=API)
    app.include_router(graph.router, prefix=API)
    app.include_router(entities.router, prefix=API)
    app.include_router(query.router, prefix=API)
    from ailn_graphrag import console

    console.install(app, gallery=console_gallery)
    # The guard wraps everything, the error handlers included.
    app.add_middleware(LocalOnly, port=settings.port, extra_hosts=extra_hosts)
    return app


def _template(request: Request) -> str:
    """The matched route's template. FastAPI 0.141 keeps an included router nested, so the route's
    path is relative to its prefix; every AILN router mounts under ``API``."""
    route = request.scope.get("route")
    path = getattr(route, "path", None)
    if path is None:
        return "unmatched"
    if request.url.path.startswith(API + "/") and not path.startswith(API):
        return API + path
    return path
