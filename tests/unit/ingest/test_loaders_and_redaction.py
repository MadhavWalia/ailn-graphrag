"""Loaders and redaction, without a database."""

from __future__ import annotations

import hashlib
from types import SimpleNamespace

import pytest

from ailn_graphrag.ingest import RedactionFailedError, SourceDocument, available_loaders, get_loader, loaders
from ailn_graphrag.ingest.redaction import redact


def test_a_source_document_has_a_text_or_a_path(tmp_path):
    with pytest.raises(ValueError, match="not both or neither"):
        SourceDocument("a")
    with pytest.raises(ValueError, match="not both or neither"):
        SourceDocument("a", text="x", path=tmp_path)
    with pytest.raises(ValueError, match="source id"):
        SourceDocument(" ", text="x")


def test_content_hash_is_of_the_text_or_the_bytes(tmp_path):
    f = tmp_path / "a.md"
    f.write_bytes(b"# A\n")
    assert SourceDocument("a.md", path=f).content_sha256() == hashlib.sha256(b"# A\n").hexdigest()
    assert SourceDocument("t", text="é").content_sha256() == hashlib.sha256("é".encode()).hexdigest()


def test_files_loader_names_sources_from_the_folder(tmp_path):
    root = tmp_path / "docs"
    (root / "a").mkdir(parents=True)
    (root / "a" / "index.md").write_text("a")
    (root / "index.md").write_text("b")
    (root / ".hidden.md").write_text("c")
    (root / ".git").mkdir()
    (root / ".git" / "config").write_text("d")
    docs = list(get_loader("files")({"path": str(root)}))
    assert [d.source_id for d in docs] == ["docs/a/index.md", "docs/index.md"]
    assert docs[0].title == "index" and docs[0].path == root / "a" / "index.md"
    assert [d.source_id for d in get_loader("files")({"path": str(root), "recursive": False})] == ["docs/index.md"]
    assert [d.source_id for d in get_loader("files")({"path": str(root / "index.md")})] == ["index.md"]
    with pytest.raises(FileNotFoundError):
        list(get_loader("files")({"path": str(tmp_path / "missing")}))


def test_text_loader():
    (doc,) = get_loader("text")({"texts": [{"source_id": 42, "text": "hello", "title": "T", "url": "https://x"}]})
    assert (doc.source_id, doc.text, doc.title, doc.url) == ("42", "hello", "T", "https://x")


def test_plugins_come_from_entry_points_and_builtins_win(monkeypatch):
    def chc(options):
        return [SourceDocument("article-1", text="x", fields={"loader": "chc-json"})]

    eps = [
        SimpleNamespace(name="chc-json", load=lambda: chc),
        SimpleNamespace(name="files", load=lambda: pytest.fail("a plugin must not replace a built-in")),
    ]
    monkeypatch.setattr(loaders, "entry_points", lambda group: eps if group == loaders.ENTRY_POINT_GROUP else [])
    found = available_loaders()
    assert set(found) == {"chc-json", "files", "text"}
    assert [d.source_id for d in found["chc-json"]({})] == ["article-1"]
    with pytest.raises(LookupError, match="installed: chc-json, files, text"):
        get_loader("nope")


class _Upper:
    def mask(self, text):
        return text.upper()


class _Broken:
    def mask(self, text):
        raise ValueError(f"cannot parse {text}")


async def test_redact_runs_the_masker_and_hides_failures():
    assert await redact(_Upper(), "abc") == "ABC"
    assert await redact(_Broken(), "") == ""
    with pytest.raises(RedactionFailedError) as err:
        await redact(_Broken(), "secret text")
    assert str(err.value) == "redaction failed: ValueError" and "secret" not in str(err.value)
    assert err.value.__cause__ is None
