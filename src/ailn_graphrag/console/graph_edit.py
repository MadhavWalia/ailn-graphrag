"""Graph edits in the console (M4 step 4, C03 "Edit"): DLS dialogs that say what an edit does
before it acts, then apply it through LightRAG's own flows (``Graph`` in ``ailn_graphrag.graph``,
under the store's write lock, LDR-0036) and go back to the same graph view with the result
selected.

A dialog is fetched into ``#dialog-slot`` (htmx) and opens itself; a form with errors comes back
in place (200, htmx swaps it); success answers ``HX-Redirect`` with a flash. The view to return
to is the page the dialog was opened from (htmx's ``HX-Current-URL``), kept only when it is this
store's Graph page. Deletes and merges ask for the name to be typed. While an ingest holds the
store, every dialog says the edit will wait for it (LD-27).
"""

from __future__ import annotations

from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from ailn_graphrag.graph import EntityNotFoundError, GraphEditError, RelationNotFoundError

from .stores import _fragment, _redirect

router = APIRouter(include_in_schema=False)

NAME_MAX = 300
TEXT_MAX = 4000
KINDS = ("entity", "new-entity", "delete-entity", "relation", "new-relation", "delete-relation", "merge")


def _back(request: Request, store: str, **changes: str | None) -> str:
    """The Graph view the dialog came from, with the selection changed (else the Graph page)."""
    base = f"/stores/{store}/graph"
    current = urlparse(request.headers.get("HX-Current-URL", "") or request.query_params.get("back", ""))
    params = dict(parse_qsl(current.query)) if current.path == base else {}
    for key in ("sel", "rsrc", "rtgt"):
        params.pop(key, None)
    params.update({k: v for k, v in changes.items() if v is not None})
    params.setdefault("label", changes.get("sel") or "*")
    return f"{base}?{urlencode(params)}"


def _start(request: Request, old: str, new: str | None) -> str | None:
    """The view's start after ``old`` was renamed or merged into ``new`` (or deleted: the whole
    graph), when the view started from it; otherwise the start stays as it was."""
    current = dict(parse_qsl(urlparse(request.headers.get("HX-Current-URL", "")).query)).get("label")
    if current in (None, "", old):
        return new or "*"
    return None


async def _context(request: Request, store: str) -> dict[str, Any]:
    running = (await request.app.state.rag.running_count()).get(store, 0)
    return {"store": store, "running": running, "errors": {}, "form": {}}


def _render(request: Request, kind: str, context: dict[str, Any]) -> Response:
    return request.app.state.console.templates.TemplateResponse(
        request, "_graph_dialog.html", {**context, "kind": kind}
    )


def _again(request: Request, kind: str, context: dict[str, Any]) -> Response:
    return _fragment(request, "_graph_dialog.html", {**context, "kind": kind}, target="#graph-dialog")


def _clean(value: Any, limit: int) -> str:
    return str(value or "").strip()[:limit]


@router.get("/stores/{store}/graph/edit/{kind}")
async def dialog(request: Request, store: str, kind: str) -> Response:
    if kind not in KINDS:
        return Response(status_code=404)
    q = request.query_params
    graph = (await request.app.state.rag.store(store)).graph
    context = await _context(request, store)
    try:
        if kind in ("entity", "delete-entity"):
            e = await graph.entity(q.get("name", ""))
            context["entity"] = e
            context["form"] = {"name": e.name, "type": e.entity_type or "", "description": e.description or ""}
            context["relations"] = e.degree
        elif kind in ("relation", "delete-relation"):
            r = await graph.relation(q.get("src", ""), q.get("tgt", ""))
            context["relation"] = r
            context["form"] = {"keywords": r.keywords or "", "description": r.description or "", "weight": r.weight}
        elif kind == "new-relation":
            context["form"] = {"source": q.get("src", ""), "target": q.get("tgt", ""), "weight": "1"}
        elif kind == "new-entity":
            context["form"] = {"name": q.get("name", "")}
        elif kind == "merge":
            a, b = q.get("a", ""), q.get("b", "")
            context["form"] = {"a": a, "b": b, "survivor": a}
            if a and b:
                context["left"], context["right"] = await graph.entity(a), await graph.entity(b)
    except (EntityNotFoundError, RelationNotFoundError):
        context["gone"] = True
    return _render(request, kind, context)


@router.get("/stores/{store}/graph/edit-check")
async def check_name(request: Request, store: str, name: str = "") -> Response:
    """Whether a name is taken (the create and rename fields say so as you type)."""
    text = _clean(name, NAME_MAX)
    graph = (await request.app.state.rag.store(store)).graph
    return JSONResponse({"name": text, "exists": bool(text) and await graph.entity_exists(text)})


@router.post("/stores/{store}/graph/edit/{kind}")
async def apply(request: Request, store: str, kind: str) -> Response:
    if kind not in KINDS:
        return Response(status_code=404)
    data = await request.form()
    graph = (await request.app.state.rag.store(store)).graph
    context = await _context(request, store)
    form = {k: _clean(v, TEXT_MAX) for k, v in data.items()}
    context["form"] = form
    errors: dict[str, str] = {}
    context["errors"] = errors
    try:
        if kind == "entity":
            old = form.get("old", "")
            context["entity"] = await graph.entity(old)
            name = form.get("name", "")[:NAME_MAX]
            if not name:
                errors["name"] = "Enter a name."
            if not form.get("description"):
                errors["description"] = "Enter a description; LightRAG keeps one for every entity."
            merge = data.get("merge") == "on"
            if name and name != old and await graph.entity_exists(name) and not merge:
                errors["name"] = (
                    f"{name} already exists. Check Merge Into It to combine the two, or choose another name."
                )
                context["clash"] = name
            if errors:
                return _again(request, kind, context)
            fields = {"entity_type": form.get("type") or "UNKNOWN", "description": form["description"]}
            if name != old:
                fields["entity_name"] = name
            await graph.edit_entity(old, fields, allow_rename=True, allow_merge=merge, merged_by="console")
            heading = (
                f"{old} merged into {name}."
                if merge and name != old
                else (f"{old} renamed to {name}." if name != old else f"{name} saved.")
            )
            return _redirect(
                request, _back(request, store, sel=name, label=_start(request, old, name)), "success", heading
            )
        if kind == "new-entity":
            name = form.get("name", "")[:NAME_MAX]
            if not name:
                errors["name"] = "Enter a name."
            elif await graph.entity_exists(name):
                errors["name"] = f"{name} already exists. Choose another name, or edit {name}."
            if not form.get("description"):
                errors["description"] = "Enter a description; LightRAG refuses an entity without one."
            if errors:
                return _again(request, kind, context)
            await graph.create_entity(
                name, {"entity_type": form.get("type") or "UNKNOWN", "description": form["description"]}
            )
            return _redirect(request, _back(request, store, sel=name, label=name), "success", f"{name} created.")
        if kind == "delete-entity":
            name = form.get("old", "")
            context["entity"] = e = await graph.entity(name)
            context["relations"] = e.degree
            if form.get("confirm", "") != name:
                errors["confirm"] = f"Type {name} exactly to confirm."
                return _again(request, kind, context)
            await graph.delete_entity(name)
            return _redirect(
                request,
                _back(request, store, label=_start(request, name, None)),
                "success",
                f"{name} deleted.",
                f"Its {e.degree} relation{'' if e.degree == 1 else 's'} went with it.",
            )
        if kind in ("relation", "new-relation"):
            src, tgt = form.get("source", ""), form.get("target", "")
            if kind == "relation":
                context["relation"] = await graph.relation(src, tgt)
            else:
                for key, name in (("source", src), ("target", tgt)):
                    if not name:
                        errors[key] = "Enter an entity's name."
                    elif not await graph.entity_exists(name):
                        errors[key] = f"No entity named {name}. Create it first, or check the spelling."
                if src and src == tgt:
                    errors["target"] = "Choose a different entity: a relation joins two."
            if not form.get("description"):
                errors["description"] = "Enter a description; LightRAG refuses a relation without one."
            try:
                weight = float(form.get("weight") or 1)
                if weight <= 0:
                    raise ValueError
            except ValueError:
                errors["weight"] = "Enter a number above 0, such as 1 or 2.5."
                weight = 1.0
            if errors:
                return _again(request, kind, context)
            fields = {"keywords": form.get("keywords", ""), "description": form["description"], "weight": weight}
            if kind == "relation":
                await graph.edit_relation(src, tgt, fields)
                heading = f"The relation between {src} and {tgt} saved."
            else:
                await graph.create_relation(src, tgt, fields)
                heading = f"The relation between {src} and {tgt} created."
            return _redirect(request, _back(request, store, rsrc=src, rtgt=tgt), "success", heading)
        if kind == "delete-relation":
            src, tgt = form.get("source", ""), form.get("target", "")
            await graph.delete_relation(src, tgt)
            return _redirect(
                request, _back(request, store, sel=src), "success", f"The relation between {src} and {tgt} deleted."
            )
        if kind == "merge":
            a, b = form.get("a", ""), form.get("b", "")
            if not b:
                errors["b"] = "Enter the name of the entity to merge with."
            elif b == a:
                errors["b"] = "Choose a different entity."
            elif not await graph.entity_exists(b):
                errors["b"] = f"No entity named {b}."
            if errors:
                context["left"] = await graph.entity(a)
                return _again(request, kind, context)
            context["left"], context["right"] = await graph.entity(a), await graph.entity(b)
            survivor = form.get("survivor") if form.get("survivor") in (a, b) else a
            loser = b if survivor == a else a
            form["survivor"] = survivor
            if form.get("step") != "confirm":  # step 1 → step 2: no error before an attempt (DLS)
                return _again(request, kind, context)
            if form.get("confirm", "") != survivor:
                errors["confirm"] = f"Type {survivor} exactly to confirm."
                return _again(request, kind, context)
            await graph.merge_entities([loser], into=survivor, merged_by="console")
            return _redirect(
                request,
                _back(request, store, sel=survivor, label=_start(request, loser, survivor)),
                "success",
                f"{loser} merged into {survivor}.",
                "Its relations moved to the merged entity.",
            )
    except (EntityNotFoundError, RelationNotFoundError):
        context["gone"] = True
        return _again(request, kind, context)
    except GraphEditError as exc:
        errors["form"] = str(exc)
        return _again(request, kind, context)
    return Response(status_code=404)
