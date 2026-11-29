# Troubleshooting

```mermaid
flowchart TD
    problem["Something went wrong"] --> doc{"A document?"}
    doc -- "failed" --> why["documents show: the reason"]
    doc -- "stuck mid-processing" --> retry["ingest --retry-failed"]
    doc -- "LightRAG refuses to delete it" --> repair["stores repair --apply"]
    problem --> store{"The store?"}
    store -- "writes stopped" --> reset["stores repair, then stores reset"]
    store -- "won't open" --> model["embedding model changed"]
```

## Why did a document fail?

```bash
ailn-graphrag documents list --store help --status failed
ailn-graphrag documents show <name or doc id> --store help
```

Each failed document shows the reason LightRAG stored, usually naming the chunk:

| Reason contains | Means | What to do |
|---|---|---|
| `rejected (HTTP 400 …)` | The gateway refused the call, usually because a prompt was too long | Split the source into smaller documents, then ingest them again |
| `blocked` | The gateway's content filter refused part of the document | Retry it redacted ([Runs](runs.md#retry)) |
| `rate_limited after N tries` | The gateway kept answering 429 | Retry later; lower `AILN_LLM_MAX_CONCURRENCY` |
| `timeout` | No answer within the deadline | Retry; if it keeps happening, raise `AILN_LLM_ATTEMPT_TIMEOUT_SEC` |
| `cancel` | The run was cancelled before LightRAG finished it | Retry it |
| `recovery anchor` | LightRAG won't delete or replace it: see below | Repair, then retry |

Then: `ailn-graphrag ingest --store help --retry-failed`.

## A run reports `delete:needs-repair`

A redacted retry, or a re-ingest of a changed file, deletes the old copy first. LightRAG refused
that delete, so the document wasn't processed again. Nothing was changed. See the next section.

## "Refusing to purge document …: recovery anchor row(s) missing"

LightRAG needs a record of what each document wrote to the graph before it deletes or re-processes
it. A document a run left half-written (stopped mid-extraction, so stuck in `analyzing` or
`processing`), or that an older LightRAG wrote, may lack it:

```bash
ailn-graphrag stores repair --store help            # audit: counts only
ailn-graphrag stores repair --store help --apply    # rebuild the records
ailn-graphrag ingest --store help --retry-failed    # then retry (or delete) the documents
```

Repair rebuilds the records from what the graph holds and never deletes anything
([Stores](stores.md#repair-when-lightrag-refuses-to-delete-or-re-process)).

## A document is stuck in `analyzing` or `processing`

A run stopped while LightRAG was working on it (a cancel, a crash, a restart). Retrying failed
documents resumes it:

```bash
ailn-graphrag ingest --store help --retry-failed
```

If LightRAG refuses because of missing recovery records, repair first (above).

## Writes to a store are stopped

When an operation LightRAG can't safely resume is cut short, LightRAG fences the store and refuses
every write. `ailn-graphrag stores reset` says why, and clears the fence once you've repaired:

```bash
ailn-graphrag stores repair --store help --apply
ailn-graphrag stores reset --store help --yes
```

## The store won't open: `embedding_mismatch`

The store was built with another embedding model or vector size than `AILN_EMBEDDING_MODEL_ID` /
`AILN_EMBEDDING_DIMENSIONS` now say. Set them back, or build a new store
([Stores](stores.md#a-store-keeps-its-embedding-model)).

## `store_busy`

A run of the store is in progress, and the store has one writer at a time. Wait for it, or cancel
it ([Runs](runs.md#cancel-a-run)). Clearing and deleting a store are refused while it runs.

## Logs say "message withheld"

AILN keeps document text out of logs. LightRAG's log lines that could quote documents are reduced
to their source location (`message withheld (operate.py:42)`). Lines known to carry no content
are shown: AILN's own gateway errors, and LightRAG's refusals to delete or purge a document. Use
`documents show` for a document's full reason.

## Many 429s from the gateway

The rate gate starts low (`AILN_LLM_START_CONCURRENCY`), doubles while calls succeed and halves on
a 429, pausing for a cool-down. If it keeps settling below `AILN_LLM_MAX_CONCURRENCY`, the
gateway's limit is lower: lower the maximum to where it settles. `AILN_LLM_REQUESTS_PER_MINUTE`
caps the rate outright.

## The gateway doesn't stream

`ailn-graphrag gateway-check` reports whether the gateway streams answers. With
`AILN_LLM_STREAM=auto`, an answer falls back to a whole answer once if the gateway refuses to
stream; set `AILN_LLM_STREAM=off` to skip the attempt.

## The CLI says "(through the server …)"

A server is running and the CLI is using it. Stop the server to work on the stores directly.

## Port 8621 is in use

Run the server on another port (`serve --port 8631`) and set `AILN_PORT` to the same value for
the CLI.

## `doctor` and `gateway-check`

`ailn-graphrag doctor` checks the packages, the ee-config file, the libraries and the database
without a model call; `gateway-check` makes a few real chat and embedding calls with synthetic
text. Run them first when anything about the gateway or the database looks wrong.
