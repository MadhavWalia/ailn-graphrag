"""Documents (M3 step 5): the store's documents (filter, search, sort, select, page) and one
document's page (why it failed, its timeline, catalog, chunks, entities, relations, blocks, text).

Deleting needs the store free (no run going): LightRAG deletes under the store's write lock, so a
delete during a run would wait for it; the console says so instead.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlencode, urlparse

from fastapi import APIRouter, Request
from fastapi.responses import Response

from ailn_graphrag.documents import DocumentNotFoundError

from .runs import PER_PAGE, _int, paging
from .web import error_response, flash, render, shell

router = APIRouter(include_in_schema=False)

STATUSES = {
    "pending": "Pending",
    "parsing": "Parsing",
    "analyzing": "Analyzing",
    "processing": "Processing",
    "processed": "Processed",
    "processed_with_blocks": "Processed with blocks",
    "failed": "Failed",
}
TIMELINE = ("pending", "parsing", "analyzing", "processing", "processed")
SORTS = {"name": "file_path", "created": "created_at", "updated": "updated_at"}
CHUNKS_STEP = 20

# What a failure reason usually means, by what it contains (C02 "Why it failed").
MEANINGS = (
    (
        "rejected (HTTP 400",
        "The gateway refused the call, usually because a prompt was too long.",
        "Split the source into smaller documents, then ingest them again.",
    ),
    ("blocked", "The gateway's content filter refused part of the document.", "Retry it redacted."),
    (
        "rate_limited",
        "The gateway kept answering that it was busy (429).",
        "Retry later, or lower AILN_LLM_MAX_CONCURRENCY.",
    ),
    (
        "timeout",
        "The gateway didn't answer within the deadline.",
        "Retry it; if it keeps happening, raise AILN_LLM_ATTEMPT_TIMEOUT_SEC.",
    ),
    ("cancel", "The run was cancelled before LightRAG finished this document.", "Retry it."),
    (
        "recovery anchor",
        (
            "LightRAG won't delete or replace this document: the records it needs to undo the"
            " document's graph changes are missing, usually because a run stopped while it was"
            " processing. Nothing was changed."
        ),
        "On Documents, choose Check Sources, then Repair; then retry it.",
    ),
    (
        "needs-repair",
        "LightRAG refused to delete the document first, so it wasn't processed again. Nothing was changed.",
        "On Documents, choose Check Sources, then Repair; then retry it.",
    ),
    (
        "purge journal",
        "LightRAG won't delete this document: an earlier delete of it stopped partway.",
        "On Documents, choose Check Sources, then Repair; then retry it.",
    ),
)


def meaning(error: str | None) -> tuple[str, str] | None:
    if not error:
        return None
    low = error.lower()
    for needle, what, fix in MEANINGS:
        if needle.lower() in low:
            return what, fix
    return None


def safe_url(url: str | None) -> str | None:
    """A catalog URL to link only when it is http(s): a document's text can't make a javascript: link."""
    if not url:
        return None
    parsed = urlparse(url.strip())
    return url.strip() if parsed.scheme in ("http", "https") and parsed.netloc else None


async def _context(request: Request, store: str) -> tuple[dict[str, Any] | None, Response | None]:
    context = await shell(request, store)
    if context["shell_problem"]:
        return None, await error_response(request, 503, "database")
    if context["current_store"] != store:
        return None, await error_response(request, 404, "store_not_found")
    return context, None


@router.get("/stores/{store}/documents")
async def documents_page(request: Request, store: str) -> Response:
    context, problem = await _context(request, store)
    if problem:
        return problem
    q = request.query_params
    chosen = [s for s in q.getlist("status") if s in STATUSES]
    text = (q.get("q") or "").strip()[:200]
    sort = q.get("sort") if q.get("sort") in SORTS else "updated"
    descending = q.get("dir", "desc") != "asc"
    per = _int(q.get("per"), 50)
    per = per if per in PER_PAGE else 50
    handle = await request.app.state.rag.store(store)
    counts = await handle.documents.counts()
    first = await handle.documents.list(
        statuses=chosen or None,
        text=text or None,
        page=1,
        page_size=max(per, 10),
        sort=SORTS[sort],
        descending=descending,
    )
    pg = paging(first.total, _int(q.get("page"), 1), per)
    result = (
        first
        if pg["page"] == 1
        else await handle.documents.list(
            statuses=chosen or None,
            text=text or None,
            page=pg["page"],
            page_size=per,
            sort=SORTS[sort],
            descending=descending,
        )
    )

    def link(**changes: Any) -> str:
        params: dict[str, Any] = {
            "q": text,
            "sort": sort,
            "dir": "desc" if descending else "asc",
            "per": pg["per"],
            "page": pg["page"],
        }
        statuses = changes.pop("status", chosen)
        params.update(changes)
        pairs = [("status", s) for s in statuses] + [(k, v) for k, v in params.items() if v not in ("", None)]
        return f"/stores/{store}/documents?{urlencode(pairs)}"

    def sort_link(key: str) -> str:
        flip = "asc" if sort == key and descending else "desc"
        return link(sort=key, dir=flip, page=1)

    total_docs = sum(n for k, n in counts.items() if k not in ("all", "processed_with_blocks"))
    return render(
        request,
        "documents.html",
        {
            "current_area": "documents",
            "store": store,
            "docs": result.documents,
            "pg": pg,
            "link": link,
            "sort_link": sort_link,
            "sort": sort,
            "descending": descending,
            "statuses": STATUSES,
            "chosen": chosen,
            "text": text,
            "counts": counts,
            "total_docs": total_docs,
            "per_page": PER_PAGE,
            "filtered": bool(chosen or text),
        },
        shell_context=context,
    )


@router.get("/stores/{store}/documents/{doc_id}")
async def document_page(request: Request, store: str, doc_id: str) -> Response:
    context, problem = await _context(request, store)
    if problem:
        return problem
    handle = await request.app.state.rag.store(store)
    try:
        detail = await handle.documents.get(doc_id)
    except DocumentNotFoundError:
        return await error_response(request, 404, "document_not_found")
    info = detail.info
    status = "processed_with_blocks" if info.status == "processed" and info.blocks else info.status
    order = list(TIMELINE)
    reached = order.index(info.status) if info.status in order else (len(order) - 1 if info.status == "failed" else 0)
    steps = []
    for i, name in enumerate(order):
        if info.status == "failed" and i == len(order) - 1:
            steps.append({"name": "Failed", "state": "failed"})
        elif i < reached or (i == reached and info.status == "processed"):
            steps.append({"name": name.capitalize(), "state": "done"})
        elif i == reached:
            steps.append({"name": name.capitalize(), "state": "current"})
        else:
            steps.append({"name": name.capitalize(), "state": "todo"})
    return render(
        request,
        "document.html",
        {
            "current_area": "documents",
            "store": store,
            "d": detail,
            "info": info,
            "status": status,
            "status_word": STATUSES.get(status, status),
            "steps": steps,
            "meaning": meaning(detail.error),
            "url": safe_url(info.url),
            "chunks_step": CHUNKS_STEP,
            "running": (await request.app.state.rag.running_count()).get(store, 0),
        },
        shell_context=context,
    )


@router.get("/stores/{store}/documents/{doc_id}/chunks")
async def chunks(request: Request, store: str, doc_id: str) -> Response:
    offset = max(0, _int(request.query_params.get("offset"), 0))
    handle = await request.app.state.rag.store(store)
    detail = await handle.documents.get(doc_id)  # DocumentNotFoundError → a notice
    rows = await handle.documents.chunks(doc_id, offset=offset, limit=CHUNKS_STEP)
    total = detail.info.chunks or 0
    return request.app.state.console.templates.TemplateResponse(
        request,
        "_chunks.html",
        {
            "chunks": rows,
            "store": store,
            "doc_id": doc_id,
            "next": offset + len(rows),
            "total": total,
            "offset": offset,
        },
    )


@router.get("/stores/{store}/documents/{doc_id}/text")
async def full_text(request: Request, store: str, doc_id: str) -> Response:
    handle = await request.app.state.rag.store(store)
    await handle.documents.get(doc_id)
    text = await handle.documents.content(doc_id)
    return request.app.state.console.templates.TemplateResponse(request, "_full_text.html", {"text": text})


# ---- Actions -------------------------------------------------------------------------------------


def _back(form: Any, store: str) -> str:
    """Where to go after a delete: the list as it was (filters, page), never elsewhere; a deleted
    document's own page is gone, so it is the list too."""
    parsed = urlparse(str(form.get("back") or ""))
    if parsed.path == f"/stores/{store}/documents" and not parsed.netloc:
        return parsed.path + (f"?{parsed.query}" if parsed.query else "")
    return f"/stores/{store}/documents"


def _ids(form: Any) -> list[str]:
    return [i for i in dict.fromkeys(str(x) for x in form.getlist("ids")) if i][:500]


@router.post("/stores/{store}/documents/actions/delete-dialog")
async def delete_dialog(request: Request, store: str) -> Response:
    form = await request.form()
    ids = _ids(form)
    handle = await request.app.state.rag.store(store)
    names = []
    for doc_id in ids[:5]:
        try:
            names.append((await handle.documents.get(doc_id)).info.name)
        except DocumentNotFoundError:
            continue
    running = (await request.app.state.rag.running_count()).get(store, 0)
    return request.app.state.console.templates.TemplateResponse(
        request,
        "_dialog_delete_docs.html",
        {"store": store, "ids": ids, "names": names, "running": running, "errors": {}, "back": _back(form, store)},
    )


@router.post("/stores/{store}/documents/actions/delete")
async def delete(request: Request, store: str) -> Response:
    form = await request.form()
    ids = _ids(form)
    if not ids:
        return await error_response(request, 422, "invalid", "Choose documents to delete.")
    if (await request.app.state.rag.running_count()).get(store, 0):
        response = request.app.state.console.templates.TemplateResponse(
            request,
            "_dialog_delete_docs.html",
            {
                "store": store,
                "ids": ids,
                "names": [],
                "running": 1,
                "back": _back(form, store),
                "errors": {
                    "form": f"{store} has a run going. Delete when it has finished, or cancel it on the Runs page."
                },
            },
        )
        response.headers["HX-Retarget"] = "#dialog-delete-docs"
        response.headers["HX-Reswap"] = "outerHTML"
        return response
    handle = await request.app.state.rag.store(store)
    results = await handle.documents.delete(ids, delete_llm_cache=form.get("delete_llm_cache") == "on")
    done = sum(r.status in ("success", "not_found") for r in results)
    failed = len(results) - done
    target = _back(form, store)
    response = Response(status_code=204, headers={"HX-Redirect": target})
    if failed:
        flash(
            request,
            response,
            "critical",
            f"{failed} document{'' if failed == 1 else 's'} couldn't be deleted.",
            f"{done} deleted. Try the rest again; if it keeps failing, check the server's log.",
        )
    else:
        flash(
            request,
            response,
            "success",
            f"{done} document{'' if done == 1 else 's'} deleted.",
            "What only they supported is gone from the graph; what they shared with other documents was rebuilt.",
        )
    return response


@router.post("/stores/{store}/documents/actions/retry-redacted")
async def retry_redacted(request: Request, store: str) -> Response:
    ids = _ids(await request.form())
    if not ids:
        return await error_response(request, 422, "invalid", "Choose documents to retry.")
    handle = await request.app.state.rag.store(store)
    run_id = await handle.retry_redacted(ids, started_by="console", background=True)
    return Response(status_code=204, headers={"HX-Redirect": f"/stores/{store}/runs/{run_id}"})


@router.post("/stores/{store}/documents/actions/retry-failed")
async def retry_failed(request: Request, store: str) -> Response:
    handle = await request.app.state.rag.store(store)
    run_id = await handle.retry_failed(started_by="console", background=True)
    return Response(status_code=204, headers={"HX-Redirect": f"/stores/{store}/runs/{run_id}"})
