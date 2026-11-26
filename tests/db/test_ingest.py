"""Ingest runs against Postgres with real LightRAG 1.5.8 and fake models (C01)."""

from __future__ import annotations

import asyncio
import uuid

import pytest

from ailn_graphrag.engine import lightrag_api, unique_name
from ailn_graphrag.ingest import Ingestor, SourceDocument, load_files


class FakeMasker:
    """Masks the fake gateway's block marks, so a redacted retry goes through."""

    def __init__(self):
        self.calls = 0

    def mask(self, text):
        self.calls += 1
        return text.replace("BLOCKME", "[masked]").replace("embedblock", "[masked]")


class FailingMasker:
    def mask(self, text):
        raise RuntimeError("masking service down")


@pytest.fixture
async def store(registry):
    name = f"i-{uuid.uuid4().hex[:10]}"
    await registry.create(name)
    return name


@pytest.fixture
def ingestor(registry):
    masker = FakeMasker()
    ing = Ingestor(registry, masker_factory=lambda: masker)
    ing.masker = masker
    return ing


def _by_source(report, *sources_and_hints):
    names = {unique_name(*s) if isinstance(s, tuple) else unique_name(s): s for s in sources_and_hints}
    return {names[d.name]: d for d in report.documents if d.name in names}


def _prompts(registry):
    return "\n".join(m.content for r in registry.chat.requests for m in r.messages)


async def test_files_and_texts_with_the_same_file_name(registry, ingestor, store, tmp_path):
    root = tmp_path / "docs"
    (root / "a").mkdir(parents=True)
    (root / "a" / "index.md").write_text("# A\n\nThe CHC handles a Chargeback.\n")
    (root / "index.md").write_text("# B\n\nA Card Dispute starts with the Merchant.\n")
    (root / "tool.exe").write_bytes(b"MZ")
    documents = [
        *load_files({"path": str(root)}),
        SourceDocument("article-42", text="The Merchant and the CHC.", title="Article 42", url="https://help/42"),
    ]
    report = await ingestor.ingest(store, documents, source="docs", started_by="cli", redact_policy="never")

    assert report.status == "succeeded" and report.finished_at is not None
    docs = _by_source(report, "docs/a/index.md", "docs/index.md", "docs/tool.exe", "article-42")
    assert {s: (d.outcome, d.status) for s, d in docs.items()} == {
        "docs/a/index.md": ("new", "processed"),
        "docs/index.md": ("new", "processed"),
        "docs/tool.exe": ("unsupported", "skipped"),
        "article-42": ("new", "processed"),
    }
    assert all(docs[s].chunks for s in ("docs/a/index.md", "docs/index.md", "article-42"))
    assert report.counts() == {"processed": 3, "skipped": 1}
    assert report.options == {"redact": "never", "chunking": None, "prune": None}

    # The catalog (LDR-0020) has the real source ids, under LightRAG's doc ids (LDR-0032).
    rows = await registry.pool.fetch(
        "SELECT doc_id, source_id, title, url, loader FROM ailn.document WHERE store = $1 ORDER BY source_id", store
    )
    assert [(r["source_id"], r["title"], r["loader"]) for r in rows] == [
        ("article-42", "Article 42", "text"),
        ("docs/a/index.md", "index", "files"),
        ("docs/index.md", "index", "files"),
    ]
    assert {r["doc_id"] for r in rows} == {d.doc_id for d in report.documents if d.outcome == "new"}
    assert rows[0]["url"] == "https://help/42"
    assert (await ingestor.list_runs(store))[0].run_id == report.run_id


async def test_unchanged_is_skipped_and_changed_is_replaced(registry, ingestor, store):
    first = await ingestor.ingest(
        store,
        [SourceDocument("a", text="The CHC and a Chargeback."), SourceDocument("b", text="The Merchant.")],
        source="t",
        redact_policy="never",
    )
    assert [d.outcome for d in first.documents] == ["new", "new"]
    second = await ingestor.ingest(
        store,
        [SourceDocument("a", text="The CHC and a Card Dispute."), SourceDocument("b", text="The Merchant.")],
        source="t",
        redact_policy="never",
    )
    docs = _by_source(second, "a", "b")
    assert (docs["a"].outcome, docs["a"].status) == ("replaced", "processed")
    assert (docs["b"].outcome, docs["b"].status) == ("unchanged", "skipped")
    opened = await registry.open(store)
    content = (await opened.rag.full_docs.get_by_id(docs["a"].doc_id))["content"]
    assert "Card Dispute" in content and "Chargeback" not in content


async def test_identical_content_under_another_source_is_a_duplicate(registry, ingestor, store):
    await ingestor.ingest(store, [SourceDocument("one", text="The CHC once.")], source="t", redact_policy="never")
    report = await ingestor.ingest(
        store, [SourceDocument("two", text="The CHC once.")], source="t", redact_policy="never"
    )
    (doc,) = report.documents
    assert (doc.outcome, doc.error_class) == ("duplicate", "duplicate:content_hash")
    sources = await registry.pool.fetch("SELECT source_id FROM ailn.document WHERE store = $1", store)
    assert [r["source_id"] for r in sources] == ["one"]  # nothing in LightRAG behind "two"


async def test_on_block_retries_blocked_documents_redacted(registry, ingestor, store):
    report = await ingestor.ingest(
        store,
        [
            SourceDocument("blocked", text="BLOCKME: the CHC and a Chargeback."),
            SourceDocument("ok", text="The Merchant."),
        ],
        source="t",
        redact_policy="on-block",
    )
    docs = _by_source(report, "blocked", "ok")
    assert (docs["blocked"].status, docs["blocked"].redacted, docs["blocked"].outcome) == ("processed", True, "new")
    assert docs["blocked"].blocks >= 1 and docs["ok"].blocks == 0 and not docs["ok"].redacted
    assert report.counts() == {"processed with blocks": 1, "processed": 1}
    # Only the blocked document was redacted; the retry got through, so the graph has its entities.
    assert ingestor.masker.calls == 1
    opened = await registry.open(store)
    assert "[masked]" in (await opened.rag.full_docs.get_by_id(docs["blocked"].doc_id))["content"]
    assert "Chargeback" in await opened.rag.get_graph_labels()
    rows = await registry.pool.fetch("SELECT kind, doc_id, chunk_id FROM ailn.block WHERE run_id = $1", report.run_id)
    assert {(r["kind"], r["doc_id"]) for r in rows} == {("chat", docs["blocked"].doc_id)}
    assert all(r["chunk_id"].startswith(docs["blocked"].doc_id) for r in rows)


async def test_never_keeps_blocks_and_retry_redacted_is_a_new_run(registry, ingestor, store):
    report = await ingestor.ingest(
        store, [SourceDocument("blocked", text="BLOCKME: the CHC.")], source="t", redact_policy="never"
    )
    (doc,) = report.documents
    assert (doc.status, doc.redacted, doc.blocks) == ("processed", False, 1) and ingestor.masker.calls == 0

    retry = await ingestor.retry_redacted(store, [doc.doc_id], started_by="console")
    assert retry.run_id != report.run_id and retry.options["redact"] == "always" and retry.started_by == "console"
    (again,) = retry.documents
    assert (again.doc_id, again.outcome, again.status, again.redacted, again.blocks) == (
        doc.doc_id,
        "replaced",
        "processed",
        True,
        0,
    )
    catalog_run = await registry.pool.fetchval(
        "SELECT run_id FROM ailn.document WHERE store = $1 AND doc_id = $2", store, doc.doc_id
    )
    assert catalog_run == retry.run_id
    with pytest.raises(LookupError):
        await ingestor.retry_redacted(store, ["doc-missing"])


async def test_always_redacts_texts_and_plain_files_and_refuses_others(registry, ingestor, store, tmp_path):
    md = tmp_path / "note.md"
    md.write_text("BLOCKME the CHC in a file.")
    pdf = tmp_path / "scan.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    report = await ingestor.ingest(
        store,
        [
            SourceDocument("t", text="BLOCKME the Merchant."),
            SourceDocument("note.md", path=md),
            SourceDocument("scan.pdf", path=pdf),
        ],
        source="t",
        redact_policy="always",
    )
    docs = _by_source(report, "t", "note.md", "scan.pdf")
    assert {s: (d.outcome, d.status, d.redacted) for s, d in docs.items()} == {
        "t": ("new", "processed", True),
        "note.md": ("new", "processed", True),
        "scan.pdf": ("refused", "skipped", False),
    }
    assert docs["scan.pdf"].error_class == "redaction:needs-text"
    assert report.blocks == 0 and "BLOCKME" not in _prompts(registry)


async def test_a_failed_redaction_never_sends_the_text(registry, store):
    ingestor = Ingestor(registry, masker_factory=FailingMasker)
    report = await ingestor.ingest(
        store, [SourceDocument("t", text="secret CHC text")], source="t", redact_policy="always"
    )
    (doc,) = report.documents
    assert (doc.outcome, doc.status, doc.error_class) == ("failed", "skipped", "redaction failed: RuntimeError")
    assert "secret" not in _prompts(registry)
    assert await registry.pool.fetchval("SELECT count(*) FROM ailn.document WHERE store = $1", store) == 0


async def test_a_blocked_embedding_is_tied_to_its_chunk(registry, ingestor, store):
    report = await ingestor.ingest(
        store,
        [SourceDocument("v", text="embedblock the Merchant and the Chargeback.")],
        source="t",
        redact_policy="never",
    )
    (doc,) = report.documents
    rows = await registry.pool.fetch(
        "SELECT doc_id, chunk_id FROM ailn.block WHERE run_id = $1 AND kind = 'embedding'", report.run_id
    )
    assert rows and {r["doc_id"] for r in rows if r["chunk_id"]} == {doc.doc_id}
    assert doc.blocks == sum(1 for r in rows if r["doc_id"] == doc.doc_id) and doc.status == "processed"


async def test_background_runs_and_recovery(registry, ingestor, store):
    run_id = await ingestor.start(store, [SourceDocument("bg", text="The CHC.")], source="t", redact_policy="never")
    assert (await ingestor.get_run(run_id)).status in ("running", "succeeded")
    report = await ingestor.wait(run_id)
    assert report.status == "succeeded" and [d.status for d in report.documents] == ["processed"]

    await registry.pool.execute(
        "INSERT INTO ailn.ingest_run (run_id, store, source, started_by) VALUES ('ingest_left', $1, 't', 'cli')", store
    )
    assert await ingestor.recover_interrupted() >= 1
    assert (await ingestor.get_run("ingest_left")).status == "failed"


async def test_closing_cancels_a_running_ingest(registry, ingestor, store):
    def slow_documents():
        yield SourceDocument("first", text="The CHC.")
        raise AssertionError("not reached")

    class Slow:
        def __iter__(self):
            return slow_documents()

    opened = await registry.open(store)
    async with opened.write_lock:  # hold the store so the run waits, then close
        run_id = await ingestor.start(store, Slow(), source="t", redact_policy="never")
        await asyncio.sleep(0)
        await ingestor.aclose()
    assert (await ingestor.get_run(run_id)).status == "cancelled"


async def test_bad_options_and_unknown_stores_write_nothing(registry, ingestor, store):
    from ailn_graphrag.engine import StoreNotFoundError

    with pytest.raises(StoreNotFoundError):
        await ingestor.ingest("no-such-store", [], source="t")
    with pytest.raises(ValueError, match="chunking is one of F, R, P"):
        await ingestor.ingest(store, [], source="t", chunking="V")
    assert await registry.pool.fetchval("SELECT count(*) FROM ailn.ingest_run WHERE store = $1", store) == 0


async def test_doc_ids_in_reports_are_lightrags(registry, ingestor, store):
    report = await ingestor.ingest(
        store, [SourceDocument("x/y.txt", text="The CHC.")], source="t", redact_policy="never"
    )
    (doc,) = report.documents
    assert doc.doc_id == lightrag_api.doc_id_for(unique_name("x/y.txt"))
    opened = await registry.open(store)
    assert await opened.rag.doc_status.get_by_id(doc.doc_id) is not None
