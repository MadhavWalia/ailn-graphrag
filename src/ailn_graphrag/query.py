"""C04 — asking a store: retrieval only, an answer, a streamed answer, and batches of retrievals.

Every result carries what the console's accordions show (LDR-0014): the keywords, the graph that
was looked at (the entities and relations used, shaped like a subgraph), the chunks, the references
with their catalog documents, and LightRAG's processing numbers. Each query runs in its own scope,
so gateway blocks are counted on the query they hit, never on a neighbour (cfr LDR-0044; LDR-0037).

``retrieve_many`` batches a list of queries (cfr LDR-0044): their keywords come from one
structured model call, every query and keyword string is embedded in one call, and LightRAG is given
the keywords (so it makes no keyword call of its own) and served the vectors from a per-batch
lookup. Queries never read or write LightRAG's answer cache (LDR-0037).
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import AsyncIterator, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from ailn_graphrag.bridge import query_vectors, run_scope
from ailn_graphrag.engine import StoreRegistry, lightrag_api
from ailn_graphrag.graph import Edge, Node, SourceDocument, Subgraph
from ailn_graphrag.llm import ModelBlockedError, ModelRequest, embed_allowing_blocks
from ailn_graphrag.telemetry import get_logger

logger = get_logger(__name__)

KEYWORDS_PROGRAM = "ailn.keywords"
KEYWORDS_VERSION = "keywords-1"
KEYWORDS_CAP = 8
QUERY_PURPOSE = "lightrag.query"
# QueryParam fields a caller may set (LightRAG's QueryRequest, base.py:91); stream is AILN's choice.
PARAMS = frozenset(
    {
        "mode",
        "top_k",
        "chunk_top_k",
        "max_entity_tokens",
        "max_relation_tokens",
        "max_total_tokens",
        "hl_keywords",
        "ll_keywords",
        "conversation_history",
        "response_type",
        "user_prompt",
        "enable_rerank",
        "disable_user_prompt_prefix",
    }
)
KEYWORD_INSTRUCTIONS = (
    "For each query, write the keywords a knowledge-graph search needs. low_level: the specific "
    "entities, products, actions and terms the query names, as a document would name them. "
    "high_level: the broader process or theme it is about. A few of each, from the query's own words; "
    "invent nothing. Answer for every query id given."
)


@dataclass
class Reference:
    """A document used to answer: its reference id in the answer, and its catalog entry (title, URL)."""

    reference_id: str
    name: str
    document: SourceDocument


@dataclass
class Retrieval:
    """What a question found: the ``keywords`` searched with, the ``graph`` looked at, the
    ``entities``, ``relations`` and ``chunks`` of the context, the ``references`` (documents, by title
    and URL), LightRAG's ``processing`` counts and timings, and how many of the question's gateway
    calls were ``blocked``."""

    query: str
    status: str  # LightRAG's: success, failure
    message: str
    mode: str | None
    keywords: dict[str, list[str]]
    graph: Subgraph  # the entities and relations used
    entities: list[dict[str, Any]]
    relations: list[dict[str, Any]]
    chunks: list[dict[str, Any]]
    references: list[Reference]
    processing: dict[str, Any]
    blocked: int = 0  # gateway blocks on this query's own calls


@dataclass
class Answer:
    """An answer: its ``text`` and the :class:`Retrieval` it was built from."""

    text: str
    retrieval: Retrieval
    from_model: bool = True


@dataclass
class StreamEvent:
    """One event of a streamed answer: ``kind`` is ``progress``, ``evidence``, ``delta``, ``done``
    or ``error``, with its ``data``."""

    kind: str  # progress, evidence, delta, done, error
    data: Any = None


@dataclass
class _Batch:
    keywords: dict[str, tuple[list[str], list[str]]] = field(default_factory=dict)
    blocked: set[str] = field(default_factory=set)


class QueryRejectedError(ValueError):
    """LightRAG refused the query before searching (empty, or too short to search with)."""


class Query:
    def __init__(self, registry: StoreRegistry) -> None:
        self.registry = registry
        self.pool = registry.pool

    async def retrieve(self, store: str, query: str, **params: Any) -> Retrieval:
        """Retrieval only (``aquery_data``): no answer is generated."""
        opened = await self.registry.open(store)
        with run_scope(_scope_id()) as scope, _rejections():
            result = await opened.rag.aquery_data(query, param=_param(params))
            blocked = len(scope.finish())
        return await self._retrieval(store, query, result, blocked)

    async def answer(self, store: str, query: str, *, system_prompt: str | None = None, **params: Any) -> Answer:
        """An answer with its references and evidence (``aquery_llm``)."""
        opened = await self.registry.open(store)
        with run_scope(_scope_id()) as scope, _rejections():
            result = await opened.rag.aquery_llm(
                query, param=_param(params, include_references=True), system_prompt=system_prompt
            )
            blocked = len(scope.finish())
        llm = result.get("llm_response") or {}
        retrieval = await self._retrieval(store, query, result, blocked)
        return Answer(str(llm.get("content") or ""), retrieval, bool(llm.get("llm_generated", True)))

    async def answer_stream(
        self, store: str, query: str, *, system_prompt: str | None = None, **params: Any
    ) -> AsyncIterator[StreamEvent]:
        """Events: ``progress`` (LightRAG's query stages), then ``evidence`` (a ``Retrieval``), the
        answer as ``delta`` pieces as the gateway sends them (LDR-0038), and ``done`` with the block
        count and timings (``first_piece_sec``, ``total_sec``, as the WebUI shows). Errors end with
        ``error`` carrying the error's type only; a cut answer's pieces stay sent.

        The query runs in one producer task that owns the query's scope; this generator only reads
        its queue, so a consumer may pull each event from a different task (the sync wrappers, a web
        server) without breaking the scope (LDR-0039). Closing the generator cancels the query."""
        opened = await self.registry.open(store)
        param = _param(params, stream=True, include_references=True)
        _validate(query, param.mode)  # refused before the stream starts, as retrieve and answer are
        events: asyncio.Queue[StreamEvent] = asyncio.Queue()

        async def produce() -> None:
            started, first = time.monotonic(), None

            async def progress(stage: Any) -> None:
                await events.put(StreamEvent("progress", str(getattr(stage, "value", stage))))

            with run_scope(_scope_id()) as scope:
                try:
                    with _rejections():
                        result = await opened.rag.aquery_llm(
                            query, param=param, system_prompt=system_prompt, progress_callback=progress
                        )
                    llm = result.get("llm_response") or {}
                    await events.put(
                        StreamEvent("evidence", await self._retrieval(store, query, result, len(scope.blocks)))
                    )
                    iterator = llm.get("response_iterator")
                    async for piece in iterator if iterator is not None else _one(llm.get("content")):
                        if piece:
                            first = first if first is not None else time.monotonic() - started
                            await events.put(StreamEvent("delta", piece))
                    await events.put(
                        StreamEvent(
                            "done",
                            {
                                "blocked": len(scope.finish()),
                                "first_piece_sec": None if first is None else round(first, 3),
                                "total_sec": round(time.monotonic() - started, 3),
                            },
                        )
                    )
                except Exception as exc:  # noqa: BLE001 - reported to the stream, type only (no content)
                    await events.put(StreamEvent("error", type(exc).__name__))

        producer = asyncio.create_task(produce(), name="ailn query stream")
        try:
            while True:
                event = await events.get()
                yield event
                if event.kind in ("done", "error"):
                    return
        finally:
            if not producer.done():
                producer.cancel()
                await asyncio.gather(producer, return_exceptions=True)

    async def prompt(self, store: str, query: str, *, context_only: bool = False, **params: Any) -> str:
        """The assembled context (``context_only``) or the whole prompt, without the answering call."""
        opened = await self.registry.open(store)
        flag = {"only_need_context": True} if context_only else {"only_need_prompt": True}
        with run_scope(_scope_id()):
            result = await opened.rag.aquery_llm(query, param=_param(params, **flag))
        return str((result.get("llm_response") or {}).get("content") or "")

    async def retrieve_many(
        self, store: str, queries: Sequence[str], *, concurrency: int = 16, **params: Any
    ) -> list[Retrieval]:
        """Retrieve for many queries: unique ones once, one keyword call and one embedding call for
        the batch, then the searches concurrently. Results come back in the order given."""
        if "hl_keywords" in params or "ll_keywords" in params:
            raise ValueError("retrieve_many writes each query's keywords itself")
        opened = await self.registry.open(store)
        unique = list(dict.fromkeys(queries))
        if not unique:
            return []
        ids = {f"q{i}": q for i, q in enumerate(unique)}
        batch = _Batch()
        await self._keywords(ids, batch)
        texts: list[str] = []
        for qid, q in ids.items():
            hl, ll = batch.keywords.get(qid, ([], [q]))
            texts += [q, ", ".join(ll), ", ".join(hl)]
        texts = [t for t in dict.fromkeys(texts) if t]
        found = await embed_allowing_blocks(self.registry.embedder, texts, purpose=QUERY_PURPOSE)
        lookup = {t: v for t, v in zip(texts, found, strict=True) if v is not None}
        gate = asyncio.Semaphore(concurrency)

        async def one(qid: str, q: str) -> Retrieval:
            hl, ll = batch.keywords.get(qid, ([], [q]))
            async with gate:
                with run_scope(_scope_id()) as scope, query_vectors(lookup):
                    result = await opened.rag.aquery_data(
                        q, param=_param({**params, "hl_keywords": hl, "ll_keywords": ll})
                    )
                    blocked = len(scope.finish()) + (qid in batch.blocked)
            return await self._retrieval(store, q, result, blocked)

        results = await asyncio.gather(*(one(qid, q) for qid, q in ids.items()))
        by_query = dict(zip(unique, results, strict=True))
        return [by_query[q] for q in queries]

    # --- helpers ----------------------------------------------------------------------------------

    async def _keywords(self, ids: dict[str, str], batch: _Batch) -> None:
        """One call for the batch; a blocked call is split in half and tried again. A query left
        without keywords searches with its own text as its one low-level keyword, so LightRAG never
        writes keywords of its own."""
        try:
            response = await self.registry.chat.complete(_keyword_request(ids))
        except ModelBlockedError:
            if len(ids) == 1:
                batch.blocked |= set(ids)
                logger.warning("ailn.keywords: the gateway blocked one query's keyword call")
                return
            items = list(ids.items())
            half = len(items) // 2
            await self._keywords(dict(items[:half]), batch)
            await self._keywords(dict(items[half:]), batch)
            return
        for row in response.output.get("queries") or []:
            qid = row.get("id")
            if qid in ids:
                hl, ll = _clean(row.get("high_level")), _clean(row.get("low_level"))
                if hl or ll:
                    batch.keywords[qid] = (hl, ll or [ids[qid]])

    async def _retrieval(self, store: str, query: str, result: dict[str, Any], blocked: int) -> Retrieval:
        data = result.get("data") or {}
        meta = result.get("metadata") or {}
        entities = list(data.get("entities") or [])
        relations = list(data.get("relationships") or [])
        refs = list(data.get("references") or [])
        docs = await self._catalog([r.get("file_path", "") for r in refs])
        return Retrieval(
            query=query,
            status=str(result.get("status", "")),
            message=str(result.get("message", "")),
            mode=meta.get("query_mode"),
            keywords={
                "high_level": list((meta.get("keywords") or {}).get("high_level") or []),
                "low_level": list((meta.get("keywords") or {}).get("low_level") or []),
            },
            graph=_looked_at(entities, relations),
            entities=entities,
            relations=relations,
            chunks=list(data.get("chunks") or []),
            references=[
                Reference(str(r.get("reference_id", "")), r.get("file_path", ""), docs[r.get("file_path", "")])
                for r in refs
            ],
            processing=dict(meta.get("processing_info") or {}),
            blocked=blocked,
        )

    async def _catalog(self, names: list[str]) -> dict[str, SourceDocument]:
        ids = {name: lightrag_api.doc_id_for(name) for name in names if name}
        rows = await self.pool.fetch(
            "SELECT doc_id, source_id, title, url FROM ailn.document WHERE doc_id = ANY($1::text[])", list(ids.values())
        )
        catalog = {r["doc_id"]: r for r in rows}
        out = {}
        for name, doc_id in ids.items():
            row = catalog.get(doc_id)
            out[name] = SourceDocument(doc_id, name, row["title"], row["url"]) if row else SourceDocument(doc_id, name)
        out[""] = SourceDocument("", "")
        return out


@contextmanager
def _rejections() -> Iterator[None]:
    from lightrag.query_validation import QueryValidationError

    try:
        yield
    except QueryValidationError as exc:
        raise QueryRejectedError(str(exc)) from None


def _validate(query: str, mode: str) -> None:
    """LightRAG's own checks, which ``aquery_llm`` runs first (``query_validation.py``)."""
    from lightrag.query_validation import validate_query_not_empty, validate_rag_query

    with _rejections():
        validate_query_not_empty(query)
        if mode != "bypass":
            validate_rag_query(query)


async def _one(text: Any) -> AsyncIterator[str]:
    if text:
        yield str(text)


def _scope_id() -> str:
    return f"query_{uuid.uuid4().hex}"


def _param(params: dict[str, Any], **fixed: Any) -> Any:
    from lightrag import QueryParam

    unknown = set(params) - PARAMS
    if unknown:
        raise ValueError(f"unknown query parameter(s): {', '.join(sorted(unknown))}")
    return QueryParam(**{**params, **fixed})


def _keyword_request(ids: dict[str, str]) -> ModelRequest:
    schema = {
        "type": "object",
        "properties": {
            "queries": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "string", "enum": list(ids)},
                        "high_level": {"type": "array", "items": {"type": "string"}},
                        "low_level": {"type": "array", "items": {"type": "string"}},
                    },
                    "required": ["id", "high_level", "low_level"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["queries"],
        "additionalProperties": False,
    }
    return ModelRequest(
        program_id=KEYWORDS_PROGRAM,
        program_version=KEYWORDS_VERSION,
        instructions=KEYWORD_INSTRUCTIONS,
        inputs={"queries": [{"id": qid, "text": q} for qid, q in ids.items()]},
        output_schema=schema,
    )


def _clean(words: Any) -> list[str]:
    out: list[str] = []
    for w in words or []:
        w = " ".join(str(w).split())
        if w and w.casefold() not in {o.casefold() for o in out}:
            out.append(w)
    return out[:KEYWORDS_CAP]


def _looked_at(entities: list[dict[str, Any]], relations: list[dict[str, Any]]) -> Subgraph:
    """The part of the graph the query used, shaped like a ``Subgraph`` so the viewer draws it."""
    nodes = {
        e["entity_name"]: Node(e["entity_name"], [e.get("entity_type") or ""], dict(e))
        for e in entities
        if e.get("entity_name")
    }
    edges = []
    for r in relations:
        src, tgt = r.get("src_id"), r.get("tgt_id")
        if not src or not tgt:
            continue
        for name in (src, tgt):
            nodes.setdefault(name, Node(name, [], {"entity_name": name}))
        edges.append(Edge(f"{src}-{tgt}", src, tgt, r.get("keywords"), dict(r)))
    return Subgraph(list(nodes.values()), edges, False)
