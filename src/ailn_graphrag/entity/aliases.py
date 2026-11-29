"""C05 — a store's aliases: names that mean an entity, mapped to it at ingest (LDR-0057).

The extraction hook (``bridge/hook.py``) renames an alias to its canonical entity in every chunk's
extraction, so a new document doesn't re-create a merged or known duplicate. Keys are LightRAG's
normalised name, case-folded (``alias_key``). Two rules keep the map a function: an alias never
names a canonical entity of another alias (no chains), and a name has one canonical entity.

A glossary seeds the table in one go: CSV rows ``canonical,alias[,type]`` (a header row is
optional), or YAML ``- {canonical: ..., aliases: [...], type: ...}``. A glossary type is applied to
the canonical entity when it already exists in the graph.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from ailn_graphrag.bridge import alias_key
from ailn_graphrag.engine import StoreRegistry

SOURCES = ("glossary", "merge", "manual")


class AliasError(ValueError):
    """An alias the rules refuse (a chain, a name with two canonical entities, an alias of itself)."""


class GlossaryError(ValueError):
    """The glossary file can't be read."""


@dataclass(frozen=True)
class Alias:
    """A name that means an entity: the ``alias``, its ``canonical`` entity, where it came from
    (``source``: ``glossary``, ``merge`` or ``manual``), who added it and when."""

    alias: str
    canonical: str
    source: str
    created_by: str
    created_at: datetime


@dataclass
class GlossaryEntry:
    canonical: str
    aliases: list[str]
    type: str | None = None


@dataclass
class GlossaryPlan:
    """What an import does: aliases added, already there, refused (with why), and types to set."""

    added: list[tuple[str, str]] = field(default_factory=list)
    unchanged: list[tuple[str, str]] = field(default_factory=list)
    refused: list[tuple[str, str, str]] = field(default_factory=list)  # alias, canonical, reason
    types: dict[str, str] = field(default_factory=dict)  # canonical → type, for entities that exist
    applied: bool = False


def parse_glossary(text: str, fmt: str) -> list[GlossaryEntry]:
    """``fmt``: ``csv`` or ``yaml``."""
    if fmt == "csv":
        return _parse_csv(text)
    if fmt in ("yaml", "yml"):
        return _parse_yaml(text)
    raise GlossaryError(f"a glossary is CSV or YAML, not {fmt!r}")


def _parse_csv(text: str) -> list[GlossaryEntry]:
    entries: dict[str, GlossaryEntry] = {}
    for n, row in enumerate(csv.reader(io.StringIO(text)), start=1):
        cells = [c.strip() for c in row]
        if not any(cells):
            continue
        if n == 1 and [c.casefold() for c in cells[:2]] == ["canonical", "alias"]:
            continue  # a header row
        if len(cells) < 2 or not cells[0] or not cells[1]:
            raise GlossaryError(f"line {n}: a row is canonical,alias[,type]")
        entry = entries.setdefault(cells[0], GlossaryEntry(cells[0], []))
        entry.aliases.append(cells[1])
        if len(cells) > 2 and cells[2]:
            entry.type = cells[2]
    return list(entries.values())


def _parse_yaml(text: str) -> list[GlossaryEntry]:
    import yaml

    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise GlossaryError(f"the YAML doesn't parse: {exc}") from None
    if not isinstance(data, list):
        raise GlossaryError("a YAML glossary is a list of {canonical, aliases, type}")
    entries = []
    for n, item in enumerate(data, start=1):
        if not isinstance(item, dict) or not str(item.get("canonical") or "").strip():
            raise GlossaryError(f"entry {n}: it needs a canonical name")
        aliases = item.get("aliases") or []
        if isinstance(aliases, str):
            aliases = [aliases]
        if not isinstance(aliases, list) or not all(isinstance(a, str | int | float) for a in aliases):
            raise GlossaryError(f"entry {n}: aliases is a list of names")
        kind = item.get("type")
        entries.append(
            GlossaryEntry(
                str(item["canonical"]).strip(),
                [str(a).strip() for a in aliases if str(a).strip()],
                str(kind).strip() if kind else None,
            )
        )
    return entries


class Aliases:
    """The alias table of every store; the registry's map follows every change."""

    def __init__(self, registry: StoreRegistry) -> None:
        self.registry = registry
        self.pool = registry.pool

    async def list(self, store: str) -> list[Alias]:
        await self.registry.get(store)
        rows = await self.pool.fetch(
            "SELECT alias, canonical, source, created_by, created_at FROM ailn.alias WHERE store = $1"
            " ORDER BY lower(canonical), lower(alias)",
            store,
        )
        return [Alias(**dict(r)) for r in rows]

    async def add(
        self, store: str, alias: str, canonical: str, *, source: str = "manual", created_by: str = "python"
    ) -> Alias:
        """Add one alias; ``AliasError`` says why one is refused. The check and the insert are one
        transaction under the store's alias lock, so two adds can't make a chain together."""
        alias, canonical = alias.strip(), canonical.strip()
        await self.registry.get(store)
        async with self.pool.acquire() as conn, conn.transaction():
            await _lock(conn, store)
            reason = _refusal(alias, canonical, await _table(conn, store))
            if reason == "unchanged":
                row = await conn.fetchrow(
                    "SELECT alias, canonical, source, created_by, created_at FROM ailn.alias"
                    " WHERE store = $1 AND alias_key = $2",
                    store,
                    alias_key(alias),
                )
                return Alias(**dict(row))
            if reason:
                raise AliasError(reason)
            row = await conn.fetchrow(
                "INSERT INTO ailn.alias (store, alias_key, alias, canonical, source, created_by)"
                " VALUES ($1, $2, $3, $4, $5, $6) RETURNING alias, canonical, source, created_by, created_at",
                store,
                alias_key(alias),
                alias,
                canonical,
                source,
                created_by,
            )
        await self.registry.reload_aliases(store)
        return Alias(**dict(row))

    async def remove(self, store: str, alias: str) -> bool:
        await self.registry.get(store)
        done = await self.pool.execute(
            "DELETE FROM ailn.alias WHERE store = $1 AND alias_key = $2", store, alias_key(alias)
        )
        await self.registry.reload_aliases(store)
        return done.endswith(" 1")

    async def import_glossary(
        self, store: str, text: str, fmt: str, *, apply: bool = False, created_by: str = "python"
    ) -> GlossaryPlan:
        """Plan (and with ``apply``, import in one transaction) a glossary's aliases. A refused row
        doesn't stop the others. Types are set on canonical entities that exist in the graph."""
        entries = parse_glossary(text, fmt)
        await self.registry.get(store)
        opened = await self.registry.open(store)
        graph = opened.rag.chunk_entity_relation_graph
        async with self.pool.acquire() as conn, conn.transaction():
            if apply:
                await _lock(conn, store)  # planned against the table as it is under the lock
            plan = _plan(entries, await _table(conn, store))
            for entry in entries:
                if entry.type and await graph.has_node(entry.canonical):
                    plan.types[entry.canonical] = entry.type
            if not apply:
                return plan
            for alias, canonical in plan.added:
                await conn.execute(
                    "INSERT INTO ailn.alias (store, alias_key, alias, canonical, source, created_by)"
                    " VALUES ($1, $2, $3, $4, 'glossary', $5)",
                    store,
                    alias_key(alias),
                    alias,
                    canonical,
                    created_by,
                )
        if plan.types:
            async with opened.write_lock:  # entity_type is a graph property, never embedded (LDR-0057)
                for canonical, kind in plan.types.items():
                    if await graph.has_node(canonical):  # re-checked under the lock: no bare node back
                        await graph.upsert_node(canonical, {"entity_id": canonical, "entity_type": kind})
        await self.registry.reload_aliases(store)
        plan.applied = True
        return plan


async def _lock(conn: Any, store: str) -> None:
    """The store's alias lock (a transaction-scoped advisory lock; merges take it too)."""
    await conn.execute("SELECT pg_advisory_xact_lock(hashtext('ailn.alias:' || $1))", store)


async def _table(conn: Any, store: str) -> dict[str, tuple[str, str]]:
    """``{alias key: (alias, canonical)}``."""
    rows = await conn.fetch("SELECT alias_key, alias, canonical FROM ailn.alias WHERE store = $1", store)
    return {r["alias_key"]: (r["alias"], r["canonical"]) for r in rows}


def _plan(entries: list[GlossaryEntry], current: dict[str, tuple[str, str]]) -> GlossaryPlan:
    plan = GlossaryPlan()
    for entry in entries:
        for alias in entry.aliases:
            reason = _refusal(alias, entry.canonical, current)
            if reason == "unchanged":
                plan.unchanged.append((alias, entry.canonical))
            elif reason:
                plan.refused.append((alias, entry.canonical, reason))
            else:
                plan.added.append((alias, entry.canonical))
                current[alias_key(alias)] = (alias, entry.canonical)
    return plan


def _refusal(alias: str, canonical: str, table: dict[str, tuple[str, str]]) -> str | None:
    """Why ``alias → canonical`` can't be added to ``table`` (``"unchanged"`` when it is there)."""
    if not alias or not canonical:
        return "both names are needed"
    key, ckey = alias_key(alias), alias_key(canonical)
    if key == ckey:
        return "an alias of itself"
    if key in table:
        if alias_key(table[key][1]) == ckey:
            return "unchanged"
        return f"already an alias of {table[key][1]}"
    if ckey in table:
        return f"{canonical} is itself an alias of {table[ckey][1]}"
    if any(alias_key(c) == key for _, c in table.values()):
        return f"{alias} is the canonical name of other aliases"
    return None


def as_dict(alias: Alias) -> dict[str, Any]:
    return {
        "alias": alias.alias,
        "canonical": alias.canonical,
        "source": alias.source,
        "created_by": alias.created_by,
        "created_at": alias.created_at.isoformat(),
    }
