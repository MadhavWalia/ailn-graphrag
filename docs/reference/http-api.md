# HTTP API

Base: `http://127.0.0.1:8621/api/v1`. The running server also describes every route, with its
request and response schemas, at `/api/docs` (OpenAPI). Requests that change anything need the
`X-AILN-Client` header, with any value ([Run the server](../guide/server.md)).

```mermaid
flowchart LR
    client["Client<br/>(X-AILN-Client)"] --> api["/api/v1"]
    api --> stores["/stores"]
    stores --> docs["…/documents"]
    stores --> kg["…/graph"]
    stores --> query["…/query"]
    stores --> er["…/aliases · /resolution<br/>/merges · /legend"]
    api --> runs["/runs/{id}<br/>(events, cancel)"]
```

## Errors

Every error has one shape:

```json
{"error": {"code": "store_not_found", "message": "no store named 'x'", "hint": "create it with POST /api/v1/stores"}}
```

| Status | Codes |
|---|---|
| 400 | `confirmation_required` |
| 403 | `csrf_required` (no `X-AILN-Client` on a write), `cross_origin` |
| 404 | `store_not_found`, `document_not_found`, `entity_not_found`, `relation_not_found`, `not_found` |
| 409 | `store_exists`, `store_busy`, `embedding_mismatch`, `import_refused`, `resolution_running`, `conflict` |
| 413 | `too_large` (1 MiB; uploads 200 MiB) |
| 421 | `host_not_allowed` |
| 422 | `invalid`, `invalid_request`, `confirm_required`, `query_rejected`, `graph_edit_refused`, `alias_refused`, `glossary_invalid`, `undo_refused`, `decision_refused`, `legend_refused`, `gateway_blocked`, `not_a_lightrag_store`, `redaction_failed` |
| 503 | `gateway_unavailable`, `gateway_rate_limited` (with `Retry-After`), `reset_unavailable` |

Validation errors name the fields at fault but never repeat what was sent.

## Service

| Route | Does |
|---|---|
| `GET /health` | Status, versions, the database, the number of stores, the gateway's models |
| `GET /file-types` | File suffixes LightRAG's parsers take |
| `GET /loaders` | Every installed loader, with its summary and declared options |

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
| `GET /stores/{store}/pipeline` | LightRAG's pipeline status: busy, the job, recent messages, `recovery_required` |
| `POST /stores/{store}/pipeline/cancel` | Ask a busy pipeline to stop: `{requested}` |
| `POST /stores/{store}/pipeline/reset` `{confirm: true}` | Clear a fenced store's fence; repairs nothing; 409 while a run of it runs |

## Ingest and runs

Long work answers **202** with `{run_id, run, events}`.

| Route | Does |
|---|---|
| `POST /stores/{store}/documents/upload` (multipart `files`, `redact`) | Upload and ingest files (each named by its file name) |
| `POST /stores/{store}/documents/text` `{texts: [{source_id, text, title, url}], redact, chunking}` | Ingest texts |
| `POST /stores/{store}/ingest/paths` `{paths, recursive, prune, redact, chunking}` · `…/plan` | Files and folders on this machine · the plan |
| `POST /stores/{store}/ingest` `{loader, options, redact, chunking, prune}` · `/ingest/plan` | A loader's documents · the plan |
| `POST /stores/{store}/import` `{folder, re_embed}` · `/import/plan` | Import a LightRAG folder into this new or empty store · the plan |
| `POST /stores/{store}/documents/retry` `{}` or `{redacted: true, doc_ids}` | Retry failed documents, or the given ones redacted |
| `GET /stores/{store}/runs?limit=&offset=` | Recent runs, newest first (counts only) |
| `GET /runs/{run_id}` | A run's report, every document included |
| `GET /runs/{run_id}/events` | Server-Sent Events: `status` on change, then `done` |
| `POST /runs/{run_id}/cancel` | `cancelled`, `cancellation_requested` or `not_running` |
| `DELETE /stores/{store}/runs/{run_id}` | Delete a failed run's history (204); 409 when it isn't failed |
| `POST /stores/{store}/runs/delete-failed` `{since, until, expected}` | Delete every failed run started in the span; with `expected`, 409 unless that many. `{deleted}` |

## Documents

| Route | Does |
|---|---|
| `GET /stores/{store}/documents?status=&search=&page=&page_size=&sort=&descending=` | A page of documents (`status` repeatable; `processed_with_blocks` too) |
| `GET /stores/{store}/documents/counts` | Per status, plus `processed_with_blocks` |
| `GET /stores/{store}/documents/{doc_id}` | One document, its error if it failed, entities, relations, blocks |
| `GET /stores/{store}/documents/{doc_id}/chunks?offset=&limit=` | Its chunks in order |
| `GET /stores/{store}/documents/{doc_id}/content` | Its text |
| `DELETE /stores/{store}/documents` `{ids, delete_file, delete_llm_cache}` | Delete; one result per id |

## Graph

| Route | Does |
|---|---|
| `GET /stores/{store}/graph/summary` | Entity and relation counts, types by frequency |
| `GET /stores/{store}/graph/labels?q=&limit=` · `/labels/popular` · `/labels/all` | Entity names: matching `q`, most connected, all |
| `GET /stores/{store}/graph?label=&depth=&max_nodes=` | A subgraph (`*` for the whole graph) |
| `GET /stores/{store}/graph/entities/{name}` · `…/exists` | An entity · whether it exists |
| `POST /stores/{store}/graph/entities` `{name, data}` | Create (201) |
| `PATCH /stores/{store}/graph/entities/{name}` `{data, allow_rename, allow_merge}` | Edit or rename (`allow_merge`: into an existing name, as a logged merge) |
| `DELETE /stores/{store}/graph/entities/{name}` | Delete it and its relations (204) |
| `POST /stores/{store}/graph/entities/merge` `{sources, target, target_data}` | Merge (logged, undoable) |
| `GET` · `POST` · `PATCH` · `DELETE /stores/{store}/graph/relations` | A relation (`src`, `tgt`); create, edit, delete |

## Aliases

| Route | Does |
|---|---|
| `GET /stores/{store}/aliases` | Every alias: `alias`, `canonical`, `source`, `created_by`, `created_at` |
| `POST /stores/{store}/aliases` `{alias, canonical}` | Add one (422 `alias_refused` with the reason) |
| `POST /stores/{store}/aliases/remove` `{alias}` | Stop mapping it: `{removed}` |
| `POST /stores/{store}/aliases/import` `{text, format: csv\|yaml, apply}` | A glossary: `added`, `unchanged`, `refused` (with reasons), `types`, `applied` |

## Duplicates and merges

| Route | Does |
|---|---|
| `GET /stores/{store}/resolution/scope` | What a search would look at: entities, aliases, the judge's cap, a running search |
| `POST /stores/{store}/resolution/jobs` `{sources, judge, judge_max}` | Start a search (202, `{job_id}`); 409 while one runs |
| `GET /stores/{store}/resolution/jobs?limit=` · `…/jobs/{job_id}` | Searches, newest first · one, with its progress and counts |
| `POST /stores/{store}/resolution/jobs/{job_id}/cancel` | Stop it: `{cancelled}` |
| `GET /stores/{store}/resolution/jobs/{job_id}/candidates?decision=&limit=&offset=` | Its groups, strongest first: `{total, candidates}` |
| `POST …/candidates/{group_id}/decision` `{action, canonical, name, target_data}` | `accept`, `reject`, `remove` or `reopen` |
| `GET /stores/{store}/merges?limit=&offset=` | Every merge, newest first, with `blocked_by` when it can't be undone |
| `POST /stores/{store}/merges/{merge_id}/undo` | Undo it (422 `undo_refused` when a later merge blocks it) |

## Legend

| Route | Does |
|---|---|
| `GET /stores/{store}/legend` | `{types, in_graph}`: the legend, and each type the graph holds with its count |
| `PUT /stores/{store}/legend` `[{name, description, slot}]` | Replace it; `[]` goes back to LightRAG's types |
| `POST /stores/{store}/legend/map-types` `{mapping, apply}` | Retype existing entities: counts, and with `apply` the change |

## Query

Bodies are `{query, …}` with LightRAG's query parameters: `mode`, `top_k`, `chunk_top_k`,
`max_entity_tokens`, `max_relation_tokens`, `max_total_tokens`, `hl_keywords`, `ll_keywords`,
`conversation_history`, `response_type`, `user_prompt`, `enable_rerank`,
`disable_user_prompt_prefix`. Unknown fields are refused ([Query a store](../guide/query.md#parameters)).

| Route | Does |
|---|---|
| `POST /stores/{store}/query/retrieve` | The evidence, no answer |
| `POST /stores/{store}/query/answer` | An answer with its evidence |
| `POST /stores/{store}/query/answer/stream` | The answer as Server-Sent Events (below) |
| `POST /stores/{store}/query/prompt` `{…, context_only}` | The context or prompt, without asking the model |
| `POST /stores/{store}/query/retrieve_many` `{queries, concurrency, …}` | The evidence for many questions |

## Events

Run events (`GET /runs/{id}/events`), with a keep-alive comment every few seconds of quiet:

```text
event: status
data: {"run_id": "…", "status": "running", "statuses": {"processed": 12}, "progress": {…}, …}

event: done
data: {"run_id": "…", "status": "succeeded", …}
```

The streamed answer (`POST …/query/answer/stream`): `progress` `{"stage"}`, `evidence` (the
retrieval), `delta` `{"text"}`, then `done` `{"blocked", "first_piece_sec", "total_sec"}` or
`error` `{"type"}`. A question the server refuses is a plain `422`, not a stream.
