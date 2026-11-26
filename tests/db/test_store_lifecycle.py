"""Appending to a store, resuming, pruning, deleting, and how LightRAG saves on Postgres.

The cfr_complaints decisions these follow: LDR-0043 (append to a store: preview, gone documents
deleted first, resume after a stop, remove a store), LDR-0030 (saves: a document LightRAG calls
processed has its vectors stored). AILN's own: LDR-0035.
"""

from __future__ import annotations

import uuid

import pytest

from ailn_graphrag.engine import StoreBusyError, StoreNotFoundError, lightrag_api, unique_name
from ailn_graphrag.ingest import Ingestor, SourceDocument, load_files
from ailn_graphrag.llm import FakeEmbeddingClient, ModelRateLimitedError


class FakeMasker:
    def mask(self, text):
        return text


@pytest.fixture
async def store(registry):
    name = f"l-{uuid.uuid4().hex[:10]}"
    await registry.create(name)
    return name


@pytest.fixture
def ingestor(registry):
    return Ingestor(registry, masker_factory=FakeMasker)


def _docs(root):
    return list(load_files({"path": str(root)}))


def _extract_calls(registry):
    return sum(r.program_id == "lightrag.extract" for r in registry.chat.requests)


async def _workspace_rows(registry, store):
    """Rows of this workspace in every LightRAG table (they all carry a workspace column)."""
    tables = await registry.pool.fetch(
        "SELECT table_name FROM information_schema.columns WHERE table_schema = 'public'"
        " AND column_name = 'workspace' AND table_name LIKE 'lightrag%'"
    )
    total = 0
    for t in tables:
        total += await registry.pool.fetchval(
            f'SELECT count(*) FROM public."{t["table_name"]}" WHERE workspace = $1', store
        )
    return total


async def test_a_plan_says_what_an_ingest_would_do_and_writes_nothing(registry, ingestor, store, tmp_path):
    root = tmp_path / "docs"
    root.mkdir()
    (root / "a.md").write_text("The CHC and a Chargeback.")
    (root / "b.md").write_text("The Merchant.")
    await ingestor.ingest(store, _docs(root), source="docs", redact_policy="never")
    (root / "a.md").write_text("The CHC and a Card Dispute.")  # changed
    (root / "b.md").unlink()  # gone
    (root / "c.md").write_text("A Chargeback again.")  # new
    (root / "d.exe").write_bytes(b"MZ")  # unsupported

    calls, runs = len(registry.chat.requests), await registry.pool.fetchval("SELECT count(*) FROM ailn.ingest_run")
    plan = await ingestor.plan(store, _docs(root), prune="docs/")
    assert {d.source_id: d.outcome for d in plan.documents} == {
        "docs/a.md": "replaced",
        "docs/b.md": "removed",
        "docs/c.md": "new",
        "docs/d.exe": "unsupported",
    }
    assert plan.counts() == {"replaced": 1, "removed": 1, "new": 1, "unsupported": 1} and plan.to_index == 2
    assert len(registry.chat.requests) == calls  # no model call
    assert await registry.pool.fetchval("SELECT count(*) FROM ailn.ingest_run") == runs
    sources = await registry.pool.fetch("SELECT source_id FROM ailn.document WHERE store = $1 ORDER BY 1", store)
    assert [r["source_id"] for r in sources] == ["docs/a.md", "docs/b.md"]  # unchanged by the plan


async def test_prune_deletes_gone_documents_first_without_extraction_calls(registry, ingestor, store, tmp_path):
    root = tmp_path / "docs"
    root.mkdir()
    (root / "a.md").write_text("The CHC and a Chargeback.")
    (root / "b.md").write_text("The Merchant and a Card Dispute.")
    other = SourceDocument("elsewhere", text="The Merchant elsewhere.")
    await ingestor.ingest(store, [*_docs(root), other], source="docs", redact_policy="never")
    gone_id = next(d.doc_id for d in (await ingestor.list_runs(store))[0].documents if d.name.startswith("b-"))

    (root / "b.md").unlink()
    before = _extract_calls(registry)
    report = await ingestor.ingest(store, _docs(root), source="docs", redact_policy="never", prune="docs/")
    by_outcome = {d.outcome: d for d in report.documents}
    assert set(by_outcome) == {"unchanged", "removed"}
    assert (by_outcome["removed"].doc_id, by_outcome["removed"].status) == (gone_id, "deleted")
    # LightRAG rebuilt what b shared from its extraction cache: no extraction call (cfr LDR-0043 §2).
    assert _extract_calls(registry) == before
    opened = await registry.open(store)
    assert await opened.rag.doc_status.get_by_id(gone_id) is None
    sources = await registry.pool.fetch("SELECT source_id FROM ailn.document WHERE store = $1 ORDER BY 1", store)
    assert [r["source_id"] for r in sources] == ["docs/a.md", "elsewhere"]  # outside the prefix: kept
    assert report.options["prune"] == "docs/"


async def test_prune_refuses_what_would_empty_a_store(ingestor, store):
    with pytest.raises(ValueError, match="source-id prefix"):
        await ingestor.ingest(store, [SourceDocument("a", text="x")], source="t", prune=" ")
    with pytest.raises(ValueError, match="no documents"):
        await ingestor.ingest(store, [], source="t", prune="docs/")


async def test_a_document_lightrag_did_not_finish_is_resumed_not_skipped(registry, ingestor, store):
    """A run stopped after writing the catalog: the next run must not call the source unchanged."""
    report = await ingestor.ingest(
        store, [SourceDocument("f", text="The CHC failed once.")], source="t", redact_policy="never"
    )
    (doc,) = report.documents
    await registry.pool.execute(
        "UPDATE public.lightrag_doc_status SET status = 'failed' WHERE workspace = $1 AND id = $2", store, doc.doc_id
    )
    again = await ingestor.ingest(
        store, [SourceDocument("f", text="The CHC failed once.")], source="t", redact_policy="never"
    )
    (resumed,) = again.documents
    assert (resumed.outcome, resumed.status) == ("resumed", "processed")

    # Enqueued but never processed (the process stopped): finished by the next run, not enqueued again.
    text, name = "The Merchant was left pending.", unique_name("p")
    opened = await registry.open(store)
    await opened.rag.apipeline_enqueue_documents(text, file_paths=name, track_id="old-run")
    await ingestor.ingest(store, [SourceDocument("q", text="The CHC.")], source="t", redact_policy="never")  # unrelated
    await registry.pool.execute(
        "UPDATE public.lightrag_doc_status SET status = 'pending' WHERE workspace = $1 AND file_path = $2", store, name
    )
    await registry.pool.execute(
        "INSERT INTO ailn.document (store, doc_id, source_id, loader, content_sha256) VALUES ($1, $2, 'p', 'text', $3)",
        store,
        lightrag_api.doc_id_for(name),
        SourceDocument("p", text=text).content_sha256(),
    )
    finished = await ingestor.ingest(store, [SourceDocument("p", text=text)], source="t", redact_policy="never")
    (p,) = finished.documents
    assert (p.outcome, p.status) == ("resumed", "processed") and p.chunks


async def test_deleting_a_store_removes_everything_and_refuses_while_busy(registry, ingestor, store):
    await ingestor.ingest(
        store, [SourceDocument("a", text="The CHC and a Chargeback.")], source="t", redact_policy="never"
    )
    assert await _workspace_rows(registry, store) > 0
    home = registry.settings.home

    await registry.pool.execute(
        "INSERT INTO ailn.ingest_run (run_id, store, source, started_by) VALUES ($1, $2, 't', 'cli')",
        f"ingest_busy_{store}",
        store,
    )
    with pytest.raises(StoreBusyError, match="running"):
        await registry.delete(store)
    await registry.pool.execute("UPDATE ailn.ingest_run SET status = 'failed' WHERE store = $1", store)

    await registry.delete(store)
    assert await _workspace_rows(registry, store) == 0
    assert await registry.pool.fetchval("SELECT count(*) FROM ailn.document WHERE store = $1", store) == 0
    assert await registry.pool.fetchval("SELECT count(*) FROM ailn.ingest_run WHERE store = $1", store) == 0
    assert not (home / "stores" / store).exists() and not (home / "inputs" / store).exists()
    assert store not in registry.open_names
    with pytest.raises(StoreNotFoundError):
        await registry.get(store)

    # The name can be used again, from empty.
    await registry.create(store)
    report = await ingestor.ingest(
        store, [SourceDocument("a", text="The CHC and a Chargeback.")], source="t", redact_policy="never"
    )
    assert [d.outcome for d in report.documents] == ["new"]


async def test_postgres_keeps_no_store_files_and_processed_means_vectors_stored(registry, ingestor, store, tmp_path):
    """cfr LDR-0030's problem was LightRAG's JSON files rewritten after every passage. On Postgres
    nothing is written under the working dir, and a processed document's chunks have their vectors."""
    root = tmp_path / "docs"
    root.mkdir()
    for i in range(4):
        (root / f"{i}.md").write_text(f"Part {i}: the CHC handles a Chargeback for the Merchant.")
    report = await ingestor.ingest(store, _docs(root), source="docs", redact_policy="never")
    assert {d.status for d in report.documents} == {"processed"}
    files = {p.name: p.stat().st_size for p in (registry.settings.home / "stores" / store).rglob("*") if p.is_file()}
    # Only LightRAG's workspace anchor (its storage settings, written once) and its locks.
    assert set(files) <= {"config_storage_anchor.json", ".lightrag_anchor.lock", ".lightrag_anchor_bind.lock"}
    assert all(size < 16_384 for size in files.values())

    opened = await registry.open(store)
    chunk_ids = []
    for d in report.documents:
        chunk_ids += (await opened.rag.doc_status.get_by_id(d.doc_id))["chunks_list"]
    table = await registry.pool.fetchval(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
        " AND table_name LIKE 'lightrag_vdb_chunks%' ORDER BY length(table_name) DESC LIMIT 1"
    )
    stored = await registry.pool.fetchval(
        f'SELECT count(*) FROM public."{table}" WHERE workspace = $1 AND id = ANY($2::text[]) AND content_vector IS NOT NULL',
        store,
        chunk_ids,
    )
    assert chunk_ids and stored == len(chunk_ids)


class _OutageEmbedder(FakeEmbeddingClient):
    async def embed(self, texts, *, purpose):
        if any("outage" in t for t in texts):
            raise ModelRateLimitedError("gateway kept answering 429")
        return await super().embed(texts, purpose=purpose)


async def test_an_embedding_outage_fails_the_document_not_the_run(registry, store):
    registry.embedder = _OutageEmbedder(dimensions=registry.settings.embedding.dimensions)
    await registry.close()  # reopen with the failing embedder
    ingestor = Ingestor(registry, masker_factory=FakeMasker)
    report = await ingestor.ingest(
        store,
        [SourceDocument("down", text="outage: the CHC."), SourceDocument("up", text="The Merchant.")],
        source="t",
        redact_policy="never",
    )
    # LightRAG aborts the whole batch on a vector flush error and halts the pipeline (LD-24): every
    # document of the batch fails, the healthy one too. The run itself completes and says so.
    assert report.status == "succeeded"
    assert {(d.status, d.error_class) for d in report.documents} == {("failed", "lightrag")}
    assert report.blocks == 0  # an outage is not a block

    # The gateway is back: the same ingest resumes both (cfr LDR-0030 "run this again to resume").
    registry.embedder = FakeEmbeddingClient(dimensions=registry.settings.embedding.dimensions)
    await registry.close()
    again = await Ingestor(registry, masker_factory=FakeMasker).ingest(
        store,
        [SourceDocument("down", text="outage: the CHC."), SourceDocument("up", text="The Merchant.")],
        source="t",
        redact_policy="never",
    )
    assert {(d.outcome, d.status) for d in again.documents} == {("resumed", "processed")}
