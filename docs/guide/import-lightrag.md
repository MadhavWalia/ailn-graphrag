# Import a LightRAG store

A store LightRAG built with its default file storages lives in a folder of
`kv_store_*.json`, `vdb_*.json` and `graph_chunk_entity_relation.graphml` files. AILN copies it
into a new Postgres store **without any LLM call**, and without embedding calls when the folder's
vectors have the size AILN uses.

=== "CLI"

    ```bash
    ailn-graphrag stores import ./data/stores/lightrag --store chc --create --plan   # what it would do
    ailn-graphrag stores import ./data/stores/lightrag --store chc --create          # the import
    ailn-graphrag stores import ./data/stores/lightrag --store chc --create --re-embed
    ```

=== "Python"

    ```python
    plan = await rag.plan_import("./data/stores/lightrag", "chc", new_store=True)
    report = await rag.import_lightrag("./data/stores/lightrag", "chc", create=True, label="CHC")
    run_id = await rag.start_import("./data/stores/lightrag", "chc", create=True)  # in the background
    ```

=== "HTTP"

    ```bash
    # Over HTTP the store must exist (create it with POST /api/v1/stores), and be empty.
    curl -s -X POST http://127.0.0.1:8621/api/v1/stores/chc/import/plan -H 'X-AILN-Client: me' \
      -H 'Content-Type: application/json' -d '{"folder": "/Users/me/lightrag-store"}'
    curl -s -X POST http://127.0.0.1:8621/api/v1/stores/chc/import -H 'X-AILN-Client: me' \
      -H 'Content-Type: application/json' -d '{"folder": "/Users/me/lightrag-store", "re_embed": false}'
    ```

An import is a run of kind `import`: follow, cancel and look it up as any other
([Runs](runs.md)).

## What the plan shows

- Counts per storage: documents, chunks, statuses, entities, relations, vectors, the cache.
- Documents per status. Failed or unfinished ones are copied as they are; retry them afterwards
  with `ailn-graphrag ingest --store chc --retry-failed`.
- Duplicate records LightRAG kept for repeated ingests: left out, since they hold no content.
- Chunks the folder holds no vector for.
- Whether the vectors are **reused** or **computed again** (a different size, or `--re-embed`),
  with an estimate of the embedding calls.

## What the import does

```mermaid
flowchart LR
    folder["LightRAG folder"] --> rename["Rename every document<br/>to AILN's name for it"]
    rename --> write["Documents → chunks → tracking → cache →<br/>graph → vectors → statuses"]
    write --> catalog["Catalog: title and URL<br/>from each document's text"]
    catalog --> verify["Verify every reference"]
```

Progress shows phase by phase, with counts, rate and time left. Every document is renamed to the
name AILN gives its source, so later ingests of the same source update it. The catalog takes each
document's title and URL from its `# Title` and `Source:` lines. LightRAG kept only file names,
not folders, so a source's original folder can't be recovered.

An import that stops continues where it left off when you run the same command again. An import
only goes into a new or empty store.

!!! tip "If LightRAG refuses to retry some documents"
    Documents an older LightRAG left half-written can lack the records LightRAG needs to clear
    them. `ailn-graphrag stores repair --store chc --apply` rebuilds those records; then retry.
