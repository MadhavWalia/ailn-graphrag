# Guide

- [Command line](cli.md): every `ailn-graphrag` command.
- [Ingest documents](ingest.md): loaders, runs, redaction, blocks, updates and removals.
- [Query a store](query.md): answers, retrieval, the evidence, batches.
- [The knowledge graph](graph.md): reading and editing entities and relations.
- [Duplicates, aliases and the legend](entity-resolution.md): find and merge duplicates, undo a
  merge, map aliases at ingest, choose the entity types.
- [Import a LightRAG store](import-lightrag.md): bring a folder-based LightRAG store into Postgres.
- [Run the server](server.md): the HTTP API on your machine, and the CLI through it.
- [The console](console.md): the same, in a browser.
- [Troubleshooting](troubleshooting.md): failed documents, refusals, ports.

```mermaid
flowchart LR
    ingest["Ingest"] --> store[("Store")]
    import["Import a LightRAG folder"] --> store
    store --> query["Query"]
    store --> kg["Graph"]
    server["Server"] -. "same operations over HTTP" .-> store
```
