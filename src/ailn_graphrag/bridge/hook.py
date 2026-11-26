"""AILN's ``kg_extraction_validator``: aliases and block attribution, per chunk (P2).

LightRAG calls it once per chunk, before merging, with the chunk key, the chunk's exact
extraction-visible text, and the extracted ``maybe_nodes`` (name → records) and ``maybe_edges``
((source, target) → records); also after a blocked call, with nothing extracted (LD-18). It must
return the same shapes and be a function of its inputs: chunks are judged concurrently.

1. **Block attribution** (LDR-0031): if a blocked prompt of the current run held this chunk's text
   (the first extraction call, or a gleaning call), the run records the block against this chunk.
2. **Aliases** (C05, OQ-03): names found in the alias map are renamed to their canonical entity:
   node keys, ``entity_name``, and both edge endpoints (``src_id`` / ``tgt_id``). A relation whose
   ends become the same entity is dropped. Verified in the M1 spike to hold through the graph, the
   vectors and a delete's rebuild.

Alias keys are matched on LightRAG's normalised name (``normalize_entity_name``: whitespace and
quotes trimmed), case-folded, since LightRAG keeps case (``chc`` and ``CHC`` differ there).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from .run import current_run

AliasSource = Callable[[], Mapping[str, str]]


def alias_key(name: str) -> str:
    from lightrag.utils import normalize_entity_name

    return normalize_entity_name(name).casefold()


def compile_aliases(aliases: Mapping[str, str]) -> dict[str, str]:
    """``{alias: canonical}`` → ``{alias key: normalised canonical}``. A canonical name never maps
    to anything else, and chains (``a → b → c``) are refused rather than guessed."""
    from lightrag.utils import normalize_entity_name

    compiled: dict[str, str] = {}
    canonicals = {alias_key(c) for c in aliases.values()}
    for alias, canonical in aliases.items():
        key = alias_key(alias)
        if key in canonicals and alias_key(canonical) != key:
            raise ValueError(f"alias {alias!r} is itself a canonical name; aliases can't chain")
        if key != alias_key(canonical):
            compiled[key] = normalize_entity_name(canonical)
    return compiled


def make_extraction_hook(aliases: AliasSource = dict) -> Callable[..., Any]:
    """``aliases`` returns the current alias map (called per chunk, so a reloaded map applies to
    the next chunk)."""

    def hook(chunk_key: str, chunk_text: str, maybe_nodes: dict, maybe_edges: dict):
        run = current_run()
        if run is not None:  # also when rows came back: a gleaning call may have been the blocked one
            run.claim_chat_block(chunk_key, chunk_text)
        table = compile_aliases(aliases())
        if not table:
            return maybe_nodes, maybe_edges
        return _rename_nodes(maybe_nodes, table), _rename_edges(maybe_edges, table)

    return hook


def _canonical(name: str, table: Mapping[str, str]) -> str:
    return table.get(alias_key(name), name)


def _rename_nodes(nodes: dict, table: Mapping[str, str]) -> dict:
    renamed: dict[str, list] = {}
    for name, records in nodes.items():
        canonical = _canonical(name, table)
        for record in records:
            record["entity_name"] = canonical
        renamed.setdefault(canonical, []).extend(records)
    return renamed


def _rename_edges(edges: dict, table: Mapping[str, str]) -> dict:
    renamed: dict[tuple[str, str], list] = {}
    for (source, target), records in edges.items():
        source, target = _canonical(source, table), _canonical(target, table)
        if source == target:  # the relation joined an alias to its own canonical entity
            continue
        for record in records:
            record["src_id"], record["tgt_id"] = source, target
        renamed.setdefault((source, target), []).extend(records)
    return renamed
