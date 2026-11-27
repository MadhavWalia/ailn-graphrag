"""Stores (P6): list, create, inspect, relabel, clear, delete, settings (M2 step 2).

Clearing and deleting a store are irreversible; like the console's typed confirmation, the API
asks for ``?confirm=<store name>``.
"""

from __future__ import annotations

import dataclasses
import os
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Query, Request, status
from pydantic import BaseModel, Field

from ..errors import ApiError

router = APIRouter(prefix="/stores", tags=["stores"])


class StoreIn(BaseModel):
    name: str = Field(description="a-z, 0-9 and '-', 1–63 characters; becomes the LightRAG workspace")
    label: str = Field("", max_length=200)


class StorePatch(BaseModel):
    label: str = Field(max_length=200)


class StoreOut(BaseModel):
    name: str
    label: str
    embedding_model: str
    embedding_dimensions: int
    ailn_version: str
    lightrag_version: str
    created_at: datetime
    updated_at: datetime
    documents: int | None = None
    last_run_at: datetime | None = None


class StoreDetail(StoreOut):
    statuses: dict[str, int]
    entities: int
    recent_runs: list[dict[str, Any]]


def _out(record: Any, **extra: Any) -> dict[str, Any]:
    data = dataclasses.asdict(record)
    data.pop("chunking", None)
    data.pop("legend_profile", None)
    return {**data, **extra}


def _confirm(name: str, confirm: str | None, action: str) -> None:
    if confirm != name:
        raise ApiError(
            400,
            "confirmation_required",
            f"{action} store {name!r} can't be undone",
            f"repeat the store's name: ?confirm={name}",
        )


@router.get("", response_model=list[StoreOut])
async def list_stores(request: Request) -> list[dict[str, Any]]:
    summaries = await request.app.state.rag.store_summaries()
    return [_out(s["record"], documents=s["documents"], last_run_at=s["last_run_at"]) for s in summaries]


@router.post("", status_code=status.HTTP_201_CREATED, response_model=StoreOut)
async def create_store(request: Request, body: StoreIn) -> dict[str, Any]:
    store = await request.app.state.rag.create_store(body.name, body.label)
    return _out(await store.record(), documents=0)


@router.get("/{store}", response_model=StoreDetail)
async def get_store(request: Request, store: str) -> dict[str, Any]:
    rag = request.app.state.rag
    handle = await rag.store(store)
    counts = await handle.documents.counts()
    entities = len(await handle.graph.all_labels())
    runs = await handle.runs(limit=5)
    summary = next(s for s in await rag.store_summaries() if s["record"].name == store)
    return _out(
        summary["record"],
        documents=summary["documents"],
        last_run_at=summary["last_run_at"],
        statuses=counts,
        entities=entities,
        recent_runs=[
            {"run_id": r.run_id, "kind": r.kind, "source": r.source, "status": r.status, "started_at": r.started_at}
            for r in runs
        ],
    )


@router.patch("/{store}", response_model=StoreOut)
async def relabel_store(request: Request, store: str, body: StorePatch) -> dict[str, Any]:
    return _out(await request.app.state.rag.relabel_store(store, body.label))


@router.post("/{store}/clear", status_code=status.HTTP_204_NO_CONTENT)
async def clear_store(
    request: Request,
    store: str,
    confirm: str | None = Query(None, description="the store's name, to confirm"),
    delete_llm_cache: bool = Query(False, description="also drop LightRAG's model-call cache"),
) -> None:
    _confirm(store, confirm, "clearing")
    await request.app.state.rag.clear_store(store, delete_llm_cache=delete_llm_cache)


@router.delete("/{store}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_store(
    request: Request, store: str, confirm: str | None = Query(None, description="the store's name, to confirm")
) -> None:
    _confirm(store, confirm, "deleting")
    await request.app.state.rag.delete_store(store)


@router.post("/{store}/repair")
async def repair(
    request: Request, store: str, apply: bool = Query(False, description="rebuild (default: audit)")
) -> dict[str, int]:
    """LightRAG's recovery-anchor audit, and with ``apply`` its repair (LDR-0042); counts only."""
    return await (await request.app.state.rag.store(store)).repair_summary(apply=apply)


@router.get("/{store}/settings")
async def store_settings(request: Request, store: str) -> dict[str, Any]:
    """The effective LightRAG settings for the store (what its pipeline and queries use)."""
    rag = request.app.state.rag
    await rag.store(store)
    opened = await rag.registry.open(store)
    lr = opened.rag
    settings = request.app.state.settings

    def attr(name: str) -> Any:
        return getattr(lr, name, None)

    return {
        "workspace": lr.workspace,
        "storages": {
            "kv": type(lr.full_docs).__name__,
            "vector": type(lr.chunks_vdb).__name__,
            "graph": type(lr.chunk_entity_relation_graph).__name__,
            "doc_status": type(lr.doc_status).__name__,
        },
        "chunking": {
            "chunk_token_size": attr("chunk_token_size"),
            "chunk_overlap_token_size": attr("chunk_overlap_token_size"),
        },
        "extraction": {
            "max_gleaning": attr("entity_extract_max_gleaning"),
            "summary_max_tokens": attr("summary_max_tokens"),
            "entity_types_guidance": (attr("addon_params") or {}).get("entity_types_guidance"),
            "llm_cache_for_extraction": attr("enable_llm_cache_for_entity_extract"),
        },
        "query": {"llm_cache": attr("enable_llm_cache"), "max_graph_nodes": attr("max_graph_nodes")},
        "models": {
            "chat": settings.llm.model_id,
            "embedding": settings.embedding.model_id,
            "embedding_dimensions": settings.embedding.dimensions,
            "llm_max_async": attr("llm_model_max_async"),
            "embedding_max_async": attr("embedding_func_max_async"),
            "stream": settings.llm.stream,
        },
        "parser": os.environ.get("LIGHTRAG_PARSER") or "default",
        "input_dir": str(opened.input_dir),
        "redaction": settings.redact,
    }
