"""Ingest (M3 step 3): Files and Text, each planned before anything is written or any model called.

**Files**: the browser uploads the chosen files to a staging folder (``AILN_HOME/staging/<id>``)
and gets back the plan: what would happen to each document. "Start Ingest" then ingests exactly
that staged batch, and the staging folder goes once the run ends. A file chosen on its own is named
by its file name (as the API's upload), a file from a chosen folder by its path inside that folder,
so uploading it again updates it.

**Text**: one text with its source id (which names it for good), title, URL and chunking.

A plan and its start are tied by a token over the inputs (and, for files, the staging id), so the
run is the one the plan described.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import time
import uuid
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import urlparse

from fastapi import APIRouter, Request
from fastapi.responses import Response

from ailn_graphrag.engine import lightrag_api
from ailn_graphrag.ingest import SourceDocument

from .web import error_response, render, shell

router = APIRouter(include_in_schema=False)

REDACT = ("on-block", "always", "never")
CHUNKING = {"F": "Fixed tokens", "R": "Recursive", "P": "Paragraph"}
STAGE_TTL_SEC = 24 * 3600
PLAN_ROWS = 200  # documents listed in the plan; the counts cover all
UPLOAD_MAX = 200 << 20  # one request (server/security.py UPLOAD_LIMIT)


def _staging(request: Request) -> Path:
    return request.app.state.settings.home / "staging"


def _token(*parts: Any) -> str:
    return hashlib.sha256("\0".join(str(p) for p in parts).encode()).hexdigest()[:24]


def _relative(name: str) -> str | None:
    """A safe relative path from an uploaded file's name (``folder/sub/file.md`` for folder
    uploads); None when it would leave the staging folder."""
    parts = [p for p in PurePosixPath(name.replace("\\", "/")).parts if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts) or PurePosixPath(name).is_absolute():
        return None
    return "/".join(parts)


def _sweep(root: Path) -> None:
    """Remove staging folders older than a day (a plan nobody started)."""
    if not root.exists():
        return
    cutoff = time.time() - STAGE_TTL_SEC
    for stage in root.iterdir():
        if stage.is_dir() and stage.stat().st_mtime < cutoff:
            shutil.rmtree(stage, ignore_errors=True)


async def _store(request: Request, store: str) -> tuple[dict[str, Any] | None, Response | None]:
    context = await shell(request, store)
    if context["shell_problem"]:
        return None, await error_response(request, 503, "database")
    if context["current_store"] != store:
        return None, await error_response(request, 404, "store_not_found")
    return context, None


@router.get("/stores/{store}/ingest")
async def ingest_page(request: Request, store: str, mode: str = "files") -> Response:
    context, problem = await _store(request, store)
    if problem:
        return problem
    suffixes = sorted(lightrag_api.supported_suffixes())
    return render(
        request,
        "ingest.html",
        {
            "current_area": "ingest",
            "mode": mode if mode in ("files", "text", "loader") else "files",
            "loaders": _loaders(),
            "loader": _loader(request.query_params.get("loader")),
            "values": {},
            "suffixes": suffixes,
            "upload_max": UPLOAD_MAX,
            "chunking": CHUNKING,
            "text": {"title": "", "source_id": "", "url": "", "text": "", "chunking": "F"},
            "redact": request.app.state.settings.redact,
            "errors": {},
        },
        shell_context=context,
    )


def _plan_context(plan: Any) -> dict[str, Any]:
    counts = plan.counts()
    return {
        "plan": plan,
        "counts": counts,
        "rows": plan.documents[:PLAN_ROWS],
        "more": max(0, len(plan.documents) - PLAN_ROWS),
        "to_index": plan.to_index,
        "total": len(plan.documents),
    }


def _fragment(request: Request, template: str, context: dict[str, Any], target: str) -> Response:
    response = request.app.state.console.templates.TemplateResponse(request, template, context)
    response.headers["HX-Retarget"] = target
    response.headers["HX-Reswap"] = "innerHTML"
    return response


# ---- Files ---------------------------------------------------------------------------------------


@router.post("/stores/{store}/ingest/stage")
async def stage(request: Request, store: str) -> Response:
    """Save the uploaded files to a staging folder and answer with the plan."""
    handle = await request.app.state.rag.store(store)  # StoreNotFoundError → 404
    form = await request.form(max_files=100_000)
    redact = str(form.get("redact") or request.app.state.settings.redact)
    if redact not in REDACT:
        redact = request.app.state.settings.redact
    uploads = [f for f in form.getlist("files") if hasattr(f, "filename")]
    root = _staging(request)
    _sweep(root)
    stage_id = uuid.uuid4().hex
    folder = root / stage_id
    folder.mkdir(parents=True)
    docs: list[dict[str, str]] = []
    problems: list[str] = []
    seen: set[str] = set()
    try:
        for upload in uploads:
            rel = _relative(upload.filename or "")
            if rel is None:
                problems.append(f"{upload.filename!r} has a name we can't use")
                continue
            if rel in seen:
                problems.append(f"{rel} was chosen twice; it is uploaded once")
                continue
            seen.add(rel)
            target = folder / "files" / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("wb") as out:
                while chunk := await upload.read(1 << 20):
                    out.write(chunk)
            docs.append({"source_id": rel, "path": str(target), "title": PurePosixPath(rel).stem})
        if not docs:
            shutil.rmtree(folder, ignore_errors=True)
            return _fragment(
                request,
                "_ingest_problem.html",
                {"message": "Choose at least one file to ingest.", "problems": problems},
                "#files-plan",
            )
        (folder / "manifest.json").write_text(json.dumps({"store": store, "docs": docs}))
        plan = await handle.plan(_source_documents(docs), redact=redact)  # type: ignore[arg-type]
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    context = {
        **_plan_context(plan),
        "store": store,
        "kind": "files",
        "hidden": {"stage": stage_id, "redact": redact, "token": _token(stage_id, redact, store)},
        "problems": problems,
        "redact": redact,
    }
    return _fragment(request, "_ingest_plan.html", context, "#files-plan")


def _source_documents(docs: list[dict[str, str]]) -> list[SourceDocument]:
    return [SourceDocument(d["source_id"], path=Path(d["path"]), title=d["title"]) for d in docs]


@router.post("/stores/{store}/ingest/files/start")
async def start_files(request: Request, store: str) -> Response:
    form = await request.form()
    stage_id, redact = str(form.get("stage", "")), str(form.get("redact", ""))
    folder = _staging(request) / stage_id
    manifest = folder / "manifest.json"
    if (
        not stage_id.isalnum()
        or not manifest.exists()
        or form.get("token") != _token(stage_id, redact, store)
        or json.loads(manifest.read_text())["store"] != store
    ):
        return _fragment(
            request,
            "_ingest_problem.html",
            {"message": "This plan is no longer available. Check what will happen again, then start."},
            "#files-plan",
        )
    docs = json.loads(manifest.read_text())["docs"]
    handle = await request.app.state.rag.store(store)
    source = docs[0]["source_id"] if len(docs) == 1 else f"{docs[0]['source_id']} and {len(docs) - 1} more"
    run_id = await handle.ingest(
        _source_documents(docs), source=source, started_by="console", redact=redact, background=True
    )
    (folder / "manifest.json").unlink()  # started once only
    _remove_after(request, run_id, folder)
    return Response(status_code=204, headers={"HX-Redirect": f"/stores/{store}/runs/{run_id}"})


def _remove_after(request: Request, run_id: str, folder: Path) -> None:
    import asyncio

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


# ---- Text ----------------------------------------------------------------------------------------


def _text_form(data: Any, default_redact: str) -> dict[str, str]:
    out = {k: str(data.get(k, "")).strip() for k in ("title", "source_id", "url")}
    out["text"] = str(data.get("text", ""))
    out["chunking"] = str(data.get("chunking", "F"))
    out["redact"] = str(data.get("redact") or default_redact)
    return out


def _text_errors(form: dict[str, str]) -> dict[str, str]:
    errors: dict[str, str] = {}
    if not form["source_id"]:
        errors["source_id"] = "Enter a source ID: it names the document, so the same ID again replaces it."
    elif len(form["source_id"]) > 500:
        errors["source_id"] = "Use 500 characters or fewer."
    if not form["text"].strip():
        errors["text"] = "Enter the text to ingest."
    if form["url"]:
        parsed = urlparse(form["url"])
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            errors["url"] = "Enter a web address starting with https:// or http://."
    if form["chunking"] not in CHUNKING:
        errors["chunking"] = "Choose how to split the text."
    if form["redact"] not in REDACT:
        errors["redact"] = "Choose a redaction policy."
    return errors


def _text_doc(form: dict[str, str]) -> SourceDocument:
    return SourceDocument(form["source_id"], text=form["text"], title=form["title"], url=form["url"] or None)


def _text_token(form: dict[str, str], store: str) -> str:
    return _token(
        store,
        form["source_id"],
        form["title"],
        form["url"],
        form["chunking"],
        form["redact"],
        hashlib.sha256(form["text"].encode()).hexdigest(),
    )


@router.post("/stores/{store}/ingest/text/plan")
async def plan_text(request: Request, store: str) -> Response:
    handle = await request.app.state.rag.store(store)
    form = _text_form(await request.form(), request.app.state.settings.redact)
    errors = _text_errors(form)
    context: dict[str, Any] = {
        "text": form,
        "errors": errors,
        "chunking": CHUNKING,
        "store": store,
        "redact": form["redact"],
    }
    if not errors:
        plan = await handle.plan([_text_doc(form)], redact=form["redact"])  # type: ignore[arg-type]
        context.update(_plan_context(plan))
        context["kind"] = "text"
        context["hidden"] = {"token": _text_token(form, store)}
    response = request.app.state.console.templates.TemplateResponse(request, "_text_form.html", context)
    response.headers["HX-Retarget"] = "#text-form"
    response.headers["HX-Reswap"] = "outerHTML"
    return response


@router.post("/stores/{store}/ingest/text/start")
async def start_text(request: Request, store: str) -> Response:
    data = await request.form()
    form = _text_form(data, request.app.state.settings.redact)
    errors = _text_errors(form)
    if not errors and data.get("token") != _text_token(form, store):
        errors["form"] = "The text or its options changed since the plan. Check what will happen again, then start."
    if errors:
        response = request.app.state.console.templates.TemplateResponse(
            request,
            "_text_form.html",
            {"text": form, "errors": errors, "chunking": CHUNKING, "store": store, "redact": form["redact"]},
        )
        response.headers["HX-Retarget"] = "#text-form"
        response.headers["HX-Reswap"] = "outerHTML"
        return response
    handle = await request.app.state.rag.store(store)
    run_id = await handle.ingest(
        [_text_doc(form)],
        source=form["source_id"],
        started_by="console",
        redact=form["redact"],  # type: ignore[arg-type]
        chunking=form["chunking"],
        background=True,
    )
    return Response(status_code=204, headers={"HX-Redirect": f"/stores/{store}/runs/{run_id}"})


# ---- Loader (M4 step 7, LDR-0054) ----------------------------------------------------------------


def _loaders() -> list[dict[str, Any]]:
    """Loaders for Ingest → Loader: every installed one except ``text`` (it has its own mode)."""
    from ailn_graphrag.ingest.loaders import describe_loaders

    return [d for d in describe_loaders() if d["name"] != "text"]


def _loader(name: str | None) -> dict[str, Any] | None:
    loaders = _loaders()
    return next((d for d in loaders if d["name"] == name), loaders[0] if loaders and not name else None)


def _loader_token(store: str, name: str, values: dict[str, Any], redact: str) -> str:
    return _token(store, name, json.dumps(values, sort_keys=True, default=str), redact)


async def _loader_form(request: Request, store: str, name: str | None, values: Any, *, plan: bool) -> Response:
    from ailn_graphrag.ingest.loaders import check_options

    loader = _loader(name)
    redact = (
        str(values.get("redact") or request.app.state.settings.redact) if values else request.app.state.settings.redact
    )
    context: dict[str, Any] = {
        "store": store,
        "loader": loader,
        "loaders": _loaders(),
        "values": values or {},
        "errors": {},
        "redact": redact,
    }
    if loader is None:
        context["errors"] = {"loader": "Choose a loader."}
    elif plan:
        options, errors = check_options(loader["options"], values)
        context["errors"] = errors
        if not errors:
            handle = await request.app.state.rag.store(store)
            try:
                planned = await handle.plan_loader(loader["name"], options, redact=redact)  # type: ignore[arg-type]
            except Exception as exc:  # noqa: BLE001 - the loader's own refusal, said at the form
                context["errors"] = {"form": f"The {loader['name']} loader couldn't read its source: {exc}"}
            else:
                context.update(_plan_context(planned))
                context["kind"] = "loader"
                context["hidden"] = {"token": _loader_token(store, loader["name"], options, redact)}
    response = request.app.state.console.templates.TemplateResponse(request, "_loader_form.html", context)
    response.headers["HX-Retarget"] = "#loader-form"
    response.headers["HX-Reswap"] = "outerHTML"
    return response


@router.get("/stores/{store}/ingest/loader/form")
async def loader_form(request: Request, store: str, loader: str | None = None) -> Response:
    return await _loader_form(request, store, loader, {}, plan=False)


@router.post("/stores/{store}/ingest/loader/plan")
async def plan_loader(request: Request, store: str) -> Response:
    data = await request.form()
    return await _loader_form(request, store, str(data.get("loader") or ""), data, plan=True)


@router.post("/stores/{store}/ingest/loader/start")
async def start_loader(request: Request, store: str) -> Response:
    from ailn_graphrag.ingest.loaders import check_options

    data = await request.form()
    loader = _loader(str(data.get("loader") or ""))
    if loader is None:
        return await _loader_form(request, store, None, data, plan=False)
    options, errors = check_options(loader["options"], data)
    redact = str(data.get("redact") or request.app.state.settings.redact)
    if errors or data.get("token") != _loader_token(store, loader["name"], options, redact):
        response = await _loader_form(request, store, loader["name"], data, plan=True)
        return response
    handle = await request.app.state.rag.store(store)
    run_id = await handle.ingest_loader(
        loader["name"], options, source=f"loader {loader['name']}", started_by="console", redact=redact, background=True
    )
    return Response(status_code=204, headers={"HX-Redirect": f"/stores/{store}/runs/{run_id}"})
