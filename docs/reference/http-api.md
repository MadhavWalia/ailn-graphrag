# HTTP API

Base: `http://127.0.0.1:8621/api/v1`. The running server describes every route at `/api/docs`
(OpenAPI). Requests that change anything need the `X-AILN-Client` header (any value) or the
console's CSRF token; see [Run the server](../guide/server.md).

## Errors

Every error has one shape:

```json
{"error": {"code": "store_not_found", "message": "no store named 'x'", "hint": "create it with POST /api/v1/stores"}}
```

| Status | Codes |
|---|---|
| 400 | `confirmation_required` |
| 403 | `csrf_required`, `cross_origin` |
| 404 | `store_not_found`, `document_not_found`, `entity_not_found`, `relation_not_found`, `not_found` |
| 409 | `store_exists`, `store_busy`, `embedding_mismatch`, `import_refused` |
| 413 | `too_large` (1 MiB; uploads 200 MiB) |
| 421 | `host_not_allowed` |
| 422 | `invalid`, `invalid_request`, `query_rejected`, `graph_edit_refused`, `gateway_blocked`, `not_a_lightrag_store`, `redaction_failed` |
| 503 | `gateway_unavailable`, `gateway_rate_limited` (with `Retry-After`) |

Validation errors name the fields at fault but never repeat what was sent.

## Service

| Route | Does |
|---|---|
| `GET /health` | Status, versions, the database, the number of stores, the gateway's models |
| `GET /file-types` | File suffixes LightRAG's parsers take |

## Stores

| Route | Does |
|---|---|
| `GET /stores` | Every store, with its document count and last run |
| `POST /stores` `{name, label}` | Create (201) |
| `GET /stores/{store}` | The store with its statuses, entity count and recent runs |
| `PATCH /stores/{store}` `{label}` | Relabel |
| `POST /stores/{store}/clear?confirm={store}&delete_llm_cache=` | Empty it, keep it and its run history (204) |
| `DELETE /stores/{store}?confirm={store}` | Delete it (204) |
| `GET /stores/{store}/settings` | Its effective LightRAG settings |
| `POST /stores/{store}/repair?apply=` | Audit (and rebuild) the recovery records; counts |

## Ingest and runs

Long work answers **202** with `{run_id, run, events}`.

| Route | Does |
|---|---|
| `POST /stores/{store}/documents/upload` (multipart `files`, `redact`) | Upload and ingest files (each named by its file name) |
| `POST /stores/{store}/documents/text` `{texts: [{source_id, text, title, url}], redact, chunking}` | Ingest texts |
| `POST /stores/{store}/ingest/paths` `{paths, recursive, prune, redact, chunking}` · `…/plan` | Files and folders on this machine · the plan |
| `POST /stores/{store}/ingest` `{loader, options, redact, chunking, prune}` · `/ingest/plan` | A loader's documents · the plan |
| `POST /stores/{store}/import` `{folder, re_embed}` · `/import/plan` | Import a LightRAG folder · the plan |
| `POST /stores/{store}/documents/retry` `{}` or `{redacted: true, doc_ids}` | Retry failed documents, or the given ones redacted |
| `GET /stores/{store}/runs` | Recent runs (counts only) |
| `GET /runs/{run_id}` | A run's report, every document included |
| `GET /runs/{run_id}/events` | Server-Sent Events: `status` on change, then `done` |
| `POST /runs/{run_id}/cancel` | `cancelled`, `cancellation_requested` or `not_running` |
| `DELETE /stores/{store}/runs/{run_id}` | Delete a failed run's history (204); 409 when it isn't failed |
| `POST /stores/{store}/runs/delete-failed` | Delete every failed run, optionally `since`/`until`, and `expected` (409 unless that many); `{"deleted": n}` |
| `GET /stores/{store}/pipeline` | LightRAG's pipeline status for the store |

## Documents

| Route | Does |
|---|---|
| `GET /stores/{store}/documents?status=&search=&page=&page_size=&sort=&descending=` | A page of documents (`status` repeatable) |
| `GET /stores/{store}/documents/counts` | Per status, plus `processed_with_blocks` |
| `GET /stores/{store}/documents/{doc_id}` | One document, its error if it failed, entities, relations, blocks |
| `GET /stores/{store}/documents/{doc_id}/chunks?offset=&limit=` | Its chunks in order |
| `GET /stores/{store}/documents/{doc_id}/content` | Its text |
| `DELETE /stores/{store}/documents` `{ids, delete_file, delete_llm_cache}` | Delete; one result per id |

## Graph

| Route | Does |
|---|---|
| `GET /stores/{store}/graph/labels?q=&limit=` · `/labels/popular` · `/labels/all` | Entity names: matching `q`, most connected, all |
| `GET /stores/{store}/graph?label=&depth=&max_nodes=` | A subgraph (`*` for the whole graph) |
| `GET /stores/{store}/graph/entities/{name}` · `…/exists` | An entity · whether it exists |
| `POST /stores/{store}/graph/entities` `{name, data}` | Create (201) |
| `PATCH /stores/{store}/graph/entities/{name}` `{data, allow_rename, allow_merge}` | Edit or rename |
| `DELETE /stores/{store}/graph/entities/{name}` | Delete (204) |
| `POST /stores/{store}/graph/entities/merge` `{sources, target, target_data}` | Merge |
| `GET` · `POST` · `PATCH` · `DELETE /stores/{store}/graph/relations` | A relation (`src`, `tgt`); create, edit, delete |

## Query

Bodies are `{query, …}` with LightRAG's query parameters: `mode`, `top_k`, `chunk_top_k`,
`max_entity_tokens`, `max_relation_tokens`, `max_total_tokens`, `hl_keywords`, `ll_keywords`,
`conversation_history`, `response_type`, `user_prompt`, `enable_rerank`,
`disable_user_prompt_prefix`. Unknown fields are refused.

| Route | Does |
|---|---|
| `POST /stores/{store}/query/retrieve` | The evidence, no answer |
| `POST /stores/{store}/query/answer` | An answer with its evidence |
| `POST /stores/{store}/query/answer/stream` | The answer as Server-Sent Events (below) |
| `POST /stores/{store}/query/prompt` `{…, context_only}` | The context or prompt, without asking the model |
| `POST /stores/{store}/query/retrieve_many` `{queries, concurrency, …}` | The evidence for many questions |

## Events

Run events (`GET /runs/{id}/events`):

```text
event: status
data: {"run_id": "…", "status": "running", "statuses": {"processed": 12}, "progress": {…}, …}

event: done
data: {"run_id": "…", "status": "succeeded", …}
```

The streamed answer (`POST …/query/answer/stream`): `progress` `{"stage"}`, `evidence` (the
retrieval), `delta` `{"text"}`, then `done` `{"blocked", "first_piece_sec", "total_sec"}` or
`error` `{"type"}`. A question the server refuses is a plain `422`, not a stream.
