"""Source conflicts and repair (M4 step 7): LightRAG's anchor audit (``kg_integrity_repair``),
the records a delete or a retry needs. The page shows counts only (entity names stay out), and a
repair runs only after the audit found something and the user confirms. Both run under the
store's write lock, so while an ingest runs they wait for it, and the page says so."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import Response

from .documents import _context
from .web import render

router = APIRouter(include_in_schema=False)

PROBLEMS = (
    ("documents_missing_entity_anchors", "documents missing the records of their entities"),
    ("documents_missing_relation_anchors", "documents missing the records of their relations"),
    ("anchorless_documents", "documents with no records at all"),
    ("orphan_entities", "entities no document points to"),
    ("orphan_relations", "relations no document points to"),
)


@router.get("/stores/{store}/documents/repair")
async def repair_page(request: Request, store: str) -> Response:
    context, problem = await _context(request, store)
    if problem:
        return problem
    running = (await request.app.state.rag.running_count()).get(store, 0)
    return render(
        request, "repair.html", {"current_area": "documents", "store": store, "running": running}, shell_context=context
    )


@router.post("/stores/{store}/documents/repair/{action}")
async def run(request: Request, store: str, action: str) -> Response:
    if action not in ("check", "apply"):
        return Response(status_code=404)
    handle = await request.app.state.rag.store(store)
    counts = await handle.repair_summary(apply=action == "apply")
    found = {k: counts.get(k, 0) for k, _ in PROBLEMS}
    return request.app.state.console.templates.TemplateResponse(
        request,
        "_repair_result.html",
        {
            "store": store,
            "action": action,
            "counts": counts,
            "found": found,
            "problems": PROBLEMS,
            "total": sum(found.values()),
        },
    )
