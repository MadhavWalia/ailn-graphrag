# Runs

Every ingest, retry and import is a **run**. A run records, for each document, what happened to it
and LightRAG's status, plus any gateway blocks, so you can always answer "what happened to this
document, and why?".

```mermaid
flowchart LR
    start["Start<br/>(ingest, retry, import)"] --> running["running"]
    running --> ok["succeeded"]
    running --> failed["failed"]
    running --> cancelled["cancelled"]
    failed --> retry["Retry failed documents<br/>(a new run)"]
    ok -. "some documents failed" .-> retry
    failed --> delete["Delete the run's history"]
```

## Wait for a run, or start it in the background

Ingest methods wait and return the **run report** by default. With `background=True` they return
the run's id at once, and the run carries on:

```python
report = await store.ingest_paths(["./articles"])  # waits
run_id = await store.ingest_paths(["./articles"], background=True)
report = await store.wait(run_id)  # later
report = await store.run(run_id)  # its report now, finished or not
```

Over HTTP, long work always runs in the background: the request answers `202` with the run's id,
and you follow it with `GET /api/v1/runs/{id}/events` (Server-Sent Events) or fetch
`GET /api/v1/runs/{id}`.

## What a report holds

A `RunReport` has the run's `status` (`running`, `succeeded`, `failed` or `cancelled`), its
`kind` (`ingest` or `import`), its `source`, who started it and when, the total `blocks`, and one
`RunDocument` per document (`report.counts()` totals them by status):

| Field | Meaning |
|---|---|
| `outcome` | What the run did with it: `new`, `replaced`, `unchanged`, `resumed`, `duplicate`, `unsupported`, `refused`, `failed`, `removed` ([Ingest](ingest.md#what-a-run-reports)) |
| `status` | LightRAG's status for it: `processed`, `failed`, `pending`, …, or `skipped` when the run didn't hand it to LightRAG |
| `error_class` | Why it failed or was skipped, without document content (`delete:needs-repair`, `redaction:needs-text`, a gateway error, …) |
| `chunks` | How many chunks it has |
| `blocks` | How many of its gateway calls were blocked (the record keeps the chunk and a hash, never the text) |
| `redacted` | Whether its text was redacted before ingest |

On the command line, `ingest` prints the report as it ends, one line per document, and
`--json` prints it whole.

## List runs

```python
for report in await store.runs(limit=20):  # newest first, with their documents
    print(report.run_id, report.status, len(report.documents))

rows, total = await store.run_summaries(view="failed", limit=25)  # counts only: cheap
```

`run_summaries` takes a **view** and an optional span of start times (`since`, `until`, in UTC):

| View | Lists |
|---|---|
| `all` | Every run |
| `running` | Runs in progress |
| `finished` | Runs that succeeded with no failed document |
| `failed` | Runs that failed, or ended with at least one failed document |

Over HTTP, `GET /api/v1/stores/{store}/runs?limit=&offset=` lists recent runs with their counts.

## Cancel a run

```python
await rag.cancel_run(run_id)  # "cancelled", "cancellation_requested" or "not_running"
```

A run still waiting for its store is cancelled at once. A run inside LightRAG's pipeline gets
LightRAG's graceful cancellation: the documents in progress finish, and those it hadn't finished
end `failed`. Either way the run ends `cancelled`. Over HTTP: `POST /api/v1/runs/{id}/cancel`.

A run left `running` by a process that stopped (a crash, a restart) is marked `failed` the next
time the server starts, or when you call `rag.recover_interrupted()`.

## Retry

```python
await store.retry_failed()  # every failed and unfinished document, as a new run
await store.retry_redacted([doc_id, ...])  # these documents again, with their text redacted
```

- **Retry failed** retries every failed document of the store at once: that is how LightRAG
  retries. In the same pass it resumes documents a stopped run left unfinished (`pending`,
  `parsing`, `analyzing`, `processing`); those are reported as `resumed`.
- **Retry redacted** deletes each document and ingests its parsed text again, redacted, under the
  same name. It is the answer to documents the gateway blocked ([Ingest](ingest.md#gateway-blocks-and-redaction)).

On the command line: `ailn-graphrag ingest --store help --retry-failed`. Over HTTP:
`POST /api/v1/stores/{store}/documents/retry` with `{}`, or `{"redacted": true, "doc_ids": [...]}`.

!!! tip "If a retry says `delete:needs-repair`"
    LightRAG refused to delete the document first, because the record of what it wrote to the
    graph is missing (a run stopped while processing it). Nothing was changed. Run
    `ailn-graphrag stores repair --store help --apply`, then retry again
    ([Stores](stores.md#repair-when-lightrag-refuses-to-delete-or-re-process)).

## Delete failed runs

Run history accumulates. Delete the runs the `failed` view lists, all of them or within a span of
start times, or one at a time:

=== "Python"

    ```python
    await store.delete_failed_runs()  # how many went
    await store.delete_failed_runs(since=datetime(2026, 11, 1, tzinfo=UTC))
    await store.delete_run(run_id)  # False if it isn't a failed run
    ```

=== "HTTP"

    ```bash
    curl -s -X POST http://127.0.0.1:8621/api/v1/stores/help/runs/delete-failed \
      -H 'X-AILN-Client: me' -H 'Content-Type: application/json' \
      -d '{"since": "2026-11-01T00:00:00Z", "expected": 7}'
    curl -s -X DELETE http://127.0.0.1:8621/api/v1/stores/help/runs/<run_id> -H 'X-AILN-Client: me'
    ```

- Only **history** goes: the run, its per-document rows and its block records. The documents stay
  in the store, where you can retry or delete them, and nothing in LightRAG changes.
- Running runs and runs that succeeded cleanly are never deleted (`DELETE` answers 409 for them).
- `expected` deletes nothing unless exactly that many runs would go (409 otherwise): send the
  count you showed someone, so a run that failed meanwhile isn't deleted unseen.
