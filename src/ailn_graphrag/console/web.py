"""Rendering, the shell's context, flash messages, the CSRF cookie and the security headers.

- Every page is rendered through :func:`render`, which adds the shell: the stores for the switcher,
  the current store, the areas that exist, the running count, versions, the CSRF token and any
  flash message.
- The CSRF token is a double-submit cookie (``ailn_csrf``, LDR-0043): the page carries the same
  value in a meta tag and htmx sends it as ``X-CSRF-Token``; ``LocalOnly`` compares the two.
- A flash message survives one redirect in a signed cookie and is shown once.
- Console responses carry a Content-Security-Policy: same-origin scripts, plus the pre-paint
  theme snippet by hash.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from ailn_graphrag import __version__
from ailn_graphrag.server.security import CSRF_COOKIE, new_csrf_token
from ailn_graphrag.telemetry import get_logger

logger = get_logger(__name__)

HERE = Path(__file__).parent
STATIC = HERE / "static"
FLASH_COOKIE = "ailn_flash"
STORE_COOKIE = "ailn_store"
THEME_KEY = "ailn-theme"
# Applies the saved theme before the first paint (no flash of the wrong theme). Its hash is in the CSP.
THEME_SNIPPET = (
    f'try{{var t=localStorage.getItem("{THEME_KEY}");'
    'if(t==="light"||t==="dark")document.documentElement.dataset.theme=t}catch(e){}'
)


@dataclass(frozen=True)
class Area:
    """A sidebar entry. ``path`` is relative to the store for store areas."""

    key: str
    label: str
    icon: str
    path: str
    store_scoped: bool = True


# The areas in sidebar order; a page appears here once it exists (M3 plan: no dead links).
AREAS: list[Area] = [
    Area("overview", "Overview", "overview", "/overview"),
    Area("documents", "Documents", "documents", "/documents"),
    Area("ingest", "Ingest", "ingest", "/ingest"),
    Area("runs", "Runs", "runs", "/runs"),
    Area("graph", "Graph", "graph", "/graph"),
    Area("query", "Query", "query", "/query"),
    Area("stores", "Stores", "stores", "/stores", store_scoped=False),
    Area("settings", "Settings", "settings", "/settings", store_scoped=False),
]


@dataclass
class Console:
    templates: Jinja2Templates
    secret: bytes
    assets: dict[str, str]
    csp: str
    gallery: bool = False
    areas: list[Area] = field(default_factory=lambda: list(AREAS))

    def asset(self, name: str) -> str:
        return f"/static/{name}?v={self.assets.get(name, __version__)}"


def install(app: FastAPI, *, gallery: bool = False) -> None:
    """Mount the console on ``app``: static files, pages, and HTML errors outside ``/api``."""
    templates = Jinja2Templates(directory=HERE / "templates")
    templates.env.filters.update(
        number=_number, ago=_ago, when=_when, duration=_duration, ago_iso=_ago_iso, when_iso=_when_iso
    )
    templates.env.globals.update(version=__version__)
    snippet_hash = base64.b64encode(hashlib.sha256(THEME_SNIPPET.encode()).digest()).decode()
    csp = (
        "default-src 'self'; "
        f"script-src 'self' 'sha256-{snippet_hash}'; "
        "style-src 'self'; style-src-attr 'unsafe-inline'; "
        "img-src 'self' data:; connect-src 'self'; font-src 'self'; "
        "worker-src 'self' blob:; "  # the graph layout's worker (ForceAtlas2) runs from a blob of the bundle
        "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    )
    app.state.console = Console(
        templates=templates, secret=secrets.token_bytes(32), assets=_hashes(STATIC), csp=csp, gallery=gallery
    )
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.middleware("http")
    async def console_headers(request: Request, call_next: Any) -> Response:
        response = await call_next(request)
        if not request.url.path.startswith(("/api/", "/static/")):
            response.headers.setdefault("Content-Security-Policy", app.state.console.csp)
            response.headers.setdefault("X-Content-Type-Options", "nosniff")
            response.headers.setdefault("Referrer-Policy", "same-origin")
        return response

    from . import (
        documents,
        entities,
        graph,
        graph_edit,
        ingest,
        overview,
        pages,
        query,
        repair,
        runs,
        settings_page,
        stores,
    )

    app.include_router(stores.router)  # before pages: /stores/new and /stores/import beat /stores/{store}
    app.include_router(ingest.router)
    app.include_router(repair.router)  # before documents: /documents/repair beats /documents/{doc_id}
    app.include_router(documents.router)
    app.include_router(overview.router)
    app.include_router(settings_page.router)
    app.include_router(entities.router)  # before graph: /graph/resolve, /graph/merges, ... are pages
    app.include_router(graph.router)
    app.include_router(graph_edit.router)
    app.include_router(query.router)
    app.include_router(runs.router)
    app.include_router(pages.router)


def _hashes(root: Path) -> dict[str, str]:
    """A short content hash per static file, for cache-busting URLs."""
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()[:10]
        for p in root.rglob("*")
        if p.is_file()
    }


# ---- Rendering -------------------------------------------------------------------------------


async def shell(request: Request, store: str | None) -> dict[str, Any]:
    """What every page's shell shows. A database that doesn't answer leaves the lists empty and
    says so, so the error page itself still renders."""
    console: Console = request.app.state.console
    rag = request.app.state.rag
    stores: list[Any] = []
    running: dict[str, int] = {}
    problem = None
    try:
        stores = await rag.stores()
        running = await rag.running_count()
    except Exception as exc:  # noqa: BLE001 - the page says the database is unreachable
        logger.warning("console: shell data unavailable (%s)", type(exc).__name__)
        problem = "database"
    names = {s.name for s in stores}
    if store is None:
        cookie = request.cookies.get(STORE_COOKIE)
        store = cookie if cookie in names else None
    current = store if store in names else None
    return {
        "request": request,
        "console": console,
        "stores": stores,
        "current_store": current,
        "areas": console.areas,
        "running": sum(running.values()),
        "running_here": running.get(current or "", 0),
        "csrf": csrf_token(request),
        "theme_key": THEME_KEY,
        "theme_snippet": THEME_SNIPPET,
        "shell_problem": problem,
        "lightrag_version": _lightrag_version(),
    }


def render(
    request: Request,
    template: str,
    context: dict[str, Any] | None = None,
    *,
    store: str | None = None,
    status: int = 200,
    shell_context: dict[str, Any] | None = None,
) -> HTMLResponse:
    console: Console = request.app.state.console
    page = {**(shell_context or {}), **(context or {})}
    flash = read_flash(request)
    if flash:
        page.setdefault("flash", flash)
    response = console.templates.TemplateResponse(request, template, page, status_code=status)
    finish(request, response, store=page.get("current_store"))
    if flash:
        response.delete_cookie(FLASH_COOKIE, path="/")
    return response


def finish(request: Request, response: Response, *, store: str | None = None) -> None:
    """Set the CSRF cookie when missing and remember the store last used."""
    if not request.cookies.get(CSRF_COOKIE):
        response.set_cookie(CSRF_COOKIE, csrf_token(request), httponly=True, samesite="strict", path="/", secure=False)
    if store and request.cookies.get(STORE_COOKIE) != store:
        response.set_cookie(STORE_COOKIE, store, httponly=True, samesite="lax", path="/", max_age=365 * 86400)


def csrf_token(request: Request) -> str:
    token = request.cookies.get(CSRF_COOKIE) or getattr(request.state, "csrf", None)
    if not token:
        token = new_csrf_token()
        request.state.csrf = token
    return token


# ---- Flash messages ----------------------------------------------------------------------------


def flash(request: Request, response: Response, tone: str, heading: str, message: str = "") -> None:
    """Show a notification on the next page (after a redirect)."""
    console: Console = request.app.state.console
    raw = base64.urlsafe_b64encode(json.dumps([tone, heading, message]).encode()).decode()
    sig = hmac.new(console.secret, raw.encode(), hashlib.sha256).hexdigest()[:32]
    response.set_cookie(FLASH_COOKIE, f"{raw}.{sig}", httponly=True, samesite="lax", path="/", max_age=120)


def read_flash(request: Request) -> dict[str, str] | None:
    value = request.cookies.get(FLASH_COOKIE)
    if not value or "." not in value:
        return None
    raw, sig = value.rsplit(".", 1)
    console: Console = request.app.state.console
    if not hmac.compare_digest(sig, hmac.new(console.secret, raw.encode(), hashlib.sha256).hexdigest()[:32]):
        return None
    try:
        tone, heading, message = json.loads(base64.urlsafe_b64decode(raw))
    except (ValueError, TypeError):
        return None
    return {"tone": tone, "heading": heading, "message": message}


# ---- Errors as pages (outside /api) ----------------------------------------------------------

# What a page says for each error code: a heading and what to do next (DLS Notification: "we", no
# apology, the problem then the solution, a full stop).
ERROR_COPY: dict[str, tuple[str, str]] = {
    "not_found": ("This page doesn't exist.", "Check the address, or go back to your stores."),
    "store_not_found": ("We couldn't find that store.", "It may have been deleted. Choose another store."),
    "document_not_found": ("We couldn't find that document.", "It may have been deleted or replaced."),
    "store_busy": ("This store is busy with a run.", "Wait for it to finish, or cancel it on the Runs page."),
    "csrf_required": ("Your session expired.", "Reload the page and try again."),
    "database": (
        "We couldn't reach the database.",
        "Start it with docker compose up -d, then reload the page.",
    ),
    "gateway_unavailable": ("We couldn't reach the model gateway.", "Try again in a minute."),
    "gateway_rate_limited": ("The model gateway is busy.", "Try again in a moment."),
    "internal_error": ("We couldn't load this page.", "Reload it, or check the server's log."),
}

DATABASE_ERRORS = ("ConnectionRefusedError", "PostgresConnectionError", "InterfaceError", "ConnectionDoesNotExistError")


async def error_response(request: Request, status: int, code: str, message: str | None = None) -> Response:
    """An error for a console request: a notification fragment for htmx, else a page in the shell."""
    heading, advice = ERROR_COPY.get(code, (message or "Something went wrong.", ""))
    tone = "caution" if status in (409, 503) else "critical"
    console: Console = request.app.state.console
    if request.headers.get("hx-request"):
        response = console.templates.TemplateResponse(
            request,
            "_notice.html",
            {"tone": tone, "heading": heading, "message": advice},
            status_code=status,
        )
        response.headers["HX-Retarget"] = "#notices"
        response.headers["HX-Reswap"] = "innerHTML"
        return response
    context = await shell(request, None)
    return render(
        request,
        "error.html",
        {"status": status, "heading": heading, "advice": advice, "code": code},
        status=status,
        shell_context=context,
    )


# ---- Filters -----------------------------------------------------------------------------------


def _number(value: Any) -> str:
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return "—"


def _ago(value: datetime | None) -> str:
    if value is None:
        return "Never"
    seconds = int((datetime.now(UTC) - value).total_seconds())
    if seconds < 60:
        return "Just now"
    for size, unit in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if seconds >= size:
            n = seconds // size
            return f"{n} {unit}{'' if n == 1 else 's'} ago"
    return "Just now"


def _duration(seconds: float | None) -> str:
    """4 min 12 s; under a second says so."""
    s = int(seconds or 0)
    if s < 1:
        return "Under a second"
    hours, rest = divmod(s, 3600)
    minutes, secs = divmod(rest, 60)
    parts = [f"{hours} h"] if hours else []
    if minutes or hours:
        parts.append(f"{minutes} min")
    if not hours:
        parts.append(f"{secs} s")
    return " ".join(parts)


def _parse(value: Any) -> datetime | None:
    """LightRAG's timestamps are ISO strings (sometimes without a zone: UTC)."""
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    try:
        parsed = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _ago_iso(value: Any) -> str:
    parsed = _parse(value)
    return _ago(parsed) if parsed else "—"


def _when_iso(value: Any) -> str:
    parsed = _parse(value)
    return _when(parsed) if parsed else "—"


def _when(value: datetime | None) -> str:
    return value.astimezone(UTC).strftime("%-d %b %Y, %H:%M UTC") if value else ""


def _lightrag_version() -> str:
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version("lightrag-hku")
    except PackageNotFoundError:
        return "?"
