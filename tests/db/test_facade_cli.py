"""The facade, the sync wrappers and the CLI end to end: Postgres, real LightRAG, fake models (P6).

Each layer is driven the way its user drives it: ``async with GraphRAG``, ``with sync.GraphRAG`` in
plain (and notebook-style) code, and ``ailn-graphrag`` through ``main`` with the store commands'
model clients replaced by the fakes.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from pathlib import Path

import pytest

from ailn_graphrag import api, sync
from ailn_graphrag.cli import main
from ailn_graphrag.config import load_settings
from ailn_graphrag.engine import StoreNotFoundError
from ailn_graphrag.llm import FakeEmbeddingClient, FakeModelClient
from tests.lightrag_fakes import lightrag_responder


class NoMask:
    def mask(self, text):
        return text.replace("BLOCKME", "[masked]")


def _settings(url: str, home: Path, **env):
    return load_settings(
        env={"AILN_DATABASE_URL": url, "AILN_HOME": str(home), "AILN_REDACT": "never", **env},
        toml_path=Path("/nonexistent"),
    )


def _fakes(settings):
    return {
        "chat": FakeModelClient(responder=lightrag_responder()),
        "embedder": FakeEmbeddingClient(dimensions=settings.embedding.dimensions),
        "masker_factory": NoMask,
    }


def _name(prefix="f"):
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


def _folder(tmp_path, name="docs"):
    root = tmp_path / name
    root.mkdir()
    (root / "disputes.md").write_text("# Disputes\n\nThe CHC handles every Chargeback for the Merchant.\n")
    (root / "cards.md").write_text("# Cards\n\nA Card Dispute starts with the Merchant and the Chargeback.\n")
    return root


# --- async ------------------------------------------------------------------------------------------


async def test_the_async_facade_end_to_end(lightrag_db, tmp_path):
    settings = _settings(lightrag_db, tmp_path / "home")
    name = _name()
    async with api.GraphRAG(settings, **_fakes(settings)) as rag:
        with pytest.raises(StoreNotFoundError):
            await rag.store(name)
        store = await rag.store(name, create=True, label="Help center")
        assert repr(store) == f"Store({name!r})" and (await store.record()).label == "Help center"
        assert name in [r.name for r in await rag.stores()]

        root = _folder(tmp_path)
        run = await store.ingest_paths([root])
        assert run.status == "succeeded" and run.counts() == {"processed": 2} and run.source == "docs"
        texts = await store.ingest_texts(
            ["The Merchant answers a Card Dispute.", "BLOCKME the CHC."],
            sources=["article-1", "article-2"],
            titles=["Answering", "Blocked"],
            redact="on-block",
        )
        assert texts.counts() == {"processed": 1, "processed with blocks": 1}
        assert any(d.redacted for d in texts.documents)  # on-block retried it redacted
        loader_run = await store.ingest_loader("text", {"texts": [{"source_id": "t-1", "text": "The CHC again."}]})
        assert loader_run.source == "loader text" and [d.outcome for d in loader_run.documents] == ["new"]

        # Plan, then prune a file that left the folder.
        (root / "cards.md").unlink()
        plan = await store.plan_paths([root], prune=True)
        assert plan.counts() == {"unchanged": 1, "removed": 1} and plan.to_index == 0
        pruned = await store.ingest_paths([root], prune=True)
        assert sorted(d.outcome for d in pruned.documents) == ["removed", "unchanged"]

        # Background, then wait.
        run_id = await store.ingest_texts(["The Merchant waits."], sources=["bg"], background=True)
        assert (await store.wait(run_id)).status == "succeeded" and (await store.run(run_id)).run_id == run_id
        assert len(await store.runs()) == 5  # a plan writes no run

        # Documents and graph through the store's views.
        page = await store.documents.list()
        assert page.total == 5 and (await store.documents.counts())["processed"] == 5
        doc = next(d for d in page.documents if d.title == "Answering")
        assert (await store.documents.get(doc.doc_id)).entities
        assert (await store.documents.chunks(doc.doc_id))[0].content
        assert "Card Dispute" in await store.documents.content(doc.doc_id)
        assert (await store.documents.pipeline_status())["busy"] is False
        assert "Chargeback" in await store.graph.all_labels()
        assert await store.graph.search_labels("charge") and await store.graph.popular_labels()
        assert (await store.graph.subgraph("*")).nodes
        assert (await store.graph.entity("Merchant")).documents
        await store.graph.create_entity("Fee Review", {"entity_type": "Process", "description": "A review."})
        await store.graph.create_relation("Fee Review", "Merchant", {"description": "asks", "keywords": "asks"})
        await store.graph.edit_relation("Fee Review", "Merchant", {"weight": 2.0})
        assert (await store.graph.relation("Fee Review", "Merchant")).weight == 2.0
        await store.graph.edit_entity("Fee Review", {"description": "A fee review."})
        await store.graph.delete_relation("Fee Review", "Merchant")
        await store.graph.merge_entities(["Fee Review"], into="Merchant")
        assert not await store.graph.entity_exists("Fee Review")
        await store.graph.create_entity("Gone Soon", {"entity_type": "Concept", "description": "x"})
        await store.graph.delete_entity("Gone Soon")

        # Query.
        hit = await store.retrieve("how is a chargeback handled?")
        assert hit.status == "success" and hit.references
        answer = await store.answer("how is a chargeback handled?")
        assert answer.text == "An answer from the fake model."
        events = [e.kind async for e in store.answer_stream("how is a chargeback handled?")]
        assert events[-1] == "done" and "delta" in events
        assert "Chargeback" in await store.prompt("how is a chargeback handled?", context_only=True)
        assert len(await store.retrieve_many(["what is a chargeback?", "who is the merchant?"])) == 2

        # Retries and the document delete.
        retried = await store.retry_failed()
        assert retried.documents == []
        assert (await store.retry_redacted([doc.doc_id])).documents[0].redacted
        deleted = await store.documents.delete([doc.doc_id])
        assert deleted[0].status == "success"

        await rag.delete_store(name)
        assert name not in [r.name for r in await rag.stores()]
    assert rag.registry is None  # closed on exit
    await rag.close()  # and closing again is fine


async def test_closing_cancels_a_background_ingest(lightrag_db, tmp_path):
    settings = _settings(lightrag_db, tmp_path / "home")
    rag = await api.GraphRAG(settings, **_fakes(settings)).open()
    store = await rag.store(_name(), create=True)
    opened = await rag.registry.open(store.name)
    async with opened.write_lock:  # the run waits for the store, then the facade closes
        run_id = await store.ingest_texts(["The CHC."], sources=["x"], background=True)
        await asyncio.sleep(0)
        ingestor = rag.ingestor
        await ingestor.aclose()
    assert (await ingestor.get_run(run_id)).status == "cancelled"
    await rag.close()


# --- sync -------------------------------------------------------------------------------------------


def _sync_round(settings, name, root):
    with sync.GraphRAG(settings, **_fakes(settings)) as rag:
        store = rag.store(name, create=True)
        run = store.ingest_paths([root])
        assert run.counts() == {"processed": 2}
        assert store.documents.list().total == 2 and "Chargeback" in store.graph.all_labels()
        assert store.answer("how is a chargeback handled?").text == "An answer from the fake model."
        kinds = [e.kind for e in store.answer_stream("how is a chargeback handled?")]
        assert kinds[-1] == "done"
        rag.delete_store(name)
    with pytest.raises(RuntimeError, match="closed"):  # the private loop is gone after close
        rag.stores()


def test_the_sync_wrapper_in_a_script(lightrag_db, tmp_path):
    _sync_round(_settings(lightrag_db, tmp_path / "home"), _name("s"), _folder(tmp_path))


def test_the_sync_wrapper_inside_a_running_loop_like_a_notebook(lightrag_db, tmp_path):
    settings, root = _settings(lightrag_db, tmp_path / "home"), _folder(tmp_path)

    async def cell():
        _sync_round(settings, _name("n"), root)

    asyncio.run(cell())


# --- CLI --------------------------------------------------------------------------------------------


@pytest.fixture
def cli(lightrag_db, tmp_path, monkeypatch, capsys):
    """Runs ``ailn-graphrag`` with fakes in place of the gateway; returns (code, out, err)."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AILN_DATABASE_URL", lightrag_db)
    monkeypatch.setenv("AILN_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("AILN_REDACT", "never")

    def make(settings):
        return api.GraphRAG(settings, **_fakes(settings))

    monkeypatch.setattr("ailn_graphrag.commands.make_graphrag", make)

    def run(*argv):
        with pytest.raises(SystemExit) as exit_:
            main(list(argv))
        out = capsys.readouterr()
        return exit_.value.code, out.out, out.err

    return run


def test_cli_stores(cli):
    name = _name("c")
    assert cli("stores", "create", name, "--label", "From the CLI")[0] == 0
    code, out, _ = cli("stores", "list")
    assert code == 0 and name in out and "From the CLI" in out
    code, _, err = cli("stores", "create", name)
    assert code == 2 and "already exists" in err
    code, _, err = cli("stores", "delete", name)
    assert code == 2 and "add --yes" in err and "0 documents" in err
    code, out, _ = cli("stores", "delete", name, "--yes")
    assert code == 0 and "deleted" in out
    code, _, err = cli("stores", "delete", name, "--yes")
    assert code == 2 and "no store named" in err


def test_cli_ingest(cli, tmp_path):
    name = _name("c")
    root = _folder(tmp_path)
    code, _, err = cli("ingest", str(root), "--store", name)
    assert code == 2 and "--create" in err  # a missing store: the hint, no traceback

    code, out, _ = cli("ingest", str(root), "--store", name, "--create")
    assert code == 0 and "2 documents: 2 processed" in out and "disputes-" in out
    assert "Chargeback" not in out  # names and counts, never content

    (root / "cards.md").unlink()
    code, out, _ = cli("ingest", str(root), "--store", name, "--plan", "--prune")
    assert code == 0 and "1 removed, 1 unchanged" in out and "nothing changed" in out
    code, out, _ = cli("ingest", str(root), "--store", name, "--prune", "--json")
    report = json.loads(out)
    assert code == 0 and sorted(d["outcome"] for d in report["documents"]) == ["removed", "unchanged"]
    assert report["options"]["prune"] == "docs/" and report["started_by"] == "cli"

    code, out, _ = cli(
        "ingest", "--store", name, "--loader", "files", "--option", f"path={tmp_path / 'docs' / 'disputes.md'}"
    )
    assert code == 0 and "duplicate" in out  # same content under another source id: reported, not failed
    fresh = tmp_path / "fresh.md"
    fresh.write_text("The Merchant opens a Card Dispute today.\n")
    code, out, _ = cli("ingest", "--store", name, "--loader", "files", "--option", f"path={fresh}")
    assert code == 0 and "new         processed" in out

    blocked = tmp_path / "blocked.md"
    blocked.write_text("BLOCKME the CHC.\n")
    code, out, _ = cli("ingest", str(blocked), "--store", name)
    assert code == 0 and "1 blocked" in out and "processed with blocks" in out  # blocks are not failures
    code, out, _ = cli("ingest", "--store", name, "--retry-failed")
    assert code == 0 and "0 documents" in out
    code, _, err = cli("ingest", str(tmp_path / "missing.md"), "--store", name)
    assert code == 2 and "no such file" in err


def test_cli_query(cli, tmp_path):
    name = _name("c")
    assert cli("ingest", str(_folder(tmp_path)), "--store", name, "--create")[0] == 0

    code, out, _ = cli("query", "how is a chargeback handled?", "--store", name)
    assert code == 0 and out.startswith("An answer from the fake model.") and "] disputes" in out  # file-name titles
    code, out, _ = cli("query", "how is a chargeback handled?", "--store", name, "--no-stream")
    assert code == 0 and out.startswith("An answer from the fake model.")
    code, out, _ = cli("query", "how is a chargeback handled?", "--store", name, "--retrieve", "--top-k", "5")
    assert code == 0 and "keywords: high card disputes; low chargeback" in out and "entity    " in out
    code, out, _ = cli("query", "how is a chargeback handled?", "--store", name, "--context")
    assert code == 0 and "Chargeback" in out
    code, out, _ = cli("query", "how is a chargeback handled?", "--store", name, "--json")
    answer = json.loads(out)
    assert code == 0 and answer["text"] and answer["retrieval"]["references"]
    code, out, _ = cli("query", "how is a chargeback handled?", "--store", name, "--retrieve", "--json")
    assert code == 0 and json.loads(out)["keywords"]["low_level"] == ["chargeback"]
    code, _, err = cli("query", "hi", "--store", name)
    assert code == 2 and "too short" in err
    code, _, err = cli("query", "how is a chargeback handled?", "--store", _name("missing"))
    assert code == 2 and "no store named" in err


def test_cli_uses_the_default_store(cli, tmp_path, monkeypatch):
    name = _name("d")
    monkeypatch.setenv("AILN_DEFAULT_STORE", name)
    assert cli("ingest", str(_folder(tmp_path)), "--create")[0] == 0
    code, out, _ = cli("query", "how is a chargeback handled?", "--no-stream")
    assert code == 0 and out.startswith("An answer")
