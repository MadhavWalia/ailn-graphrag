"""Importing a LightRAG file store into a Postgres store (LDR-0040), with real LightRAG on both sides.

The source store is built by ``tests/fixtures/build_file_store.py`` in a child process (LightRAG's
JSON, nano-vectordb and NetworkX storages), so the file-storage libraries never load here (LD-12).
"""

from __future__ import annotations

import json
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

from ailn_graphrag.engine import lightrag_api, unique_name
from ailn_graphrag.lightrag_import import Importer, ImportRefusedError, NotALightRagStoreError
from ailn_graphrag.query import Query

BUILDER = Path(__file__).resolve().parents[1] / "fixtures" / "build_file_store.py"


def build_store(out: Path, dims: int = 3072, docs: int = 4) -> Path:
    result = subprocess.run(
        [sys.executable, "-I", str(BUILDER), str(out), str(dims), str(docs)],
        check=False,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert result.returncode == 0, result.stderr[-2000:]
    return out


@pytest.fixture(scope="module")
def folder(tmp_path_factory):
    return build_store(tmp_path_factory.mktemp("filestore") / "rag")


@pytest.fixture
async def store(registry):
    name = f"m-{uuid.uuid4().hex[:10]}"
    await registry.create(name)
    return name


def _read(path: Path, name: str) -> dict:
    return json.loads((path / name).read_text())


async def test_a_plan_writes_nothing(registry, store, folder):
    plan = await Importer(registry).plan(folder, store)
    assert plan.documents == 4 and plan.vectors == "reuse" and plan.embedding_calls == 0
    assert plan.statuses == {"processed": 4} and plan.duplicates_dropped == 1 and plan.chunks_without_vectors == 0
    assert plan.counts["kv.doc_status"] == 5 and not plan.warnings
    assert plan.counts["kv.full_docs"] == 4 and plan.counts["graph.nodes"] >= 4 and plan.resumes is None
    opened = await registry.open(store)
    assert await opened.rag.doc_status.get_by_id(lightrag_api.doc_id_for(unique_name("000-disputes.json"))) is None
    assert await registry.pool.fetchval("SELECT count(*) FROM ailn.ingest_run WHERE store = $1", store) == 0


async def test_an_import_copies_renames_and_verifies(registry, store, folder):
    events = []
    calls_before, embeds_before = len(registry.chat.requests), len(registry.embedder.calls)
    report = await Importer(registry).run(folder, store, progress=events.append, started_by="cli")

    assert report.status == "succeeded" and report.problems == []
    assert report.vectors_embedded == 0 and report.vectors_reused == sum(
        report.plan.counts[f"vdb.{n}"] for n in ("chunks", "entities", "relationships")
    )
    assert len(registry.chat.requests) == calls_before  # no LLM call
    assert len(registry.embedder.calls) == embeds_before  # no embedding call: the folder's vectors were used

    # Every document under its AILN name and id, with the old ones gone.
    opened = await registry.open(store)
    old = _read(folder, "kv_store_doc_status.json")
    for old_id, row in old.items():
        new_name = unique_name(row["file_path"])
        new_id = lightrag_api.doc_id_for(new_name)
        status = await opened.rag.doc_status.get_by_id(new_id)
        assert status["file_path"] == new_name and str(status["status"]).endswith("processed")
        assert all(c.startswith(new_id + "-chunk-") for c in status["chunks_list"])
        assert await opened.rag.doc_status.get_by_id(old_id) is None
        chunk = await opened.rag.text_chunks.get_by_id(status["chunks_list"][0])
        assert chunk["full_doc_id"] == new_id and chunk["file_path"] == new_name

    # The graph cites the new chunk ids and names.
    node = await opened.rag.chunk_entity_relation_graph.get_node("Chargeback")
    assert node and all(
        "-chunk-" in c and not any(c.startswith(o) for o in old) for c in node["source_id"].split("<SEP>")
    )
    assert all("-" in n and n.endswith(".json") for n in node["file_path"].split("<SEP>"))

    # The catalog: source id = the old name, title and URL from the text.
    rows = await registry.pool.fetch(
        "SELECT source_id, title, url, loader, loader_fields FROM ailn.document WHERE store = $1 ORDER BY source_id",
        store,
    )
    assert [r["source_id"] for r in rows] == sorted({row["file_path"] for row in old.values()})
    assert rows[0]["title"] == "Disputes 0" and rows[0]["url"] == "https://help.example/0"
    assert (
        rows[0]["loader"] == "import" and json.loads(rows[0]["loader_fields"])["lightrag_name"] == "000-disputes.json"
    )

    # The run: kind import, progress at the end, one row per document.
    run = await registry.pool.fetchrow(
        "SELECT kind, status, progress, started_by FROM ailn.ingest_run WHERE run_id = $1", report.run_id
    )
    assert (run["kind"], run["status"], run["started_by"]) == ("import", "succeeded", "cli")
    assert json.loads(run["progress"])["phase"] == "verify"
    assert await registry.pool.fetchval("SELECT count(*) FROM ailn.run_document WHERE run_id = $1", report.run_id) == 4

    # Progress came phase by phase, in order, and each phase reached its total.
    phases = [e.phase for e in events]
    assert phases[0] == "documents" and phases[-1] == "verify"
    order = list(dict.fromkeys(phases))
    assert order == [
        "documents",
        "chunks",
        "tracking",
        "cache",
        "graph nodes",
        "graph edges",
        "vectors",
        "statuses",
        "catalog",
        "verify",
    ]
    finals = {}
    for e in events:
        finals[e.phase] = e
    assert all(e.done == e.total for e in finals.values())

    # And the store works: a query finds the imported documents with their catalog titles.
    hit = await Query(registry).retrieve(store, "how does the CHC handle a chargeback?")
    assert hit.status == "success" and {r.document.title for r in hit.references} & {"Disputes 0", "Fees 2"}


async def test_an_import_refuses_a_store_with_documents_and_continues_its_own(registry, store, folder, tmp_path):
    importer = Importer(registry)
    first = await importer.run(folder, store)
    with pytest.raises(ImportRefusedError, match="already holds this import"):
        await importer.run(folder, store)

    # Simulate an import that stopped: mark it failed; running again continues the same run.
    await registry.pool.execute("UPDATE ailn.ingest_run SET status = 'failed' WHERE run_id = $1", first.run_id)
    again = await importer.run(folder, store)
    assert again.run_id == first.run_id and again.status == "succeeded" and again.plan.resumes == first.run_id

    other = build_store(tmp_path / "other", docs=2)
    with pytest.raises(ImportRefusedError, match="already holds documents"):
        await importer.run(other, store)


async def test_different_vector_sizes_are_embedded_again(registry, store, tmp_path):
    small = build_store(tmp_path / "small", dims=64, docs=2)
    importer = Importer(registry)
    plan = await importer.plan(small, store)
    assert plan.vectors == "re-embed" and plan.vector_dimensions == 64 and plan.embedding_calls >= 1
    assert any("64 dimensions" in w for w in plan.warnings)
    before = len(registry.embedder.calls)
    report = await importer.run(small, store)
    assert report.status == "succeeded" and report.vectors_reused == 0 and report.vectors_embedded > 0
    assert len(registry.embedder.calls) > before


async def test_forcing_a_re_embed(registry, store, folder):
    plan = await Importer(registry).plan(folder, store, re_embed=True)
    assert plan.vectors == "re-embed" and plan.embedding_calls >= 1 and not plan.warnings


async def test_a_folder_that_is_not_a_store(registry, store, tmp_path):
    with pytest.raises(NotALightRagStoreError, match="not a LightRAG file store"):
        await Importer(registry).plan(tmp_path, store)


async def test_an_imported_store_works_like_any_other(registry, store, folder):
    """Deletes rebuild from the imported extraction cache (no extraction call); new documents
    ingest; an imported source ingested again by its name is recognised as unchanged."""
    from ailn_graphrag.documents import Documents
    from ailn_graphrag.ingest import Ingestor, SourceDocument

    await Importer(registry).run(folder, store)
    docs = Documents(registry)
    gone = lightrag_api.doc_id_for(unique_name("001-cards.json"))
    extracts = sum(r.program_id == "lightrag.extract" for r in registry.chat.requests)
    assert [r.status for r in await docs.delete(store, [gone])] == ["success"]
    assert sum(r.program_id == "lightrag.extract" for r in registry.chat.requests) == extracts
    assert (await docs.list(store)).total == 3

    ingestor = Ingestor(registry)
    content = _read(folder, "kv_store_full_docs.json")
    old_id = next(k for k, v in content.items() if v["file_path"] == "000-disputes.json")
    report = await ingestor.ingest(
        store,
        [
            SourceDocument("000-disputes.json", text=content[old_id]["content"]),
            SourceDocument("new-article", text="The Merchant opens a new Card Dispute."),
        ],
        source="t",
        redact_policy="never",
    )
    outcomes = {d.name: d.outcome for d in report.documents}
    assert outcomes[unique_name("000-disputes.json")] == "unchanged"
    assert outcomes[unique_name("new-article")] == "new"


async def test_an_import_reports_spans_with_counts_only(registry, store, folder, spans):
    await Importer(registry).run(folder, store)
    names = [s.name for s in spans.get_finished_spans()]
    assert "ailn.import" in names and names.count("ailn.import.phase") == 7
    top = next(s for s in spans.get_finished_spans() if s.name == "ailn.import")
    assert top.attributes["ailn.documents"] == 4 and top.attributes["ailn.outcome"] == "ok"
    for s in spans.get_finished_spans():
        if s.name.startswith("ailn.import"):
            assert set(s.attributes) <= {"ailn.phase", "ailn.items", "ailn.documents", "ailn.outcome"}


# --- the CLI ----------------------------------------------------------------------------------------


def test_cli_import(cli, folder, tmp_path):
    name = f"m-{uuid.uuid4().hex[:10]}"
    code, out, _ = cli("stores", "import", str(folder), "--store", name, "--create", "--plan")
    assert code == 0 and "4 documents (4 processed), renamed to AILN names" in out and "no LLM calls" in out
    assert "1 duplicate records (LightRAG's dup-*, no content) are left out" in out
    assert "(nothing changed)" in out and "vectors reused (3072 dimensions" in out

    code, out, err = cli("stores", "import", str(folder), "--store", name)
    assert code == 0 and "succeeded" in out and "vectors: " in out and "0 embedded" in out
    progress = err.splitlines()
    assert progress[0].startswith("[1/10] documents") and any(line.startswith("[10/10] verify") for line in progress)
    assert "Chargeback" not in err + out  # counts and names, never content

    code, _, err = cli("stores", "import", str(folder), "--store", name)
    assert code == 2 and "already holds this import" in err
    code, _, err = cli("stores", "import", str(tmp_path), "--store", name)
    assert code == 2 and "not a LightRAG file store" in err
    code, _, err = cli("stores", "import", str(folder), "--store", f"m-{uuid.uuid4().hex[:10]}")
    assert code == 2 and "--create" in err

    other = f"m-{uuid.uuid4().hex[:10]}"
    code, out, _ = cli("stores", "import", str(folder), "--store", other, "--create", "--json")
    report = json.loads(out)
    assert code == 0 and report["status"] == "succeeded" and report["plan"]["documents"] == 4

    code, out, _ = cli("query", "how does the CHC handle a chargeback?", "--store", name, "--retrieve")
    assert code == 0 and "Disputes 0" in out  # catalog titles from the imported text


async def test_a_plan_names_failed_documents_and_chunks_without_vectors(registry, store, folder, tmp_path):
    """What the CHC plan showed: status records far beyond the documents (duplicates), and a few
    chunks without vectors. The plan says so, and the import copies them as they are."""
    import base64
    import shutil

    import numpy as np

    copy = tmp_path / "copy"
    shutil.copytree(folder, copy)
    statuses = _read(copy, "kv_store_doc_status.json")
    failed_id = next(k for k, v in statuses.items() if v["file_path"] == "003-closing.json")
    statuses[failed_id]["status"] = "failed"
    (copy / "kv_store_doc_status.json").write_text(json.dumps(statuses))
    vdb = _read(copy, "vdb_chunks.json")
    matrix = np.frombuffer(base64.b64decode(vdb["matrix"]), dtype=np.float32).reshape(len(vdb["data"]), -1)
    vdb["data"], vdb["matrix"] = vdb["data"][1:], base64.b64encode(matrix[1:].tobytes()).decode()
    (copy / "vdb_chunks.json").write_text(json.dumps(vdb))

    plan = await Importer(registry).plan(copy, store)
    assert plan.statuses == {"processed": 3, "failed": 1} and plan.chunks_without_vectors == 1
    assert any("--retry-failed" in w for w in plan.warnings) and any("no vector" in w for w in plan.warnings)
    report = await Importer(registry).run(copy, store)
    assert report.status == "succeeded" and report.vectors_embedded == 0
    opened = await registry.open(store)
    failed = await opened.rag.doc_status.get_by_id(lightrag_api.doc_id_for(unique_name("003-closing.json")))
    assert str(failed["status"]).endswith("failed")
