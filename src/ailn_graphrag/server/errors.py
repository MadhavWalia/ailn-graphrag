"""Errors as ``{"error": {"code", "message", "hint"}}`` with a fitting status (P6 conventions).

AILN's exceptions map to stable codes. Validation errors list the fields at fault but never echo
what was sent (a request body can be a document or a question). Anything unexpected is a 500 with
its type only, logged by type only.
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from ailn_graphrag.telemetry import get_logger

logger = get_logger(__name__)


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, hint: str | None = None, headers: dict | None = None):
        super().__init__(message)
        self.status, self.code, self.message, self.hint, self.headers = status, code, message, hint, headers


def body(code: str, message: str, hint: str | None = None) -> dict[str, Any]:
    return {"error": {"code": code, "message": message, "hint": hint}}


def _mapping() -> list[tuple[type[BaseException], int, str, str | None]]:
    """(exception, status, code, hint), most specific first."""
    from ailn_graphrag.documents import DocumentNotFoundError
    from ailn_graphrag.engine import StoreBusyError, StoreExistsError, StoreMismatchError, StoreNotFoundError
    from ailn_graphrag.engine.lightrag_api import PipelineResetError
    from ailn_graphrag.entity import AliasError, GlossaryError
    from ailn_graphrag.entity.legend import LegendError
    from ailn_graphrag.entity.resolution import DecisionError, ResolutionBusyError
    from ailn_graphrag.graph import EntityNotFoundError, GraphEditError, MergeUndoError, RelationNotFoundError
    from ailn_graphrag.ingest import RedactionFailedError
    from ailn_graphrag.lightrag_import import ImportRefusedError, NotALightRagStoreError
    from ailn_graphrag.llm import ModelBlockedError, ModelError, ModelRateLimitedError
    from ailn_graphrag.query import QueryRejectedError

    return [
        (StoreNotFoundError, 404, "store_not_found", "create it with POST /api/v1/stores"),
        (DocumentNotFoundError, 404, "document_not_found", None),
        (EntityNotFoundError, 404, "entity_not_found", None),
        (RelationNotFoundError, 404, "relation_not_found", None),
        (StoreExistsError, 409, "store_exists", None),
        (StoreBusyError, 409, "store_busy", "wait for the running ingest, or cancel it"),
        (StoreMismatchError, 409, "embedding_mismatch", None),
        (ImportRefusedError, 409, "import_refused", None),
        (NotALightRagStoreError, 422, "not_a_lightrag_store", None),
        (GraphEditError, 422, "graph_edit_refused", None),
        (AliasError, 422, "alias_refused", None),
        (MergeUndoError, 422, "undo_refused", None),
        (ResolutionBusyError, 409, "resolution_running", "wait for the running search, or cancel it"),
        (DecisionError, 422, "decision_refused", None),
        (LegendError, 422, "legend_refused", None),
        (PipelineResetError, 503, "reset_unavailable", "the fence is unchanged; try again shortly"),
        (GlossaryError, 422, "glossary_invalid", "CSV rows are canonical,alias[,type]"),
        (QueryRejectedError, 422, "query_rejected", None),
        (RedactionFailedError, 422, "redaction_failed", None),
        (ModelBlockedError, 422, "gateway_blocked", "the gateway refused this content"),
        (ModelRateLimitedError, 503, "gateway_rate_limited", "try again shortly"),
        (ModelError, 503, "gateway_unavailable", "check `ailn-graphrag gateway-check`"),
        (LookupError, 404, "not_found", None),
        (ValueError, 422, "invalid", None),
    ]


def _console(request: Request) -> bool:
    """A console request (anything outside ``/api``) gets its errors as pages (C06)."""
    return not request.url.path.startswith("/api/") and hasattr(request.app.state, "console")


async def _page(request: Request, status: int, code: str, message: str) -> Any:
    from ailn_graphrag.console.web import error_response

    return await error_response(request, status, code, message)


def install(app: FastAPI) -> None:
    mapping = _mapping()

    @app.exception_handler(ApiError)
    async def api_error(request: Request, exc: ApiError) -> Any:
        if _console(request):
            return await _page(request, exc.status, exc.code, exc.message)
        return JSONResponse(body(exc.code, exc.message, exc.hint), exc.status, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def invalid(_: Request, exc: RequestValidationError) -> JSONResponse:
        fields = sorted({".".join(str(p) for p in e.get("loc", ()) if p != "body") or "body" for e in exc.errors()})
        problems = "; ".join(
            f"{'.'.join(str(p) for p in e.get('loc', ())[1:]) or 'body'}: {e.get('msg')}" for e in exc.errors()
        )
        return JSONResponse(body("invalid_request", problems, f"fields: {', '.join(fields)}"), 422)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException) -> Any:
        code = {404: "not_found", 405: "method_not_allowed", 413: "too_large"}.get(exc.status_code, "http_error")
        if _console(request):
            return await _page(request, exc.status_code, code, str(exc.detail))
        return JSONResponse(body(code, str(exc.detail)), exc.status_code, headers=getattr(exc, "headers", None))

    async def mapped(request: Request, exc: Exception) -> Any:
        for kind, status, code, hint in mapping:
            if isinstance(exc, kind):
                if _console(request):
                    return await _page(request, status, code, str(exc))
                headers = None
                retry = getattr(exc, "retry_after_sec", None)
                if status == 503 and retry:
                    headers = {"Retry-After": str(max(1, int(retry)))}
                return JSONResponse(body(code, str(exc), hint), status, headers=headers)
        return await unexpected(request, exc)

    # One handler per mapped class: Starlette handles these like any HTTP error. A handler on
    # ``Exception`` itself is Starlette's last resort, which sends the response and then re-raises
    # (a logged traceback, whose message may carry content), so it is kept for the unexpected only.
    for kind, *_ in mapping:
        app.add_exception_handler(kind, mapped)

    @app.exception_handler(Exception)
    async def unexpected(request: Request, exc: Exception) -> Any:
        logger.error("server: unexpected %s", type(exc).__name__)
        if _console(request):
            from ailn_graphrag.console.web import DATABASE_ERRORS

            database = type(exc).__name__ in DATABASE_ERRORS or isinstance(exc, ConnectionError)
            return await _page(request, 503 if database else 500, "database" if database else "internal_error", "")
        return JSONResponse(body("internal_error", f"unexpected {type(exc).__name__}"), 500)
