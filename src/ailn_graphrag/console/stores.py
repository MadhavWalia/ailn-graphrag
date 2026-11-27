"""Stores (M3 step 2): list, create, rename, clear, delete, and import a LightRAG folder.

Forms post through htmx (the CSRF header). A form with errors comes back re-rendered (422, with
``HX-Retarget`` to itself) holding the values, an error summary and each field's message; a form
that worked answers with ``HX-Redirect`` and a flash notification for the next page.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import Response

from ailn_graphrag.engine import StoreBusyError, StoreExistsError, StoreNotFoundError
from ailn_graphrag.engine.registry import STORE_NAME
from ailn_graphrag.lightrag_import import NotALightRagStoreError
from ailn_graphrag.lightrag_import.runner import ImportRefusedError

from .web import error_response, flash, render, shell

router = APIRouter(include_in_schema=False)

NAME_HINT = "Lowercase letters, numbers and hyphens, up to 63. It can't be changed later."
# LightRAG's storage keys in the import plan, in words.
STORAGE_NAMES = {
    "kv.full_docs": "Documents",
    "kv.text_chunks": "Chunks",
    "kv.doc_status": "Document statuses",
    "kv.full_entities": "Entities per document",
    "kv.full_relations": "Relations per document",
    "kv.entity_chunks": "Entity–chunk links",
    "kv.relation_chunks": "Relation–chunk links",
    "kv.llm_response_cache": "Model-call cache",
    "vdb.chunks": "Chunk vectors",
    "vdb.entities": "Entity vectors",
    "vdb.relationships": "Relation vectors",
    "graph.nodes": "Graph nodes",
    "graph.edges": "Graph edges",
}
LABEL_MAX = 200


def _fragment(request: Request, template: str, context: dict[str, Any], *, target: str, status: int = 200) -> Response:
    """A form re-rendered in place (its errors and values). 200, not 422: a form sent back with
    errors is an answer, not a failed request (no console error), and htmx swaps it as is."""
    response = request.app.state.console.templates.TemplateResponse(
        request, template, {**context, "csrf": None}, status_code=status
    )
    response.headers["HX-Retarget"] = target
    response.headers["HX-Reswap"] = "outerHTML"
    return response


def _redirect(request: Request, to: str, tone: str, heading: str, message: str = "") -> Response:
    response = Response(status_code=204, headers={"HX-Redirect": to})
    flash(request, response, tone, heading, message)
    return response


def _name_error(name: str) -> str | None:
    if not name:
        return "Enter a name for the store."
    if not STORE_NAME.fullmatch(name):
        return "Use 1–63 lowercase letters, numbers and hyphens, not starting or ending with a hyphen."
    return None


# ---- List and create ---------------------------------------------------------------------------


@router.get("/stores")
async def stores(request: Request) -> Response:
    context = await shell(request, None)
    rows = []
    if not context["shell_problem"]:
        rows = await request.app.state.rag.store_summaries()
        rows.sort(key=lambda r: r["record"].name)
    return render(request, "stores.html", {"rows": rows, "current_area": "stores"}, shell_context=context)


@router.get("/stores/new")
async def new_store(request: Request) -> Response:
    context = await shell(request, None)
    return render(
        request,
        "store_new.html",
        {"current_area": "stores", "form": {"name": "", "label": ""}, "errors": {}, "name_hint": NAME_HINT},
        shell_context=context,
    )


@router.post("/stores/new")
async def create_store(request: Request) -> Response:
    data = await request.form()
    form = {"name": str(data.get("name", "")).strip(), "label": str(data.get("label", "")).strip()}
    errors: dict[str, str] = {}
    if problem := _name_error(form["name"]):
        errors["name"] = problem
    if len(form["label"]) > LABEL_MAX:
        errors["label"] = f"Use {LABEL_MAX} characters or fewer."
    if not errors:
        try:
            await request.app.state.rag.create_store(form["name"], form["label"])
        except StoreExistsError:
            errors["name"] = f"A store named {form['name']} already exists. Choose another name."
    if errors:
        return _fragment(
            request,
            "_store_form.html",
            {"form": form, "errors": errors, "name_hint": NAME_HINT},
            target="#store-form",
        )
    return _redirect(request, f"/stores/{form['name']}", "success", f"Store {form['name']} created.")


# ---- Rename, clear, delete (dialogs) -------------------------------------------------------------


async def _scope(request: Request, store: str) -> dict[str, Any]:
    """What clearing or deleting a store removes, for the dialog."""
    rag = request.app.state.rag
    summary = next((s for s in await rag.store_summaries() if s["record"].name == store), None)
    if summary is None:
        raise StoreNotFoundError(store)
    handle = await rag.store(store)
    return {
        "store": store,
        "label": summary["record"].label,
        "documents": summary["documents"],
        "entities": len(await handle.graph.all_labels()),
        "running": (await rag.running_count()).get(store, 0),
    }


@router.get("/stores/{store}/dialog/{kind}")
async def dialog(request: Request, store: str, kind: str) -> Response:
    if kind not in ("label", "clear", "delete"):
        return await error_response(request, 404, "not_found")
    scope = await _scope(request, store)
    return request.app.state.console.templates.TemplateResponse(
        request, f"_dialog_{kind}.html", {**scope, "form": {"label": scope["label"]}, "errors": {}}
    )


@router.post("/stores/{store}/label")
async def relabel(request: Request, store: str) -> Response:
    label = str((await request.form()).get("label", "")).strip()
    if len(label) > LABEL_MAX:
        scope = await _scope(request, store)
        return _fragment(
            request,
            "_dialog_label.html",
            {**scope, "form": {"label": label}, "errors": {"label": f"Use {LABEL_MAX} characters or fewer."}},
            target=f"#dialog-label-{store}",
        )
    await request.app.state.rag.relabel_store(store, label)
    return _redirect(request, "/stores", "success", f"Label of {store} changed.")


async def _confirmed(request: Request, store: str, kind: str) -> tuple[dict[str, Any], dict[str, str], Any]:
    data = await request.form()
    scope = await _scope(request, store)
    errors = {}
    if str(data.get("confirm", "")).strip() != store:
        errors["confirm"] = f"Type {store} exactly to confirm."
    return scope, errors, data


@router.post("/stores/{store}/clear")
async def clear(request: Request, store: str) -> Response:
    scope, errors, data = await _confirmed(request, store, "clear")
    cache = data.get("delete_llm_cache") == "on"
    if not errors:
        try:
            await request.app.state.rag.clear_store(store, delete_llm_cache=cache)
        except StoreBusyError:
            errors["confirm"] = f"{store} is busy with a run. Wait for it to finish, or cancel it, then clear it."
    if errors:
        return _fragment(
            request,
            "_dialog_clear.html",
            {**scope, "errors": errors, "typed": data.get("confirm", ""), "cache": cache},
            target=f"#dialog-clear-{store}",
        )
    return _redirect(
        request,
        "/stores",
        "success",
        f"Store {store} cleared.",
        "Its documents, graph and vectors are gone; its runs stay.",
    )


@router.post("/stores/{store}/delete")
async def delete(request: Request, store: str) -> Response:
    scope, errors, data = await _confirmed(request, store, "delete")
    if not errors:
        try:
            await request.app.state.rag.delete_store(store)
        except StoreBusyError:
            errors["confirm"] = f"{store} is busy with a run. Wait for it to finish, or cancel it, then delete it."
    if errors:
        return _fragment(
            request,
            "_dialog_delete.html",
            {**scope, "errors": errors, "typed": data.get("confirm", "")},
            target=f"#dialog-delete-{store}",
        )
    response = _redirect(request, "/stores", "success", f"Store {store} deleted.")
    if request.cookies.get("ailn_store") == store:
        response.delete_cookie("ailn_store", path="/")
    return response


# ---- Import a LightRAG folder ------------------------------------------------------------------


def _import_form(data: Any) -> dict[str, Any]:
    return {
        "folder": str(data.get("folder", "")).strip(),
        "store": str(data.get("store", "")).strip(),
        "label": str(data.get("label", "")).strip(),
        "re_embed": data.get("re_embed") == "on",
    }


def _token(form: dict[str, Any], fingerprint: str) -> str:
    """Ties "Start Import" to the plan shown: the same inputs and the same folder contents."""
    raw = f"{form['folder']}\0{form['store']}\0{form['re_embed']}\0{fingerprint}"
    return hashlib.sha256(raw.encode()).hexdigest()[:24]


@router.get("/stores/import")
async def import_page(request: Request) -> Response:
    context = await shell(request, None)
    return render(
        request,
        "store_import.html",
        {
            "current_area": "stores",
            "form": {"folder": "", "store": "", "label": "", "re_embed": False},
            "errors": {},
            "plan": None,
            "name_hint": NAME_HINT,
        },
        shell_context=context,
    )


async def _plan_or_errors(request: Request, form: dict[str, Any]) -> tuple[Any, dict[str, str]]:
    errors: dict[str, str] = {}
    if not form["folder"]:
        errors["folder"] = "Enter the folder that holds the LightRAG store."
    elif not Path(form["folder"]).expanduser().is_absolute():
        errors["folder"] = "Enter the folder's full path, starting with /."
    if problem := _name_error(form["store"]):
        errors["store"] = problem
    if len(form["label"]) > LABEL_MAX:
        errors["label"] = f"Use {LABEL_MAX} characters or fewer."
    if errors:
        return None, errors
    try:
        plan = await request.app.state.rag.plan_import(
            str(Path(form["folder"]).expanduser()), form["store"], re_embed=form["re_embed"], new_store=True
        )
    except NotALightRagStoreError:
        errors["folder"] = (
            "We couldn't find a LightRAG store in this folder. Choose the folder that holds "
            "kv_store_full_docs.json and graph_chunk_entity_relation.graphml."
        )
    except ImportRefusedError as exc:
        already = "already holds this import" in str(exc)
        errors["store"] = (
            f"{form['store']} already holds this import."
            if already
            else f"{form['store']} already holds documents. Import into a new or empty store."
        )
    return (None if errors else plan), errors


@router.post("/stores/import/plan")
async def import_plan(request: Request) -> Response:
    form = _import_form(await request.form())
    plan, errors = await _plan_or_errors(request, form)
    context = {"form": form, "errors": errors, "plan": plan, "name_hint": NAME_HINT, "storage_names": STORAGE_NAMES}
    if plan is not None:
        context["token"] = _token(form, plan.fingerprint)
        context["store_exists"] = form["store"] in {s.name for s in await request.app.state.rag.stores()}
    return _fragment(request, "_import_form.html", context, target="#import-form")


@router.post("/stores/import/start")
async def import_start(request: Request) -> Response:
    data = await request.form()
    form = _import_form(data)
    plan, errors = await _plan_or_errors(request, form)
    if plan is not None and data.get("token") != _token(form, plan.fingerprint):
        errors["form"] = "The form or the folder changed since the plan. Check the folder again before starting."
        plan = None
    if errors:
        return _fragment(
            request,
            "_import_form.html",
            {"form": form, "errors": errors, "plan": None, "name_hint": NAME_HINT},
            target="#import-form",
        )
    run_id = await request.app.state.rag.start_import(
        str(Path(form["folder"]).expanduser()),
        form["store"],
        create=True,
        label=form["label"],
        re_embed=form["re_embed"],
        started_by="console",
    )
    # No flash: the run's page says it is going (one notification at a time, DLS).
    return Response(status_code=204, headers={"HX-Redirect": f"/stores/{form['store']}/runs/{run_id}"})
