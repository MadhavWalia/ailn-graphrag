"""The knowledge graph (C03; M2 step 4): labels, subgraphs, entity and relation detail, edits.

Entity names may hold any character, slashes included, so they travel in the path as a path
segment (``{name:path}``), URL-encoded. Edits wait for the store's write lock (LD-27).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query, Request, status
from pydantic import BaseModel, Field

router = APIRouter(prefix="/stores/{store}/graph", tags=["graph"])


class EntityIn(BaseModel):
    name: str = Field(min_length=1)
    data: dict[str, Any] = Field(default_factory=dict, description="entity_type, description, ...")


class EntityPatch(BaseModel):
    data: dict[str, Any] = Field(description='fields to change; {"entity_name": new} renames')
    allow_rename: bool = True
    allow_merge: bool = False


class RelationIn(BaseModel):
    source: str = Field(min_length=1)
    target: str = Field(min_length=1)
    data: dict[str, Any] = Field(default_factory=dict, description="description, keywords, weight")


class MergeIn(BaseModel):
    sources: list[str] = Field(min_length=1)
    target: str = Field(min_length=1)
    target_data: dict[str, Any] | None = None


async def _graph(request: Request, store: str) -> Any:
    return (await request.app.state.rag.store(store)).graph


@router.get("/labels")
async def labels(
    request: Request, store: str, q: str | None = None, limit: int = Query(50, ge=1, le=1000)
) -> list[str]:
    """Entity names matching ``q`` (LightRAG's fuzzy search), or the most connected without one."""
    graph = await _graph(request, store)
    return await (graph.search_labels(q, limit) if q else graph.popular_labels(limit))


@router.get("/labels/popular")
async def popular(request: Request, store: str, limit: int = Query(50, ge=1, le=1000)) -> list[str]:
    return await (await _graph(request, store)).popular_labels(limit)


@router.get("/labels/all")
async def all_labels(request: Request, store: str) -> list[str]:
    return await (await _graph(request, store)).all_labels()


@router.get("/summary")
async def summary(request: Request, store: str) -> Any:
    """Entity and relation counts, and entity types with their counts, most frequent first."""
    return await (await _graph(request, store)).summary()


@router.get("")
async def subgraph(
    request: Request,
    store: str,
    label: str = Query(description="an entity name, or * for the whole graph"),
    depth: int = Query(3, ge=1, le=10),
    max_nodes: int = Query(1000, ge=1, le=5000),
) -> Any:
    return await (await _graph(request, store)).subgraph(label, depth=depth, max_nodes=max_nodes)


@router.get("/relations")
async def relation(request: Request, store: str, src: str, tgt: str) -> Any:
    return await (await _graph(request, store)).relation(src, tgt)


@router.post("/relations", status_code=status.HTTP_201_CREATED)
async def create_relation(request: Request, store: str, body: RelationIn) -> Any:
    return await (await _graph(request, store)).create_relation(body.source, body.target, body.data)


@router.patch("/relations")
async def edit_relation(request: Request, store: str, body: RelationIn) -> Any:
    return await (await _graph(request, store)).edit_relation(body.source, body.target, body.data)


@router.delete("/relations", status_code=status.HTTP_204_NO_CONTENT)
async def delete_relation(request: Request, store: str, src: str, tgt: str) -> None:
    await (await _graph(request, store)).delete_relation(src, tgt)


@router.post("/entities", status_code=status.HTTP_201_CREATED)
async def create_entity(request: Request, store: str, body: EntityIn) -> Any:
    return await (await _graph(request, store)).create_entity(body.name, body.data)


@router.post("/entities/merge")
async def merge(request: Request, store: str, body: MergeIn) -> Any:
    return await (await _graph(request, store)).merge_entities(
        body.sources, body.target, body.target_data, merged_by="api"
    )


@router.get("/entities/{name:path}/exists")
async def exists(request: Request, store: str, name: str) -> dict[str, Any]:
    return {"name": name, "exists": await (await _graph(request, store)).entity_exists(name)}


@router.get("/entities/{name:path}")
async def entity(request: Request, store: str, name: str) -> Any:
    return await (await _graph(request, store)).entity(name)


@router.patch("/entities/{name:path}")
async def edit_entity(request: Request, store: str, name: str, body: EntityPatch) -> Any:
    return await (await _graph(request, store)).edit_entity(
        name, body.data, allow_rename=body.allow_rename, allow_merge=body.allow_merge, merged_by="api"
    )


@router.delete("/entities/{name:path}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_entity(request: Request, store: str, name: str) -> None:
    await (await _graph(request, store)).delete_entity(name)
