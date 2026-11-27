"""Documents (C02; M2 step 4): list, counts, detail, chunks, content, delete.

A failed document's ``error`` (LightRAG's message) is returned to the client that asks, never
logged (LDR-0041).
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Body, Query, Request
from pydantic import BaseModel, Field

router = APIRouter(prefix="/stores/{store}/documents", tags=["documents"])

Status = Literal["pending", "parsing", "analyzing", "processing", "processed", "failed", "processed_with_blocks"]


class DeleteIn(BaseModel):
    ids: list[str] = Field(min_length=1)
    delete_file: bool = True
    delete_llm_cache: bool = False


async def _docs(request: Request, store: str) -> Any:
    return (await request.app.state.rag.store(store)).documents


@router.get("")
async def list_documents(
    request: Request,
    store: str,
    status: Annotated[list[Status] | None, Query()] = None,
    search: str | None = Query(None, description="text in the title or source"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=10, le=200),
    sort: Literal["updated_at", "created_at", "id", "file_path"] = "updated_at",
    descending: bool = True,
) -> Any:
    docs = await _docs(request, store)
    return await docs.list(
        statuses=status, text=search, page=page, page_size=page_size, sort=sort, descending=descending
    )


@router.get("/counts")
async def counts(request: Request, store: str) -> dict[str, int]:
    return await (await _docs(request, store)).counts()


@router.get("/{doc_id}")
async def get_document(request: Request, store: str, doc_id: str) -> Any:
    return await (await _docs(request, store)).get(doc_id)


@router.get("/{doc_id}/chunks")
async def chunks(
    request: Request,
    store: str,
    doc_id: str,
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=500),
) -> Any:
    return await (await _docs(request, store)).chunks(doc_id, offset=offset, limit=limit)


@router.get("/{doc_id}/content")
async def content(request: Request, store: str, doc_id: str) -> dict[str, str]:
    return {"doc_id": doc_id, "content": await (await _docs(request, store)).content(doc_id)}


@router.delete("")
async def delete_documents(request: Request, store: str, body: Annotated[DeleteIn, Body()]) -> Any:
    """Delete documents; LightRAG rebuilds what they shared. One result per id (``success``,
    ``not_found``, or LightRAG's refusal)."""
    return await (await _docs(request, store)).delete(
        body.ids, delete_llm_cache=body.delete_llm_cache, delete_file=body.delete_file
    )
