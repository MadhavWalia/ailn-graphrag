"""Graph — Explore (M4 step 1, C03): start from an entity, the most connected ones or the whole
graph; draw it (the vendored sigma island, LDR-0052) or read it as tables; select an entity or a
relation to see its details.

The page renders everything from the server: the subgraph travels as JSON inside the page (a
non-executable ``application/json`` script), so the canvas, the tables, the legend, the counts and
the truncation notice all come from one read. Entity types are coloured by their rank in the
whole store (the most frequent eight; the rest share "Other"), so a type keeps its colour whatever
part of the graph is loaded (DESIGN.md, categorical palette).

Max entities is a DLS Select of presets, not the Stepper the plan first named: the Stepper spec
rules it out for large ranges (stepper1, "Don't force users to repeatedly increment").
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from ailn_graphrag.graph import EntityNotFoundError, RelationNotFoundError

from .documents import _context
from .runs import PER_PAGE, _int, paging
from .web import render

router = APIRouter(include_in_schema=False)

DEPTHS = range(1, 6)
DEPTH = 2
MAX_NODES = (100, 250, 500, 1000, 2000, 5000)
MAX = 500
SLOTS = 8  # categorical colours (DESIGN.md); types past the eighth are "Other"
STARTS = 7  # most connected entities offered as starts (a short list, not tags: DLS tag1)
SEP = "\x1f"  # between source and target in an edge id (entity names never hold it)
ENTITY_SORTS = {"name": "id", "type": "type", "relations": "degree"}
RELATION_SORTS = {"from": "source", "to": "target", "weight": "weight"}
TABLE_PER = 25


def palette(types: list[tuple[str, int]]) -> dict[str, int]:
    """Type → colour slot 1–8 by its rank in the store; missing means "Other" (slot 0)."""
    return {name: i + 1 for i, (name, _) in enumerate(types[:SLOTS])}


def view_params(q: Any) -> dict[str, Any]:
    depth = _int(q.get("depth"), DEPTH)
    limit = _int(q.get("max"), MAX)
    sort = q.get("esort") if q.get("esort") in ENTITY_SORTS else "relations"
    rsort = q.get("rsort") if q.get("rsort") in RELATION_SORTS else "from"
    return {
        "label": (q.get("label") or "").strip()[:300],
        "depth": depth if depth in DEPTHS else DEPTH,
        "max": limit if limit in MAX_NODES else MAX,
        "view": "table" if q.get("view") == "table" else "graph",
        "sel": (q.get("sel") or "").strip()[:300] or None,
        "rsrc": (q.get("rsrc") or "").strip()[:300] or None,
        "rtgt": (q.get("rtgt") or "").strip()[:300] or None,
        "webgl_off": q.get("webgl") == "0",
        "esort": sort,
        "edir": q.get("edir") if q.get("edir") in ("asc", "desc") else ("desc" if sort == "relations" else "asc"),
        "rsort": rsort,
        "rdir": q.get("rdir") if q.get("rdir") in ("asc", "desc") else ("desc" if rsort == "weight" else "asc"),
        "ep": _int(q.get("ep"), 1),
        "eper": _int(q.get("eper"), TABLE_PER),
        "rp": _int(q.get("rp"), 1),
        "rper": _int(q.get("rper"), TABLE_PER),
    }


def graph_data(sub: Any, slots: dict[str, int]) -> dict[str, Any]:
    """The subgraph for the island and the tables: degree within the loaded part, type, slot."""
    degree: dict[str, int] = {}
    for e in sub.edges:
        degree[e.source] = degree.get(e.source, 0) + 1
        degree[e.target] = degree.get(e.target, 0) + 1
    nodes = []
    for n in sub.nodes:
        kind = (n.properties.get("entity_type") or "UNKNOWN").strip() or "UNKNOWN"
        nodes.append({"id": n.id, "type": kind, "slot": slots.get(kind, 0), "degree": degree.get(n.id, 0)})
    edges = [
        {
            "id": f"{e.source}{SEP}{e.target}",
            "source": e.source,
            "target": e.target,
            "keywords": (e.properties.get("keywords") or "").strip(),
            "weight": e.properties.get("weight"),
        }
        for e in sub.edges
    ]
    return {"nodes": nodes, "edges": edges, "truncated": bool(sub.truncated)}


def legend(nodes: list[dict[str, Any]], slots: dict[str, int]) -> list[dict[str, Any]]:
    """The types in view with their counts, in colour order; the unranked fold into "Other"."""
    counts: dict[str, int] = {}
    other = 0
    for n in nodes:
        if n["slot"]:
            counts[n["type"]] = counts.get(n["type"], 0) + 1
        else:
            other += 1
    rows = [{"type": t, "slot": slots[t], "count": c} for t, c in counts.items()]
    rows.sort(key=lambda r: r["slot"])
    if other:
        rows.append({"type": "Other", "slot": 0, "count": other})
    return rows


async def suggestions(graph: Any, text: str, limit: int = 8) -> list[str]:
    """LightRAG's fuzzy search; when it finds nothing, shorter prefixes of the text (a typo at the
    end, "Hubb", still finds "Hub 0")."""
    names = await graph.search_labels(text, limit)
    probe = text
    while not names and len(probe) > 2:
        probe = probe[:-1]
        names = await graph.search_labels(probe, limit)
    return names


@router.get("/stores/{store}/graph")
async def graph_page(request: Request, store: str) -> Response:
    context, problem = await _context(request, store)
    if problem:
        return problem
    p = view_params(request.query_params)
    handle = await request.app.state.rag.store(store)
    summary = await handle.graph.summary()
    slots = palette(summary.types)

    def link(**changes: Any) -> str:
        """This view's URL with some parameters changed (empty values dropped)."""
        keys = (
            "label",
            "depth",
            "max",
            "view",
            "sel",
            "rsrc",
            "rtgt",
            "esort",
            "edir",
            "rsort",
            "rdir",
            "ep",
            "eper",
            "rp",
            "rper",
        )
        params = {k: p[k] for k in keys} | changes
        if params.get("view") == "graph":
            params["view"] = None
        return f"/stores/{store}/graph?" + urlencode([(k, v) for k, v in params.items() if v not in ("", None)])

    page: dict[str, Any] = {
        "current_area": "graph",
        "store": store,
        "p": p,
        "summary": summary,
        "max_options": MAX_NODES,
        "starts": [],
        "missing": None,
        "suggestions": [],
        "data": None,
        "legend": [],
        "selected": None,
        "relation": None,
        "link": link,
    }
    if summary.entities and (
        not p["label"] or (p["label"] != "*" and not await handle.graph.entity_exists(p["label"]))
    ):
        page["starts"] = await handle.graph.top_entities(STARTS)
        if p["label"]:
            page["missing"] = p["label"]
            page["suggestions"] = await suggestions(handle.graph, p["label"])
    elif p["label"] and summary.entities:
        sub = await handle.graph.subgraph(p["label"], depth=p["depth"], max_nodes=p["max"])
        data = graph_data(sub, slots)
        page["data"] = data
        page["legend"] = legend(data["nodes"], slots)
        if p["view"] == "table":
            page.update(_tables(data, p, link))
        if p["sel"]:
            page["selected"] = await _entity_context(handle, p["sel"], slots)
        elif p["rsrc"] and p["rtgt"]:
            page["relation"] = await _relation(handle, p["rsrc"], p["rtgt"])
            page["relation_asked"] = (p["rsrc"], p["rtgt"])
    return render(request, "graph.html", page, shell_context=context)


def _tables(data: dict[str, Any], p: dict[str, Any], link: Any) -> dict[str, Any]:
    """The Table view's two tables, each sorted and paged on its own (DLS Table, Pagination)."""
    key = ENTITY_SORTS[p["esort"]]
    nodes = sorted(data["nodes"], key=lambda n: (n[key].lower() if isinstance(n[key], str) else n[key], n["id"]))
    if p["edir"] == "desc":
        nodes.reverse()
    epg = paging(len(nodes), p["ep"], p["eper"] if p["eper"] in PER_PAGE else TABLE_PER)
    rkey = RELATION_SORTS[p["rsort"]]

    def relation_order(e: dict[str, Any]) -> tuple[Any, ...]:
        if rkey == "weight":
            return (float(e["weight"] or 0), e["source"].lower(), e["target"].lower())
        other = "target" if rkey == "source" else "source"
        return (e[rkey].lower(), e[other].lower())

    edges = sorted(data["edges"], key=relation_order, reverse=p["rdir"] == "desc")
    rpg = paging(len(edges), p["rp"], p["rper"] if p["rper"] in PER_PAGE else TABLE_PER)

    def entity_link(page: int | None = None, per: int | None = None) -> str:
        return link(ep=page, eper=per or epg["per"])

    def relation_link(page: int | None = None, per: int | None = None) -> str:
        return link(rp=page, rper=per or rpg["per"])

    def sort_link(name: str) -> str:
        if p["esort"] == name:
            flip = "asc" if p["edir"] == "desc" else "desc"
        else:
            flip = "desc" if name == "relations" else "asc"
        return link(esort=name, edir=flip, ep=1)

    def relation_sort_link(name: str) -> str:
        if p["rsort"] == name:
            flip = "asc" if p["rdir"] == "desc" else "desc"
        else:
            flip = "desc" if name == "weight" else "asc"
        return link(rsort=name, rdir=flip, rp=1)

    return {
        "table_nodes": nodes[epg["offset"] : epg["offset"] + epg["per"]],
        "table_edges": edges[rpg["offset"] : rpg["offset"] + rpg["per"]],
        "epg": epg,
        "rpg": rpg,
        "entity_link": entity_link,
        "relation_link": relation_link,
        "sort_link": sort_link,
        "relation_sort_link": relation_sort_link,
        "per_page": PER_PAGE,
    }


async def _entity_context(handle: Any, name: str, slots: dict[str, int]) -> dict[str, Any] | None:
    try:
        entity = await handle.graph.entity(name)
    except EntityNotFoundError:
        return None
    kind = (entity.entity_type or "UNKNOWN").strip() or "UNKNOWN"
    return {"entity": entity, "slot": slots.get(kind, 0), "type": kind}


async def _relation(handle: Any, src: str, tgt: str) -> Any:
    try:
        return await handle.graph.relation(src, tgt)
    except RelationNotFoundError:
        return None


@router.get("/stores/{store}/graph/entity")
async def entity_panel(request: Request, store: str, name: str) -> Response:
    handle = await request.app.state.rag.store(store)
    slots = palette((await handle.graph.summary()).types)
    selected = await _entity_context(handle, name, slots)
    return request.app.state.console.templates.TemplateResponse(
        request, "_graph_entity.html", {"store": store, "selected": selected, "name": name}
    )


@router.get("/stores/{store}/graph/relation")
async def relation_panel(request: Request, store: str, src: str, tgt: str) -> Response:
    handle = await request.app.state.rag.store(store)
    relation = await _relation(handle, src, tgt)
    return request.app.state.console.templates.TemplateResponse(
        request, "_graph_relation.html", {"store": store, "relation": relation, "src": src, "tgt": tgt}
    )


@router.get("/stores/{store}/graph/suggest")
async def suggest(request: Request, store: str, q: str = "") -> Response:
    """Entity names for the start field's suggestions (fuzzy, then shorter prefixes)."""
    text = q.strip()[:300]
    handle = await request.app.state.rag.store(store)
    names = await suggestions(handle.graph, text, 10) if text else []
    return JSONResponse(names)
