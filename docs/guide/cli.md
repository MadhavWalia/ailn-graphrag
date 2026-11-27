# Command line

`ailn-graphrag <command> --help` describes each command. Store commands use
`AILN_DEFAULT_STORE` when you don't pass `--store`.

!!! info "With a server running"
    When an AILN server answers on `AILN_PORT`, the store commands go through it (they print
    `(through the server at …)`), so only one process works on the stores. Output and exit codes
    are the same. See [Run the server](server.md).

**Exit codes:** `0` done; `1` a document failed, or an answer stopped early; `2` a refusal (bad
arguments, a missing store, a busy store, an unconfirmed delete).

## Setup and checks

| Command | Does |
|---|---|
| `settings` | Every setting, its value (secrets masked) and where it came from |
| `db migrate` · `db status` | Apply AILN's database migrations · list them |
| `doctor` | Packages, the ee-config file, libraries, the database; no model calls |
| `gateway-check [--embeddings-load]` | A few real model calls; whether the gateway streams. `--embeddings-load` measures embeddings at an ingest's load |
| `serve [--port PORT]` | The localhost server ([Run the server](server.md)) |

## Stores

| Command | Does |
|---|---|
| `stores list` | Every store with its embedding model |
| `stores create NAME [--label LABEL]` | Create a store (`a-z`, `0-9`, `-`) |
| `stores delete NAME [--yes]` | Delete it for good; without `--yes`, say what would go |
| `stores repair [--store S] [--apply] [--json]` | Audit, and with `--apply` rebuild, the records LightRAG needs before it deletes or re-processes a document |
| `stores import FOLDER --store S [--create] [--label L] [--plan] [--re-embed] [--json]` | Copy a LightRAG folder store into a store ([Import](import-lightrag.md)) |

## Ingest

```text
ingest [PATHS…] [--store S] [--create] [--loader NAME --option KEY=VALUE…]
       [--no-recursive] [--prune] [--plan] [--redact never|always|on-block]
       [--chunking F|R|P] [--retry-failed] [--json]
```

| Option | Does |
|---|---|
| `PATHS` | Files and folders; folders are read recursively unless `--no-recursive` |
| `--loader NAME --option KEY=VALUE` | Documents from a loader (`files`, `text`, or an installed plugin) instead of paths |
| `--plan` | Say what would happen per document; change nothing |
| `--prune` | With one folder: delete documents that folder no longer holds |
| `--redact` | Redaction policy for this run (default `AILN_REDACT`) |
| `--chunking` | For texts: `F` fixed tokens, `R` recursive, `P` paragraph |
| `--retry-failed` | Retry the store's failed (and unfinished) documents instead |
| `--json` | The run report as JSON |

## Documents

| Command | Does |
|---|---|
| `documents list [--store S] [--status …] [--search TEXT] [--limit N] [--json]` | Documents with status, chunks and blocks; a failed one's error under it |
| `documents show DOCUMENT [--store S] [--json]` | One document by doc id or name: catalog, status, error, entities, blocks |

`--status` takes `pending`, `parsing`, `analyzing`, `processing`, `processed`, `failed` or
`processed_with_blocks`, and can be repeated.

## Query

```text
query QUESTION [--store S] [--mode mix|hybrid|local|global|naive|bypass]
      [--retrieve | --context] [--top-k N] [--chunk-top-k N] [--no-stream] [--json]
```

By default the answer streams, followed by its references. `--retrieve` prints the evidence
(keywords, entities, relations, references) without an answer; `--context` the assembled context.
