# The knowledge graph

LightRAG extracts **entities** (people, products, processes, …) and the **relations** between them
from every chunk, and merges them across documents. Each entity has a name, a type, a description
and the chunks it came from; each relation joins two entities, with keywords, a description and a
weight.

```mermaid
flowchart LR
    chunks["Chunks"] --> extract["Extraction<br/>(model calls)"]
    extract --> entities["Entities<br/>name, type, description"]
    extract --> relations["Relations<br/>keywords, description, weight"]
    entities --> kg[("The store's graph")]
    relations --> kg
```

## Read it

```python
graph = store.graph

await graph.summary()  # entity and relation counts, types by frequency
await graph.search_labels("charge")  # entity names matching a text (fuzzy)
await graph.popular_labels(20)  # the most connected entity names
await graph.top_entities(7)  # [(name, relation count), ...]
await graph.all_labels()  # every entity name

sub = await graph.subgraph("Chargeback", depth=2, max_nodes=300)  # "*" for the whole graph
sub.nodes, sub.edges, sub.truncated

chc = await graph.entity("CHC")  # type, description, degree, neighbours, source documents
await graph.entity_exists("CHC")
await graph.relations_of("CHC")  # its relations, strongest first
await graph.entity_chunks("CHC")  # the chunks it was extracted from, with their documents
await graph.relation("CHC", "Chargeback")
```

- `entity(...)` lists the documents behind an entity by their catalog **titles and URLs**.
- A `subgraph` is capped at `max_nodes` (and at LightRAG's own limit); `truncated` says when it
  was cut.
- **Relations have no direction.** LightRAG stores one relation per pair of entities, so
  `relation("A", "B")` and `relation("B", "A")` are the same relation, and its `source` and
  `target` are only the two ends in a fixed order.

## Edit it

```python
await graph.create_entity("Fee Review", {"entity_type": "process", "description": "A review of a disputed fee."})
await graph.edit_entity("CHC", {"description": "The Customer Help Center."})
await graph.edit_entity("CHC", {"entity_type": "organization"})
await graph.edit_entity("CHC", {"entity_name": "Customer Help Center"})  # rename
await graph.delete_entity("Obsolete Term")  # and its relations

await graph.create_relation(
    "Fee Review", "Chargeback", {"description": "can end in", "keywords": "outcome", "weight": 1.0}
)
await graph.edit_relation("Fee Review", "Chargeback", {"description": "may lead to"})
await graph.delete_relation("Fee Review", "Chargeback")
```

Edits keep the graph, its vectors and its source tracking consistent: a renamed or re-described
entity is embedded again. They wait for any run in progress on the same store, then take its write
lock.

**Renaming to a name that exists** is refused unless you ask to merge:

```python
await graph.edit_entity("CHC", {"entity_name": "Customer Help Center"}, allow_merge=True)
```

That is a logged merge (below): the existing entity keeps its own fields, and the merge can be
undone.

## Merge entities

When several entities are the same thing, merge them into one:

```python
result = await graph.merge_entities(
    ["CHC", "Help Center", "Customer Help Centre"],
    into="Customer Help Center",
    target_data={"entity_type": "organization"},  # optional: fields for the merged entity
)
result["merge_id"]
```

- Relations of the merged entities move to the target; their descriptions and sources combine,
  and the merged entities are deleted.
- `into` may be one of them or a new name (the target is then created).
- Every merge is **logged** with what it needs to be undone, and each merged name becomes an
  **alias** of the target, so a later document that says "CHC" maps to "Customer Help Center" too.

```python
for m in await graph.merges(limit=20):  # newest first
    print(m.sources, "→", m.target, m.blocked_by or "can be undone")
await graph.undo_merge(m.merge_id)
```

Finding duplicates, aliases and undo in full: [Duplicates, aliases and the legend](entity-resolution.md).

## Over HTTP

The same operations are under `/api/v1/stores/{store}/graph`, and entity names may hold any
character, slashes included:

```bash
curl -s 'http://127.0.0.1:8621/api/v1/stores/help/graph/labels?q=charge'
curl -s 'http://127.0.0.1:8621/api/v1/stores/help/graph?label=Chargeback&depth=2&max_nodes=300'
curl -s http://127.0.0.1:8621/api/v1/stores/help/graph/entities/CHC
curl -s -X PATCH http://127.0.0.1:8621/api/v1/stores/help/graph/entities/CHC -H 'X-AILN-Client: me' \
  -H 'Content-Type: application/json' -d '{"data": {"description": "The Customer Help Center."}}'
curl -s -X POST http://127.0.0.1:8621/api/v1/stores/help/graph/entities/merge -H 'X-AILN-Client: me' \
  -H 'Content-Type: application/json' -d '{"sources": ["CHC", "Help Center"], "target": "Customer Help Center"}'
```

Every route is in the [HTTP API](../reference/http-api.md#graph).
