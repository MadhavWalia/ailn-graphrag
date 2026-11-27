# Troubleshooting

## Why did a document fail?

```bash
ailn-graphrag documents list --store help --status failed
ailn-graphrag documents show <name or doc id> --store help
```

Each failed document shows the reason LightRAG stored, usually naming the chunk:

| Reason contains | Means | What to do |
|---|---|---|
| `rejected (HTTP 400 …)` | The gateway refused the call (for example a prompt too long) | Split the source, or use smaller chunks |
| `blocked` | The gateway's content filter refused it | Retry it redacted |
| `rate_limited after N tries` | The gateway kept answering 429 | Retry later; lower `AILN_LLM_MAX_CONCURRENCY` |
| `timeout` | No answer within the deadline | Retry; raise `AILN_LLM_ATTEMPT_TIMEOUT_SEC` |

Then: `ailn-graphrag ingest --store help --retry-failed`.

## "Refusing to purge document …: recovery anchor row(s) missing"

LightRAG needs a record of what each document wrote to the graph before it deletes or re-processes
it. Documents an older LightRAG left half-written lack it:

```bash
ailn-graphrag stores repair --store help            # audit
ailn-graphrag stores repair --store help --apply    # rebuild, then retry or delete
```

## Logs say "message withheld"

AILN keeps document text out of logs. LightRAG's log lines that could quote documents are reduced
to their source location; AILN's own gateway errors, which carry no content, are shown. Use
`documents show` for a document's full reason.

## Many 429s from the gateway

The rate gate starts low (`AILN_LLM_START_CONCURRENCY`), doubles while calls succeed and halves on
a 429. If it keeps settling below `AILN_LLM_MAX_CONCURRENCY`, the gateway's limit is lower: lower
the maximum to where it settles.

## The CLI says "(through the server …)"

A server is running and the CLI is using it. Stop the server to work on the stores directly.

## Port 8621 is in use

Run the server on another port (`serve --port 8631`) and set `AILN_PORT` to the same value for
the CLI.
