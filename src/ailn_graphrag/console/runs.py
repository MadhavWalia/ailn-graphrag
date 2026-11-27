"""A run's page, live (M3 step 2 for imports; step 4 adds ingests, the list and cancel).

While the run goes, the page holds an SSE connection (htmx-ext-sse) that sends the status block
as an HTML fragment whenever it changes (``status``), a short sentence for screen readers when
the phase or status changes (``announce``), and the final block (``done``), after which the
connection closes. The state comes from ``Ingestor.run_status``, polled as the API's events do
(LDR-0044).
"""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import Response, StreamingResponse

from ailn_graphrag.lightrag_import.runner import PHASES

from .web import error_response, render, shell

router = APIRouter(include_in_schema=False)
POLL_SEC = 1.0
KEEPALIVE_SEC = 15.0


def view(state: dict[str, Any], rate: float | None = None) -> dict[str, Any]:
    """What the status block shows."""
    progress = state.get("progress") or {}
    kind = state.get("kind") or "ingest"
    out: dict[str, Any] = {"state": state, "kind": kind, "status": state["status"], "report": progress.get("report")}
    if kind == "import":
        index = int(progress.get("phase_index") or 0)
        done, total = int(progress.get("done") or 0), int(progress.get("total") or 0)
        out["phases"] = [
            {
                "name": name.capitalize(),
                "state": "done"
                if i + 1 < index or state["status"] == "succeeded"
                else ("current" if i + 1 == index else "todo"),
                "fill": (100 if i + 1 < index else round(100 * done / total) if i + 1 == index and total else 0),
            }
            for i, name in enumerate(PHASES)
        ]
        out["phase"] = progress.get("phase") or "starting"
        out["phase_index"], out["phase_count"] = index, len(PHASES)
        out["done"], out["total"] = done, total
        out["elapsed"] = float(progress.get("elapsed_sec") or 0)
        if rate and total > done and state["status"] == "running":
            out["rate"] = rate
            out["left"] = (total - done) / rate
    else:
        pipeline = state.get("pipeline") or {}
        out["batches"] = int(pipeline.get("batchs") or 0)
        out["batch"] = int(pipeline.get("cur_batch") or 0)
        out["pipeline_docs"] = int(pipeline.get("docs") or 0)
        out["message"] = pipeline.get("latest_message") or ""
        out["outcomes"] = state.get("outcomes") or {}
        out["statuses"] = state.get("statuses") or {}
        out["blocks"] = state.get("blocks") or 0
        started, finished = state.get("started_at"), state.get("finished_at")
        if started:
            end = finished or datetime.now(UTC)
            out["elapsed"] = (end - started).total_seconds()
    return out


def announcement(v: dict[str, Any]) -> str:
    if v["status"] != "running":
        return {
            "succeeded": "The run finished.",
            "failed": "The run failed.",
            "cancelled": "The run was cancelled.",
        }.get(v["status"], f"The run is {v['status']}.")
    if v["kind"] == "import":
        return f"Phase {v['phase_index']} of {v['phase_count']}: {v['phase']}."
    if v.get("batches"):
        return f"Batch {v['batch']} of {v['batches']}."
    return "The run is going."


async def _state(request: Request, store: str, run_id: str) -> dict[str, Any] | None:
    try:
        state = await request.app.state.rag.ingestor.run_status(run_id)
    except LookupError:
        return None
    return state if state["store"] == store else None


@router.get("/stores/{store}/runs/{run_id}")
async def run_page(request: Request, store: str, run_id: str) -> Response:
    context = await shell(request, store)
    if context["current_store"] != store:
        return await error_response(request, 404, "store_not_found")
    state = await _state(request, store, run_id)
    if state is None:
        return await error_response(request, 404, "not_found")
    v = view(state)
    return render(
        request, "run.html", {"current_area": "runs", "run": state, "v": v, "store": store}, shell_context=context
    )


@router.get("/stores/{store}/runs/{run_id}/live")
async def run_live(request: Request, store: str, run_id: str) -> Response:
    if await _state(request, store, run_id) is None:
        return Response(status_code=404)
    templates = request.app.state.console.templates

    def fragment(v: dict[str, Any]) -> str:
        return templates.get_template("_run_status.html").render(v=v, store=store, run_id=run_id)

    async def stream() -> Any:
        last_html = last_said = None
        quiet = 0.0
        prev: tuple[str, int, float] | None = None
        rate: float | None = None
        while True:
            if await request.is_disconnected():
                return
            state = await _state(request, store, run_id)
            if state is None:
                return
            progress = state.get("progress") or {}
            now = time.monotonic()
            key = (str(progress.get("phase")), int(progress.get("done") or 0), now)
            if prev and prev[0] == key[0] and key[1] > prev[1]:
                step = (key[1] - prev[1]) / max(now - prev[2], 1e-6)
                rate = step if rate is None else 0.7 * rate + 0.3 * step
            elif prev and prev[0] != key[0]:
                rate = None
            if not prev or prev[0] != key[0] or key[1] != prev[1]:
                prev = key
            v = view(state, rate)
            html = fragment(v)
            said = announcement(v)
            if said != last_said:
                yield _event("announce", said)
                last_said = said
            if state["status"] != "running":
                yield _event("done", html)
                return
            if html != last_html:
                yield _event("status", html)
                last_html, quiet = html, 0.0
            await asyncio.sleep(POLL_SEC)
            quiet += POLL_SEC
            if quiet >= KEEPALIVE_SEC:
                yield ": keepalive\n\n"
                quiet = 0.0

    return StreamingResponse(
        stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )


def _event(name: str, data: str) -> str:
    lines = "\n".join(f"data: {line}" for line in data.splitlines() or [""])
    return f"event: {name}\n{lines}\n\n"
