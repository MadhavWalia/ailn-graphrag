"""Settings (M4 step 7, C06 "Settings"): the effective configuration (each value, where it came
from, secrets masked), versions, the doctor's checks, and a gateway check that says what it costs
before it runs. Global, not per store."""

from __future__ import annotations

import os
from importlib.metadata import PackageNotFoundError, version
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import Response

from ailn_graphrag import __version__

from .web import render, shell

router = APIRouter(include_in_schema=False)

SOURCES = {"default": "Default", "ailn.toml": "ailn.toml", "environment": "Environment"}


def _version(dist: str) -> str:
    try:
        return version(dist)
    except PackageNotFoundError:
        return "Not installed"


async def _database(request: Request) -> dict[str, str]:
    pool = request.app.state.rag._registry().pool
    try:
        pg = str(await pool.fetchval("SHOW server_version")).split()[0]  # "16.4 (Debian …)" → "16.4"
        vector = await pool.fetchval("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
    except Exception:  # noqa: BLE001 - the page says it couldn't ask
        return {"postgres": "Not reachable", "pgvector": "—"}
    return {"postgres": str(pg), "pgvector": str(vector or "Not installed")}


@router.get("/settings")
async def settings_page(request: Request) -> Response:
    context = await shell(request, None)
    settings = request.app.state.settings
    rows = [{"name": n, "value": v, "source": SOURCES.get(s, s)} for n, v, s in settings.display()]
    versions = {
        "AILN GraphRAG": __version__,
        "LightRAG": _version("lightrag-hku"),
        "safechain": _version("safechain"),
        **{
            k.replace("postgres", "Postgres").replace("pgvector", "pgvector"): v
            for k, v in (await _database(request)).items()
        },
    }
    return render(
        request,
        "settings.html",
        {
            "current_area": "settings",
            "rows": rows,
            "versions": versions,
            "telemetry": settings.telemetry,
            "otlp": settings.otlp_endpoint,
        },
        shell_context=context,
    )


def _checks(request: Request, title: str, checks: list[Any], note: str = "") -> Response:
    return request.app.state.console.templates.TemplateResponse(
        request, "_settings_checks.html", {"title": title, "checks": checks, "note": note}
    )


@router.post("/settings/doctor")
async def doctor(request: Request) -> Response:
    """The doctor's checks (offline: Python, packages, the config file, the database)."""
    from ailn_graphrag.doctor import run_doctor

    return _checks(request, "Doctor", await run_doctor(request.app.state.settings))


@router.post("/settings/gateway-check")
async def gateway_check(request: Request) -> Response:
    """A few real model calls with made-up text (no store content), as ``ailn-graphrag gateway-check``."""
    from ailn_graphrag.config import library_environment
    from ailn_graphrag.llm import smoke

    settings = request.app.state.settings
    if missing := smoke.prerequisites(settings.config_path):
        return _checks(request, "Gateway check", missing, "Nothing was sent: fix these first.")
    os.environ.update(library_environment(settings))
    checks = [
        *await smoke.run_checks(settings.llm, echo=lambda *_: None),
        await smoke.run_embedding_check(settings.embedding),
    ]
    return _checks(request, "Gateway check", checks)
