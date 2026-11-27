"""The console's pages (M3 step 1: the shell, Stores read-only, error pages; the component
gallery for tests)."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse, Response

from .web import STORE_COOKIE, error_response, render, shell

router = APIRouter(include_in_schema=False)


@router.get("/")
async def home(request: Request) -> Response:
    """The last store used, else the Stores page."""
    store = request.cookies.get(STORE_COOKIE)
    if store:
        return RedirectResponse(f"/stores/{store}", status_code=303)
    return RedirectResponse("/stores", status_code=303)


@router.get("/stores")
async def stores(request: Request) -> Response:
    context = await shell(request, None)
    rows = []
    if not context["shell_problem"]:
        rows = await request.app.state.rag.store_summaries()
    return render(request, "stores.html", {"rows": rows, "current_area": "stores"}, shell_context=context)


@router.get("/stores/{store}")
async def store_home(request: Request, store: str) -> Response:
    """A store's first page (Overview arrives in M4). Until a store page exists, this remembers
    the store and returns to the Stores page."""
    context = await shell(request, store)
    if context["shell_problem"]:
        return await error_response(request, 503, "database")
    if context["current_store"] != store:
        return await error_response(request, 404, "store_not_found")
    first = next((a for a in request.app.state.console.areas if a.store_scoped), None)
    target = f"/stores/{store}{first.path}" if first else "/stores"
    response = RedirectResponse(target, status_code=303)
    response.set_cookie(STORE_COOKIE, store, httponly=True, samesite="lax", path="/", max_age=365 * 86400)
    return response


@router.get("/_components")
async def components(request: Request) -> Response:
    """Every shared component in its states, for the browser tests (off unless enabled)."""
    if not request.app.state.console.gallery:
        return await error_response(request, 404, "not_found")
    context = await shell(request, None)
    return render(request, "components.html", {"current_area": None}, shell_context=context)
