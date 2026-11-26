"""The store registry against Postgres, with real LightRAG and fake models."""

from __future__ import annotations

import asyncio
import uuid

import pytest

from ailn_graphrag.config import load_settings
from ailn_graphrag.db.pool import create_pool
from ailn_graphrag.engine import (
    StoreExistsError,
    StoreMismatchError,
    StoreNotFoundError,
    StoreRegistry,
    lightrag_api,
    unique_name,
)
from ailn_graphrag.llm import FakeEmbeddingClient, FakeModelClient
from tests.lightrag_fakes import lightrag_responder


def _name() -> str:
    return f"s-{uuid.uuid4().hex[:10]}"


@pytest.fixture
async def registry(lightrag_db, tmp_path):
    from pathlib import Path

    settings = load_settings(
        env={"AILN_DATABASE_URL": lightrag_db, "AILN_HOME": str(tmp_path)}, toml_path=Path("/nonexistent")
    )
    pool = await create_pool(lightrag_db)
    reg = StoreRegistry(
        settings,
        pool,
        FakeModelClient(responder=lightrag_responder()),
        FakeEmbeddingClient(dimensions=settings.embedding.dimensions),
    )
    yield reg
    await reg.close()
    await pool.close()


async def test_create_list_get(registry):
    name = _name()
    record = await registry.create(name, label="Help center")
    assert (record.name, record.label, record.embedding_model, record.embedding_dimensions) == (
        name,
        "Help center",
        "text-embedding-3-large",
        3072,
    )
    assert record.lightrag_version.startswith("1.5.")
    assert name in [r.name for r in await registry.list()]
    assert (await registry.get(name)).created_at == record.created_at
    with pytest.raises(StoreExistsError):
        await registry.create(name)
    with pytest.raises(StoreNotFoundError):
        await registry.get("no-such-store")
    with pytest.raises(ValueError, match="store names"):
        await registry.create("Bad_Name")


async def test_open_once_and_close(registry):
    name = _name()
    await registry.create(name)
    first, second = await asyncio.gather(registry.open(name), registry.open(name))
    assert first is second and registry.open_names == [name]
    assert first.rag.workspace == name
    assert first.input_dir == registry.settings.home / "inputs" / name and first.input_dir.is_dir()
    await registry.close()
    assert registry.open_names == []


async def test_a_store_built_with_another_embedding_is_refused(registry):
    name = _name()
    await registry.pool.execute(
        "INSERT INTO ailn.store (name, embedding_model, embedding_dimensions, ailn_version, lightrag_version)"
        " VALUES ($1, 'text-embedding-ada-002', 1536, '0.0.1', '1.5.7')",
        name,
    )
    with pytest.raises(StoreMismatchError, match="ada-002 .1536"):
        await registry.open(name)
    assert registry.open_names == []


async def test_lightrags_doc_ids_are_the_ones_we_compute(registry):
    """The contract LDR-0032 rests on: LightRAG's id for a unique name equals doc_id_for(name), for a
    staged file (found under INPUT_DIR/<workspace>, LD-19) and for a text."""
    name = _name()
    await registry.create(name)
    store = await registry.open(name)

    file_name = unique_name("docs/disputes.md")
    (store.input_dir / file_name).write_text("# Disputes\n\nThe CHC handles every Chargeback.\n")
    text_name = unique_name("article-42")
    assert await lightrag_api.enqueue_file(store.rag, store.input_dir / file_name, "track-1")
    await lightrag_api.index_texts(store.rag, ["The Merchant starts a Card Dispute."], [text_name], "track-1", "R")
    await store.rag.apipeline_process_enqueue_documents()

    docs = await store.rag.aget_docs_by_track_id("track-1")
    assert set(docs) == {lightrag_api.doc_id_for(file_name), lightrag_api.doc_id_for(text_name)}
    assert {d.file_path for d in docs.values()} == {file_name, text_name}
    assert {str(getattr(d.status, "value", d.status)) for d in docs.values()} == {"processed"}

    # LightRAG's tables are in public, not in AILN's schema, though the role is named like it (LD-21).
    rows = await registry.pool.fetch("SELECT DISTINCT schemaname FROM pg_tables WHERE tablename LIKE 'lightrag_%'")
    assert [r["schemaname"] for r in rows] == ["public"]


async def test_a_pool_refuses_an_unmigrated_database(new_database):
    from ailn_graphrag.db import SchemaOutOfDateError

    with pytest.raises(SchemaOutOfDateError):
        await create_pool(await new_database())
