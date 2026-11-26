"""Unique LightRAG names for sources (LDR-0032).

LightRAG keeps only a source's file name and derives the doc id from it (LD-17), so two sources
called ``index.md`` collide. Each source gets ``<stem>-<8 hex of SHA-256(source id)><suffix>``:

- the stem is the file name's, reduced to ``[A-Za-z0-9._-]`` (LightRAG refuses some characters in
  sources, and reads ``[...]`` in a file name as parser hints) and at most 80 characters;
- the suffix is kept, lower-cased, since LightRAG's parser routing goes by extension; texts get
  ``.txt``;
- the hash is of the full source id (a path, a URL, an article id), so the same source always gets
  the same name, and so the same doc id.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import PurePosixPath

_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")
STEM_MAX = 80


def unique_name(source_id: str, file_name: str | None = None) -> str:
    """The LightRAG name for ``source_id``; ``file_name`` supplies stem and suffix when the source
    id isn't itself a file name (a URL, an article id). Raises on an empty source id."""
    if not source_id.strip():
        raise ValueError("a source needs a non-empty id")
    base = PurePosixPath((file_name or source_id).replace("\\", "/")).name or "source"
    stem, dot, suffix = base.rpartition(".")
    if not dot or not stem:  # no extension (or a dotfile): the whole name is the stem
        stem, suffix = base, ""
    stem = _UNSAFE.sub("-", stem).strip("-.") or "source"
    suffix = "." + _UNSAFE.sub("", suffix).lower() if suffix else ".txt"
    if suffix == ".":
        suffix = ".txt"
    tag = hashlib.sha256(source_id.encode("utf-8")).hexdigest()[:8]
    return f"{stem[:STEM_MAX]}-{tag}{suffix}"
