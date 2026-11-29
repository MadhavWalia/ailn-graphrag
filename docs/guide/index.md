# Guide

**Working with stores**

- [Command line](cli.md): every `ailn-graphrag` command.
- [Stores](stores.md): create, label, clear and delete stores; repair and reset one LightRAG
  refuses to write.
- [Ingest documents](ingest.md): files, texts and loaders; names and updates; plans; redaction and
  gateway blocks; chunking; pruning.
- [Runs](runs.md): what each run recorded; waiting, cancelling and retrying; deleting failed runs.
- [Documents](documents.md): list and search documents, read one, delete them.
- [Query a store](query.md): modes and parameters, answers and their evidence, streaming, batches.

**The graph**

- [The knowledge graph](graph.md): read, edit and merge entities and relations.
- [Duplicates, aliases and the legend](entity-resolution.md): aliases and glossaries, duplicate
  searches and decisions, merges and undo, the entity types extraction uses.

**Running it**

- [Import a LightRAG store](import-lightrag.md): bring a folder-based LightRAG store into Postgres.
- [Run the server](server.md): the HTTP API on your machine, and the CLI through it.
- [Troubleshooting](troubleshooting.md): failed and stuck documents, refusals, fences, ports.

```mermaid
flowchart LR
    ingest["Ingest"] --> store[("Store")]
    import["Import a LightRAG folder"] --> store
    store --> runs["Runs"]
    store --> docs["Documents"]
    store --> query["Query"]
    store --> kg["Graph"]
    kg --> er["Duplicates, aliases, legend"]
    server["Server"] -. "same operations over HTTP" .-> store
```
