"""Graph → Resolve, Merges, Aliases and Legend (C05, M5): finding and reviewing duplicates, the merge
log with undo, the alias table with the glossary import, and the legend editor with type mapping.

Every change is an htmx POST (CSRF in its header); a change that spends model calls, merges or
retypes many entities is confirmed in a DLS dialog first, with its scope. Forms sent back with
errors re-render in place (200, ``HX-Retarget``); success redirects with a flash.
"""

from __future__ import annotations

from typing import Annotated, Any
from urllib.parse import urlencode

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import JSONResponse, RedirectResponse, Response

from ailn_graphrag.entity import AliasError, GlossaryError
from ailn_graphrag.entity.legend import SLOTS, LegendError, LegendType, default_types, type_key
from ailn_graphrag.entity.resolution import SOURCES, DecisionError, ResolutionBusyError
from ailn_graphrag.graph import EntityNotFoundError, GraphEditError, MergeUndoError

from .documents import _context
from .graph import suggestions
from .runs import PER_PAGE, _int, paging
from .stores import _fragment, _redirect
from .web import flash, render

router = APIRouter(include_in_schema=False)

SOURCE_LABELS = {
    "alias": ("Aliases", "An alias and the entity it means both exist."),
    "acronym": ("Acronyms", "Initials that are another entity's name, like CHC."),
    "name": ("Names", "The same name apart from case, spacing or a plural, or spelled alike."),
    "meaning": ("Meaning", "Described alike, from the stored entity vectors. No model calls."),
}
COLOURS = {
    1: "Blue",
    2: "Green",
    3: "Violet",
    4: "Orange",
    5: "Magenta",
    6: "Sienna",
    7: "Turquoise",
    8: "Red",
    # The second palette (LDR-0058): drawn as hollow rings, so "ring" is part of the name.
    9: "Jade ring",
    10: "Cobalt ring",
    11: "Cerulean ring",
    12: "Rust ring",
    13: "Periwinkle ring",
    14: "Fuchsia ring",
    15: "Purple ring",
    16: "Raspberry ring",
}
DECISIONS = {"pending": "To Review", "accepted": "Merged", "rejected": "Not the Same", "stale": "Out of Date"}
GLOSSARY_MAX = 5_000_000
PICK_MAX = 10  # entities in one merge made by hand
NAME_MAX = 300


def _same_page(request: Request, path: str) -> str:
    """The page the action came from (its query kept), when it is ``path``; else ``path``."""
    from urllib.parse import urlsplit

    current = urlsplit(request.headers.get("HX-Current-URL") or "")
    if current.path != path:
        return path
    return f"{path}?{current.query}" if current.query else path


def _sub(area: str) -> dict[str, Any]:
    return {"current_area": "graph", "graph_tab": area}


# ---- Resolve ----------------------------------------------------------------------------------------


@router.get("/stores/{store}/graph/resolve")
async def resolve_page(request: Request, store: str) -> Response:
    context, problem = await _context(request, store)
    if problem:
        return problem
    handle = await request.app.state.rag.store(store)
    q = request.query_params
    scope = await handle.resolution.scope()
    jobs = await handle.resolution.jobs(10)
    job = None
    if q.get("job"):
        job = next((j for j in jobs if j.job_id == q["job"]), None)
        if job is None:
            try:
                job = await handle.resolution.job(q["job"])
            except LookupError:
                job = None
    elif jobs:
        job = jobs[0]
    out: dict[str, Any] = {
        **_sub("resolve"),
        "store": store,
        "scope": scope,
        "jobs": jobs,
        "job": job,
        "sources": SOURCE_LABELS,
        "decisions": DECISIONS,
    }
    if job is not None and job.status == "succeeded":
        decision = q.get("decision") if q.get("decision") in DECISIONS else "pending"
        per = _int(q.get("per"), 25)
        _, total = await handle.resolution.candidates(job.job_id, decision=decision, limit=1)
        pg = paging(total, _int(q.get("page"), 1), per)
        rows, _ = await handle.resolution.candidates(
            job.job_id, decision=decision, limit=pg["per"], offset=pg["offset"]
        )
        counts = {}
        for key in DECISIONS:
            _, counts[key] = await handle.resolution.candidates(job.job_id, decision=key, limit=1)

        def link(**changes: Any) -> str:
            params = {"job": job.job_id, "decision": decision, "per": pg["per"], "page": pg["page"], **changes}
            return f"/stores/{store}/graph/resolve?{urlencode(params)}"

        judged = len(await handle.resolution.judged_same(job.job_id)) if job.options.get("judge") else 0
        out.update(
            {
                "rows": rows,
                "pg": pg,
                "link": link,
                "per_page": PER_PAGE,
                "decision": decision,
                "counts": counts,
                "judged_same": judged,
            }
        )
    return render(request, "resolve.html", out, shell_context=context)


@router.post("/stores/{store}/graph/resolve/start")
async def resolve_start(request: Request, store: str) -> Response:
    form = await request.form()
    sources = [s for s in SOURCES if form.get(f"source-{s}") == "on"]
    judge = form.get("judge") == "on"
    back = f"/stores/{store}/graph/resolve"
    if not sources:
        return _redirect(request, back, "caution", "Choose at least one way to find duplicates.", "")
    handle = await request.app.state.rag.store(store)
    try:
        job_id = await handle.resolution.start(sources=sources, judge=judge, started_by="console")
    except ResolutionBusyError:
        return _redirect(request, back, "caution", "A search of this store is already running.", "Wait for it.")
    return Response(status_code=204, headers={"HX-Redirect": f"{back}?job={job_id}"})


@router.post("/stores/{store}/graph/resolve/{job_id}/accept-judged")
async def resolve_accept_judged(request: Request, store: str, job_id: str) -> Response:
    """Merge every open group the model called the same, into the name it would keep (confirmed first)."""
    handle = await request.app.state.rag.store(store)
    back = f"/stores/{store}/graph/resolve?job={job_id}"
    merged = failed = 0
    for cand in await handle.resolution.judged_same(job_id):
        try:
            await handle.resolution.decide(
                job_id, cand.group_id, "accept", canonical=cand.verdict["canonical"], decided_by="console"
            )
            merged += 1
        except DecisionError:
            failed += 1
    detail = f"{failed} couldn't be merged: they're marked out of date." if failed else "You can undo each in Merges."
    return _redirect(request, back, "success", f"Merged {merged} group{'' if merged == 1 else 's'}.", detail)


@router.post("/stores/{store}/graph/resolve/{job_id}/cancel")
async def resolve_cancel(request: Request, store: str, job_id: str) -> Response:
    handle = await request.app.state.rag.store(store)
    await handle.resolution.cancel(job_id)
    return _redirect(request, f"/stores/{store}/graph/resolve?job={job_id}", "information", "The search stopped.", "")


@router.get("/stores/{store}/graph/resolve/{job_id}/{group_id}")
async def resolve_group(request: Request, store: str, job_id: str, group_id: int) -> Response:
    context, problem = await _context(request, store)
    if problem:
        return problem
    handle = await request.app.state.rag.store(store)
    try:
        cand = await handle.resolution.candidate(job_id, group_id)
    except LookupError:
        return _redirect(request, f"/stores/{store}/graph/resolve", "caution", "That group isn't there.", "")
    entities = []
    for name in cand.names:
        try:
            entities.append({"name": name, "detail": await handle.graph.entity(name)})
        except EntityNotFoundError:
            entities.append({"name": name, "detail": None})
    back = request.query_params.get("back") or f"/stores/{store}/graph/resolve?job={job_id}"
    if not back.startswith(f"/stores/{store}/graph/resolve"):
        back = f"/stores/{store}/graph/resolve?job={job_id}"
    suggested = (cand.verdict or {}).get("canonical") or max(cand.names, key=len)
    return render(
        request,
        "resolve_group.html",
        {
            **_sub("resolve"),
            "store": store,
            "job_id": job_id,
            "cand": cand,
            "entities": entities,
            "back": back,
            "suggested": suggested,
            "sources": SOURCE_LABELS,
            "decisions": DECISIONS,
        },
        shell_context=context,
    )


@router.post("/stores/{store}/graph/resolve/{job_id}/{group_id}/decide")
async def resolve_decide(request: Request, store: str, job_id: str, group_id: int) -> Response:
    form = await request.form()
    action = str(form.get("action", ""))
    back = str(form.get("back") or f"/stores/{store}/graph/resolve?job={job_id}")
    if not back.startswith(f"/stores/{store}/graph/resolve"):
        back = f"/stores/{store}/graph/resolve?job={job_id}"
    here = f"/stores/{store}/graph/resolve/{job_id}/{group_id}?{urlencode({'back': back})}"
    handle = await request.app.state.rag.store(store)

    async def onward() -> str:
        """After a decision, the next group to review (strongest first), or the list when none is left."""
        nxt = await handle.resolution.next_pending(job_id, group_id)
        if nxt is None:
            return back
        return f"/stores/{store}/graph/resolve/{job_id}/{nxt}?{urlencode({'back': back})}"

    try:
        if action == "accept":
            canonical = str(form.get("canonical", ""))
            cand = await handle.resolution.decide(job_id, group_id, "accept", canonical=canonical, decided_by="console")
            others = [n for n in cand.names if n != canonical]
            return _redirect(
                request,
                await onward(),
                "success",
                f"{', '.join(others)} merged into {canonical}.",
                "You can undo it in Merges.",
            )
        if action == "reject":
            await handle.resolution.decide(job_id, group_id, "reject", decided_by="console")
            return _redirect(
                request,
                await onward(),
                "success",
                "Marked as not the same.",
                "You can review it again from Not the Same.",
            )
        if action == "reopen":
            await handle.resolution.decide(job_id, group_id, "reopen", decided_by="console")
            return _redirect(request, back, "success", "The group is back in To Review.", "")
        if action == "remove":
            name = str(form.get("name", ""))
            cand = await handle.resolution.decide(job_id, group_id, "remove", name=name, decided_by="console")
            if cand.decision == "rejected":
                return _redirect(request, back, "success", f"{name} taken out: nothing left to merge.", "")
            return _redirect(request, here, "success", f"{name} taken out of the group.", "")
    except DecisionError as exc:
        return _redirect(request, here, "caution", "That couldn't be done.", str(exc))
    return _redirect(request, here, "caution", "Choose what to do with the group.", "")


# ---- Merges -----------------------------------------------------------------------------------------


def _picks(values: list[str]) -> list[str]:
    """The entities picked for a merge, in order, without repeats or blanks, at most ``PICK_MAX``."""
    return list(dict.fromkeys(v.strip()[:NAME_MAX] for v in values if v.strip()))[:PICK_MAX]


def _merges_link(store: str, picks: list[str], **params: Any) -> str:
    query = urlencode([*(("pick", p) for p in picks), *params.items()], doseq=True)
    return f"/stores/{store}/graph/merges" + (f"?{query}" if query else "")


@router.get("/stores/{store}/graph/merges")
async def merges_page(request: Request, store: str) -> Response:
    """The merge log, and above it a picker: search entities, add them, then review and merge them."""
    context, problem = await _context(request, store)
    if problem:
        return problem
    handle = await request.app.state.rag.store(store)
    q = request.query_params
    picks = _picks(q.getlist("pick"))
    added = (q.get("add") or "").strip()[:NAME_MAX]
    add_error, did_you_mean = "", []
    if "add" in q:
        if not added:
            add_error = "Enter the name of an entity."
        elif added in picks:
            add_error = f"{added} is already picked."
        elif len(picks) >= PICK_MAX:
            add_error = f"One merge takes at most {PICK_MAX} entities."
        elif not await handle.graph.entity_exists(added):
            add_error = f"No entity is named {added}."
            did_you_mean = await handle.graph.briefs(
                [n for n in await suggestions(handle.graph, added, 6) if n not in picks]
            )
        else:
            return RedirectResponse(_merges_link(store, [*picks, added]), status_code=303)
    picked = await handle.graph.briefs(picks)  # an entity merged or deleted since is dropped
    gone = [p for p in picks if p not in {b["name"] for b in picked}]
    picks = [b["name"] for b in picked]
    per = _int(q.get("per"), 25)
    pg = paging(await handle.graph.merge_count(), _int(q.get("page"), 1), per)
    rows = await handle.graph.merges(limit=pg["per"], offset=pg["offset"])

    def link(**changes: Any) -> str:
        return _merges_link(store, picks, **{"per": pg["per"], "page": pg["page"], **changes})

    return render(
        request,
        "merges.html",
        {
            **_sub("merges"),
            "store": store,
            "rows": rows,
            "pg": pg,
            "link": link,
            "per_page": PER_PAGE,
            "picked": picked,
            "picks": picks,
            "gone": gone,
            "added": added if add_error else "",
            "add_error": add_error,
            "did_you_mean": did_you_mean,
            "pick_max": PICK_MAX,
            "without": lambda name: _merges_link(store, [p for p in picks if p != name]),
            "with_name": lambda name: _merges_link(store, picks, add=name),
            "review": f"/stores/{store}/graph/merges/review?{urlencode([('pick', p) for p in picks])}",
        },
        shell_context=context,
    )


@router.get("/stores/{store}/graph/merges/suggest")
async def merges_suggest(request: Request, store: str, q: str = "") -> Response:
    """Entity names like the text, each with its type and relation count, for the picker."""
    text = q.strip()[:NAME_MAX]
    handle = await request.app.state.rag.store(store)
    names = await suggestions(handle.graph, text, 10) if text else []
    return JSONResponse(await handle.graph.briefs(names))


@router.get("/stores/{store}/graph/merges/review")
async def merges_review(request: Request, store: str) -> Response:
    """The picked entities side by side, and the choice of the name that stays."""
    context, problem = await _context(request, store)
    if problem:
        return problem
    handle = await request.app.state.rag.store(store)
    entities = []
    for name in _picks(request.query_params.getlist("pick")):
        try:
            entities.append({"name": name, "detail": await handle.graph.entity(name)})
        except EntityNotFoundError:
            continue
    names = [e["name"] for e in entities]
    if len(entities) < 2:
        response = RedirectResponse(_merges_link(store, names), status_code=303)
        flash(
            request,
            response,
            "caution",
            "Pick at least two entities to merge.",
            "One of them may have been merged or deleted since.",
        )
        return response
    keep = request.query_params.get("keep")
    suggested = keep if keep in names else max(entities, key=lambda e: e["detail"].degree)["name"]
    return render(
        request,
        "merge_review.html",
        {
            **_sub("merges"),
            "store": store,
            "entities": entities,
            "names": names,
            "suggested": suggested,
            "back": _merges_link(store, names),
            "leave_out": {
                n: f"/stores/{store}/graph/merges/review?{urlencode([('pick', m) for m in names if m != n])}"
                for n in names
            },
            "most": max(entities, key=lambda e: e["detail"].degree)["name"],
        },
        shell_context=context,
    )


@router.post("/stores/{store}/graph/merges/merge")
async def merges_merge(request: Request, store: str) -> Response:
    """Merge the picked entities into the one chosen to stay; it is logged and can be undone."""
    form = await request.form()
    names = _picks([str(v) for v in form.getlist("pick")])
    canonical = str(form.get("canonical", ""))
    handle = await request.app.state.rag.store(store)
    review = f"/stores/{store}/graph/merges/review?{urlencode([('pick', n) for n in names])}"
    if canonical not in names:
        return _redirect(request, review, "caution", "Choose the name that stays.", "")
    missing = [n for n in names if not await handle.graph.entity_exists(n)]
    if missing:
        return _redirect(
            request,
            review,
            "caution",
            "The entities have changed.",
            f"{', '.join(missing)} {'isn’t' if len(missing) == 1 else 'aren’t'} in {store} any more. Check the rest and merge again.",
        )
    others = [n for n in names if n != canonical]
    try:
        await handle.graph.merge_entities(others, into=canonical, merged_by="console")
    except (GraphEditError, EntityNotFoundError, ValueError) as exc:
        return _redirect(request, review, "caution", "The merge couldn't be done.", str(exc))
    return _redirect(
        request,
        f"/stores/{store}/graph/merges",
        "success",
        f"{', '.join(others)} merged into {canonical}.",
        "Their relations moved to it and their names became its aliases. You can undo it below.",
    )


@router.post("/stores/{store}/graph/merges/{merge_id}/undo")
async def merges_undo(request: Request, store: str, merge_id: str) -> Response:
    handle = await request.app.state.rag.store(store)
    back = _same_page(request, f"/stores/{store}/graph/merges")
    try:
        merge = await handle.graph.undo_merge(merge_id, undone_by="console")
    except (MergeUndoError, LookupError) as exc:
        return _redirect(request, back, "caution", "The merge can't be undone.", str(exc))
    return _redirect(
        request,
        back,
        "success",
        f"Undone: {', '.join(merge.sources)} are back.",
        f"Their relations are restored and {merge.target} has its own fields again.",
    )


# ---- Aliases ----------------------------------------------------------------------------------------


@router.get("/stores/{store}/graph/aliases")
async def aliases_page(request: Request, store: str) -> Response:
    context, problem = await _context(request, store)
    if problem:
        return problem
    handle = await request.app.state.rag.store(store)
    q = request.query_params
    text = (q.get("q") or "").strip()[:200]
    everything = await handle.aliases.list()
    shown = [
        a for a in everything if text.casefold() in a.alias.casefold() or text.casefold() in a.canonical.casefold()
    ]
    per = _int(q.get("per"), 25)
    pg = paging(len(shown), _int(q.get("page"), 1), per)

    def link(**changes: Any) -> str:
        params = {"q": text, "per": pg["per"], "page": pg["page"], **changes}
        return f"/stores/{store}/graph/aliases?{urlencode({k: v for k, v in params.items() if v not in ('', None)})}"

    return render(
        request,
        "aliases.html",
        {
            **_sub("aliases"),
            "store": store,
            "rows": shown[pg["offset"] : pg["offset"] + pg["per"]],
            "total": len(everything),
            "q": text,
            "pg": pg,
            "link": link,
            "per_page": PER_PAGE,
            "form": {},
            "errors": {},
        },
        shell_context=context,
    )


@router.post("/stores/{store}/graph/aliases/add")
async def aliases_add(request: Request, store: str) -> Response:
    form = await request.form()
    alias, canonical = str(form.get("alias", "")).strip()[:300], str(form.get("canonical", "")).strip()[:300]
    errors = {}
    if not alias:
        errors["alias"] = "Enter the alias: the other name."
    if not canonical:
        errors["canonical"] = "Enter the entity it means."
    handle = await request.app.state.rag.store(store)
    if not errors:
        try:
            await handle.aliases.add(alias, canonical, created_by="console")
        except AliasError as exc:
            errors["alias"] = f"{alias}: {exc}."
    if errors:
        return _fragment(
            request,
            "_alias_form.html",
            {"store": store, "form": {"alias": alias, "canonical": canonical}, "errors": errors},
            target="#alias-form",
        )
    return _redirect(
        request,
        f"/stores/{store}/graph/aliases",
        "success",
        f"{alias} now means {canonical}.",
        "Documents ingested from now on use it.",
    )


@router.post("/stores/{store}/graph/aliases/remove")
async def aliases_remove(request: Request, store: str) -> Response:
    form = await request.form()
    alias = str(form.get("alias", ""))
    handle = await request.app.state.rag.store(store)
    await handle.aliases.remove(alias)
    back = _same_page(request, f"/stores/{store}/graph/aliases")
    return _redirect(request, back, "success", f"{alias} is no longer an alias.", "")


@router.post("/stores/{store}/graph/aliases/import")
async def aliases_import(
    request: Request,
    store: str,
    glossary: Annotated[UploadFile | None, File()] = None,
    apply: Annotated[str, Form()] = "",
    text: Annotated[str, Form()] = "",
    fmt: Annotated[str, Form()] = "",
) -> Response:
    """A glossary file: first the plan (what would change), then Import (the plan's text again)."""
    if glossary is not None and glossary.filename:
        raw = await glossary.read(GLOSSARY_MAX + 1)
        name = glossary.filename.lower()
        fmt = "yaml" if name.endswith((".yaml", ".yml")) else "csv"
        if len(raw) > GLOSSARY_MAX:
            return _import_result(request, store, None, "The file is larger than 5 MB.", "", fmt)
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            return _import_result(request, store, None, "The file isn't UTF-8 text.", "", fmt)
    if not text.strip():
        return _import_result(request, store, None, "Choose a CSV or YAML glossary file.", "", fmt or "csv")
    handle = await request.app.state.rag.store(store)
    try:
        plan = await handle.aliases.import_glossary(
            text=text, fmt=fmt or "csv", apply=apply == "yes", created_by="console"
        )
    except GlossaryError as exc:
        return _import_result(request, store, None, str(exc), "", fmt)
    if plan.applied:
        return _redirect(
            request,
            f"/stores/{store}/graph/aliases",
            "success",
            f"Imported {len(plan.added)} alias{'' if len(plan.added) == 1 else 'es'}.",
            f"{len(plan.refused)} refused." if plan.refused else "",
        )
    return _import_result(request, store, plan, None, text, fmt or "csv")


def _import_result(request: Request, store: str, plan: Any, error: str | None, text: str, fmt: str) -> Response:
    return request.app.state.console.templates.TemplateResponse(
        request, "_glossary_plan.html", {"store": store, "plan": plan, "error": error, "text": text, "fmt": fmt}
    )


# ---- Legend -----------------------------------------------------------------------------------------


@router.get("/stores/{store}/graph/legend")
async def legend_page(request: Request, store: str) -> Response:
    context, problem = await _context(request, store)
    if problem:
        return problem
    handle = await request.app.state.rag.store(store)
    types = await handle.legend.get()
    start = request.query_params.get("start") == "lightrag"
    rows = default_types() if (start or not types) else types
    return render(
        request,
        "legend.html",
        {
            **_sub("legend"),
            "store": store,
            **_legend_context(rows, await handle.legend.types_in_graph(), saved=bool(types), draft=start or not types),
            "errors": {},
        },
        shell_context=context,
    )


def _legend_context(rows: list[LegendType], in_graph: list[dict[str, Any]], *, saved: bool, draft: bool) -> dict:
    keys = {t.key for t in rows}
    return {
        "rows": rows,
        "slots": range(1, SLOTS + 1),
        "colours": COLOURS,
        "saved": saved,
        "draft": draft,
        "in_graph": in_graph,
        "unmapped": [r for r in in_graph if type_key(r["type"]) not in keys] if saved else [],
    }


@router.post("/stores/{store}/graph/legend/save")
async def legend_save(request: Request, store: str) -> Response:
    form = await request.form()
    rows = []
    for position, row in enumerate(form.getlist("row")):  # each row's fields carry its index (moves keep order)
        name, text = str(form.get(f"name-{row}", "")), str(form.get(f"description-{row}", ""))
        if not name.strip() and not text.strip():
            continue
        slot = str(form.get(f"slot-{row}", ""))
        rows.append(LegendType(name, text, int(slot) if slot.isdigit() else None, position))
    handle = await request.app.state.rag.store(store)
    try:
        await handle.legend.set(rows)
    except LegendError as exc:
        return _fragment(
            request,
            "_legend_form.html",
            {"store": store, **_legend_context(rows, [], saved=False, draft=True), "errors": {"legend": str(exc)}},
            target="#legend-form",
        )
    return _redirect(
        request,
        f"/stores/{store}/graph/legend",
        "success",
        "Legend saved.",
        "Documents extracted from now on use these types; map existing types below.",
    )


@router.post("/stores/{store}/graph/legend/map")
async def legend_map(request: Request, store: str) -> Response:
    form = await request.form()
    mapping = {
        str(k)[4:]: str(v) for k, v in form.multi_items() if str(k).startswith("map:") and str(v) not in ("", "keep")
    }
    back = f"/stores/{store}/graph/legend"
    if not mapping:
        return _redirect(request, back, "information", "Nothing to map.", "Choose a legend type for a type first.")
    handle = await request.app.state.rag.store(store)
    try:
        counts = await handle.legend.map_types(mapping, apply=True)
    except LegendError as exc:
        return _redirect(request, back, "caution", "The mapping couldn't be applied.", str(exc))
    n = sum(counts.values())
    return _redirect(request, back, "success", f"Retyped {n:,} entit{'y' if n == 1 else 'ies'}.", "")
