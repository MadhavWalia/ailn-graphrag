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
| `serve [--port PORT]` | The localhost server: the HTTP API and the console ([Run the server](server.md)) |

## Stores

See [Stores](stores.md).

| Command | Does |
|---|---|
| `stores list` | Every store with its embedding model |
| `stores create NAME [--label LABEL]` | Create a store (`a-z`, `0-9`, `-`) |
| `stores delete NAME [--yes]` | Delete it for good; without `--yes`, say what would go |
| `stores repair [--store S] [--apply] [--json]` | Audit, and with `--apply` rebuild, the records LightRAG needs before it deletes or re-processes a document |
| `stores import FOLDER --store S [--create] [--label L] [--plan] [--re-embed] [--json]` | Copy a LightRAG folder store into a store ([Import](import-lightrag.md)) |
| `stores reset [--store S] [--yes]` | Clear LightRAG's recovery fence on a store whose writes are stopped, as LightRAG's force reset does. It repairs nothing: run `stores repair` first |

## Duplicates, aliases and the legend

See [Duplicates, aliases and the legend](entity-resolution.md).

| Command | Does |
|---|---|
| `aliases list [--store S] [--json]` | Every alias and the entity it means |
| `aliases add ALIAS CANONICAL [--store S]` | Map an alias to its entity from the next ingest |
| `aliases remove ALIAS [--store S]` | Stop mapping an alias |
| `aliases import FILE [--store S] [--apply] [--json]` | A glossary (CSV `canonical,alias[,type]` or YAML): what would change; `--apply` imports it |
| `resolve [--store S] [--source alias\|acronym\|name\|meaning]... [--judge] [--judge-max N] [--json]` | Find duplicate entities and list the groups; decide on them in Python or over HTTP |
| `legend show [--store S]` | The legend, and the types the graph holds with their counts |
| `legend set FILE\|lightrag\|none [--store S]` | Replace the legend from a YAML list of `name`, `description`, `slot`; `lightrag` for LightRAG's own types; `none` to remove it |
| `legend map OLD NEW [--store S] [--apply]` | Retype existing entities of type OLD to the legend type NEW |

## Ingest

See [Ingest documents](ingest.md) and [Runs](runs.md).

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

See [Documents](documents.md).

| Command | Does |
|---|---|
| `documents list [--store S] [--status …] [--search TEXT] [--limit N] [--json]` | Documents with status, chunks and blocks; a failed one's error under it |
| `documents show DOCUMENT [--store S] [--json]` | One document by doc id or name: catalog, status, error, entities, blocks |

`--status` takes `pending`, `parsing`, `analyzing`, `processing`, `processed`, `failed` or
`processed_with_blocks`, and can be repeated. `--search` looks in titles and source ids; `--limit`
is 10 to 200 (default 50).

## Query

See [Query a store](query.md).

```text
query QUESTION [--store S] [--mode mix|hybrid|local|global|naive|bypass]
      [--retrieve | --context] [--top-k N] [--chunk-top-k N] [--no-stream] [--json]
```

By default the answer streams, followed by its references. `--retrieve` prints the evidence
(keywords, entities, relations, references) without an answer; `--context` the assembled context.

## JSON output

`ingest`, `query`, `documents list`/`show`, `aliases list`/`import`, `resolve`, `stores repair` and
`stores import` take `--json`: the same data, as JSON on standard output, for scripts. Notes such
as "(through the server at …)" go to standard error, so the JSON stays clean.
