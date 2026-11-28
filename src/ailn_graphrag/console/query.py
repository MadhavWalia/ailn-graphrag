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
from .graph import slot_of
from .web import error_response, render, shell

router = APIRouter(include_in_schema=False)

# Modes, in the composer's Mode menu with what each searches (docs: "Query a store").
MODES = {
    "mix": ("Mix", "Entities, relations and text chunks: the broadest search."),
    "hybrid": ("Hybrid", "Entities and relations, by specific and broad keywords."),
    "local": ("Local", "Entities and their chunks: specific names and terms."),
    "global": ("Global", "Relations between entities: broader themes."),
    "naive": ("Naive", "Text chunks only, like plain vector search."),
    "bypass": ("Bypass", "No retrieval: the question goes straight to the model."),
}
OUTPUTS = {
    "answer": ("Answer", "The model's answer, with what it was built from."),
    "retrieval": ("Retrieval", "What retrieval finds, without asking the model."),
    "context": ("Context", "The context an answer would be built from. No model call."),
    "prompt": ("Prompt", "The whole prompt LightRAG would send. No model call."),
}
TURN = re.compile(r"^[a-z0-9-]{1,40}$")
# LightRAG's answer prompt ends the answer with "### References" and "* [n] Title" lines; the console
# shows the sources itself, so the section is cut from the answer (from its heading to the end).
REFERENCES = re.compile(
    r"^[ \t]{0,3}(?:#{1,6}[ \t]*)?(?:\*\*|__)?[ \t]*References?[ \t]*:?[ \t]*(?:\*\*|__)?[ \t]*$",
    re.IGNORECASE | re.MULTILINE,
)
SOURCES_SHOWN = 5
CITATION = re.compile(r"\[(\d{1,3})\]")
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


def markdown(text: str, turn: str | None = None, refs: set[str] | None = None) -> str:
    """The answer's Markdown as HTML: raw HTML is shown as text, and markdown-it refuses
    javascript:, vbscript: and data: links. With ``turn`` and the reference ids, each ``[n]`` that
    names a reference becomes a link to that turn's reference entry (never inside code or links)."""
    html = _md.render(text or "")
    if turn and refs:
        html = link_citations(html, turn, refs)
    return html


def split_references(text: str) -> tuple[str, list[str]]:
    """The answer without the model's References section, and the reference ids it cites, in the
    order cited (the section's list first, then citations in the text)."""
    body, section = text, ""
    if (m := REFERENCES.search(text)) is not None:
        body, section = text[: m.start()].rstrip(), text[m.end() :]
    cited: list[str] = []
    for n in CITATION.findall(section) + CITATION.findall(body):
        if n not in cited:
            cited.append(n)
    return body, cited


def top_sources(references: list[dict[str, Any]], cited: list[str]) -> list[dict[str, Any]]:
    """The sources shown under an answer: those the answer cites, else the first retrieved, at most 5."""
    by_id = {str(r.get("id")): r for r in references if r.get("id")}
    chosen = [by_id[n] for n in cited if n in by_id]
    return (chosen or list(references))[:SOURCES_SHOWN]


def link_citations(html: str, turn: str, refs: set[str]) -> str:
    out, skip = [], 0
    for part in re.split(r"(<[^>]+>)", html):
        if part.startswith("<"):
            tag = re.match(r"</?\s*([a-zA-Z0-9]+)", part)
            if tag and tag.group(1).lower() in ("code", "pre", "a"):
                skip += -1 if part.startswith("</") else 1
            out.append(part)
        elif skip > 0:
            out.append(part)
        else:

            def link(m: re.Match[str]) -> str:
                n = m.group(1)
                return f'<a class="cite" href="#{turn}-ref-{n}">[{n}]</a>' if n in refs else m.group(0)

            out.append(CITATION.sub(link, part))
    return "".join(out)


def parse(form: Any) -> tuple[dict[str, Any], dict[str, str]]:
    """The form as a question, an output and LightRAG's parameters; and what's wrong with it."""
    errors: dict[str, str] = {}
    question = str(form.get("question") or "").strip()
    mode = str(form.get("mode") or "mix")
    if (m := PREFIX.match(question)) is not None:
        mode, question = m.group(1).lower(), question[m.end() :].strip()
    if mode not in MODES:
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
    turn = str(form.get("turn") or "t")
    turn = turn if TURN.match(turn) else "t"
    return {"question": question, "output": output, "mode": mode, "params": params, "turn": turn}, errors


EMBED_MAX = 300  # Graph Looked At draws up to this many entities; beyond, the tables and Open in Graph


def evidence_context(retrieval: Any, store: str, slots: dict[str, int] | None = None) -> dict[str, Any]:
    """What the "How the answer was found" accordions show. ``slots`` colours entity types as the
    Graph page does (the store's ranking), for the drawn Graph Looked At (LDR-0049)."""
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
    nodes = [n if isinstance(n, dict) else n.__dict__ for n in graph.get("nodes") or []]
    edges = [e if isinstance(e, dict) else e.__dict__ for e in graph.get("edges") or []]
    degree: dict[str, int] = {}
    for e in edges:
        for end in (e.get("source"), e.get("target")):
            degree[end] = degree.get(end, 0) + 1
    embed_nodes = []
    for n in nodes:
        kind = ((n.get("properties") or {}).get("entity_type") or "UNKNOWN").strip() or "UNKNOWN"
        embed_nodes.append(
            {"id": n.get("id"), "type": kind, "slot": slot_of(slots or {}, kind), "degree": degree.get(n.get("id"), 0)}
        )
    embed = {
        "nodes": embed_nodes,
        "edges": [
            {
                "source": e.get("source"),
                "target": e.get("target"),
                "keywords": ((e.get("properties") or {}).get("keywords") or "").strip(),
            }
            for e in edges
        ],
    }
    hub = max(embed_nodes, key=lambda n: n["degree"])["id"] if embed_nodes else None
    return {
        "store": store,
        "mode": data.get("mode"),
        "keywords": data.get("keywords") or {},
        "nodes": nodes,
        "edges": edges,
        "embed": embed,
        "embed_drawn": 0 < len(nodes) <= EMBED_MAX,
        "hub": hub,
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
    return request.app.state.console.templates.get_template(template).render({"request": request, **context})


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
                request,
                "_query_result.html",
                {
                    "kind": "retrieval",
                    **evidence_context(retrieval, store, await _slots(handle)),
                    "open": True,
                    "turn": asked["turn"],
                },
            )
        else:
            text = await handle.prompt(asked["question"], context_only=asked["output"] == "context", **asked["params"])
            body = _fragment(
                request, "_query_result.html", {"kind": asked["output"], "text": text, "turn": asked["turn"]}
            )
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

    slots = await _slots(handle)

    async def gen() -> AsyncIterator[str]:
        text, rendered_at, evidence, seen_stage = "", 0.0, None, None
        turn, refs = asked["turn"], set()

        def answer_html(final: bool = False) -> tuple[str, list[dict[str, Any]]]:
            body, cited = split_references(text)
            if not final:
                return markdown(body, turn, refs), []
            shown = top_sources((evidence or {}).get("references", []), cited)
            return markdown(body, turn, {str(r["id"]) for r in shown}), shown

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
                    evidence = evidence_context(event.data, store, slots)
                    refs = {str(r["id"]) for r in evidence["references"] if r.get("id")}
                    yield _sse(
                        "evidence",
                        _fragment(request, "_evidence.html", {**evidence, "open": False, "turn": turn, "h": 3}),
                    )
                elif event.kind == "delta":
                    text += str(event.data)
                    if time.monotonic() - rendered_at >= RENDER_EVERY_SEC:
                        rendered_at = time.monotonic()
                        yield _sse("answer", answer_html()[0])
                elif event.kind == "done":
                    html, shown = answer_html(final=True)
                    yield _sse("answer", html)
                    data = event.data or {}
                    yield _sse(
                        "done",
                        _fragment(
                            request,
                            "_answer_done.html",
                            {
                                "data": data,
                                "refs": shown,
                                "store": store,
                                "blocked": data.get("blocked") or 0,
                                "empty": not text.strip(),
                                "turn": turn,
                            },
                        ),
                    )
                    return
                elif event.kind == "error":
                    yield _sse("answer", answer_html()[0])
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


async def _slots(handle: Any) -> dict[str, int]:
    """Entity types' colour slots, as on the Graph page (one cheap SQL read)."""
    from .graph import store_slots

    try:
        return await store_slots(handle)
    except Exception:  # noqa: BLE001 - colours are a nicety; the evidence still shows
        return {}
