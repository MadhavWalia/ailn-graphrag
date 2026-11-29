"""The bridge's parts, without running LightRAG's pipeline."""

from __future__ import annotations

import asyncio
import logging

import numpy as np
import pytest

from ailn_graphrag.bridge import (
    GatewayLlm,
    NoTextInLightRagLogs,
    compile_aliases,
    current_run,
    doc_id_of_chunk,
    lightrag_model_kwargs,
    make_embedding_func,
    make_extraction_hook,
    quiet_lightrag_logs,
    run_scope,
    sha256_hex,
    unmatched_vector,
)
from ailn_graphrag.bridge.run import RunState
from ailn_graphrag.llm import (
    EmbeddingSettings,
    FakeEmbeddingClient,
    FakeModelClient,
    GatewaySettings,
    ModelBlockedError,
)

CHUNK = "The CHC handles every Chargeback."
PROMPT = f"---Task---\nExtract entities and relationships\n---Input Text---\n```\n{CHUNK}\n```\n"


# --- the run --------------------------------------------------------------------------------------


def test_doc_id_of_chunk():
    assert doc_id_of_chunk("doc-30458ad5-chunk-000") == "doc-30458ad5"
    assert doc_id_of_chunk("doc-a-chunk-1-chunk-002") == "doc-a-chunk-1"  # the last marker counts
    assert doc_id_of_chunk("plain") is None


def test_a_chunk_claims_every_blocked_prompt_that_held_it():
    run = RunState("r1")
    run.chat_blocked(PROMPT)  # first extraction call
    run.chat_blocked("history:\n" + PROMPT + "\nfind what you missed")  # a gleaning call
    run.chat_blocked("Summarise: Chargeback is ...")  # a description summary: no chunk
    assert run.claim_chat_block("doc-abc-chunk-001", CHUNK) == 2
    assert run.claim_chat_block("doc-abc-chunk-001", CHUNK) == 0
    assert [(b.kind, b.chunk_id, b.doc_id, b.chunk_sha256) for b in run.blocks] == [
        ("chat", "doc-abc-chunk-001", "doc-abc", sha256_hex(CHUNK))
    ] * 2
    blocks = run.finish()  # the summary prompt becomes a block of its own, hash only
    assert len(blocks) == 3 and blocks[-1].chunk_id is None and blocks[-1].doc_id is None
    assert run.pending_prompts == []


def test_empty_chunk_text_claims_nothing():
    run = RunState("r1")
    run.chat_blocked(PROMPT)
    assert run.claim_chat_block("doc-a-chunk-000", "") == 0


async def test_the_run_reaches_tasks_started_inside_it():
    seen = []

    async def worker():
        seen.append(current_run().run_id if current_run() else None)

    with run_scope("run-7"):
        await asyncio.create_task(worker())
    await asyncio.create_task(worker())
    assert seen == ["run-7", None]


# --- the model function ---------------------------------------------------------------------------


async def test_gateway_llm_sends_history_and_prompt_after_the_instructions():
    fake = FakeModelClient(responder=lambda r: {"text": "ok"})
    llm = GatewayLlm(fake, "lightrag.query")
    history = [
        {"role": "user", "content": "earlier question"},
        {"role": "assistant", "content": "earlier answer"},
        {"role": "system", "content": "ignored"},
    ]
    text = await llm(
        "the prompt", system_prompt="be brief", history_messages=history, response_format={"type": "json_object"}
    )
    (request,) = fake.requests
    assert text == "ok"
    assert request.program_id == "lightrag.query" and request.instructions == "be brief"
    assert [(t.role, t.content) for t in request.messages] == [
        ("user", "earlier question"),
        ("assistant", "earlier answer"),
        ("user", "the prompt"),
    ]


async def test_gateway_llm_without_a_system_prompt_uses_default_instructions():
    fake = FakeModelClient(responder=lambda r: {"text": "ok"})
    await GatewayLlm(fake)("p")
    assert fake.requests[0].instructions == "Follow the instructions in the message."


async def test_a_stream_request_gets_an_iterator():
    llm = GatewayLlm(FakeModelClient(responder=lambda r: {"text": "whole answer"}))
    stream = await llm("p", stream=True)
    assert [part async for part in stream] == ["whole ", "answer"]  # the client's pieces (LDR-0038)


async def test_a_client_without_stream_gives_one_piece():
    class WholeOnly:
        def __init__(self):
            self.inner = FakeModelClient(responder=lambda r: {"text": "whole answer"})

        async def complete(self, request):
            return await self.inner.complete(request)

    stream = await GatewayLlm(WholeOnly())("p", stream=True)
    assert [part async for part in stream] == ["whole answer"]


async def test_a_block_gives_an_empty_answer_and_tells_the_run():
    def refuse(_request):
        raise ModelBlockedError("filtered")

    llm = GatewayLlm(FakeModelClient(responder=refuse), "lightrag.extract")
    assert await llm("outside a run") == ""  # no run: nothing to record, no failure
    with run_scope("r1") as run:
        assert await llm(PROMPT, history_messages=[{"role": "user", "content": "before"}]) == ""
    assert llm.blocked == 2 and llm.calls == 2
    assert len(run.pending_prompts) == 1 and CHUNK in run.pending_prompts[0] and "before" in run.pending_prompts[0]


async def test_other_model_errors_propagate():
    from ailn_graphrag.llm import ModelTimeoutError

    def slow(_request):
        raise ModelTimeoutError("deadline")

    with pytest.raises(ModelTimeoutError):
        await GatewayLlm(FakeModelClient(responder=slow))("p")


# --- the embedding function -----------------------------------------------------------------------


async def test_embedding_func_is_asymmetric_and_sized():
    func = make_embedding_func(FakeEmbeddingClient(dimensions=16))
    assert func.embedding_dim == 16 and func.supports_asymmetric is True
    vectors = await func.func(["a red bicycle"], context="query")
    assert vectors.shape == (1, 16) and vectors.dtype == np.float32


async def test_a_blocked_text_gets_the_unmatched_vector_and_its_hash_goes_to_the_run():
    embedder = FakeEmbeddingClient(dimensions=8, blocked={"forbidden"})
    func = make_embedding_func(embedder)
    with run_scope("r1") as run:
        vectors = await func.func(["fine text", "forbidden text", "also fine"])
    assert np.array_equal(vectors[1], unmatched_vector(8))
    assert not np.array_equal(vectors[0], unmatched_vector(8))
    assert [(b.kind, b.chunk_sha256) for b in run.blocks] == [("embedding", sha256_hex("forbidden text"))]
    assert float(np.linalg.norm(unmatched_vector(8))) == 1.0


# --- the extraction hook --------------------------------------------------------------------------


def _rows():
    nodes = {
        "CHC": [{"entity_name": "CHC", "description": "a"}],
        "Chargeback": [{"entity_name": "Chargeback", "description": "b"}],
        "Customer Help Center": [{"entity_name": "Customer Help Center", "description": "c"}],
    }
    edges = {
        ("CHC", "Chargeback"): [{"src_id": "CHC", "tgt_id": "Chargeback"}],
        ("CHC", "Customer Help Center"): [{"src_id": "CHC", "tgt_id": "Customer Help Center"}],
    }
    return nodes, edges


def test_aliases_rename_nodes_and_edge_ends_and_drop_self_relations():
    hook = make_extraction_hook(lambda: {"chc": " Customer Help Center "})
    nodes, edges = hook("doc-a-chunk-000", "text", *_rows())
    assert sorted(nodes) == ["Chargeback", "Customer Help Center"]
    assert [r["entity_name"] for r in nodes["Customer Help Center"]] == ["Customer Help Center"] * 2
    assert list(edges) == [("Customer Help Center", "Chargeback")]  # CHC–Customer Help Center collapsed
    assert edges[("Customer Help Center", "Chargeback")][0]["src_id"] == "Customer Help Center"


def test_no_aliases_leaves_rows_untouched():
    nodes, edges = _rows()
    assert make_extraction_hook()("k", "t", nodes, edges) == (nodes, edges)


def test_the_alias_map_is_read_for_every_chunk():
    table = {}
    hook = make_extraction_hook(lambda: table)
    assert "CHC" in hook("k", "t", *_rows())[0]
    table["CHC"] = "Customer Help Center"
    assert "CHC" not in hook("k", "t", *_rows())[0]


def test_alias_chains_and_identity_aliases():
    with pytest.raises(ValueError, match="can't chain"):
        compile_aliases({"CHC": "Customer Help Center", "Customer Help Center": "Help Center"})
    assert compile_aliases({"CHC": "chc"}) == {}  # same entity after normalising: nothing to do
    assert compile_aliases({"“CHC”": "Customer Help Center"}) == {"chc": "Customer Help Center"}


def test_the_hook_claims_blocks_for_its_chunk():
    hook = make_extraction_hook()
    with run_scope("r1") as run:
        run.chat_blocked(PROMPT)
        hook("doc-a-chunk-002", CHUNK, {}, {})
    assert [(b.chunk_id, b.doc_id) for b in run.blocks] == [("doc-a-chunk-002", "doc-a")]


# --- logs and LightRAG arguments --------------------------------------------------------------------


def test_lightrag_messages_are_withheld_unless_known_safe():
    def record(message):
        return logging.LogRecord("lightrag", logging.ERROR, "operate.py", 42, message, (), None)

    secret = record("Merged entity: Customer Help Center (from 'a private document')")
    safe = record("Failed to extract document doc-123: 3 chunks")
    NoTextInLightRagLogs().filter(secret)
    NoTextInLightRagLogs().filter(safe)
    assert secret.getMessage() == "message withheld (operate.py:42)"
    assert safe.getMessage().startswith("Failed to extract document")


def test_quiet_lightrag_logs_is_idempotent():
    quiet_lightrag_logs()
    quiet_lightrag_logs()
    logger = logging.getLogger("lightrag")
    assert logger.level == logging.ERROR
    assert sum(isinstance(f, NoTextInLightRagLogs) for f in logger.filters) == 1


def test_lightrag_kwargs_follow_the_gateway_settings():
    llm = GatewaySettings(max_concurrency=12, call_deadline_sec=900.0)
    emb = EmbeddingSettings(max_concurrency=3, batch_size=32, call_deadline_sec=1800.0, dimensions=8)
    kwargs = lightrag_model_kwargs(FakeModelClient(), FakeEmbeddingClient(dimensions=8), llm, emb)
    assert kwargs["llm_model_max_async"] == 12 and kwargs["embedding_func_max_async"] == 3
    assert kwargs["embedding_batch_num"] == 32
    assert (kwargs["default_llm_timeout"], kwargs["default_embedding_timeout"]) == (900, 1800)
    assert {r: c.func.program_id for r, c in kwargs["role_llm_configs"].items()} == {
        "extract": "lightrag.extract",
        "keyword": "lightrag.keyword",
        "query": "lightrag.query",
    }


def test_lightrag_stays_quiet_when_quietened_before_its_first_import(tmp_path):
    """Seen on the Mac: quieting before LightRAG's first import let its import reset the level to
    INFO, so every INFO line printed as "message withheld"."""
    import subprocess
    import sys

    code = (
        "import logging;"
        "from ailn_graphrag.bridge.logs import quiet_lightrag_logs;"
        "assert 'lightrag' not in __import__('sys').modules;"
        "quiet_lightrag_logs();"
        "from lightrag import LightRAG;"
        "assert logging.getLogger('lightrag').getEffectiveLevel() == logging.ERROR, logging.getLogger('lightrag').level"
    )
    result = subprocess.run([sys.executable, "-c", code], check=False, cwd=tmp_path, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr[-1500:]


@pytest.mark.parametrize(
    "message, kept",
    [
        (
            "Failed to extract entities and relationships: lightrag.extract: rejected (HTTP 400, BadRequestError: context_length_exceeded)",
            "lightrag.extract: rejected (HTTP 400, BadRequestError: context_length_exceeded)",
        ),
        (
            "Failed to extract entities and relationships: lightrag.extract: rate_limited after 9 tries (HTTP 429, RateLimitError)",
            "lightrag.extract: rate_limited after 9 tries (HTTP 429, RateLimitError)",
        ),
        (
            "Failed to extract entities and relationships: lightrag: timeout (TimeoutError)",
            "lightrag: timeout (TimeoutError)",
        ),
        ("Failed to extract entities and relationships: Invalid entity 'Card Dispute' in chunk text", None),
        ("Merging the Chargeback description failed: rejected (HTTP 400)", None),
    ],
)
def test_only_ailns_content_free_gateway_errors_pass_the_log_filter(message, kept):
    from ailn_graphrag.bridge.logs import model_error

    assert model_error(message) == kept
    record = logging.LogRecord("lightrag", logging.ERROR, "lightrag.py", 4718, message, None, None)
    NoTextInLightRagLogs().filter(record)
    shown = record.getMessage()
    assert shown == (f"{kept} (lightrag.py:4718)" if kept else "message withheld (lightrag.py:4718)")
    assert "Card Dispute" not in shown and "Chargeback" not in shown


def test_error_classes_from_lightrags_messages():
    from ailn_graphrag.ingest.runs import _error_class

    assert (
        _error_class(
            "Failed to extract entities and relationships: lightrag.extract: rejected (HTTP 400, BadRequestError)"
        )
        == "model:rejected:400"
    )
    assert _error_class("x: lightrag.extract: timeout after 3 tries (TimeoutError)") == "model:timeout"
    assert _error_class("chunk 'Card Dispute' could not be parsed") == "lightrag"
    assert _error_class(None) == "lightrag"


def test_lightrag_can_copy_its_config_with_the_real_gateway_clients(tmp_path, monkeypatch):
    """Seen on the Mac: every extraction failed with "cannot pickle '_thread.RLock' object".
    LightRAG deep-copies its fields on every operation; the real client's model (safechain, with
    its HTTP client) holds a thread lock. The fakes hold none, so only this test reproduces it."""
    import copy
    import threading

    from lightrag import LightRAG

    from ailn_graphrag.llm import EmbeddingSettings, GatewayModelClient, GatewaySettings
    from ailn_graphrag.llm.embeddings import GatewayEmbeddingClient

    class SafechainLike:
        def __init__(self):
            self.lock = threading.RLock()  # what an httpx client holds

    for name, value in {"POSTGRES_USER": "x", "POSTGRES_PASSWORD": "x", "POSTGRES_DATABASE": "x"}.items():
        monkeypatch.setenv(name, value)  # LightRAG checks they exist; nothing connects here
    chat = GatewayModelClient(GatewaySettings())
    chat._model = SafechainLike()  # as after the first call
    embedder = GatewayEmbeddingClient(EmbeddingSettings())
    embedder._model = SafechainLike()
    kwargs = lightrag_model_kwargs(chat, embedder, GatewaySettings(), EmbeddingSettings())
    rag = LightRAG(
        working_dir=str(tmp_path),
        kv_storage="PGKVStorage",
        vector_storage="PGVectorStorage",
        graph_storage="PGTableGraphStorage",
        doc_status_storage="PGDocStatusStorage",
        **kwargs,
    )
    config = rag._build_global_config()  # raised TypeError before the fix
    assert config["llm_model_func"] is kwargs["llm_model_func"]  # the same object, not a copy
    assert copy.deepcopy(chat) is chat and copy.copy(chat) is chat and copy.deepcopy(embedder) is embedder
    llm = kwargs["llm_model_func"]
    assert copy.deepcopy(llm) is llm and copy.deepcopy(llm).client.gate is chat.gate  # one rate gate


def test_lightrags_delete_refusals_pass_the_log_filter():
    """Seen on the Mac: a redacted retry's refusal (lightrag.py:8673) read "message withheld",
    hiding that Repair was the fix. Its message is a doc id, namespaces and the remedy."""
    from ailn_graphrag.bridge.logs import NoTextInLightRagLogs

    text = (
        "Refusing to delete document doc-0a1b: Refusing to purge document doc-0a1b: recovery anchor"
        " row(s) missing or unusable (full_entities, full_relations)"
    )
    kept = logging.LogRecord("lightrag", logging.ERROR, "lightrag.py", 8673, text, (), None)
    NoTextInLightRagLogs().filter(kept)
    assert kept.getMessage() == text
