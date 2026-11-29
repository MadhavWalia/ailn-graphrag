"""Runs (M3 steps 2–4): the store's runs in views and pages, and one run's page, live.

While the run goes, the page holds an SSE connection (htmx-ext-sse) that sends the status block
as an HTML fragment whenever it changes (``status``), a short sentence for screen readers when
the phase or status changes (``announce``), and the final block (``done``), after which the
connection closes. The state comes from ``Ingestor.run_status``, polled as the API's events do
(LDR-0044).
"""

from __future__ import annotations

import asyncio
import math
import time
from datetime import UTC, date, datetime, timedelta
from datetime import time as clock
from html import escape
from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, Request
from fastapi.responses import Response, StreamingResponse

from ailn_graphrag.lightrag_import.runner import PHASES

from .web import error_response, flash, render, shell

router = APIRouter(include_in_schema=False)
POLL_SEC = 1.0
KEEPALIVE_SEC = 15.0
VIEWS = {"all": "All", "running": "Running", "finished": "Finished", "failed": "Failed"}
PER_PAGE = (10, 25, 50, 100)
DOC_STATUSES = ("processed", "processed with blocks", "failed", "skipped", "pending", "processing")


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


def paging(total: int, page: int, per: int) -> dict[str, Any]:
    """Pagination numbers (DLS Pagination): the range shown, the pages, the ends."""
    per = per if per in PER_PAGE else 25
    pages = max(1, math.ceil(total / per))
    page = min(max(1, page), pages)
    start = (page - 1) * per
    return {
        "page": page,
        "pages": pages,
        "per": per,
        "total": total,
        "offset": start,
        "first": start + 1 if total else 0,
        "last": min(start + per, total),
    }


def date_range(start: str | None, end: str | None) -> tuple[tuple[datetime | None, datetime | None], str | None]:
    """The Started between filter: ``YYYY-MM-DD`` days, both ends included (UTC). A date that isn't
    one, or an end before the start, gives a message and no filter."""
    parsed: list[date | None] = []
    for raw in (start, end):
        text = (raw or "").strip()
        if not text:
            parsed.append(None)
            continue
        try:
            parsed.append(date.fromisoformat(text))
        except ValueError:
            return (None, None), f"Enter dates as year-month-day, such as {datetime.now(UTC).date().isoformat()}."
    first, last = parsed
    if first and last and last < first:
        return (None, None), "The end date is before the start date. Swap them, or change one."
    since = datetime.combine(first, clock.min, tzinfo=UTC) if first else None
    until = datetime.combine(last + timedelta(days=1), clock.min, tzinfo=UTC) if last else None
    return (since, until), None


def _int(value: str | None, default: int) -> int:
    try:
        return int(value) if value is not None else default
    except ValueError:
        return default


@router.get("/stores/{store}/runs")
async def runs_page(request: Request, store: str) -> Response:
    context = await shell(request, store)
    if context["shell_problem"]:
        return await error_response(request, 503, "database")
    if context["current_store"] != store:
        return await error_response(request, 404, "store_not_found")
    q = request.query_params
    view_name = q.get("view", "all") if q.get("view") in VIEWS else "all"
    handle = await request.app.state.rag.store(store)
    per = _int(q.get("per"), 25)
    dates, date_error = date_range(q.get("from"), q.get("to"))
    since, until = dates
    _, total = await handle.run_summaries(view=view_name, limit=1, offset=0, since=since, until=until)
    pg = paging(total, _int(q.get("page"), 1), per)
    rows, _ = await handle.run_summaries(view=view_name, limit=pg["per"], offset=pg["offset"], since=since, until=until)
    typed = {"from": (q.get("from") or "").strip()[:10], "to": (q.get("to") or "").strip()[:10]}

    def link(**changes: Any) -> str:
        params = {"view": view_name, "per": pg["per"], "page": pg["page"], **typed, **changes}
        if params["view"] == "all":
            params.pop("view")
        return f"/stores/{store}/runs?{urlencode({k: v for k, v in params.items() if v not in ('', None)})}"

    return render(
        request,
        "runs.html",
        {
            "current_area": "runs",
            "store": store,
            "views": VIEWS,
            "view": view_name,
            "rows": rows,
            "pg": pg,
            "link": link,
            "per_page": PER_PAGE,
            "live": any(r["status"] == "running" for r in rows),
            "dates": typed,
            "date_error": date_error,
            "dated": bool(since or until),
            "failed_total": total if view_name == "failed" and not date_error else 0,
        },
        shell_context=context,
    )


async def detail(request: Request, store: str, run_id: str, state: dict[str, Any]) -> dict[str, Any]:
    """What a run's page shows below its status: actions, documents (filtered and paged), log."""
    q = request.query_params
    out: dict[str, Any] = {"store": store, "run_id": run_id}
    if state["status"] == "running":
        out["log"] = await request.app.state.rag.ingestor.pipeline_history(run_id) or []
        return out
    report = await request.app.state.rag.ingestor.get_run(run_id)
    docs = [
        {**d.__dict__, "shown_status": "processed with blocks" if d.status == "processed" and d.blocks else d.status}
        for d in report.documents
    ]
    present = [s for s in DOC_STATUSES if any(d["shown_status"] == s for d in docs)]
    present += sorted({d["shown_status"] for d in docs} - set(present))
    chosen = [s for s in q.getlist("status") if s in present]
    shown = [d for d in docs if not chosen or d["shown_status"] in chosen]
    pg = paging(len(shown), _int(q.get("page"), 1), _int(q.get("per"), 50))
    out.update(
        docs=shown[pg["offset"] : pg["offset"] + pg["per"]],
        doc_total=len(docs),
        statuses=present,
        chosen=chosen,
        dpg=pg,
        per_page=PER_PAGE,
        failed=sum(d["status"] == "failed" for d in docs),
        blocked=[d["doc_id"] for d in docs if d["blocks"] and not d["redacted"]],
    )

    def link(**changes: Any) -> str:
        params: list[tuple[str, Any]] = [("status", s) for s in chosen] + [("per", pg["per"]), ("page", pg["page"])]
        params = [(k, v) for k, v in params if k not in changes] + list(changes.items())
        return f"/stores/{store}/runs/{run_id}?{urlencode(params)}#documents"

    out["dlink"] = link
    return out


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
        request,
        "run.html",
        {
            "current_area": "runs",
            "run": state,
            "v": v,
            "deletable": await request.app.state.rag.ingestor.is_failed(run_id),
            **await detail(request, store, run_id, state),
        },
        shell_context=context,
    )


@router.get("/stores/{store}/runs/{run_id}/dialog/cancel")
async def cancel_dialog(request: Request, store: str, run_id: str) -> Response:
    state = await _state(request, store, run_id)
    if state is None:
        return await error_response(request, 404, "not_found")
    return request.app.state.console.templates.TemplateResponse(
        request, "_dialog_cancel.html", {"store": store, "run": state, "kind": state.get("kind") or "ingest"}
    )


@router.post("/stores/{store}/runs/{run_id}/cancel")
async def cancel(request: Request, store: str, run_id: str) -> Response:
    state = await _state(request, store, run_id)
    if state is None:
        return await error_response(request, 404, "not_found")
    result = await request.app.state.rag.cancel_run(run_id)
    response = Response(status_code=204, headers={"HX-Redirect": f"/stores/{store}/runs/{run_id}"})
    if result == "not_running":
        flash(request, response, "information", "The run had already ended.")
    elif state.get("kind") == "import":
        flash(
            request,
            response,
            "information",
            "Cancel requested.",
            "The import stops between writes; start it again to continue it.",
        )
    else:
        flash(
            request,
            response,
            "information",
            "Cancel requested.",
            "The run stops after the documents in progress; documents it hadn't finished end failed.",
        )
    return response


@router.post("/stores/{store}/runs/delete-failed")
async def delete_failed(request: Request, store: str) -> Response:
    """Delete the runs the Failed view lists, within the dates it shows (history only)."""
    form = await request.form()
    dates, date_error = date_range(str(form.get("from") or "") or None, str(form.get("to") or "") or None)
    typed = {k: str(form.get(k) or "").strip()[:10] for k in ("from", "to")}
    back = f"/stores/{store}/runs?{urlencode({'view': 'failed', **{k: v for k, v in typed.items() if v}})}"
    response = Response(status_code=204, headers={"HX-Redirect": back})
    if date_error:
        flash(request, response, "caution", "Nothing was deleted.", date_error)
        return response
    handle = await request.app.state.rag.store(store)
    from ailn_graphrag.ingest.runs import FailedRunsChangedError

    try:
        n = await handle.delete_failed_runs(
            since=dates[0], until=dates[1], expected=_int(str(form["expected"]), -1) if form.get("expected") else None
        )
    except FailedRunsChangedError:
        flash(
            request,
            response,
            "caution",
            "Nothing was deleted: the failed runs changed.",
            "Check the list and try again.",
        )
        return response
    if n:
        flash(
            request,
            response,
            "success",
            f"Deleted {n:,} failed run{'' if n == 1 else 's'}.",
            "Their documents are still in the store, on the Documents page.",
        )
    else:
        flash(request, response, "information", "There were no failed runs to delete.")
    return response


@router.post("/stores/{store}/runs/{run_id}/delete")
async def delete_one(request: Request, store: str, run_id: str) -> Response:
    """Delete one failed run (history only), then go to the Failed runs."""
    state = await _state(request, store, run_id)
    if state is None:
        return await error_response(request, 404, "not_found")
    handle = await request.app.state.rag.store(store)
    if not await handle.delete_run(run_id):
        response = Response(status_code=204, headers={"HX-Redirect": f"/stores/{store}/runs/{run_id}"})
        flash(request, response, "caution", "The run wasn't deleted.", "Only a failed run can be deleted.")
        return response
    response = Response(status_code=204, headers={"HX-Redirect": f"/stores/{store}/runs?view=failed"})
    flash(request, response, "success", "Run deleted.", "Its documents are still in the store, on the Documents page.")
    return response


@router.post("/stores/{store}/runs/{run_id}/retry-failed")
async def retry_failed(request: Request, store: str, run_id: str) -> Response:
    if await _state(request, store, run_id) is None:
        return await error_response(request, 404, "not_found")
    handle = await request.app.state.rag.store(store)
    new = await handle.retry_failed(started_by="console", background=True)
    return Response(status_code=204, headers={"HX-Redirect": f"/stores/{store}/runs/{new}"})


@router.post("/stores/{store}/runs/{run_id}/retry-redacted")
async def retry_redacted(request: Request, store: str, run_id: str) -> Response:
    state = await _state(request, store, run_id)
    if state is None:
        return await error_response(request, 404, "not_found")
    report = await request.app.state.rag.ingestor.get_run(run_id)
    blocked = [d.doc_id for d in report.documents if d.blocks and not d.redacted]
    if not blocked:
        response = Response(status_code=204, headers={"HX-Redirect": f"/stores/{store}/runs/{run_id}"})
        flash(request, response, "information", "No documents in this run have blocks to retry.")
        return response
    handle = await request.app.state.rag.store(store)
    new = await handle.retry_redacted(blocked, started_by="console", background=True)
    return Response(status_code=204, headers={"HX-Redirect": f"/stores/{store}/runs/{new}"})


@router.get("/stores/{store}/runs/{run_id}/live")
async def run_live(request: Request, store: str, run_id: str) -> Response:
    if await _state(request, store, run_id) is None:
        return Response(status_code=404)
    templates = request.app.state.console.templates

    def fragment(v: dict[str, Any], more: dict[str, Any] | None = None) -> str:
        return templates.get_template("_run_status.html").render(
            {"v": v, "store": store, "run_id": run_id, **(more or {})}
        )

    async def stream() -> Any:
        last_html = last_said = None
        quiet = 0.0
        prev: tuple[str, int, float] | None = None
        rate: float | None = None
        seen: list[str] = await request.app.state.rag.ingestor.pipeline_history(run_id) or []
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
                yield _event("done", fragment(v, await detail(request, store, run_id, state)))
                return
            lines = await request.app.state.rag.ingestor.pipeline_history(run_id) or []
            new = _new_lines(lines, seen)
            if new:
                yield _event("log", "\n".join(escape(line) for line in new) + "\n")
                seen = lines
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


def _new_lines(lines: list[str], seen: list[str]) -> list[str]:
    """Lines of LightRAG's log not sent yet. The log is a trimmed tail, so new lines are those
    after the last line already sent; if that line is gone, the whole tail is new."""
    if not seen:
        return lines
    last = seen[-1]
    for i in range(len(lines) - 1, -1, -1):
        if lines[i] == last:
            return lines[i + 1 :]
    return lines
