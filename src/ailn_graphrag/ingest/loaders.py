"""Loaders: where documents come from (C01).

A loader yields ``SourceDocument``s: a text or a file path, with a source id that names the source
for good (a path, a URL, an article id; the unique LightRAG name and so the doc id derive from it,
LDR-0032) and catalog fields (title, URL, anything else in ``fields``). Built-ins: ``files`` and
``text``. Others register under the ``ailn_graphrag.loaders`` entry-point group as a callable
taking the loader's options and returning an iterable of documents; the CHC example registers
``chc-json`` that way.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from importlib.metadata import entry_points
from pathlib import Path
from typing import Any

ENTRY_POINT_GROUP = "ailn_graphrag.loaders"


@dataclass(frozen=True)
class SourceDocument:
    source_id: str
    text: str | None = None
    path: Path | None = None
    title: str = ""
    url: str | None = None
    fields: Mapping[str, Any] = field(default_factory=dict)
    file_name: str | None = None  # stem and suffix for the LightRAG name, when source_id isn't a file name

    def __post_init__(self) -> None:
        if (self.text is None) == (self.path is None):
            raise ValueError("a source document has a text or a path, not both or neither")
        if not self.source_id.strip():
            raise ValueError("a source document needs a source id")

    @property
    def name_hint(self) -> str | None:
        return self.file_name or (self.path.name if self.path is not None else None)

    def content_sha256(self) -> str:
        """SHA-256 of the text, or of the file's bytes; what 'unchanged' is judged by."""
        if self.text is not None:
            return hashlib.sha256(self.text.encode("utf-8")).hexdigest()
        digest = hashlib.sha256()
        with self.path.open("rb") as f:  # type: ignore[union-attr]
            for block in iter(lambda: f.read(1 << 16), b""):
                digest.update(block)
        return digest.hexdigest()


Loader = Callable[[Mapping[str, Any]], Iterable[SourceDocument]]


def load_files(options: Mapping[str, Any]) -> Iterator[SourceDocument]:
    """``path`` (a file or a folder), ``recursive`` (default true). A file's source id is its path
    from the folder's parent (``docs/a/b.md`` for ``docs/a/b.md`` under ``docs``), so it stays the
    same wherever the folder is moved. Hidden files are skipped; types are checked at ingest."""
    root = Path(options["path"]).expanduser()
    if not root.exists():
        raise FileNotFoundError(f"no such file or folder: {root}")
    if root.is_file():
        yield SourceDocument(root.name, path=root, title=root.stem)
        return
    pattern = "**/*" if options.get("recursive", True) else "*"
    for path in sorted(root.glob(pattern)):
        rel = path.relative_to(root)
        if path.is_file() and not any(part.startswith(".") for part in rel.parts):
            yield SourceDocument(f"{root.name}/{rel.as_posix()}", path=path, title=path.stem)


def load_texts(options: Mapping[str, Any]) -> Iterator[SourceDocument]:
    """``texts``: a list of ``{"source_id", "text", "title"?, "url"?}``."""
    for item in options["texts"]:
        yield SourceDocument(
            str(item["source_id"]), text=item["text"], title=item.get("title", ""), url=item.get("url")
        )


BUILTIN: dict[str, Loader] = {"files": load_files, "text": load_texts}


def available_loaders() -> dict[str, Loader]:
    """Built-ins and every installed ``ailn_graphrag.loaders`` entry point (a built-in name wins)."""
    found: dict[str, Loader] = {ep.name: ep.load for ep in entry_points(group=ENTRY_POINT_GROUP)}  # type: ignore[misc]
    return {**{name: _lazy(load) for name, load in found.items()}, **BUILTIN}


def _lazy(load: Callable[[], Loader]) -> Loader:
    def loader(options: Mapping[str, Any]) -> Iterable[SourceDocument]:
        return load()(options)

    return loader


def get_loader(name: str) -> Loader:
    loaders = available_loaders()
    if name not in loaders:
        raise LookupError(f"no loader named {name!r}; installed: {', '.join(sorted(loaders))}")
    return loaders[name]
