"""Query (C04; M2 step 5): retrieve, answer, the streamed answer, prompt, retrieve_many.

The streamed answer is Server-Sent Events: ``progress`` (LightRAG's stages), ``evidence`` (the
retrieval: keywords, the graph looked at, chunks, references), ``delta`` (answer pieces as the
gateway sends them), then ``done`` (blocks, timings) or ``error`` (the error's type). The first event
is read before the response starts, so a refused question is still a plain 422 (or a gateway outage
a 503). A client that disconnects closes the stream, which cancels the query.
"""

from __future__ import annotations

import json
from typing import Any, Literal

from fastapi import APIRouter, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

router = APIRouter(prefix="/stores/{store}/query", tags=["query"])


class Params(BaseModel):
    """LightRAG's query parameters (``QueryParam``); unset ones keep LightRAG's defaults."""

    model_config = ConfigDict(extra="forbid")

    mode: Literal["local", "global", "hybrid", "naive", "mix", "bypass"] | None = None
    top_k: int | None = Field(None, ge=1)
    chunk_top_k: int | None = Field(None, ge=1)
    max_entity_tokens: int | None = Field(None, ge=1)
    max_relation_tokens: int | None = Field(None, ge=1)
    max_total_tokens: int | None = Field(None, ge=1)
    hl_keywords: list[str] | None = None
    ll_keywords: list[str] | None = None
    conversation_history: list[dict[str, str]] | None = None
    response_type: str | None = None
    user_prompt: str | None = None
    enable_rerank: bool | None = None
    disable_user_prompt_prefix: bool | None = None

    def given(self) -> dict[str, Any]:
        return self.model_dump(exclude_none=True)


class QueryIn(Params):
    query: str = Field(min_length=1)


class AnswerIn(QueryIn):
    system_prompt: str | None = None


class PromptIn(QueryIn):
    context_only: bool = False


class ManyIn(Params):
    queries: list[str] = Field(min_length=1, max_length=1000)
    concurrency: int = Field(16, ge=1, le=64)


async def _store(request: Request, name: str) -> Any:
    return await request.app.state.rag.store(name)


def _params(body: Params, *drop: str) -> dict[str, Any]:
    return {k: v for k, v in body.given().items() if k not in {"query", "queries", "concurrency", *drop}}


@router.post("/retrieve")
async def retrieve(request: Request, store: str, body: QueryIn) -> Any:
    """Retrieval only (no answer): keywords, the graph looked at, entities, relations, chunks,
    references with their catalog documents, processing numbers, blocks."""
    return await (await _store(request, store)).retrieve(body.query, **_params(body))


@router.post("/answer")
async def answer(request: Request, store: str, body: AnswerIn) -> Any:
    handle = await _store(request, store)
    return await handle.answer(body.query, system_prompt=body.system_prompt, **_params(body, "system_prompt"))


@router.post("/answer/stream")
async def answer_stream(request: Request, store: str, body: AnswerIn) -> StreamingResponse:
    handle = await _store(request, store)
    events = handle.answer_stream(body.query, system_prompt=body.system_prompt, **_params(body, "system_prompt"))
    first = await events.__anext__()  # refusals and outages raise here, before a 200 is sent

    async def stream() -> Any:
        try:
            yield _sse(first)
            async for event in events:
                if await request.is_disconnected():
                    return
                yield _sse(event)
        finally:
            await events.aclose()  # cancels the query if the client left early

    return StreamingResponse(
        stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )


@router.post("/prompt")
async def prompt(request: Request, store: str, body: PromptIn) -> dict[str, str]:
    """The assembled context (``context_only``) or the whole prompt, without asking the model."""
    handle = await _store(request, store)
    text = await handle.prompt(body.query, context_only=body.context_only, **_params(body, "context_only"))
    return {"text": text}


@router.post("/retrieve_many")
async def retrieve_many(request: Request, store: str, body: ManyIn) -> Any:
    """Retrieval for many queries: one keyword call and one embedding call per batch (LDR-0037);
    results in the order given."""
    handle = await _store(request, store)
    return await handle.retrieve_many(body.queries, concurrency=body.concurrency, **_params(body))


def _sse(event: Any) -> str:
    data = event.data
    if event.kind == "delta":
        data = {"text": data}
    elif event.kind == "progress":
        data = {"stage": data}
    elif event.kind == "error":
        data = {"type": data}
    return f"event: {event.kind}\ndata: {json.dumps(jsonable_encoder(data))}\n\n"
