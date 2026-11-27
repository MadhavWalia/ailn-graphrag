"""The facade, the sync wrappers and the CLI's store commands, without a database (P6, LDR-0039)."""

from __future__ import annotations

import asyncio
import subprocess
import sys
from pathlib import Path

import pytest

from ailn_graphrag import api, sync
from ailn_graphrag.cli import main
from ailn_graphrag.config import load_settings

NO_TOML = Path("/nonexistent/ailn.toml")


def _settings(**env):
    return load_settings(env=env, toml_path=NO_TOML)


def test_the_package_exports_graphrag_lazily_without_lightrag_or_dotenv(tmp_path):
    (tmp_path / ".env").write_text("AILN_PROBE=leaked\n")
    code = (
        "import os, sys, ailn_graphrag;"
        "assert ailn_graphrag.GraphRAG.__module__ == 'ailn_graphrag.api';"
        "assert ailn_graphrag.Store.__name__ == 'Store';"
        "assert 'lightrag' not in sys.modules, 'lightrag imported';"
        "assert 'AILN_PROBE' not in os.environ, '.env read'"
    )
    result = subprocess.run([sys.executable, "-c", code], check=False, cwd=tmp_path, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    with pytest.raises(AttributeError):
        _ = __import__("ailn_graphrag").Nope


async def test_a_closed_graphrag_says_how_to_open_it():
    rag = api.GraphRAG(_settings())
    with pytest.raises(RuntimeError, match="async with GraphRAG"):
        await rag.stores()
    store = api.Store(rag, "x")
    with pytest.raises(RuntimeError, match="not open"):
        await store.retrieve("how?")
    with pytest.raises(RuntimeError, match="not open"):
        await store.documents.counts()
    with pytest.raises(RuntimeError, match="not open"):
        await store.graph.all_labels()
    await rag.close()  # closing what was never opened is fine


def test_paths_become_documents_and_one_folder_gives_a_prune_prefix(tmp_path):
    docs = tmp_path / "docs"
    (docs / "sub").mkdir(parents=True)
    (docs / "a.md").write_text("a")
    (docs / "sub" / "b.md").write_text("b")
    other = tmp_path / "one.txt"
    other.write_text("o")

    found, prefix = api._from_paths([docs], recursive=True)
    assert [d.source_id for d in found] == ["docs/a.md", "docs/sub/b.md"] and prefix == "docs/"
    found, _ = api._from_paths([str(docs)], recursive=False)
    assert [d.source_id for d in found] == ["docs/a.md"]
    assert api._from_paths([other], recursive=True)[1] is None  # a file: nothing to prune
    assert api._from_paths([docs, other], recursive=True)[1] is None  # several paths: no single scope
    with pytest.raises(ValueError):
        api._from_paths([], recursive=True)
    with pytest.raises(FileNotFoundError):
        api._from_paths([tmp_path / "missing"], recursive=True)
    assert api._describe([docs]) == "docs" and api._describe([docs, other]) == "docs and 1 more"


async def test_store_argument_checks_need_no_database(tmp_path):
    rag = api.GraphRAG(_settings())
    store = api.Store(rag, "x")
    with pytest.raises(ValueError, match="same length"):
        await store.ingest_texts(["a", "b"], sources=["a"])
    (tmp_path / "f.txt").write_text("f")
    with pytest.raises(ValueError, match="exactly one folder"):
        await store.ingest_paths([tmp_path / "f.txt"], prune=True)
    with pytest.raises(ValueError, match="exactly one folder"):
        await store.plan_paths([tmp_path / "f.txt"], prune=True)


# --- the sync wrappers ------------------------------------------------------------------------------


class _Target:
    def __init__(self):
        self.loop_thread = None

    async def double(self, x):
        import threading

        self.loop_thread = threading.current_thread().name
        return x * 2

    async def count(self, n):
        for i in range(n):
            await asyncio.sleep(0)
            yield i

    def plain(self):
        return "plain"


def test_sync_calls_run_on_one_private_loop_thread():
    loop = sync._Loop()
    try:
        wrapped = sync._Sync(_Target(), loop)
        assert wrapped.double(21) == 42 and wrapped._target.loop_thread == "ailn-graphrag-loop"
        assert list(wrapped.count(3)) == [0, 1, 2]
        assert wrapped.plain() == "plain"

        async def inside():
            return loop.run(_Target().double(1))

        with pytest.raises(RuntimeError, match="deadlock"):
            loop.run(inside())
    finally:
        loop.close()
        loop.close()  # twice is fine
    assert loop.loop.is_closed()


def test_sync_wraps_stores_and_their_views():
    loop = sync._Loop()
    try:
        store = api.Store(api.GraphRAG(_settings()), "x")
        wrapped = sync._wrap(store, loop)
        assert isinstance(wrapped, sync._Sync) and isinstance(wrapped.documents, sync._Sync)
        assert isinstance(wrapped.graph, sync._Sync) and wrapped.name == "x"
        assert sync._wrap("text", loop) == "text"
    finally:
        loop.close()


def test_sync_works_inside_a_running_event_loop_like_a_notebook():
    async def notebook_cell():
        loop = sync._Loop()
        try:
            return sync._Sync(_Target(), loop).double(5)
        finally:
            loop.close()

    assert asyncio.run(notebook_cell()) == 10


# --- CLI refusals (before any store opens) ----------------------------------------------------------


def run(argv, capsys):
    with pytest.raises(SystemExit) as exit_:
        main(argv)
    out = capsys.readouterr()
    return exit_.value.code, out.out, out.err


@pytest.mark.parametrize(
    "argv, message",
    [
        (["ingest"], "give paths, or --loader"),
        (["ingest", "docs", "--loader", "text"], "give paths, or --loader"),
        (["ingest", "a", "b", "--prune"], "--prune needs exactly one folder"),
        (["ingest", "--loader", "files", "--prune"], "--prune needs exactly one folder"),
        (["ingest", "--loader", "files", "--option", "path"], "KEY=VALUE"),
        (["ingest", "docs", "--retry-failed"], "--retry-failed takes no paths"),
    ],
)
def test_ingest_refuses_bad_arguments_before_opening_anything(argv, message, capsys, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("ailn_graphrag.commands.make_graphrag", lambda s: pytest.fail("must not open stores"))
    code, _, err = run(argv, capsys)
    assert code == 2 and message in err


def test_query_outputs_are_exclusive(capsys, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    code, _, err = run(["query", "how?", "--retrieve", "--context"], capsys)
    assert code == 2 and "not allowed with" in err


def test_help_lists_the_store_commands(capsys):
    code, out, _ = run(["--help"], capsys)
    assert code == 0 and all(c in out for c in ("stores", "ingest", "query"))


# --- CLI output and exit codes, with a stand-in GraphRAG --------------------------------------------


class _FakeRag:
    def __init__(self, store):
        self._store = store

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return None

    async def store(self, name=None, create=False):
        return self._store


class _CutStore:
    async def answer_stream(self, question, **params):
        from ailn_graphrag.query import StreamEvent

        yield StreamEvent("progress", "generating_response")
        yield StreamEvent("delta", "The first half")
        yield StreamEvent("error", "ModelStreamInterruptedError")


def test_a_cut_streamed_answer_keeps_its_text_and_exits_1(capsys, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("ailn_graphrag.commands.make_graphrag", lambda s: _FakeRag(_CutStore()))
    code, out, err = run(["query", "how is a chargeback handled?"], capsys)
    assert code == 1 and out.startswith("The first half") and "stopped early (ModelStreamInterruptedError)" in err


def _report(*docs, status="succeeded"):
    from datetime import UTC, datetime

    from ailn_graphrag.ingest import RunDocument, RunReport

    now = datetime.now(UTC)
    return RunReport("ingest_x", "s", "src", status, "cli", {}, now, now, [RunDocument(*d) for d in docs])


@pytest.mark.parametrize(
    "docs, status, code",
    [
        ([("d1", "a.md", "new", "processed", 1)], "succeeded", 0),
        ([("d1", "a.md", "duplicate", "failed", 0, False, "duplicate:content_hash")], "succeeded", 0),
        ([("d1", "a.md", "new", "processed", 1, False, None, 2)], "succeeded", 0),  # blocks are not failures
        ([("d1", "a.md", "new", "failed", 0, False, "lightrag")], "succeeded", 1),
        ([("d1", "a.md", "failed", "skipped", None, False, "redaction failed: X")], "succeeded", 1),
        ([], "failed", 1),
    ],
)
def test_ingest_exit_codes(docs, status, code, capsys):
    from ailn_graphrag import commands

    assert commands._print_report(_report(*docs, status=status), as_json=False) == code
    out = capsys.readouterr().out
    assert f"run ingest_x: {status}" in out


def test_the_import_progress_line():
    import io

    from ailn_graphrag.commands import _ProgressLine
    from ailn_graphrag.lightrag_import import ImportProgress

    def events(phase, total):
        return [ImportProgress("r", phase, done, total, 1, 10, 1.0) for done in range(0, total + 1, 5)]

    plain = io.StringIO()
    show = _ProgressLine(plain)
    for p in events("documents", 100):
        show(p)
    show.close()
    lines = plain.getvalue().splitlines()
    assert len(lines) == 11 and lines[0].startswith("[1/10] documents") and "100%" in lines[-1]  # one per tenth

    class Tty(io.StringIO):
        def isatty(self):
            return True

    tty = Tty()
    show = _ProgressLine(tty)
    for p in events("graph nodes", 20):
        show(p)
    show.close()
    assert tty.getvalue().count("\r") == 5 and tty.getvalue().endswith("\n")
