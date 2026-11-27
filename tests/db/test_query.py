"""Querying a store (C04) against Postgres, with real LightRAG and fake models.

Includes the acceptance tests the cfr review set for this step (cfr LDR-0044, C04): blocks counted
per query, and a batch costing one keyword call and one embedding call with no lookup miss.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest

from ailn_graphrag.ingest import Ingestor, SourceDocument
from ailn_graphrag.query import KEYWORDS_PROGRAM, Query


class _NoMask:
    def mask(self, text):
        return text


@pytest.fixture
async def store(registry):
    name = f"q-{uuid.uuid4().hex[:10]}"
    await registry.create(name)
    await Ingestor(registry, masker_factory=_NoMask).ingest(
        name,
        [
            SourceDocument(
                "help/disputes",
                text="The CHC handles every Chargeback for the Merchant.",
                title="Disputes",
                url="https://help/d",
            ),
            SourceDocument(
                "help/cards", text="A Card Dispute starts with the Merchant and the Chargeback.", title="Cards"
            ),
        ],
        source="t",
        redact_policy="never",
    )
    return name


def _calls(registry, program):
    return sum(r.program_id == program for r in registry.chat.requests)


async def test_retrieve_returns_the_evidence_and_catalog_references(registry, store):
    before = _calls(registry, "lightrag.keyword")
    r = await Query(registry).retrieve(store, "how does the help center handle a chargeback?", mode="mix")
    assert r.status == "success" and r.mode == "mix" and r.blocked == 0
    assert r.keywords == {"high_level": ["card disputes"], "low_level": ["chargeback"]}
    assert _calls(registry, "lightrag.keyword") == before + 1  # LightRAG wrote the keywords
    assert r.entities and r.chunks and r.references
    assert {n.id for n in r.graph.nodes} >= {e["entity_name"] for e in r.entities}
    assert all(e.source in {n.id for n in r.graph.nodes} for e in r.graph.edges)
    titles = {ref.document.title for ref in r.references}
    assert titles <= {"Disputes", "Cards"} and titles
    assert {"final_chunks_count"} <= set(r.processing)


async def test_answers_are_never_served_from_a_cache(registry, store):
    q = Query(registry)
    before = _calls(registry, "lightrag.query")
    first = await q.answer(store, "how is a chargeback handled?")
    second = await q.answer(store, "how is a chargeback handled?")
    assert first.text == second.text == "An answer from the fake model." and first.from_model
    assert _calls(registry, "lightrag.query") == before + 2  # asked twice, answered twice (LDR-0037)
    assert first.retrieval.references
    cached = await registry.pool.fetchval(
        "SELECT count(*) FROM public.lightrag_llm_cache WHERE workspace = $1 AND id NOT LIKE 'default:%'", store
    )
    assert cached == 0


async def test_a_streamed_answer_sends_progress_evidence_then_the_answer(registry, store):
    events = [e async for e in Query(registry).answer_stream(store, "how is a chargeback handled?")]
    kinds = [e.kind for e in events]
    assert kinds[-1] == "done" and "evidence" in kinds and "delta" in kinds
    assert kinds.index("evidence") < kinds.index("delta")
    assert all(k == "progress" for k in kinds[: kinds.index("evidence")]) and kinds[0] == "progress"
    assert "".join(e.data for e in events if e.kind == "delta") == "An answer from the fake model."
    assert sum(e.kind == "delta" for e in events) > 1  # streamed in the client's pieces (LDR-0038)
    done = events[-1].data
    assert done["blocked"] == 0 and 0 <= done["first_piece_sec"] <= done["total_sec"]  # as the WebUI shows


async def test_context_and_prompt_without_an_answer(registry, store):
    q = Query(registry)
    before = _calls(registry, "lightrag.query")
    context = await q.prompt(store, "how is a chargeback handled?", context_only=True)
    whole = await q.prompt(store, "how is a chargeback handled?")
    assert "Chargeback" in context and "Chargeback" in whole and whole != context
    assert _calls(registry, "lightrag.query") == before  # no answering call


async def test_blocks_count_on_the_query_they_hit_only(registry, store):
    """cfr LDR-0044 §3.4: three queries at once, one keyword call blocked: only that one is marked."""
    q = Query(registry)
    results = await asyncio.gather(
        q.retrieve(store, "how is a chargeback handled?"),
        q.retrieve(store, "BLOCKME what does the merchant do?"),
        q.retrieve(store, "what is a card dispute?"),
    )
    assert [r.blocked for r in results] == [0, 1, 0]


async def test_a_blocked_query_embedding_matches_nothing_and_is_counted(registry, store):
    r = await Query(registry).retrieve(store, "embedblock the chargeback", mode="naive")
    assert r.blocked >= 1  # no exception: the blocked text got the unmatched vector


async def test_retrieve_many_makes_one_keyword_and_one_embedding_call(registry, store):
    q = Query(registry)
    opened = await registry.open(store)
    queries = ["how does the CHC handle a Chargeback?", "what does the Merchant do?", "what is a Card Dispute?"]
    lightrag_kw, ours = _calls(registry, "lightrag.keyword"), _calls(registry, KEYWORDS_PROGRAM)
    embeds, misses = len(registry.embedder.calls), opened.embedding_stats.query_misses

    results = await q.retrieve_many(store, [*queries, queries[0]], mode="mix")

    assert [r.query for r in results] == [*queries, queries[0]] and results[0] is results[3]
    assert _calls(registry, KEYWORDS_PROGRAM) == ours + 1
    assert _calls(registry, "lightrag.keyword") == lightrag_kw  # LightRAG wrote no keywords
    assert len(registry.embedder.calls) == embeds + 1
    assert opened.embedding_stats.query_misses == misses  # every vector came from the batch
    assert results[0].keywords == {"high_level": ["card disputes"], "low_level": ["CHC", "Chargeback"]}
    assert all(r.status == "success" and r.blocked == 0 for r in results)

    # Each result is what retrieve finds with the same keywords.
    alone = await q.retrieve(
        store, queries[0], mode="mix", hl_keywords=["card disputes"], ll_keywords=["CHC", "Chargeback"]
    )
    assert {e["entity_name"] for e in alone.entities} == {e["entity_name"] for e in results[0].entities}


async def test_retrieve_many_splits_a_blocked_keyword_call(registry, store):
    q = Query(registry)
    ours = _calls(registry, KEYWORDS_PROGRAM)
    results = await q.retrieve_many(
        store,
        ["how does the CHC handle a Chargeback?", "BLOCKME the Merchant", "what is a Card Dispute?", "the Merchant"],
    )
    assert _calls(registry, KEYWORDS_PROGRAM) > ours + 1  # split in halves until the blocked one
    by_query = {r.query: r for r in results}
    blocked = by_query["BLOCKME the Merchant"]
    assert blocked.blocked == 1 and blocked.keywords["low_level"] == ["BLOCKME the Merchant"]
    assert all(r.blocked == 0 for r in results if r is not blocked)


async def test_bad_parameters_are_refused(registry, store):
    from ailn_graphrag.query import QueryRejectedError

    q = Query(registry)
    with pytest.raises(QueryRejectedError, match="too short"):
        await q.retrieve(store, "hi")
    ok = await q.retrieve(store, "how is a chargeback handled?", disable_user_prompt_prefix=True)
    assert ok.status == "success"
    with pytest.raises(ValueError, match="unknown query parameter"):
        await q.retrieve(store, "x?", temperature=0)
    with pytest.raises(ValueError, match="writes each query's keywords"):
        await q.retrieve_many(store, ["x?"], hl_keywords=["a"])
    assert await q.retrieve_many(store, []) == []


async def test_a_stream_can_be_pulled_from_different_tasks(registry, store):
    """The sync wrappers and web servers pull each event in its own task; the query's scope lives in
    the producer task, so this works (it broke when the scope spanned the generator's yields)."""
    stream = Query(registry).answer_stream(store, "how is a chargeback handled?")
    kinds = []
    while True:
        try:
            event = await asyncio.create_task(stream.__anext__())
        except StopAsyncIteration:
            break
        kinds.append(event.kind)
    assert kinds[-1] == "done" and "delta" in kinds


async def test_closing_a_stream_early_cancels_its_query(registry, store):
    stream = Query(registry).answer_stream(store, "how is a chargeback handled?")
    first = await stream.__anext__()
    assert first.kind == "progress"
    await stream.aclose()
    leftover = [t for t in asyncio.all_tasks() if t.get_name() == "ailn query stream" and not t.done()]
    assert leftover == []


async def test_a_streamed_question_too_short_is_refused_before_streaming(registry, store):
    from ailn_graphrag.query import QueryRejectedError

    with pytest.raises(QueryRejectedError, match="too short"):
        await Query(registry).answer_stream(store, "hi").__anext__()
