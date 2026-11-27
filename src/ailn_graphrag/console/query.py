"""Query (M3 step 6): ask a store, see the answer stream in, and see how it was found.

**Answer** streams over a console SSE endpoint read with ``fetch`` (a POST, with the CSRF header;
Stop aborts it, which closes the query's stream and cancels it, LDR-0047). The server sends HTML:
``stage`` (LightRAG's step, in words), ``evidence`` (the "How the answer was found" accordions),
``answer`` (the Markdown so far, rendered with HTML off, at most every 150 ms), ``done`` (times,
references, blocks) or ``problem`` (what went wrong, the text so far kept).

**Retrieval**, **Context** and **Prompt** answer at once with an HTML fragment.

A question may start with ``/local``, ``/global``, ``/hybrid``, ``/naive``, ``/mix`` or ``/bypass``
to set the mode, as in LightRAG's WebUI.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import Response, StreamingResponse
from markdown_it import MarkdownIt

from ailn_graphrag.llm import ModelError, ModelRateLimitedError
from ailn_graphrag.query import QueryRejectedError

from .documents import safe_url
from .web import error_response, render, shell

router = APIRouter(include_in_schema=False)

MODES = {"mix": "Mix", "hybrid": "Hybrid", "local": "Local", "global": "Global", "naive": "Naive"}
OUTPUTS = {"answer": "Answer", "retrieval": "Retrieval", "context": "Context", "prompt": "Prompt"}
STAGES = {
    "extracting_keywords": "Extracting keywords",
    "retrieving_entities": "Retrieving entities",
    "retrieving_relations": "Retrieving relations",
    "retrieving_chunks": "Retrieving text chunks",
    "reranking": "Reranking",
    "generating_response": "Writing the answer",
}
# Number fields: name → (label, LightRAG's default, minimum, maximum).
NUMBERS = {
    "top_k": ("Entities and relations to retrieve", 40, 1, 200),
    "chunk_top_k": ("Text chunks to retrieve", 20, 1, 200),
    "max_entity_tokens": ("Token budget for entities", 6000, 1, 100000),
    "max_relation_tokens": ("Token budget for relations", 8000, 1, 100000),
    "max_total_tokens": ("Total token budget", 30000, 1, 200000),
}
RENDER_EVERY_SEC = 0.15
PREFIX = re.compile(r"^/(local|global|hybrid|naive|mix|bypass)\s+", re.IGNORECASE)

_md = MarkdownIt("commonmark", {"html": False, "linkify": False, "typographer": False}).enable("table")


def markdown(text: str) -> str:
    """The answer's Markdown as HTML: raw HTML is shown as text, and markdown-it refuses
    javascript:, vbscript: and data: links."""
    return _md.render(text or "")


def parse(form: Any) -> tuple[dict[str, Any], dict[str, str]]:
    """The form as a question, an output and LightRAG's parameters; and what's wrong with it."""
    errors: dict[str, str] = {}
    question = str(form.get("question") or "").strip()
    mode = str(form.get("mode") or "mix")
    if (m := PREFIX.match(question)) is not None:
        mode, question = m.group(1).lower(), question[m.end() :].strip()
    if form.get("bypass") == "on":
        mode = "bypass"
    if mode not in (*MODES, "bypass"):
        mode = "mix"
    output = str(form.get("output") or "answer")
    if output not in OUTPUTS:
        output = "answer"
    if not question:
        errors["question"] = "Enter a question."
    params: dict[str, Any] = {"mode": mode}
    for name, (label, _default, low, high) in NUMBERS.items():
        raw = str(form.get(name) or "").strip()
        if not raw:
            continue
        try:
            value = int(raw)
        except ValueError:
            errors[name] = f"{label}: enter a whole number."
            continue
        if not low <= value <= high:
            errors[name] = f"{label}: enter a number from {low:,} to {high:,}."
            continue
        params[name] = value
    for name in ("hl_keywords", "ll_keywords"):
        words = [w.strip() for w in str(form.get(name) or "").split(",") if w.strip()]
        if words:
            params[name] = words[:20]
    for name in ("response_type", "user_prompt"):
        value = str(form.get(name) or "").strip()
        if value:
            params[name] = value[:4000]
    if form.get("use_history") == "on":
        try:
            history = json.loads(str(form.get("history") or "[]"))
        except ValueError:
            history = []
        turns = [
            {"role": h["role"], "content": str(h["content"])[:8000]}
            for h in history
            if isinstance(h, dict) and h.get("role") in ("user", "assistant") and h.get("content")
        ]
        if turns:
            params["conversation_history"] = turns[-20:]
    return {"question": question, "output": output, "mode": mode, "params": params}, errors


def evidence_context(retrieval: Any, store: str) -> dict[str, Any]:
    """What the "How the answer was found" accordions show."""
    data = retrieval if isinstance(retrieval, dict) else retrieval.__dict__
    refs = []
    for r in data.get("references") or []:
        ref = r if isinstance(r, dict) else r.__dict__
        doc = ref.get("document")
        doc = doc if isinstance(doc, dict) else (doc.__dict__ if doc is not None else {})
        refs.append(
            {
                "id": ref.get("reference_id"),
                "name": ref.get("name"),
                "title": doc.get("title") or ref.get("name"),
                "url": safe_url(doc.get("url")),
                "doc_id": doc.get("doc_id"),
            }
        )
    by_file = {r["name"]: r for r in refs}
    chunks = [{**c, "ref": by_file.get(c.get("file_path"))} for c in data.get("chunks") or []]
    graph = data.get("graph")
    graph = graph if isinstance(graph, dict) else (graph.__dict__ if graph is not None else {})
    return {
        "store": store,
        "mode": data.get("mode"),
        "keywords": data.get("keywords") or {},
        "nodes": [n if isinstance(n, dict) else n.__dict__ for n in graph.get("nodes") or []],
        "edges": [e if isinstance(e, dict) else e.__dict__ for e in graph.get("edges") or []],
        "entities": data.get("entities") or [],
        "relations": data.get("relations") or [],
        "chunks": chunks,
        "references": refs,
        "processing": data.get("processing") or {},
        "blocked": data.get("blocked") or 0,
        "bypass": data.get("mode") == "bypass",
    }


@router.get("/stores/{store}/query")
async def query_page(request: Request, store: str) -> Response:
    context = await shell(request, store)
    if context["shell_problem"]:
        return await error_response(request, 503, "database")
    if context["current_store"] != store:
        return await error_response(request, 404, "store_not_found")
    documents = sum(
        n
        for k, n in (await (await request.app.state.rag.store(store)).documents.counts()).items()
        if k not in ("all", "processed_with_blocks")
    )
    return render(
        request,
        "query.html",
        {
            "current_area": "query",
            "store": store,
            "modes": MODES,
            "outputs": OUTPUTS,
            "numbers": NUMBERS,
            "documents": documents,
            "port": request.app.state.settings.port,
        },
        shell_context=context,
    )


def _fragment(request: Request, template: str, context: dict[str, Any]) -> str:
    return request.app.state.console.templates.get_template(template).render(context)


def _problem(kind: str, exc: BaseException | None = None) -> tuple[str, str]:
    if isinstance(exc, QueryRejectedError):
        return "LightRAG refused the question.", str(exc)
    if isinstance(exc, ModelRateLimitedError):
        return "The gateway is busy.", "Try again in a moment."
    if isinstance(exc, ModelError):
        return (
            "We couldn't reach the model gateway.",
            "Try again in a minute; if it keeps happening, run ailn-graphrag gateway-check.",
        )
    return {
        "cut": (
            "The answer stopped early: the gateway cut it off.",
            "The text so far is kept. Ask again to try for the whole answer.",
        ),
        "blocked": ("The gateway blocked the answer.", "Nothing was written. The evidence below is what was found."),
    }.get(kind, ("We couldn't finish the answer.", "Ask again; if it keeps happening, check the server's log."))


@router.post("/stores/{store}/query/run")
async def run(request: Request, store: str) -> Response:
    """Retrieval, Context or Prompt: one fragment."""
    asked, errors = parse(await request.form())
    if errors:
        return _html(_fragment(request, "_query_errors.html", {"errors": errors}), 200, invalid=True)
    handle = await request.app.state.rag.store(store)
    try:
        if asked["output"] == "retrieval":
            retrieval = await handle.retrieve(asked["question"], **asked["params"])
            body = _fragment(
                request, "_query_result.html", {"kind": "retrieval", **evidence_context(retrieval, store), "open": True}
            )
        else:
            text = await handle.prompt(asked["question"], context_only=asked["output"] == "context", **asked["params"])
            body = _fragment(request, "_query_result.html", {"kind": asked["output"], "text": text})
    except (QueryRejectedError, ModelError) as exc:
        heading, advice = _problem("", exc)
        if isinstance(exc, QueryRejectedError):
            return _html(
                _fragment(request, "_query_errors.html", {"errors": {"question": str(exc)}}), 200, invalid=True
            )
        return _html(
            _fragment(request, "_notice.html", {"tone": "critical", "heading": heading, "message": advice}), 200
        )
    return _html(body, 200)


def _html(body: str, status: int, invalid: bool = False) -> Response:
    headers = {"X-Query-Invalid": "1"} if invalid else {}
    return Response(body, status_code=status, media_type="text/html; charset=utf-8", headers=headers)


@router.post("/stores/{store}/query/stream")
async def stream(request: Request, store: str) -> Response:
    """The answer as SSE of HTML fragments (see the module's docstring)."""
    asked, errors = parse(await request.form())
    if errors:
        return _html(_fragment(request, "_query_errors.html", {"errors": errors}), 200, invalid=True)
    handle = await request.app.state.rag.store(store)
    events = handle.answer_stream(asked["question"], **asked["params"])
    try:
        first = await events.__anext__()  # a refused question or an outage raises here
    except QueryRejectedError as exc:
        return _html(_fragment(request, "_query_errors.html", {"errors": {"question": str(exc)}}), 200, invalid=True)
    except ModelError as exc:
        heading, advice = _problem("", exc)
        return _html(
            _fragment(request, "_notice.html", {"tone": "critical", "heading": heading, "message": advice}), 200
        )

    async def gen() -> AsyncIterator[str]:
        text, rendered_at, evidence, seen_stage = "", 0.0, None, None
        try:
            event = first
            while True:
                if await request.is_disconnected():
                    return
                if event.kind == "progress":
                    stage = STAGES.get(str(event.data), str(event.data).replace("_", " ").capitalize())
                    if stage != seen_stage:
                        seen_stage = stage
                        yield _sse("stage", stage)
                elif event.kind == "evidence":
                    evidence = evidence_context(event.data, store)
                    yield _sse("evidence", _fragment(request, "_evidence.html", {**evidence, "open": False}))
                elif event.kind == "delta":
                    text += str(event.data)
                    if time.monotonic() - rendered_at >= RENDER_EVERY_SEC:
                        rendered_at = time.monotonic()
                        yield _sse("answer", markdown(text))
                elif event.kind == "done":
                    yield _sse("answer", markdown(text))
                    data = event.data or {}
                    yield _sse(
                        "done",
                        _fragment(
                            request,
                            "_answer_done.html",
                            {
                                "data": data,
                                "refs": (evidence or {}).get("references", []),
                                "store": store,
                                "blocked": data.get("blocked") or 0,
                                "empty": not text.strip(),
                            },
                        ),
                    )
                    return
                elif event.kind == "error":
                    yield _sse("answer", markdown(text))
                    error = str(event.data)  # the exception's type name (no content)
                    kind = "cut" if text.strip() else "blocked" if "Block" in error else ""
                    if kind:
                        heading, advice = _problem(kind)
                    elif "RateLimited" in error:
                        heading, advice = _problem("", ModelRateLimitedError("busy"))
                    elif "Model" in error or "Gateway" in error:
                        heading, advice = _problem("", ModelError("unavailable"))
                    else:
                        heading, advice = _problem("")
                    yield _sse(
                        "problem",
                        _fragment(
                            request,
                            "_notice.html",
                            {"tone": "caution" if kind else "critical", "heading": heading, "message": advice},
                        ),
                    )
                    return
                try:
                    event = await events.__anext__()
                except StopAsyncIteration:
                    return
        finally:
            await events.aclose()  # Stop (the client aborted): cancels the query

    return StreamingResponse(
        gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )


def _sse(name: str, data: str) -> str:
    lines = "\n".join(f"data: {line}" for line in data.splitlines() or [""])
    return f"event: {name}\n{lines}\n\n"
