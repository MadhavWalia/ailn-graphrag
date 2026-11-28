# The knowledge graph

LightRAG extracts **entities** (people, products, processes, …) and the **relations** between them
from every chunk, and merges them across documents.

```python
graph = store.graph
await graph.search_labels("charge")  # entity names matching a text
sub = await graph.subgraph("Chargeback", depth=2, max_nodes=300)  # or "*" for the whole graph
chc = await graph.entity("CHC")  # type, description, neighbours, source documents
rel = await graph.relation("CHC", "Chargeback")
```

`entity(...)` lists the documents behind an entity by their catalog titles and URLs.

## Editing

```python
await graph.edit_entity("CHC", {"description": "The Customer Help Center."})
await graph.edit_entity("CHC", {"entity_name": "Customer Help Center"})  # rename
await graph.merge_entities(["CHC", "Help Center"], into="Customer Help Center")
await graph.create_relation("Fee Review", "Chargeback", {"description": "can end in", "keywords": "outcome"})
await graph.delete_entity("Obsolete Term")
```

Merges are logged and can be undone, and each merged name becomes an alias of the target
([Duplicates, aliases and the legend](entity-resolution.md)). Edits keep the graph, its vectors and its source tracking consistent, and wait for any ingest
running on the same store to finish first.

The same operations are on the HTTP API under `/api/v1/stores/{store}/graph`; entity names may
contain any character, slashes included.
