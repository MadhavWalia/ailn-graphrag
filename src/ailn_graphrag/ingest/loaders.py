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
    """One document to ingest: a ``text`` or a ``path`` (exactly one), named for good by ``source_id``
    (a path, a URL, an article id). ``title`` and ``url`` go into the catalog and come back in query
    references; ``fields`` are a loader's own; ``file_name`` gives the stored name a suffix when the
    source id isn't a file name."""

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


@dataclass(frozen=True)
class LoaderOption:
    """One option a loader declares, so a form can be drawn for it and its values checked before
    planning. A loader carries them as ``loader.options = [LoaderOption(...)]``;
    a loader that declares none is given its options as JSON."""

    name: str
    label: str
    kind: str = "text"  # text, path, number, yes_no, choice
    hint: str = ""
    required: bool = False
    default: Any = None
    choices: tuple[str, ...] = ()


KINDS = ("text", "path", "number", "yes_no", "choice")


def describe(name: str, loader: Loader) -> dict[str, Any]:
    """A loader's name, its first doc line, and its declared options (``None`` when undeclared)."""
    load = getattr(loader, "__load__", None)
    try:
        target = load() if load else loader
    except Exception:  # noqa: BLE001 - a plugin that can't be imported shows as undeclared, and fails when run
        target = loader
    doc = " ".join((target.__doc__ or "").strip().split("\n\n")[0].split())
    summary = doc.replace("``", "").replace("`", "")  # docstring markup isn't for a form
    if summary and not summary.endswith("."):
        summary += "."
    return {
        "name": name,
        "summary": getattr(target, "summary", None) or summary,
        "options": getattr(target, "options", None),
    }


def describe_loaders() -> list[dict[str, Any]]:
    """Every installed loader (built-ins and plugins), described for forms and the API."""
    return [describe(name, loader) for name, loader in sorted(available_loaders().items())]


def check_options(
    options: list[LoaderOption] | None, values: Mapping[str, Any]
) -> tuple[dict[str, Any], dict[str, str]]:
    """Values typed into a loader's form, converted to their kinds, with an error per field.
    Undeclared loaders take one ``json`` field holding a JSON object."""
    import json

    if options is None:
        text = str(values.get("json") or "").strip() or "{}"
        try:
            parsed = json.loads(text)
        except ValueError as exc:
            return {}, {"json": f"This isn't valid JSON ({exc.msg} at line {exc.lineno}, column {exc.colno})."}
        if not isinstance(parsed, dict):
            return {}, {"json": 'Enter a JSON object, such as {"path": "docs"}.'}
        return parsed, {}
    out: dict[str, Any] = {}
    errors: dict[str, str] = {}
    for o in options:
        raw = values.get(o.name)
        text = "" if raw is None else str(raw).strip()
        if o.kind == "yes_no":
            out[o.name] = text in ("on", "true", "yes", "1")
            continue
        if not text:
            if o.required:
                errors[o.name] = f"Enter {o.label[:1].lower() + o.label[1:]}."
            elif o.default is not None:
                out[o.name] = o.default
            continue
        if o.kind == "number":
            try:
                out[o.name] = float(text) if "." in text else int(text)
            except ValueError:
                errors[o.name] = "Enter a number."
        elif o.kind == "choice" and text not in o.choices:
            errors[o.name] = f"Choose one of: {', '.join(o.choices)}."
        elif o.kind == "path" and not Path(text).expanduser().exists():
            errors[o.name] = f"There's no file or folder at {text} on this machine."
        else:
            out[o.name] = text
    return out, errors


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


load_files.summary = "Files from a folder or a single file on this machine; subfolders included unless you say."  # type: ignore[attr-defined]
load_files.options = [  # type: ignore[attr-defined]
    LoaderOption(
        "path", "File or folder", "path", "A path on this machine, such as ~/docs/help-center.", required=True
    ),
    LoaderOption(
        "recursive", "Include subfolders", "yes_no", "Every file under the folder, not only its own.", default=True
    ),
]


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

    loader.__load__ = load  # type: ignore[attr-defined]  # describe() imports it only when asked
    return loader


def get_loader(name: str) -> Loader:
    loaders = available_loaders()
    if name not in loaders:
        raise LookupError(f"no loader named {name!r}; installed: {', '.join(sorted(loaders))}")
    return loaders[name]
