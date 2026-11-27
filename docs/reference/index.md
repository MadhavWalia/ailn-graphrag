# Reference

- [Python: GraphRAG and Store](python-api.md): the async API.
- [Python: blocking wrappers](python-sync.md): the same API for scripts and notebooks.
- [Python: results](python-results.md): run reports, documents, the graph, retrieval and answers.
- [HTTP API](http-api.md): the server's routes, errors and events. The running server also serves
  its OpenAPI description at `/api/docs`.

```mermaid
flowchart LR
    py["GraphRAG / Store"] --> results["Results"]
    sync["sync.GraphRAG"] --> py
    http["HTTP API"] --> py
```
