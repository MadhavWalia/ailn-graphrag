"""Documents (C02) and the knowledge graph (C03) against Postgres, with real LightRAG and fake models."""

from __future__ import annotations

import asyncio
import json
import uuid

import pytest

from ailn_graphrag.documents import WITH_BLOCKS, DocumentNotFoundError, Documents
from ailn_graphrag.graph import EntityNotFoundError, Graph, GraphEditError, RelationNotFoundError
from ailn_graphrag.ingest import Ingestor, SourceDocument


class _NoMask:
    def mask(self, text):
        return text


@pytest.fixture
async def loaded(registry, tmp_path):
    """A store with a file, two texts (one blocked) and the catalog behind them."""
    store = f"d-{uuid.uuid4().hex[:10]}"
    await registry.create(store)
    f = tmp_path / "disputes.md"
    f.write_text("# Disputes\n\nThe CHC handles every Chargeback for the Merchant.\n")
    ingestor = Ingestor(registry, masker_factory=_NoMask)
    report = await ingestor.ingest(
        store,
        [
            SourceDocument("help/disputes.md", path=f, title="Disputes", url="https://help/disputes"),
            SourceDocument("article-7", text="A Card Dispute starts with the Merchant.", title="Card disputes"),
            SourceDocument("blocked", text="BLOCKME the CHC and a Chargeback.", title="Blocked one"),
        ],
        source="t",
        redact_policy="never",
    )
    ids = {d.name.split("-")[0]: d.doc_id for d in report.documents}
    return store, ids, ingestor


async def test_list_counts_and_filters(registry, loaded):
    store, ids, _ = loaded
    docs = Documents(registry)
    page = await docs.list(store)
    assert page.total == 3 and {d.doc_id for d in page.documents} == set(ids.values())
    disputes = next(d for d in page.documents if d.doc_id == ids["disputes"])
    assert (disputes.title, disputes.url, disputes.source_id, disputes.loader) == (
        "Disputes",
        "https://help/disputes",
        "help/disputes.md",
        "files",
    )
    assert disputes.status == "processed" and disputes.chunks and not disputes.with_blocks
    assert disputes.summary and "Chargeback" in disputes.summary  # the WebUI's Summary column (OQ-04)
    names = [d.name for d in (await docs.list(store, sort="file_path", descending=False)).documents]
    assert names == sorted(names)
    found = await docs.list(store, statuses=[WITH_BLOCKS, "processed"], sort="file_path", descending=False)
    assert [d.name for d in found.documents] == sorted(d.name for d in found.documents)

    assert {d.doc_id for d in (await docs.list(store, text="disput")).documents} == {ids["disputes"], ids["article"]}
    assert [d.doc_id for d in (await docs.list(store, text="ARTICLE-7")).documents] == [ids["article"]]
    assert [d.doc_id for d in (await docs.list(store, statuses=[WITH_BLOCKS])).documents] == [ids["blocked"]]
    assert (await docs.list(store, statuses=["processed"])).total == 3
    assert (await docs.list(store, statuses=["failed"])).total == 0
    assert (await docs.list(store, text="%")).total == 0  # LIKE wildcards are literal
    paged = await docs.list(store, page=2, page_size=10)
    assert paged.documents == [] and paged.total == 3

    counts = await docs.counts(store)
    assert counts["processed"] == 3 and counts[WITH_BLOCKS] == 1
    with pytest.raises(ValueError, match="page_size"):
        await docs.list(store, page_size=5)
    with pytest.raises(ValueError, match="sort"):
        await docs.list(store, sort="title")


async def test_detail_chunks_and_content(registry, loaded):
    store, ids, _ = loaded
    docs = Documents(registry)
    detail = await docs.get(store, ids["disputes"])
    assert {"CHC", "Chargeback", "Merchant"} <= set(detail.entities)
    assert ("CHC", "Chargeback") in {tuple(sorted(p)) for p in detail.relations} or detail.relations
    assert detail.error is None and detail.blocks == []

    blocked = await docs.get(store, ids["blocked"])
    assert [b.kind for b in blocked.blocks] == ["chat"] and blocked.info.with_blocks
    assert blocked.blocks[0].chunk_id.startswith(ids["blocked"])

    chunks = await docs.chunks(store, ids["disputes"])
    assert chunks and chunks[0].order == 0 and "Chargeback" in chunks[0].content
    assert "every Chargeback" in await docs.content(store, ids["disputes"])
    for call in (docs.get, docs.chunks, docs.content):
        with pytest.raises(DocumentNotFoundError):
            await call(store, "doc-missing")


async def test_delete_removes_lightrag_data_catalog_and_files(registry, loaded):
    store, ids, _ = loaded
    docs, graph = Documents(registry), Graph(registry)
    opened = await registry.open(store)
    name = (await docs.get(store, ids["disputes"])).info.name
    staged = [p for p in opened.input_dir.rglob(f"{name}*")]
    assert staged  # the staged file (or its parsed copy) is there before

    results = await docs.delete(store, [ids["disputes"], "doc-missing"])
    assert [(r.doc_id, r.status) for r in results] == [(ids["disputes"], "success"), ("doc-missing", "not_found")]
    assert await opened.rag.doc_status.get_by_id(ids["disputes"]) is None
    assert (await docs.list(store)).total == 2
    assert [p for p in opened.input_dir.rglob(f"{name}*")] == []
    # "Merchant" is still supported by article-7; nothing only the deleted file held survives as its own.
    labels = await graph.all_labels(store)
    assert "Merchant" in labels


async def test_retry_failed_processes_them_again_as_a_new_run(registry, loaded):
    store, ids, ingestor = loaded
    await registry.pool.execute(
        "UPDATE public.lightrag_doc_status SET status = 'failed' WHERE workspace = $1 AND id = $2",
        store,
        ids["article"],
    )
    docs = Documents(registry)
    assert (await docs.counts(store)).get("failed") == 1
    report = await ingestor.retry_failed(store)
    assert report.source == "retry failed" and report.status == "succeeded"
    assert [(d.doc_id, d.outcome, d.status) for d in report.documents] == [(ids["article"], "resumed", "processed")]
    assert (await docs.get(store, ids["article"])).info.run_id == report.run_id
    nothing = await ingestor.retry_failed(store)
    assert nothing.documents == [] and nothing.status == "succeeded"


async def test_pipeline_status_is_a_safe_subset(registry, loaded):
    store, _, _ = loaded
    status = await Documents(registry).pipeline_status(store)
    assert status["busy"] is False and status["write_locked"] is False
    assert set(status) == {
        "busy",
        "job_name",
        "job_start",
        "docs",
        "batchs",
        "cur_batch",
        "latest_message",
        "cancellation_requested",
        "history",
        "write_locked",
        "recovery_required",  # LightRAG's safe projection of its fence (LDR-0056): no PIDs or tokens
        "recovery_kind",
        "recovery_message",
    }


async def test_graph_reads(registry, loaded):
    store, ids, _ = loaded
    graph = Graph(registry)
    assert "Chargeback" in await graph.search_labels(store, "charge")
    assert set(await graph.popular_labels(store, 10)) <= set(await graph.all_labels(store))

    whole = await graph.subgraph(store, "*", depth=2)
    assert {"CHC", "Chargeback", "Merchant"} <= {n.id for n in whole.nodes} and whole.edges
    capped = await graph.subgraph(store, "*", max_nodes=1)
    assert len(capped.nodes) == 1 and capped.truncated

    chc = await graph.entity(store, "CHC")
    assert chc.entity_type and chc.description and chc.degree == len(chc.neighbours) >= 1
    by_doc = {d.doc_id: d for d in chc.documents}
    assert by_doc[ids["disputes"]].title == "Disputes" and by_doc[ids["disputes"]].url == "https://help/disputes"
    assert chc.chunk_ids

    other = chc.neighbours[0]
    source, target = ("CHC", other)
    try:
        rel = await graph.relation(store, source, target)
    except RelationNotFoundError:
        rel = await graph.relation(store, target, source)
    assert rel.description and rel.documents
    assert await graph.entity_exists(store, "CHC") and not await graph.entity_exists(store, "Nobody")
    with pytest.raises(EntityNotFoundError):
        await graph.entity(store, "Nobody")
    with pytest.raises(ValueError):
        await graph.subgraph(store, "*", depth=0)


async def test_graph_edits(registry, loaded):
    store, _, _ = loaded
    graph = Graph(registry)
    await graph.create_entity(store, "Fee Review", {"entity_type": "Process", "description": "Reviewing a fee."})
    with pytest.raises(GraphEditError, match="already exists"):
        await graph.create_entity(store, "Fee Review", {"entity_type": "Process", "description": "again"})
    await graph.edit_entity(store, "Fee Review", {"description": "Reviewing a disputed fee."})
    assert (await graph.entity(store, "Fee Review")).description == "Reviewing a disputed fee."

    await graph.create_relation(store, "Fee Review", "Chargeback", {"description": "can end in", "keywords": "outcome"})
    assert (await graph.relation(store, "Fee Review", "Chargeback")).keywords == "outcome"
    await graph.edit_relation(store, "Fee Review", "Chargeback", {"weight": 2.0})
    assert (await graph.relation(store, "Fee Review", "Chargeback")).weight == 2.0

    await graph.edit_entity(store, "Fee Review", {"entity_name": "Fee Dispute Review"})
    assert await graph.entity_exists(store, "Fee Dispute Review") and not await graph.entity_exists(store, "Fee Review")
    assert "Chargeback" in (await graph.entity(store, "Fee Dispute Review")).neighbours  # the relation moved

    await graph.merge_entities(store, ["CHC"], "Customer Help Center")
    assert not await graph.entity_exists(store, "CHC")
    assert "Chargeback" in (await graph.entity(store, "Customer Help Center")).neighbours

    await graph.delete_relation(store, "Fee Dispute Review", "Chargeback")
    with pytest.raises(RelationNotFoundError):
        await graph.relation(store, "Fee Dispute Review", "Chargeback")
    await graph.delete_entity(store, "Fee Dispute Review")
    assert not await graph.entity_exists(store, "Fee Dispute Review")
    with pytest.raises(EntityNotFoundError):
        await graph.delete_entity(store, "Fee Dispute Review")
    with pytest.raises(ValueError):
        await graph.merge_entities(store, [], "X")


async def test_graph_edits_wait_for_the_stores_write_lock(registry, loaded):
    """LightRAG's admin-write gate is a no-op on Postgres (LD-27): AILN's lock keeps edits off ingests."""
    store, _, _ = loaded
    graph = Graph(registry)
    opened = await registry.open(store)
    async with opened.write_lock:
        task = asyncio.create_task(graph.create_entity(store, "Late Fee", {"entity_type": "Fee", "description": "x"}))
        await asyncio.sleep(0.2)
        assert not task.done() and not await graph.entity_exists(store, "Late Fee")
    await task
    assert await graph.entity_exists(store, "Late Fee")


async def test_a_refused_document_says_why_and_a_retry_reports_unfinished_ones(registry, loaded):
    """Seen on the Mac: a retry's failures read "message withheld" and its report missed the
    documents LightRAG resumed alongside the failed ones."""
    store, ids, ingestor = loaded
    report = await ingestor.ingest(
        store, [SourceDocument("long-one", text="TOOLONG the CHC and the Merchant.")], source="t", redact_policy="never"
    )
    (doc,) = report.documents
    assert (doc.status, doc.error_class) == ("failed", "model:rejected:400")
    detail = await Documents(registry).get(store, doc.doc_id)
    assert "rejected (HTTP 400" in detail.error

    await registry.pool.execute(
        "UPDATE public.lightrag_doc_status SET status = 'pending' WHERE workspace = $1 AND id = $2",
        store,
        ids["article"],
    )
    retry = await ingestor.retry_failed(store)
    by_id = {d.doc_id: d for d in retry.documents}
    assert set(by_id) == {doc.doc_id, ids["article"]}  # the failed one and the unfinished one
    assert by_id[ids["article"]].status == "processed" and by_id[doc.doc_id].status == "failed"


def test_cli_documents(cli, tmp_path):
    import uuid as _uuid

    name = f"c-{_uuid.uuid4().hex[:10]}"
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "ok.md").write_text("The CHC handles a Chargeback.\n")
    (tmp_path / "docs" / "long.md").write_text("TOOLONG the Merchant.\n")
    assert cli("ingest", str(tmp_path / "docs"), "--store", name, "--create")[0] == 1  # one failed

    code, out, _ = cli("documents", "list", "--store", name)
    assert code == 0 and "processed" in out and "failed" in out and "2 of 2 documents" in out
    code, out, _ = cli("documents", "list", "--store", name, "--status", "failed")
    # LightRAG's own message: the failing chunk, then AILN's content-free gateway error.
    assert code == 0 and "-chunk-000: lightrag.extract: rejected (HTTP 400, BadRequestError" in out
    assert "1 of 1 documents" in out
    long_name = next(line.split()[-1] for line in out.splitlines() if line.startswith("failed"))
    code, out, _ = cli("documents", "show", long_name, "--store", name)
    assert code == 0 and "status   failed" in out and "error    " in out and "rejected (HTTP 400" in out
    code, out, _ = cli("documents", "list", "--store", name, "--json")
    assert code == 0 and len(json.loads(out)) == 2
    code, _, err = cli("documents", "show", "doc-missing", "--store", name)
    assert code == 2 and "no document" in err


async def test_repair_rebuilds_missing_anchors_so_a_refused_delete_works(registry, loaded):
    """Seen on the Mac after the CHC import: LightRAG refused to purge two documents ("recovery
    anchor row(s) missing"); its remedy is audit_kg_integrity(apply=True), here `Store.repair`."""
    from ailn_graphrag.api import GraphRAG, Store

    store, ids, _ = loaded
    await registry.pool.execute(
        "DELETE FROM public.lightrag_full_entities WHERE workspace = $1 AND id = $2", store, ids["disputes"]
    )
    await registry.pool.execute(
        "DELETE FROM public.lightrag_full_relations WHERE workspace = $1 AND id = $2", store, ids["disputes"]
    )
    rag = GraphRAG(registry.settings)
    rag.registry = registry  # the test's registry, with its fakes
    handle = Store(rag, store)

    from ailn_graphrag.commands import _repair_summary

    audit = _repair_summary(await handle.repair())
    assert audit["documents_missing_entity_anchors"] >= 1 and audit["repaired_documents"] == 0
    refused = await Documents(registry).delete(store, [ids["disputes"]])
    assert refused[0].status != "success"  # LightRAG refuses: no anchors to prove what it owns

    fixed = _repair_summary(await handle.repair(apply=True))
    assert fixed["repaired_documents"] >= 1
    assert _repair_summary(await handle.repair())["documents_missing_entity_anchors"] == 0
    assert (await Documents(registry).delete(store, [ids["disputes"]]))[0].status == "success"


async def test_a_redacted_retry_refused_for_missing_anchors_says_repair(registry, loaded):
    """Seen on the Mac: Retry Blocked Documents Redacted logged only "message withheld
    (lightrag.py:8673)" and the document stayed as it was. LightRAG refused the delete the retry
    starts with (no recovery anchors); the run now says delete:needs-repair, the document's
    error says what it means, and after Repair the retry goes through."""
    from ailn_graphrag.api import GraphRAG, Store
    from ailn_graphrag.console.documents import meaning

    store, ids, ingestor = loaded
    for table in ("lightrag_full_entities", "lightrag_full_relations"):
        await registry.pool.execute(
            f"DELETE FROM public.{table} WHERE workspace = $1 AND id = $2", store, ids["blocked"]
        )
    refused = await ingestor.retry_redacted(store, [ids["blocked"]])
    doc = refused.documents[0]
    assert doc.error_class == "delete:needs-repair"  # not processed again: the run reports it skipped
    status = await (await registry.open(store)).rag.doc_status.get_by_id(ids["blocked"])
    assert "recovery anchor" in status["error_msg"] and "Check Sources, then Repair" in meaning(status["error_msg"])[1]

    rag = GraphRAG(registry.settings)
    rag.registry = registry
    await Store(rag, store).repair(apply=True)
    again = await ingestor.retry_redacted(store, [ids["blocked"]])
    assert again.documents[0].status == "processed" and again.documents[0].redacted


def test_cli_stores_repair(cli, tmp_path):
    import uuid as _uuid

    name = f"c-{_uuid.uuid4().hex[:10]}"
    (tmp_path / "d").mkdir()
    (tmp_path / "d" / "a.md").write_text("The CHC handles a Chargeback for the Merchant.\n")
    assert cli("ingest", str(tmp_path / "d"), "--store", name, "--create")[0] == 0
    code, out, _ = cli("stores", "repair", "--store", name)
    assert code == 0 and "every document's anchors are complete" in out and "entities total" in out
    code, out, _ = cli("stores", "repair", "--store", name, "--json")
    assert code == 0 and json.loads(out)["documents_missing_entity_anchors"] == 0
    assert "Chargeback" not in out  # counts only
