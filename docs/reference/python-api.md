# Python: GraphRAG and Store

```python
from ailn_graphrag import GraphRAG

async with GraphRAG.from_env() as rag:
    store = await rag.store("help", create=True)
    run = await store.ingest_paths(["./articles"])
    answer = await store.answer("how do I dispute a charge?")
```

::: ailn_graphrag.api.GraphRAG

::: ailn_graphrag.api.Store

::: ailn_graphrag.api.StoreDocuments

::: ailn_graphrag.api.StoreGraph
