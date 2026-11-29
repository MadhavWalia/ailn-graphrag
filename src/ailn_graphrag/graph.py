"""C03 — the knowledge graph of a store: labels, subgraphs, entity and relation detail, and edits.

Reads go straight to LightRAG's graph storage. Edits use LightRAG's own flows (``utils_graph``:
they keep the graph, the entity and relation vectors and the chunk tracking in step) under the
store's write lock: LightRAG's admin-write gate is a no-op on Postgres (LD-27), so without the lock an
edit could interleave with an ingest of the same store. Entity sources resolve to catalog
documents through their file names (LDR-0032).
"""

from __future__ import annotations

import json
import uuid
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
    """An entity in a subgraph: its id (the name), labels, and properties (type, description, …)."""

    id: str
    labels: list[str]
    properties: dict[str, Any]


@dataclass
class Edge:
    """A relation in a subgraph: its two ends and properties (keywords, description, weight).
    Relations have no direction: ``source`` and ``target`` are only the ends in a fixed order."""

    id: str
    source: str
    target: str
    type: str | None
    properties: dict[str, Any]


@dataclass
class Subgraph:
    """Entities and relations around a start; ``truncated`` when it was cut at the node limit."""

    nodes: list[Node]
    edges: list[Edge]
    truncated: bool


@dataclass
class GraphSummary:
    """A store's graph at a glance: entity and relation counts, and entity types with their counts,
    most frequent first (the order colours follow when a store has no legend)."""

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
    """An entity: its ``entity_type``, ``description``, the ``chunk_ids`` it came from, the
    ``documents`` behind it (catalog titles and URLs), its ``degree`` (relation count), its
    ``neighbours``, and LightRAG's raw ``properties``."""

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
    """A relation between two entities: keywords, description, weight, and the documents behind it."""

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

    async def briefs(self, store: str, names: list[str]) -> list[dict[str, Any]]:
        """Each named entity's type and relation count, in the order given (missing ones left out):
        enough to tell look-alikes apart in a list. One SQL read on LightRAG's graph tables."""
        if not names:
            return []
        g = await self._graph(store)
        rows = await self.pool.fetch(
            "SELECT n.id, NULLIF(NULLIF(n.properties->>'entity_type', ''), 'UNKNOWN') AS type, COALESCE(d.degree, 0) AS degree"
            " FROM lightrag_graph_nodes n LEFT JOIN (SELECT id, count(*) AS degree FROM ("
            "   SELECT src_id AS id FROM lightrag_graph_edges WHERE workspace = $1 AND namespace = $2 AND src_id = ANY($3)"
            "   UNION ALL SELECT tgt_id FROM lightrag_graph_edges WHERE workspace = $1 AND namespace = $2"
            "   AND tgt_id = ANY($3)) e GROUP BY id) d ON d.id = n.id"
            " WHERE n.workspace = $1 AND n.namespace = $2 AND n.id = ANY($3)",
            g.workspace,
            g.namespace,
            list(names),
        )
        found = {r["id"]: {"name": r["id"], "type": r["type"], "degree": int(r["degree"])} for r in rows}
        return [found[n] for n in dict.fromkeys(names) if n in found]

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
        self,
        store: str,
        name: str,
        data: dict[str, Any],
        *,
        allow_rename: bool = True,
        allow_merge: bool = False,
        merged_by: str = "python",
    ) -> dict[str, Any]:
        """Change fields; ``{"entity_name": new}`` renames (``allow_merge`` merges into an existing one,
        through the logged merge, so it can be undone; the target keeps its own fields)."""
        new = (data.get("entity_name") or "").strip()
        if allow_merge and new and new != name and await self.entity_exists(store, new):
            return await self.merge_entities(store, [name], new, merged_by=merged_by)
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
        self,
        store: str,
        sources: list[str],
        target: str,
        target_data: dict[str, Any] | None = None,
        *,
        merged_by: str = "python",
        job_id: str | None = None,
    ) -> dict[str, Any]:
        """Merge ``sources`` into ``target`` (created if missing): relations move, descriptions and
        sources combine, the sources are deleted. The merge is logged with its before-state (so it
        can be undone), and each source becomes an alias of the target, so a later ingest maps it
        there too (C05, LDR-0057). The result carries the log's ``merge_id``."""
        sources = [s for s in dict.fromkeys(sources) if s != target]
        if not sources:
            raise ValueError("merge needs at least one source entity other than the target")
        opened = await self.registry.open(store)
        graph = opened.rag.chunk_entity_relation_graph
        async with opened.write_lock:
            before = await _before_state(graph, sources, target)
            try:
                result = await opened.rag.amerge_entities(sources, target, None, target_data)
            except ValueError as exc:
                raise GraphEditError(str(exc)) from None
            merge_id = uuid.uuid4().hex
            await self.pool.execute(
                "INSERT INTO ailn.merge_log (merge_id, store, job_id, sources, target, target_existed, before_state,"
                " merged_by) VALUES ($1, $2, $3, $4, $5, $6, $7::jsonb, $8)",
                merge_id,
                store,
                job_id,
                sources,
                target,
                before["target"] is not None,
                json.dumps(before),
                merged_by,
            )
        await self._alias_sources(store, sources, target, merged_by, merge_id)
        return {**(result or {}), "merge_id": merge_id}

    async def merge_count(self, store: str) -> int:
        return int(await self.pool.fetchval("SELECT count(*) FROM ailn.merge_log WHERE store = $1", store))

    async def merges(self, store: str, limit: int = 50, offset: int = 0) -> list[MergeRecord]:
        """The store's merges, newest first."""
        await self.registry.get(store)
        rows = await self.pool.fetch(
            "SELECT merge_id, job_id, sources, target, target_existed, merged_by, merged_at, undone_at"
            " FROM ailn.merge_log WHERE store = $1 ORDER BY merged_at DESC LIMIT $2 OFFSET $3",
            store,
            limit,
            offset,
        )
        undoable = await self._undo_blockers(store, rows)
        return [MergeRecord(**dict(r), blocked_by=undoable.get(r["merge_id"])) for r in rows]

    async def undo_merge(self, store: str, merge_id: str, *, undone_by: str = "python") -> MergeRecord:
        """Undo a merge, best-effort: recreate its sources with their relations, take off the target
        the relations the merge moved there, restore the target's fields (or delete a target the
        merge created), and drop the merge's aliases. Refused when a later merge touched any of the
        same entities, or when the target is gone (``MergeUndoError``)."""
        row = await self.pool.fetchrow(
            "SELECT * FROM ailn.merge_log WHERE store = $1 AND merge_id = $2", store, merge_id
        )
        if row is None:
            raise LookupError(f"no merge {merge_id!r} in store {store!r}")
        if row["undone_at"] is not None:
            raise MergeUndoError("this merge was already undone")
        blockers = await self._undo_blockers(store, [row])
        if merge_id in blockers:
            raise MergeUndoError(blockers[merge_id])
        before = row["before_state"] if isinstance(row["before_state"], dict) else json.loads(row["before_state"])
        target = row["target"]
        opened = await self.registry.open(store)
        rag, graph = opened.rag, opened.rag.chunk_entity_relation_graph
        async with opened.write_lock:
            if not await graph.has_node(target):
                raise MergeUndoError(f"{target} isn't in the store any more, so its merge can't be undone")
            names = set(before["sources"])
            for name in names:  # every check before any write: an undo never stops half-way
                if await graph.has_node(name):
                    raise MergeUndoError(f"{name} exists again, so its merge can't be undone")
            for name, state in before["sources"].items():
                await rag.acreate_entity(name, _fields(state["properties"], ENTITY_FIELDS))
            # Relations on the target the merge brought: their other end was a source's neighbour
            # and wasn't the target's before.
            brought = {
                other
                for state in before["sources"].values()
                for e in state["edges"]
                for other in (e["source"], e["target"])
                if other not in names and other != target
            }
            kept = set(before["target"]["neighbours"]) if before["target"] else set()
            for other in sorted(brought - kept):
                if await graph.has_edge(target, other):
                    await rag.adelete_by_relation(target, other)
            done: set[tuple[str, str]] = set()
            for state in before["sources"].values():
                for e in state["edges"]:
                    pair = tuple(sorted((e["source"], e["target"])))
                    if pair in done:
                        continue
                    done.add(pair)  # type: ignore[arg-type]
                    ends = await graph.has_node(e["source"]) and await graph.has_node(e["target"])
                    if ends and not await graph.has_edge(e["source"], e["target"]):
                        await rag.acreate_relation(e["source"], e["target"], _relation_fields(e["properties"]))
            if before["target"] is None:
                await rag.adelete_by_entity(target)
            else:
                await rag.aedit_entity(
                    target, _fields(before["target"]["properties"], ENTITY_FIELDS), allow_rename=False
                )
        await self._restore_aliases(store, before)
        row = await self.pool.fetchrow(
            "UPDATE ailn.merge_log SET undone_at = now() WHERE merge_id = $1"
            " RETURNING merge_id, job_id, sources, target, target_existed, merged_by, merged_at, undone_at",
            merge_id,
        )
        return MergeRecord(**dict(row))

    async def _alias_sources(self, store: str, sources: list[str], target: str, by: str, merge_id: str) -> None:
        """Each source becomes an alias of the target; aliases that meant a source now mean the
        target (no chains, matched on the alias key as the extraction hook does). In one transaction
        under the store's alias lock; the rows it changes are kept in the log, so undo restores them."""
        from ailn_graphrag.bridge import alias_key

        skeys = {alias_key(s) for s in sources}
        tkey = alias_key(target)
        async with self.pool.acquire() as conn, conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock(hashtext('ailn.alias:' || $1))", store)
            rows = await conn.fetch(
                "SELECT alias_key, alias, canonical, source, created_by FROM ailn.alias WHERE store = $1", store
            )
            touched = [dict(r) for r in rows if r["alias_key"] in skeys | {tkey} or alias_key(r["canonical"]) in skeys]
            for r in touched:
                if alias_key(r["canonical"]) in skeys and r["alias_key"] != tkey:
                    await conn.execute(
                        "UPDATE ailn.alias SET canonical = $3 WHERE store = $1 AND alias_key = $2",
                        store,
                        r["alias_key"],
                        target,
                    )
            await conn.execute("DELETE FROM ailn.alias WHERE store = $1 AND alias_key = $2", store, tkey)
            for source in sources:
                if alias_key(source) == tkey:
                    continue
                await conn.execute(
                    "INSERT INTO ailn.alias (store, alias_key, alias, canonical, source, created_by)"
                    " VALUES ($1, $2, $3, $4, 'merge', $5)"
                    " ON CONFLICT (store, alias_key) DO UPDATE SET canonical = EXCLUDED.canonical,"
                    " alias = EXCLUDED.alias, source = 'merge', created_by = EXCLUDED.created_by",
                    store,
                    alias_key(source),
                    source,
                    target,
                    by,
                )
            await conn.execute(
                "UPDATE ailn.merge_log SET before_state = before_state || jsonb_build_object('aliases', $2::jsonb)"
                " WHERE merge_id = $1",
                merge_id,
                json.dumps({"keys": sorted(skeys | {tkey} | {r["alias_key"] for r in touched}), "rows": touched}),
            )
        await self.registry.reload_aliases(store)

    async def _restore_aliases(self, store: str, before: dict[str, Any]) -> None:
        """Put the alias rows a merge changed back as they were (undo)."""
        saved = before.get("aliases")
        if not saved:
            return
        async with self.pool.acquire() as conn, conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock(hashtext('ailn.alias:' || $1))", store)
            await conn.execute(
                "DELETE FROM ailn.alias WHERE store = $1 AND alias_key = ANY($2::text[])", store, saved["keys"]
            )
            for r in saved["rows"]:
                await conn.execute(
                    "INSERT INTO ailn.alias (store, alias_key, alias, canonical, source, created_by)"
                    " VALUES ($1, $2, $3, $4, $5, $6) ON CONFLICT (store, alias_key) DO UPDATE SET"
                    " alias = EXCLUDED.alias, canonical = EXCLUDED.canonical, source = EXCLUDED.source",
                    store,
                    r["alias_key"],
                    r["alias"],
                    r["canonical"],
                    r["source"],
                    r["created_by"],
                )
        await self.registry.reload_aliases(store)

    async def _undo_blockers(self, store: str, rows: list[Any]) -> dict[str, str]:
        """``{merge_id: why it can't be undone}`` for merges a later, standing merge touched."""
        later = await self.pool.fetch(
            "SELECT merge_id, sources, target, merged_at FROM ailn.merge_log"
            " WHERE store = $1 AND undone_at IS NULL ORDER BY merged_at",
            store,
        )
        out: dict[str, str] = {}
        for row in rows:
            if row["undone_at"] is not None:
                continue
            mine = {*row["sources"], row["target"]}
            for other in later:
                if other["merged_at"] > row["merged_at"] and mine & {*other["sources"], other["target"]}:
                    out[row["merge_id"]] = (
                        f"a later merge into {other['target']} touched the same entities; undo that one first"
                    )
                    break
        return out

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


ENTITY_FIELDS = ("entity_type", "description", "source_id", "file_path")
RELATION_FIELDS = ("description", "keywords", "source_id", "file_path", "weight")


class MergeUndoError(ValueError):
    """The merge can't be undone (a later merge touched it, or an entity changed since)."""


@dataclass
class MergeRecord:
    """One logged merge: the ``sources`` merged ``into`` the ``target``, whether the target existed
    before, who merged and when, the duplicate search it came from (``job_id``), when it was undone,
    and ``blocked_by``: why it can't be undone now, when it can't."""

    merge_id: str
    job_id: str | None
    sources: list[str]
    target: str
    target_existed: bool
    merged_by: str
    merged_at: Any
    undone_at: Any
    blocked_by: str | None = None


async def _before_state(graph: Any, sources: list[str], target: str) -> dict[str, Any]:
    """What undo needs: each source's properties and relations, and the target's properties and
    neighbours (``None`` when the merge creates it)."""
    state: dict[str, Any] = {"sources": {}, "target": None}
    for name in sources:
        node = await graph.get_node(name)
        if node is None:
            raise EntityNotFoundError(f"no entity {name!r} to merge")
        edges = []
        for s, t in await graph.get_node_edges(name) or []:
            props = await graph.get_edge(s, t) or {}
            edges.append({"source": s, "target": t, "properties": _plain(props)})
        state["sources"][name] = {"properties": _plain(node), "edges": edges}
    node = await graph.get_node(target)
    if node is not None:
        neighbours = sorted({t if s == target else s for s, t in await graph.get_node_edges(target) or []})
        state["target"] = {"properties": _plain(node), "neighbours": neighbours}
    return state


def _plain(props: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in dict(props).items() if isinstance(v, str | int | float | bool) or v is None}


def _fields(props: dict[str, Any], keys: tuple[str, ...]) -> dict[str, Any]:
    out = {k: props[k] for k in keys if props.get(k) not in (None, "")}
    out.setdefault("description", "Restored by undoing a merge.")
    return out


def _relation_fields(props: dict[str, Any]) -> dict[str, Any]:
    out = _fields(props, RELATION_FIELDS)
    if "weight" in out:
        try:
            out["weight"] = float(out["weight"])
        except (TypeError, ValueError):
            out.pop("weight")
    return out


def _split(value: str | None) -> list[str]:
    return [v for v in (value or "").split(SEP) if v and v != "unknown_source"]
