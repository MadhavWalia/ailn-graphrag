"""C05 — a store's legend: the entity types extraction is told to use, with their colours (LDR-0057).

A legend writes LightRAG's ``addon_params["entity_types_guidance"]`` in LightRAG's own format, at
open and on save. ``addon_params`` notices the change and LightRAG rebuilds its prompt profile, so
the next chunk extracted uses the new types. Changing the legend changes new extractions only;
**type mapping** retypes existing entities (``entity_type`` is a graph property, never embedded:
nothing is re-embedded).

LightRAG stores types normalised (spaces removed, lower-cased: ``operate.py:751``, LD-30), so a
legend's ``Natural Object`` matches the graph's ``naturalobject``. Colour slots are 1–16, each used
once: 1–8 the main palette (LDR-0055, filled dots), 9–16 the second palette (LDR-0058, hollow
rings). A type without a slot is "Other".
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from ailn_graphrag.engine import StoreRegistry

SLOTS = 16  # 1–8 the main palette, 9–16 the second (rings)
NAME_MAX = 60
DESCRIPTION_MAX = 300
TYPES_MAX = 40
OTHER = "Other"


class LegendError(ValueError):
    """A legend the rules refuse (a repeated name or colour, an empty name, too many types)."""


@dataclass
class LegendType:
    """One legend type: its ``name``, the ``description`` extraction is given, its colour
    ``slot`` (1–16, or none), and its ``position`` in the legend."""

    name: str
    description: str = ""
    slot: int | None = None
    position: int = 0

    @property
    def key(self) -> str:
        return type_key(self.name)


def type_key(name: str) -> str:
    """LightRAG's form of a type (``operate.py:751``): spaces removed, lower-cased."""
    return (name or "").replace(" ", "").lower()


def default_types() -> list[LegendType]:
    """LightRAG 1.5.8's own types (its default guidance), each with a colour while they last."""
    from lightrag.prompt import PROMPTS

    rows = re.findall(r"^- ([^:\n]+):\s*(.+)$", PROMPTS["default_entity_types_guidance"], re.MULTILINE)
    return [
        LegendType(name.strip(), text.strip(), i + 1 if i < SLOTS else None, i) for i, (name, text) in enumerate(rows)
    ]


def guidance(types: list[LegendType]) -> str:
    """The legend as LightRAG's ``entity_types_guidance``."""
    lines = [f"- {t.name}: {t.description}" if t.description else f"- {t.name}" for t in types]
    return f"Classify each entity using one of the following types. If no type fits, use `{OTHER}`.\n\n" + "\n".join(
        lines
    )


def check(types: list[LegendType]) -> list[LegendType]:
    """The legend, cleaned and checked; ``LegendError`` says what's wrong."""
    if len(types) > TYPES_MAX:
        raise LegendError(f"a legend has at most {TYPES_MAX} types")
    seen: dict[str, str] = {}
    slots: dict[int, str] = {}
    out = []
    for i, t in enumerate(types):
        name = " ".join((t.name or "").split())
        if not name:
            raise LegendError(f"type {i + 1} needs a name")
        if len(name) > NAME_MAX or not re.fullmatch(r"[\w][\w '\-/&]*", name):
            raise LegendError(f"{name!r}: a type name is letters, digits, spaces and - ' / &, at most {NAME_MAX}")
        if type_key(name) == type_key(OTHER):
            raise LegendError(f"{OTHER} is always there; leave it out")
        if type_key(name) in seen:
            raise LegendError(f"{name} and {seen[type_key(name)]} are the same type to LightRAG")
        seen[type_key(name)] = name
        if t.slot is not None:
            if not 1 <= int(t.slot) <= SLOTS:
                raise LegendError(f"{name}: colours are 1 to {SLOTS}")
            if int(t.slot) in slots:
                raise LegendError(f"{name} and {slots[int(t.slot)]} have the same colour")
            slots[int(t.slot)] = name
        description = " ".join((t.description or "").split())[:DESCRIPTION_MAX]
        out.append(LegendType(name, description, int(t.slot) if t.slot is not None else None, i))
    return out


class Legend:
    def __init__(self, registry: StoreRegistry) -> None:
        self.registry = registry
        self.pool = registry.pool

    async def get(self, store: str) -> list[LegendType]:
        """The store's legend, in order; empty when it has none (LightRAG's default guidance applies)."""
        await self.registry.get(store)
        rows = await self.pool.fetch(
            "SELECT name, description, slot, position FROM ailn.legend_type WHERE store = $1 ORDER BY position", store
        )
        return [LegendType(**dict(r)) for r in rows]

    async def set(self, store: str, types: list[LegendType]) -> list[LegendType]:
        """Replace the legend (an empty list removes it: LightRAG's default types apply again), and
        tell the open store's LightRAG from the next chunk."""
        await self.registry.get(store)
        types = check(types)
        async with self.pool.acquire() as conn, conn.transaction():
            await conn.execute("DELETE FROM ailn.legend_type WHERE store = $1", store)
            await conn.executemany(
                "INSERT INTO ailn.legend_type (store, name, description, slot, position) VALUES ($1, $2, $3, $4, $5)",
                [(store, t.name, t.description, t.slot, t.position) for t in types],
            )
        await self.registry.apply_legend(store)
        return types

    async def types_in_graph(self, store: str) -> list[dict[str, Any]]:
        """Every type the graph holds, with its count and whether the legend has it: what a type
        mapping works from."""
        legend = {t.key: t for t in await self.get(store)}
        g = (await self.registry.open(store)).rag.chunk_entity_relation_graph
        rows = await self.pool.fetch(
            "SELECT COALESCE(properties->>'entity_type', '') AS type, count(*) AS n FROM lightrag_graph_nodes"
            " WHERE workspace = $1 AND namespace = $2 GROUP BY 1 ORDER BY 2 DESC, 1",
            g.workspace,
            g.namespace,
        )
        return [
            {
                "type": r["type"],
                "count": int(r["n"]),
                "in_legend": type_key(r["type"]) in legend,
                "legend_name": legend[type_key(r["type"])].name if type_key(r["type"]) in legend else None,
            }
            for r in rows
        ]

    async def map_types(self, store: str, mapping: dict[str, str], *, apply: bool = False) -> dict[str, int]:
        """Retype existing entities: ``{old type: legend type}``. Returns how many each moves; with
        ``apply``, moves them (under the write lock; graph storage only, nothing re-embedded)."""
        legend = {t.key: t for t in await self.get(store)}
        if not legend:
            raise LegendError("set a legend first: types map onto legend types")
        targets = {}
        for old, new in mapping.items():
            if type_key(new) not in legend and type_key(new) != type_key(OTHER):
                raise LegendError(f"{new} isn't a legend type")
            if type_key(old) != type_key(new):
                targets[old] = type_key(new)
        opened = await self.registry.open(store)
        g = opened.rag.chunk_entity_relation_graph
        counts: dict[str, int] = {}
        select = (
            "SELECT id FROM lightrag_graph_nodes WHERE workspace = $1 AND namespace = $2"
            " AND COALESCE(properties->>'entity_type', '') = $3"
        )
        if not apply:
            for old in targets:
                counts[old] = len(await self.pool.fetch(select, g.workspace, g.namespace, old))
            return counts
        async with opened.write_lock:  # ids read under the lock: a merged or deleted entity isn't brought back
            for old, new in targets.items():
                ids = [r["id"] for r in await self.pool.fetch(select, g.workspace, g.namespace, old)]
                counts[old] = len(ids)
                for start in range(0, len(ids), 500):
                    await g.upsert_nodes_batch(
                        [(i, {"entity_id": i, "entity_type": new}) for i in ids[start : start + 500]]
                    )
        return counts

    async def slots(self, store: str) -> dict[str, int] | None:
        """``{type key: colour slot}`` from the legend, or None when the store has no legend."""
        types = await self.get(store)
        if not types:
            return None
        return {t.key: t.slot for t in types if t.slot}
