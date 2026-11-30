"""Renaming an imported store's documents to AILN's unique names (LDR-0040, LDR-0032).

A LightRAG store names a document by its file name and derives its id from that name
(``doc-md5(name)``, LD-17); its chunks are ``<doc id>-chunk-NNN``. AILN names every source
``<stem>-<hash8><suffix>`` from its source id, so an import gives each document that name and the
matching doc id, and its chunks the new doc id as their prefix.

Those ids and names appear all over a store: record keys, ``full_doc_id``, ``chunks_list``,
``chunk_ids``, the graph's and vectors' ``source_id`` and ``file_path`` (``<SEP>``-joined),
the extraction cache's ``chunk_id``, ``_id`` fields. ``Renames.apply`` walks any record and replaces
a string, or a ``<SEP>``-joined part of one, only when it is **exactly** an old doc id, chunk id or
file name, so text that merely mentions a name is left alone.

Names live only in ``file_path`` fields, ids everywhere else, and the two are kept apart: a store
that was built with ``ids=`` equal to its ``file_paths=`` (a store built a passage at a time may be)
has the same string as a document's id and its name, and one map would turn that id into the new
*name* (the statuses then sat under names, and every document read as having none).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ailn_graphrag.engine import lightrag_api, unique_name

SEP = "<SEP>"
CHUNK_MARK = "-chunk-"


@dataclass
class DocumentRename:
    old_id: str
    new_id: str
    old_name: str
    new_name: str
    source_id: str


@dataclass
class Renames:
    documents: list[DocumentRename]
    ids: dict[str, str] = field(default_factory=dict)  # old doc ids and chunk ids → new
    names: dict[str, str] = field(default_factory=dict)  # old file names → new (``file_path`` fields)

    def apply(self, value: Any, *, name: bool = False) -> Any:
        """``value`` with every exact old id (or, in a ``file_path`` field, name) replaced; a new
        object (the input is untouched)."""
        if isinstance(value, str):
            table = self.names if name else self.ids
            if value in table:
                return table[value]
            if SEP in value:  # once each: two old parts can become one new one (LDR-0067)
                return SEP.join(dict.fromkeys(table.get(part, part) for part in value.split(SEP)))
            return value
        if isinstance(value, dict):
            return {
                self.apply(k) if isinstance(k, str) else k: self.apply(v, name=k == "file_path")
                for k, v in value.items()
            }
        if isinstance(value, list):
            return [self.apply(v, name=name) for v in value]
        return value

    def key(self, old: str) -> str:
        return self.ids.get(old, old)


def plan_renames(doc_status: dict[str, dict[str, Any]], text_chunks: dict[str, dict[str, Any]]) -> Renames:
    """New names and ids for every document LightRAG holds (not its ``dup-*`` records, which are
    dropped: they hold no content). Chunk ids are renamed by prefix when they follow
    ``<doc id>-chunk-NNN``; others (older LightRAG hashed them) keep their ids."""
    documents: list[DocumentRename] = []
    ids: dict[str, str] = {}
    names: dict[str, str] = {}
    for old_id, row in sorted(doc_status.items()):
        if old_id.startswith("dup-") or (row.get("metadata") or {}).get("is_duplicate"):
            continue
        old_name = str(row.get("file_path") or old_id)
        source_id = old_name
        new_name = unique_name(source_id)
        new_id = lightrag_api.doc_id_for(new_name)
        documents.append(DocumentRename(old_id, new_id, old_name, new_name, source_id))
        ids[old_id] = new_id
        names[old_name] = new_name
    for chunk_id in text_chunks:
        doc_id, mark, rest = chunk_id.partition(CHUNK_MARK)
        if mark and doc_id in ids:
            ids[chunk_id] = f"{ids[doc_id]}{CHUNK_MARK}{rest}"
    return Renames(documents, ids, names)
