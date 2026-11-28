"""Overview (M4 step 6, C06 "Overview"): a store at a glance, and where a store opens (LDR-0053).
Documents by status as the pipeline bar, the figures, what needs attention with its action, and
the latest runs. Everything is one cheap read each: document counts, the graph summary (SQL
counts), LightRAG's pipeline state, five run summaries."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import Response

from .documents import STATUSES, _context
from .web import render

router = APIRouter(include_in_schema=False)

STAGES = ("pending", "parsing", "analyzing", "processing", "processed")


@router.get("/stores/{store}/overview")
async def overview(request: Request, store: str) -> Response:
    context, problem = await _context(request, store)
    if problem:
        return problem
    handle = await request.app.state.rag.store(store)
    counts = await handle.documents.counts()
    summary = await handle.graph.summary()
    pipeline = await handle.documents.pipeline_status()
    runs, _ = await handle.run_summaries(view="all", limit=5)
    running = [r for r in runs if r["status"] == "running"]
    total = sum(counts.get(s, 0) for s in (*STAGES, "failed"))
    stages = [{"key": s, "label": STATUSES[s], "count": counts.get(s, 0)} for s in STAGES]
    stages.append({"key": "failed", "label": STATUSES["failed"], "count": counts.get("failed", 0)})
    attention: list[dict[str, Any]] = []
    if counts.get("failed"):
        attention.append({"tone": "failed", "kind": "failed", "count": counts["failed"]})
    if counts.get("processed_with_blocks"):
        attention.append({"tone": "blocked", "kind": "blocks", "count": counts["processed_with_blocks"]})
    if running:
        attention.append({"tone": "waiting", "kind": "running", "run": running[0]})
    elif pipeline.get("busy"):
        attention.append({"tone": "blocked", "kind": "stuck"})
    return render(
        request,
        "overview.html",
        {
            "current_area": "overview",
            "store": store,
            "counts": counts,
            "total": total,
            "stages": stages,
            "summary": summary,
            "attention": attention,
            "runs": runs,
            "record": await handle.record(),
        },
        shell_context=context,
    )
