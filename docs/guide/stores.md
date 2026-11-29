# Stores

A **store** is one knowledge base: its documents, chunks, graph and vectors, plus AILN's record of
its runs, catalog, aliases, merges and legend. Each store is one LightRAG **workspace** in the
shared Postgres database, so stores never see each other's data.

```mermaid
flowchart LR
    create["Create<br/>(name, label)"] --> use["Ingest · query · edit"]
    use --> clear["Clear<br/>(empty it, keep it)"]
    use --> delete["Delete<br/>(for good)"]
    use --> repair["Repair · reset<br/>(when LightRAG refuses)"]
```

## Create, list and label

=== "CLI"

    ```bash
    ailn-graphrag stores create help --label "Help center"
    ailn-graphrag stores list                         # every store with its embedding model
    ailn-graphrag ingest ./articles --store help --create   # or create it on first ingest
    ```

=== "Python"

    ```python
    store = await rag.create_store("help", label="Help center")
    store = await rag.store("help", create=True)  # open it, creating it if needed
    await rag.relabel_store("help", "Help center (EN)")
    for record in await rag.stores():
        print(record.name, record.label, record.embedding_model, record.embedding_dimensions)
    ```

=== "HTTP"

    ```bash
    curl -s -X POST http://127.0.0.1:8621/api/v1/stores -H 'X-AILN-Client: me' \
      -H 'Content-Type: application/json' -d '{"name": "help", "label": "Help center"}'
    curl -s http://127.0.0.1:8621/api/v1/stores        # with document counts and last runs
    ```

A store name is 1 to 63 lowercase letters, digits and hyphens, not starting or ending with a
hyphen. The **label** is free text for people. When a command doesn't name a store, it uses
`AILN_DEFAULT_STORE` (`default`).

## A store keeps its embedding model

A store records the embedding model and vector size it was built with. Opening it with a different
`AILN_EMBEDDING_MODEL_ID` or `AILN_EMBEDDING_DIMENSIONS` is refused (`embedding_mismatch`, HTTP
409), because vectors of two models can't be compared. To change models, ingest into a new store,
or [import](import-lightrag.md) with `--re-embed`.

## Clear and delete

| | Clear | Delete |
|---|---|---|
| Documents, chunks, graph, vectors | Removed | Removed |
| The store, its name, label, embedding model | Kept | Removed |
| Run history | Kept | Removed |
| LightRAG's answer cache | Kept, unless you ask | Removed |

=== "CLI"

    ```bash
    ailn-graphrag stores delete help            # says what would go; changes nothing
    ailn-graphrag stores delete help --yes      # deletes it
    ```

=== "Python"

    ```python
    await rag.clear_store("help", delete_llm_cache=False)
    await rag.delete_store("help")
    ```

=== "HTTP"

    ```bash
    # Both need the store's name again as confirm=, so a stray request can't do it.
    curl -s -X POST 'http://127.0.0.1:8621/api/v1/stores/help/clear?confirm=help' -H 'X-AILN-Client: me'
    curl -s -X DELETE 'http://127.0.0.1:8621/api/v1/stores/help?confirm=help' -H 'X-AILN-Client: me'
    ```

A store with a run in progress can't be cleared or deleted (`store_busy`, HTTP 409).

## Settings LightRAG uses

`GET /api/v1/stores/{store}/settings` lists the store's effective LightRAG settings: its storages,
chunk sizes, extraction settings (with the entity types guidance its legend sets), the models and
the query cache. `ailn-graphrag settings` shows
AILN's own settings ([Settings](../reference/settings.md)).

## Repair: when LightRAG refuses to delete or re-process

Before it deletes or re-processes a document, LightRAG checks a record of what the document wrote
to the graph (its **recovery anchors**). A document left half-written, by a run that stopped
part-way or an older LightRAG, may lack it, and LightRAG then refuses with "recovery anchor row(s)
missing". Nothing is changed when it refuses.

=== "CLI"

    ```bash
    ailn-graphrag stores repair --store help            # audit: counts only, changes nothing
    ailn-graphrag stores repair --store help --apply    # rebuild the records
    ```

=== "Python"

    ```python
    await store.repair_summary()  # counts
    await store.repair_summary(apply=True)  # rebuild
    ```

=== "HTTP"

    ```bash
    curl -s -X POST 'http://127.0.0.1:8621/api/v1/stores/help/repair?apply=true' -H 'X-AILN-Client: me'
    ```

Repair rebuilds the records from what the graph holds. It never deletes entities, relations or
documents. Then delete or retry the documents again.

## Reset: a store whose writes are stopped

When an operation LightRAG can't safely resume is cut short (a delete interrupted by a restart,
for example), LightRAG **fences** the store: it refuses every write until someone clears the
fence. `GET /api/v1/stores/{store}/pipeline` shows it as `recovery_required`.

```bash
ailn-graphrag stores repair --store help --apply   # first: rebuild what was half-written
ailn-graphrag stores reset --store help --yes      # then clear the fence
```

Reset is LightRAG's own force reset: it clears the fence and nothing else, so run the repair
first. It is refused while a run of the store is in progress. In Python it is
`store.documents.reset_pipeline()`, and over HTTP `POST /stores/{store}/pipeline/reset` with
`{"confirm": true}`.

## The pipeline

LightRAG processes a store's documents in one **pipeline** at a time:

```python
await store.documents.pipeline_status()  # busy, the current job, recent messages
await store.documents.cancel_pipeline()  # ask a busy pipeline to stop
```

Over HTTP: `GET /stores/{store}/pipeline` and `POST /stores/{store}/pipeline/cancel`. To stop one
run, cancel the run instead ([Runs](runs.md)).
