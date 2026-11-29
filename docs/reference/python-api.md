# Python: GraphRAG and Store

The Python API is **async**. `GraphRAG` opens the database and the gateway clients once; `Store`
is one store, with its documents, graph, aliases, duplicate searches and legend as attributes.
For scripts and notebooks without `await`, see [Python: blocking wrappers](python-sync.md).

```python
from ailn_graphrag import GraphRAG

async with GraphRAG.from_env() as rag:
    store = await rag.store("help", create=True)
    run = await store.ingest_paths(["./articles"])
    answer = await store.answer("how do I dispute a charge?")

    await store.documents.list(statuses=["failed"])
    await store.graph.entity("CHC")
    await store.aliases.add("CHC", "Customer Help Center")
    job = await store.resolution.start(wait=True)
    await store.legend.get()
```

```mermaid
flowchart LR
    rag["GraphRAG"] --> store["Store"]
    store --> documents["store.documents"]
    store --> kg["store.graph"]
    store --> aliases["store.aliases"]
    store --> resolution["store.resolution"]
    store --> legend["store.legend"]
```

::: ailn_graphrag.api.GraphRAG

::: ailn_graphrag.api.Store

::: ailn_graphrag.api.StoreDocuments

::: ailn_graphrag.api.StoreGraph

::: ailn_graphrag.api.StoreAliases

::: ailn_graphrag.api.StoreResolution

::: ailn_graphrag.api.StoreLegend
