"""Ingest and runs (C01, C02; M2 step 3).

Everything that ingests answers **202** with the run's id and links; the work goes on in the
background. ``GET /runs/{id}`` is the report, ``GET /runs/{id}/events`` the live view (Server-Sent
Events: ``status`` whenever it changes, ``done`` at the end, a comment every 15 s to keep the
connection open). Uploads are streamed to disk, ingested from there, and removed when the run ends.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import uuid
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, File, Form, Query, Request, UploadFile, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ailn_graphrag.engine import lightrag_api

from ..errors import ApiError

router = APIRouter(tags=["ingest"])
EVENT_POLL_SEC = 1.0
KEEPALIVE_SEC = 15.0
CHUNK = 1 << 20

Redact = Literal["never", "always", "on-block"]
Chunking = Literal["F", "R", "P"]


class TextIn(BaseModel):
    source_id: str = Field(min_length=1, description="names the source for good (a path, URL or id)")
    text: str = Field(min_length=1)
    title: str = ""
    url: str | None = None


class TextsIn(BaseModel):
    texts: list[TextIn] = Field(min_length=1)
    redact: Redact | None = None
    chunking: Chunking | None = None


class LoaderIn(BaseModel):
    loader: str = Field(description="files, text, or an installed ailn_graphrag.loaders plugin")
    options: dict[str, Any] = Field(default_factory=dict)
    redact: Redact | None = None
    chunking: Chunking | None = None
    prune: str | None = Field(None, description="a source-id prefix: delete what this run no longer holds")


class PathsIn(BaseModel):
    paths: list[str] = Field(min_length=1, description="files and folders on this machine")
    recursive: bool = True
    prune: bool = Field(False, description="delete what the one folder given no longer holds")
    redact: Redact | None = None
    chunking: Chunking | None = None


class ImportIn(BaseModel):
    folder: str = Field(description="a LightRAG working directory on this machine")
    re_embed: bool = False


class RetryIn(BaseModel):
    doc_ids: list[str] | None = Field(None, description="for a redacted retry: the documents")
    redacted: bool = False


def _accepted(run_id: str) -> dict[str, Any]:
    return {"run_id": run_id, "run": f"/api/v1/runs/{run_id}", "events": f"/api/v1/runs/{run_id}/events"}


async def _store(request: Request, name: str) -> Any:
    return await request.app.state.rag.store(name)


# --- ingest -----------------------------------------------------------------------------------------


@router.post("/stores/{store}/documents/upload", status_code=status.HTTP_202_ACCEPTED)
async def upload(
    request: Request,
    store: str,
    files: Annotated[list[UploadFile], File(description="the files; each is named by its file name")],
    redact: Annotated[Redact | None, Form()] = None,
) -> dict[str, Any]:
    """Files through LightRAG's parsers. Each file's name is its source id, so uploading it again
    updates it (unchanged ones are skipped)."""
    from ailn_graphrag.ingest import SourceDocument

    handle = await _store(request, store)
    settings = request.app.state.settings
    folder = settings.home / "uploads" / uuid.uuid4().hex
    folder.mkdir(parents=True)
    docs = []
    try:
        for upload_file in files:
            name = Path(upload_file.filename or "").name
            if not name:
                raise ApiError(422, "invalid", "every file needs a name")
            target = folder / name
            with target.open("wb") as out:
                while chunk := await upload_file.read(CHUNK):
                    out.write(chunk)
            docs.append(SourceDocument(name, path=target, title=Path(name).stem))
        run_id = await handle.ingest(
            docs, source=_describe([d.source_id for d in docs]), started_by="api", redact=redact, background=True
        )
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    _cleanup_after(request, run_id, folder)
    return _accepted(run_id)


@router.post("/stores/{store}/documents/text", status_code=status.HTTP_202_ACCEPTED)
async def texts(request: Request, store: str, body: TextsIn) -> dict[str, Any]:
    from ailn_graphrag.ingest import SourceDocument

    handle = await _store(request, store)
    docs = [SourceDocument(t.source_id, text=t.text, title=t.title, url=t.url) for t in body.texts]
    run_id = await handle.ingest(
        docs,
        source=_describe([d.source_id for d in docs]),
        started_by="api",
        redact=body.redact,
        chunking=body.chunking,
        background=True,
    )
    return _accepted(run_id)


@router.post("/stores/{store}/ingest", status_code=status.HTTP_202_ACCEPTED)
async def ingest_loader(request: Request, store: str, body: LoaderIn) -> dict[str, Any]:
    """A loader's documents (files on this machine, a plugin's source)."""
    from ailn_graphrag.ingest import get_loader

    handle = await _store(request, store)
    docs = await asyncio.to_thread(lambda: list(get_loader(body.loader)(body.options)))
    run_id = await handle.ingest(
        docs,
        source=f"loader {body.loader}",
        started_by="api",
        redact=body.redact,
        chunking=body.chunking,
        prune=body.prune,
        background=True,
    )
    return _accepted(run_id)


@router.post("/stores/{store}/ingest/plan")
async def plan_loader(request: Request, store: str, body: LoaderIn) -> Any:
    """What ``POST /ingest`` would do with this body; nothing is written."""
    handle = await _store(request, store)
    return _plan(await handle.plan_loader(body.loader, body.options, redact=body.redact, prune=body.prune))


@router.post("/stores/{store}/ingest/paths", status_code=status.HTTP_202_ACCEPTED)
async def ingest_paths(request: Request, store: str, body: PathsIn) -> dict[str, Any]:
    """Files and folders on this machine, as ``Store.ingest_paths`` (the CLI's ``ingest PATH…``)."""
    handle = await _store(request, store)
    run_id = await handle.ingest_paths(
        body.paths,
        recursive=body.recursive,
        prune=body.prune,
        started_by="api",
        redact=body.redact,
        chunking=body.chunking,
        background=True,
    )
    return _accepted(run_id)


@router.post("/stores/{store}/ingest/paths/plan")
async def plan_paths(request: Request, store: str, body: PathsIn) -> Any:
    handle = await _store(request, store)
    return _plan(await handle.plan_paths(body.paths, recursive=body.recursive, prune=body.prune, redact=body.redact))


def _plan(plan: Any) -> dict[str, Any]:
    return {"store": plan.store, "counts": plan.counts(), "to_index": plan.to_index, "documents": plan.documents}


@router.post("/stores/{store}/import", status_code=status.HTTP_202_ACCEPTED)
async def import_folder(request: Request, store: str, body: ImportIn) -> dict[str, Any]:
    """A LightRAG file store into this (new or empty) store (LDR-0040)."""
    run_id = await request.app.state.rag.start_import(body.folder, store, re_embed=body.re_embed, started_by="api")
    return _accepted(run_id)


@router.post("/stores/{store}/import/plan")
async def plan_import(request: Request, store: str, body: ImportIn) -> Any:
    return await request.app.state.rag.plan_import(body.folder, store, re_embed=body.re_embed)


@router.post("/stores/{store}/documents/retry", status_code=status.HTTP_202_ACCEPTED)
async def retry(request: Request, store: str, body: RetryIn) -> dict[str, Any]:
    """Retry the store's failed (and unfinished) documents, or with ``redacted`` the given ones,
    redacted."""
    handle = await _store(request, store)
    if body.redacted:
        if not body.doc_ids:
            raise ApiError(422, "invalid", "a redacted retry names its documents", "send doc_ids")
        run_id = await handle.retry_redacted(body.doc_ids, started_by="api", background=True)
    else:
        if body.doc_ids:
            raise ApiError(422, "invalid", "LightRAG retries every failed document at once (LD-28)", "omit doc_ids")
        run_id = await handle.retry_failed(started_by="api", background=True)
    return _accepted(run_id)


@router.get("/loaders")
async def loaders() -> list[dict[str, Any]]:
    """Installed loaders, each with its declared options (LDR-0054; ``null`` when undeclared)."""
    from dataclasses import asdict

    from ailn_graphrag.ingest.loaders import describe_loaders

    return [
        {**d, "options": [asdict(o) for o in d["options"]] if d["options"] is not None else None}
        for d in describe_loaders()
    ]


# --- runs -------------------------------------------------------------------------------------------


@router.get("/stores/{store}/runs")
async def list_runs(
    request: Request,
    store: str,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0, description="runs to skip, newest first (paging)"),
) -> list[dict[str, Any]]:
    handle = await _store(request, store)
    ingestor = request.app.state.rag.ingestor
    rows = await ingestor.pool.fetch(
        "SELECT run_id FROM ailn.ingest_run WHERE store = $1 ORDER BY started_at DESC LIMIT $2 OFFSET $3",
        handle.name,
        limit,
        offset,
    )
    return [await ingestor.run_status(r["run_id"]) for r in rows]


class DeleteFailedIn(BaseModel):
    since: datetime | None = Field(None, description="only runs started at or after this")
    until: datetime | None = Field(None, description="only runs started before this")
    expected: int | None = Field(None, ge=0, description="delete only if this is how many there are (409 otherwise)")


@router.post("/stores/{store}/runs/delete-failed")
async def delete_failed_runs(request: Request, store: str, body: DeleteFailedIn | None = None) -> dict[str, int]:
    """Delete the store's failed runs (what ``GET .../runs`` calls failed: the run failed, or a
    document in it did), optionally only those started in [since, until). Run history only: the
    documents stay in the store."""
    handle = await _store(request, store)
    body = body or DeleteFailedIn()
    from ailn_graphrag.ingest.runs import FailedRunsChangedError

    try:
        return {"deleted": await handle.delete_failed_runs(since=body.since, until=body.until, expected=body.expected)}
    except FailedRunsChangedError as exc:
        raise ApiError(409, "conflict", str(exc), "list the failed runs again") from None


@router.delete("/stores/{store}/runs/{run_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_run(request: Request, store: str, run_id: str) -> None:
    """Delete one failed run (history only). 404 when the store has no such run; 409 when it
    isn't failed (running and succeeded runs are kept)."""
    handle = await _store(request, store)
    ingestor = request.app.state.rag.ingestor
    if await ingestor.pool.fetchval("SELECT store FROM ailn.ingest_run WHERE run_id = $1", run_id) != store:
        raise ApiError(404, "not_found", f"no run {run_id} in store {store}")
    if not await handle.delete_run(run_id):
        raise ApiError(409, "conflict", "only a failed run can be deleted", "running and succeeded runs are kept")


@router.get("/runs/{run_id}")
async def get_run(request: Request, run_id: str) -> Any:
    return await request.app.state.rag.ingestor.get_run(run_id)


@router.post("/runs/{run_id}/cancel", status_code=status.HTTP_202_ACCEPTED)
async def cancel_run(request: Request, run_id: str) -> dict[str, str]:
    return {"run_id": run_id, "result": await request.app.state.rag.cancel_run(run_id)}


@router.get("/runs/{run_id}/events")
async def run_events(request: Request, run_id: str) -> StreamingResponse:
    ingestor = request.app.state.rag.ingestor
    await ingestor.run_status(run_id)  # 404 before the stream starts

    async def stream() -> Any:
        last: str | None = None
        quiet = 0.0
        while True:
            if await request.is_disconnected():
                return
            state = await ingestor.run_status(run_id)
            payload = json.dumps(state, default=str)
            if payload != last:
                yield _event("status", payload)
                last, quiet = payload, 0.0
            if state["status"] != "running":
                yield _event("done", payload)
                return
            await asyncio.sleep(EVENT_POLL_SEC)
            quiet += EVENT_POLL_SEC
            if quiet >= KEEPALIVE_SEC:
                yield ": keepalive\n\n"
                quiet = 0.0

    return StreamingResponse(
        stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )


# --- pipeline and file types ------------------------------------------------------------------------


@router.get("/stores/{store}/pipeline")
async def pipeline(request: Request, store: str) -> dict[str, Any]:
    handle = await _store(request, store)
    return await handle.documents.pipeline_status()


class ResetPipeline(BaseModel):
    confirm: bool = False


@router.post("/stores/{store}/pipeline/reset")
async def reset_pipeline(request: Request, store: str, body: ResetPipeline) -> dict[str, Any]:
    """Clear a ``recovery_required`` fence as LightRAG's force reset does (LDR-0056). It repairs
    nothing; ``confirm`` must be true. 409 while a run of the store is running."""
    if not body.confirm:
        raise ApiError(
            422, "confirm_required", "the reset repairs nothing", "check the sources first, then send confirm: true"
        )
    handle = await _store(request, store)
    return await handle.documents.reset_pipeline()


@router.post("/stores/{store}/pipeline/cancel")
async def cancel_pipeline(request: Request, store: str) -> dict[str, bool]:
    """Ask LightRAG's running pipeline to stop at its next checkpoint."""
    handle = await _store(request, store)
    return {"requested": await handle.documents.cancel_pipeline()}


@router.get("/file-types")
async def file_types() -> dict[str, Any]:
    """Suffixes LightRAG's parsers take without a filename hint (its own live list)."""
    return {"suffixes": sorted(lightrag_api.supported_suffixes())}


# --- helpers ----------------------------------------------------------------------------------------


def _event(name: str, data: str) -> str:
    return f"event: {name}\ndata: {data}\n\n"


def _describe(sources: list[str]) -> str:
    return sources[0] if len(sources) == 1 else f"{sources[0]} and {len(sources) - 1} more"


def _cleanup_after(request: Request, run_id: str, folder: Path) -> None:
    """Remove an upload's files once its run ends (the store keeps its own staged copies)."""
    ingestor = request.app.state.rag.ingestor
    pending = request.app.state.cleanups

    async def wait_then_remove() -> None:
        try:
            await ingestor.wait(run_id)
        finally:
            await asyncio.to_thread(shutil.rmtree, folder, True)

    task = asyncio.create_task(wait_then_remove(), name=f"cleanup {run_id}")
    pending.add(task)
    task.add_done_callback(pending.discard)
