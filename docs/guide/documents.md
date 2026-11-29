# Documents

A store's documents are LightRAG's documents, with what AILN adds in its **catalog**: the real
source id, a title, a URL, the loader that produced them, the run that last touched them, and the
gateway blocks recorded against them. References in answers come back as these titles and URLs.

```mermaid
flowchart LR
    list["List<br/>(status, search, sort)"] --> show["One document:<br/>status, error, entities, blocks"]
    show --> chunks["Its chunks and text"]
    show --> retry["Retry it<br/>(plainly or redacted)"]
    show --> delete["Delete it"]
```

## List

=== "CLI"

    ```bash
    ailn-graphrag documents list --store help
    ailn-graphrag documents list --store help --status failed               # each failure's reason under it
    ailn-graphrag documents list --store help --status processed_with_blocks
    ailn-graphrag documents list --store help --search dispute --limit 100 --json
    ```

=== "Python"

    ```python
    page = await store.documents.list(statuses=["failed"], text="dispute", page=1, page_size=50)
    for doc in page.documents:
        print(doc.name, doc.status, doc.title, doc.url, doc.blocks)
    print(page.total)
    await store.documents.counts()  # {"processed": 120, "failed": 3, "processed_with_blocks": 2, ...}
    ```

=== "HTTP"

    ```bash
    curl -s 'http://127.0.0.1:8621/api/v1/stores/help/documents?status=failed&search=dispute&page=1&page_size=50'
    curl -s http://127.0.0.1:8621/api/v1/stores/help/documents/counts
    ```

**Statuses** are LightRAG's: `pending`, `parsing`, `analyzing`, `processing`, `processed`,
`failed`, plus AILN's `processed_with_blocks`: processed, but some of its gateway calls were
blocked, so it holds fewer entities than it would otherwise. Statuses can be combined. **Search**
looks in the titles and source ids. **Sort** by `updated_at` (the default), `created_at`, `id` or
`file_path`.

## One document

=== "CLI"

    ```bash
    ailn-graphrag documents show disputes-b4d68dc8.md --store help   # by name or doc id
    ```

=== "Python"

    ```python
    detail = await store.documents.get(doc_id)
    detail.info.status, detail.error  # LightRAG's reason, for a failed document
    detail.entities, detail.relations  # what it contributed to the graph
    detail.blocks  # each blocked call: kind, chunk, when
    chunks = await store.documents.chunks(doc_id, offset=0, limit=50)  # in order, with token counts
    text = await store.documents.content(doc_id)  # its full parsed text
    ```

=== "HTTP"

    ```bash
    curl -s http://127.0.0.1:8621/api/v1/stores/help/documents/<doc_id>
    curl -s 'http://127.0.0.1:8621/api/v1/stores/help/documents/<doc_id>/chunks?offset=0&limit=50'
    curl -s http://127.0.0.1:8621/api/v1/stores/help/documents/<doc_id>/content
    ```

A document's **name** is the name AILN gave its source (a stable name with a short hash, such as
`disputes-b4d68dc8.md`); its **doc id** is LightRAG's id for it. Either finds it on the command
line. What a failure reason usually means, and what to do, is in
[Troubleshooting](troubleshooting.md#why-did-a-document-fail).

## Delete

=== "Python"

    ```python
    results = await store.documents.delete([doc_id, ...], delete_llm_cache=False, delete_file=True)
    [(r.doc_id, r.status) for r in results]  # success, not_found, not_allowed or fail
    ```

=== "HTTP"

    ```bash
    curl -s -X DELETE http://127.0.0.1:8621/api/v1/stores/help/documents -H 'X-AILN-Client: me' \
      -H 'Content-Type: application/json' -d '{"ids": ["<doc_id>"], "delete_file": true}'
    ```

Deleting a document removes its chunks and vectors, and what it alone contributed to the graph;
LightRAG rebuilds the entities and relations it shared with other documents from its cache. Its
catalog row goes too, and with `delete_file` its staged and parsed files. Its runs and block
records stay, as history.

To delete the documents whose files are gone from a folder, ingest that folder with `--prune`
([Ingest](ingest.md#update-prune-retry)).

Deletes wait for any run in progress on the store, then take its write lock. If LightRAG refuses
with "recovery anchor row(s) missing", see
[Stores](stores.md#repair-when-lightrag-refuses-to-delete-or-re-process).

## Retry

```bash
ailn-graphrag ingest --store help --retry-failed
```

Retrying, redacted retries and what they report are in [Runs](runs.md#retry).
