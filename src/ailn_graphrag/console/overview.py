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
    if pipeline.get("recovery_required"):  # writes refused until reset (LDR-0056)
        attention.append(
            {
                "tone": "failed",
                "kind": "fenced",
                "why": pipeline.get("recovery_message") or pipeline.get("recovery_kind"),
            }
        )
    if running:
        attention.append({"tone": "waiting", "kind": "running", "run": running[0]})
    elif pipeline.get("busy") and not pipeline.get("recovery_required"):
        attention.append({"tone": "blocked", "kind": "busy", "message": pipeline.get("latest_message")})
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


@router.post("/stores/{store}/pipeline/reset")
async def reset_pipeline(request: Request, store: str) -> Response:
    """Clear LightRAG's recovery fence, as its force reset does (LDR-0056); the confirmation came first."""
    from ailn_graphrag.engine import StoreBusyError
    from ailn_graphrag.engine.lightrag_api import PipelineResetError

    from .stores import _redirect

    handle = await request.app.state.rag.store(store)
    back = f"/stores/{store}/overview"
    try:
        result = await handle.documents.reset_pipeline()
    except StoreBusyError:
        return _redirect(
            request, back, "caution", "A run of this store is going.", "Wait for it to finish, then reset."
        )
    except PipelineResetError:
        return _redirect(request, back, "caution", "The reset couldn't run.", "Nothing changed; try again shortly.")
    if result["status"] != "reset":
        return _redirect(request, back, "information", "The store wasn't fenced any more.", "Nothing was reset.")
    n = result["cancelled_manual_retries"]
    detail = f"{n} queued retr{'y was' if n == 1 else 'ies were'} cancelled." if n else ""
    return _redirect(request, back, "success", "Writes to this store are open again.", detail)


@router.post("/stores/{store}/pipeline/stop")
async def stop_pipeline(request: Request, store: str) -> Response:
    """Ask LightRAG's busy pipeline to stop at its next checkpoint (its own cancel)."""
    from .stores import _redirect

    handle = await request.app.state.rag.store(store)
    asked = await handle.documents.cancel_pipeline()
    back = f"/stores/{store}/overview"
    if not asked:
        return _redirect(request, back, "information", "LightRAG had already finished.", "")
    return _redirect(
        request,
        back,
        "success",
        "LightRAG will stop at its next checkpoint.",
        "Documents it hadn't finished are marked failed.",
    )
