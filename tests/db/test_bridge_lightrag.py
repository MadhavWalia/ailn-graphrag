"""The bridge driving real LightRAG 1.5.8 on Postgres, with fake models (the M1 spike, as tests).

LightRAG's Postgres client is a process-wide singleton configured from ``POSTGRES_*`` once, so all
tests here share one database and isolate themselves with a workspace each.
"""

from __future__ import annotations

import asyncio
import os
import sys
import uuid
from urllib.parse import urlsplit

import asyncpg
import pytest

from ailn_graphrag.bridge import lightrag_model_kwargs, run_scope, sha256_hex
from ailn_graphrag.llm import EmbeddingSettings, FakeEmbeddingClient, FakeModelClient, GatewaySettings
from tests.db.conftest import admin_execute, url_for
from tests.lightrag_fakes import lightrag_responder

DIMS = 3072


@pytest.fixture(scope="session")
def lightrag_db(admin_available):
    """One database for every LightRAG test, exported the way LightRAG reads it."""
    name = f"ailn_test_lightrag_{uuid.uuid4().hex[:8]}"
    admin_execute(f'CREATE DATABASE "{name}"')
    url = url_for(name)
    parts = urlsplit(url)
    env = {
        "POSTGRES_HOST": parts.hostname,
        "POSTGRES_PORT": str(parts.port),
        "POSTGRES_USER": parts.username,
        "POSTGRES_PASSWORD": parts.password,
        "POSTGRES_DATABASE": name,
        "POSTGRES_VECTOR_INDEX_TYPE": "HNSW_HALFVEC",
    }
    saved = {k: os.environ.get(k) for k in env}
    os.environ.update(env)
    yield url
    for k, v in saved.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    admin_execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def _lightrag(tmp_path, chat, embedder, aliases=dict):
    from lightrag import LightRAG

    return LightRAG(
        working_dir=str(tmp_path),
        workspace=f"t_{uuid.uuid4().hex[:10]}",
        kv_storage="PGKVStorage",
        vector_storage="PGVectorStorage",
        graph_storage="PGTableGraphStorage",
        doc_status_storage="PGDocStatusStorage",
        enable_llm_cache=False,
        **lightrag_model_kwargs(chat, embedder, GatewaySettings(), EmbeddingSettings(dimensions=DIMS), aliases=aliases),
    )


async def _ingest(rag, texts: dict[str, str], run_id: str):
    from lightrag.api import config as api_config

    argv, sys.argv = sys.argv, sys.argv[:1]  # LightRAG's API config parses argv (LD-01)
    try:
        api_config.initialize_config()
    finally:
        sys.argv = argv
    from lightrag.api.routers.document_routes import pipeline_index_texts

    with run_scope(run_id) as run:
        await pipeline_index_texts(rag, list(texts.values()), file_sources=list(texts), track_id=run_id)
        await rag.apipeline_process_enqueue_documents()
        run.finish()
    return run


async def test_blocks_aliases_roles_and_keywords_through_real_lightrag(lightrag_db, tmp_path):
    chat = FakeModelClient(responder=lightrag_responder())
    embedder = FakeEmbeddingClient(dimensions=DIMS, blocked={"embedblock"})
    rag = _lightrag(tmp_path, chat, embedder, aliases=lambda: {"CHC": "Customer Help Center"})
    await rag.initialize_storages()
    try:
        texts = {
            "disputes-0001.txt": "The CHC handles every Chargeback. A Card Dispute starts with the Merchant.",
            "blocked-0002.txt": "BLOCKME: the Customer Help Center and a Chargeback.",
            "vectors-0003.txt": "embedblock the Merchant and the Chargeback.",
        }
        run = await _ingest(rag, texts, "run-1")

        docs = await rag.aget_docs_by_track_id("run-1")
        by_name = {d.file_path: (doc_id, str(getattr(d.status, "value", d.status))) for doc_id, d in docs.items()}
        assert {name: status for name, (_, status) in by_name.items()} == dict.fromkeys(texts, "processed")

        # The blocked chat chunk was named by the hook (LDR-0031); its document still says "processed".
        chat_blocks = [b for b in run.blocks if b.kind == "chat"]
        assert [(b.doc_id, b.chunk_id is not None) for b in chat_blocks] == [(by_name["blocked-0002.txt"][0], True)]
        assert chat_blocks[0].chunk_sha256 == sha256_hex(texts["blocked-0002.txt"])

        # The blocked embedding is the chunk's own text: its hash matches the stored chunk content.
        embedding_hashes = {b.chunk_sha256 for b in run.blocks if b.kind == "embedding"}
        conn = await asyncpg.connect(lightrag_db)
        try:
            rows = await conn.fetch(
                "SELECT full_doc_id, content FROM lightrag_doc_chunks WHERE workspace = $1", rag.workspace
            )
        finally:
            await conn.close()
        chunk_hashes = {sha256_hex(r["content"]): r["full_doc_id"] for r in rows}
        assert {chunk_hashes.get(h) for h in embedding_hashes} >= {by_name["vectors-0003.txt"][0]}

        # Aliases applied while extracting (OQ-03).
        labels = await rag.get_graph_labels()
        assert "Customer Help Center" in labels and "CHC" not in labels

        # Every model call went through the role's adapter.
        assert {r.program_id for r in chat.requests} >= {"lightrag.extract"}

        from lightrag import QueryParam

        data = await rag.aquery_data("how does the help center handle a chargeback?", param=QueryParam(mode="mix"))
        assert data["metadata"]["keywords"] == {"high_level": ["card disputes"], "low_level": ["chargeback"]}
        assert "lightrag.keyword" in {r.program_id for r in chat.requests}
        assert "nano_vectordb" not in sys.modules  # LD-12
    finally:
        await rag.finalize_storages()


async def test_concurrent_runs_keep_their_blocks_apart(lightrag_db, tmp_path):
    chat = FakeModelClient(responder=lightrag_responder())
    rag = _lightrag(tmp_path, chat, FakeEmbeddingClient(dimensions=DIMS))
    await rag.initialize_storages()
    try:
        first, second = await asyncio.gather(
            _ingest(rag, {"a-0001.txt": "BLOCKME CHC and Chargeback."}, "run-a"),
            _ingest(rag, {"b-0001.txt": "The Merchant and a Card Dispute."}, "run-b"),
        )
    finally:
        await rag.finalize_storages()
    assert [b.kind for b in first.blocks] == ["chat"]
    assert second.blocks == []
