"""C03 — the knowledge graph of a store: labels, subgraphs, entity and relation detail, and edits.

Reads go straight to LightRAG's graph storage. Edits use LightRAG's own flows (``utils_graph``:
they keep the graph, the entity and relation vectors and the chunk tracking in step) under the
store's write lock: LightRAG's admin-write gate is a no-op on Postgres (LD-27), so without the lock an
edit could interleave with an ingest of the same store. Entity sources resolve to catalog
documents through their file names (LDR-0032).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from ailn_graphrag.engine import StoreRegistry, lightrag_api

SEP = "<SEP>"  # LightRAG's GRAPH_FIELD_SEP


class EntityNotFoundError(LookupError):
    pass


class RelationNotFoundError(LookupError):
    pass


class GraphEditError(ValueError):
    """LightRAG refused the edit (a name that exists, a field it doesn't allow, ...)."""


@dataclass
class Node:
    id: str
    labels: list[str]
    properties: dict[str, Any]


@dataclass
class Edge:
    id: str
    source: str
    target: str
    type: str | None
    properties: dict[str, Any]


@dataclass
class Subgraph:
    nodes: list[Node]
    edges: list[Edge]
    truncated: bool


@dataclass
class GraphSummary:
    """A store's graph at a glance: entity and relation counts, and entity types with their counts,
    most frequent first (the order the console colours them in)."""

    entities: int
    relations: int
    types: list[tuple[str, int]]
    chunks: int = 0


@dataclass
class SourceDocument:
    doc_id: str
    name: str
    title: str | None = None
    url: str | None = None


@dataclass
class EntityDetail:
    name: str
    entity_type: str | None
    description: str | None
    chunk_ids: list[str]
    documents: list[SourceDocument]
    degree: int
    neighbours: list[str]
    properties: dict[str, Any] = field(default_factory=dict)


@dataclass
class RelationDetail:
    source: str
    target: str
    description: str | None
    keywords: str | None
    weight: float | None
    chunk_ids: list[str]
    documents: list[SourceDocument]
    properties: dict[str, Any] = field(default_factory=dict)


class Graph:
    def __init__(self, registry: StoreRegistry) -> None:
        self.registry = registry
        self.pool = registry.pool

    # --- reads ------------------------------------------------------------------------------------

    async def search_labels(self, store: str, query: str, limit: int = 50) -> list[str]:
        return await (await self._graph(store)).search_labels(query, limit)

    async def popular_labels(self, store: str, limit: int = 50) -> list[str]:
        return await (await self._graph(store)).get_popular_labels(limit)

    async def all_labels(self, store: str) -> list[str]:
        return await (await self._graph(store)).get_all_labels()

    async def subgraph(self, store: str, label: str, *, depth: int = 3, max_nodes: int = 1000) -> Subgraph:
        """The connected subgraph around ``label`` (``*`` = the whole graph), capped at ``max_nodes``
        and at LightRAG's ``max_graph_nodes``."""
        if depth < 1 or max_nodes < 1:
            raise ValueError("depth and max_nodes are at least 1")
        opened = await self.registry.open(store)
        kg = await opened.rag.get_knowledge_graph(label, max_depth=depth, max_nodes=max_nodes)
        return Subgraph(
            [Node(n.id, list(n.labels), dict(n.properties)) for n in kg.nodes],
            [Edge(e.id, e.source, e.target, e.type, dict(e.properties)) for e in kg.edges],
            bool(kg.is_truncated),
        )

    async def summary(self, store: str) -> GraphSummary:
        """Counts and entity types from LightRAG's graph tables (PGTableGraphStorage), by SQL: no
        graph walk, so it stays cheap on large stores."""
        g = await self._graph(store)
        ws, ns = g.workspace, g.namespace
        entities = await self.pool.fetchval(
            "SELECT count(*) FROM lightrag_graph_nodes WHERE workspace = $1 AND namespace = $2", ws, ns
        )
        relations = await self.pool.fetchval(
            "SELECT count(*) FROM lightrag_graph_edges WHERE workspace = $1 AND namespace = $2", ws, ns
        )
        rows = await self.pool.fetch(
            "SELECT COALESCE(NULLIF(properties->>'entity_type', ''), 'UNKNOWN') AS type, count(*) AS n"
            " FROM lightrag_graph_nodes WHERE workspace = $1 AND namespace = $2"
            " GROUP BY 1 ORDER BY n DESC, 1 ASC",
            ws,
            ns,
        )
        chunks = await self.pool.fetchval(
            "SELECT COALESCE(SUM(chunks_count), 0) FROM lightrag_doc_status WHERE workspace = $1", ws
        )
        return GraphSummary(
            int(entities or 0), int(relations or 0), [(r["type"], int(r["n"])) for r in rows], int(chunks or 0)
        )

    async def entity_chunks(self, store: str, name: str, limit: int = 20) -> list[dict[str, Any]]:
        """The text chunks an entity was extracted from (its ``source_id`` chunk ids), with the
        catalog document each came from: why the entity is in the store."""
        entity = await self.entity(store, name)
        ids = entity.chunk_ids[:limit]
        opened = await self.registry.open(store)
        rows = await opened.rag.text_chunks.get_by_ids(ids) if ids else []
        docs = {
            d.name: d
            for d in await self._documents(store, "<SEP>".join(str(r.get("file_path") or "") for r in rows if r))
        }
        out = []
        for cid, row in zip(ids, rows, strict=False):
            if not row:
                continue
            doc = docs.get(str(row.get("file_path") or ""))
            out.append({"id": cid, "content": row.get("content", ""), "document": doc})
        return out

    async def top_entities(self, store: str, limit: int = 7) -> list[tuple[str, int]]:
        """The most connected entities with their relation counts (LightRAG's popular-labels
        ranking: degree, then name), by SQL on its graph tables."""
        g = await self._graph(store)
        rows = await self.pool.fetch(
            "SELECT n.id, COALESCE(d.degree, 0) AS degree FROM lightrag_graph_nodes n"
            " LEFT JOIN (SELECT id, count(*) AS degree FROM ("
            "   SELECT src_id AS id FROM lightrag_graph_edges WHERE workspace = $1 AND namespace = $2"
            "   UNION ALL SELECT tgt_id FROM lightrag_graph_edges WHERE workspace = $1 AND namespace = $2"
            " ) e GROUP BY id) d ON d.id = n.id"
            ' WHERE n.workspace = $1 AND n.namespace = $2 ORDER BY degree DESC, n.id COLLATE "C" LIMIT $3',
            g.workspace,
            g.namespace,
            limit,
        )
        return [(r["id"], int(r["degree"])) for r in rows]

    async def relations_of(self, store: str, name: str, limit: int = 200) -> list[dict[str, Any]]:
        """An entity's relations, strongest first: the other end, keywords, description and weight
        (SQL on LightRAG's edge table; one read for the panel). Relations have no direction:
        LightRAG stores each with its ends in code-point order (LD-37), so ``source`` and ``target``
        are only that order."""
        g = await self._graph(store)
        rows = await self.pool.fetch(
            "SELECT src_id, tgt_id, properties FROM lightrag_graph_edges"
            " WHERE workspace = $1 AND namespace = $2 AND (src_id = $3 OR tgt_id = $3)"
            " ORDER BY COALESCE((properties->>'weight')::float, 0) DESC, src_id, tgt_id LIMIT $4",
            g.workspace,
            g.namespace,
            name,
            limit,
        )
        out = []
        for r in rows:
            props = r["properties"] if isinstance(r["properties"], dict) else json.loads(r["properties"] or "{}")
            out.append(
                {
                    "other": r["tgt_id"] if r["src_id"] == name else r["src_id"],
                    "source": r["src_id"],
                    "target": r["tgt_id"],
                    "keywords": (props.get("keywords") or "").strip(),
                    "description": (props.get("description") or "").split("<SEP>")[0].strip(),
                    "weight": props.get("weight"),
                }
            )
        return out

    async def entity_exists(self, store: str, name: str) -> bool:
        return await (await self._graph(store)).has_node(name)

    async def entity(self, store: str, name: str) -> EntityDetail:
        graph = await self._graph(store)
        node = await graph.get_node(name)
        if node is None:
            raise EntityNotFoundError(f"no entity {name!r} in store {store!r}")
        edges = await graph.get_node_edges(name) or []
        neighbours = sorted({t if s == name else s for s, t in edges})
        return EntityDetail(
            name=name,
            entity_type=node.get("entity_type"),
            description=node.get("description"),
            chunk_ids=_split(node.get("source_id")),
            documents=await self._documents(store, node.get("file_path")),
            degree=await graph.node_degree(name),
            neighbours=neighbours,
            properties=dict(node),
        )

    async def relation(self, store: str, source: str, target: str) -> RelationDetail:
        edge = await (await self._graph(store)).get_edge(source, target)
        if edge is None:
            raise RelationNotFoundError(f"no relation between {source!r} and {target!r} in store {store!r}")
        weight = edge.get("weight")
        return RelationDetail(
            source=source,
            target=target,
            description=edge.get("description"),
            keywords=edge.get("keywords"),
            weight=float(weight) if weight is not None else None,
            chunk_ids=_split(edge.get("source_id")),
            documents=await self._documents(store, edge.get("file_path")),
            properties=dict(edge),
        )

    # --- edits (under the store's write lock, LD-27) ----------------------------------------------

    async def create_entity(self, store: str, name: str, data: dict[str, Any]) -> dict[str, Any]:
        return await self._edit(store, "acreate_entity", name, data)

    async def edit_entity(
        self, store: str, name: str, data: dict[str, Any], *, allow_rename: bool = True, allow_merge: bool = False
    ) -> dict[str, Any]:
        """Change fields; ``{"entity_name": new}`` renames (``allow_merge`` merges into an existing one)."""
        return await self._edit(store, "aedit_entity", name, data, allow_rename, allow_merge)

    async def delete_entity(self, store: str, name: str) -> str:
        return await self._delete(store, "adelete_by_entity", name)

    async def create_relation(self, store: str, source: str, target: str, data: dict[str, Any]) -> dict[str, Any]:
        return await self._edit(store, "acreate_relation", source, target, data)

    async def edit_relation(self, store: str, source: str, target: str, data: dict[str, Any]) -> dict[str, Any]:
        return await self._edit(store, "aedit_relation", source, target, data)

    async def delete_relation(self, store: str, source: str, target: str) -> str:
        return await self._delete(store, "adelete_by_relation", source, target)

    async def merge_entities(
        self, store: str, sources: list[str], target: str, target_data: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Merge ``sources`` into ``target`` (created if missing): relations move, descriptions and
        sources combine, the sources are deleted."""
        if not sources:
            raise ValueError("merge needs at least one source entity")
        return await self._edit(store, "amerge_entities", sources, target, None, target_data)

    # --- helpers ----------------------------------------------------------------------------------

    async def _graph(self, store: str) -> Any:
        return (await self.registry.open(store)).rag.chunk_entity_relation_graph

    async def _edit(self, store: str, method: str, *args: Any) -> dict[str, Any]:
        opened = await self.registry.open(store)
        async with opened.write_lock:
            try:
                return await getattr(opened.rag, method)(*args)
            except ValueError as exc:
                raise GraphEditError(str(exc)) from None

    async def _delete(self, store: str, method: str, *args: Any) -> str:
        opened = await self.registry.open(store)
        async with opened.write_lock:
            result = await getattr(opened.rag, method)(*args)
        status = str(getattr(result, "status", "fail"))
        if status == "not_found":
            raise (EntityNotFoundError if len(args) == 1 else RelationNotFoundError)(
                f"nothing to delete: {' and '.join(args)!s} in store {store!r}"
            )
        if status != "success":
            raise GraphEditError(f"LightRAG could not delete it ({status})")
        return status

    async def _documents(self, store: str, file_paths: str | None) -> list[SourceDocument]:
        """Catalog documents behind a node's or edge's ``file_path`` (LightRAG names, ``<SEP>``-joined)."""
        names = list(dict.fromkeys(_split(file_paths)))
        if not names:
            return []
        ids = {lightrag_api.doc_id_for(n): n for n in names}
        rows = await self.pool.fetch(
            "SELECT doc_id, title, url FROM ailn.document WHERE store = $1 AND doc_id = ANY($2::text[])",
            store,
            list(ids),
        )
        catalog = {r["doc_id"]: r for r in rows}
        return [
            SourceDocument(doc_id, name, catalog[doc_id]["title"], catalog[doc_id]["url"])
            if doc_id in catalog
            else SourceDocument(doc_id, name)
            for doc_id, name in ids.items()
        ]


def _split(value: str | None) -> list[str]:
    return [v for v in (value or "").split(SEP) if v and v != "unknown_source"]
