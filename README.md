# AILN GraphRAG

LightRAG knowledge graphs as a Python package and a localhost web console: ingest documents and
watch them process, explore and edit the knowledge graph, resolve duplicate entities, and query it,
through the enterprise model gateway. Built on `lightrag-hku` 1.5.x (tested on 1.5.8).

Status: early development. The engine and the Python API (milestone M1) are built: stores, ingest
with runs and the blocked-content ledger, documents, the knowledge graph, and query, from Python or
the command line. The web console comes next (M2 server, M3 console).

## Install

Python 3.12 and [uv](https://docs.astral.sh/uv/).

On the enterprise Mac (gateway, ee-config, ee-logging available from the internal index), first
point uv at Artifactory as described in [Using your pip configuration](#using-your-pip-configuration-artifactory),
then:

```bash
uv venv --python 3.12 .venv
uv pip install -e '.[enterprise]' --group dev
```

### Using your pip configuration (Artifactory)

Install with uv, not pip: Artifactory blocks `langchain-experimental` (a dependency of
`lightrag-hku[api]`), and `pyproject.toml` tells uv to leave it out, which pip can't. It only
serves LightRAG's semantic-vector chunker, which AILN doesn't offer.

uv does not read pip's configuration (`pip.conf`), so it won't see the Artifactory index pip uses
unless you point it there. `pip config list` shows what pip has; copy it to uv once, for all
projects, in `~/.config/uv/uv.toml`:

```toml
# The index from pip.conf: `pip config get global.index-url`
index-url = "https://<artifactory-host>/artifactory/api/pypi/<repo>/simple"
# Only if pip.conf also has an extra-index-url:
# extra-index-url = ["https://<artifactory-host>/artifactory/api/pypi/<other-repo>/simple"]

# Trust the corporate CA from the macOS keychain, as pip does behind the proxy.
system-certs = true
```

Or, for the current shell only, take the values straight from pip:

```bash
export UV_DEFAULT_INDEX="$(pip config get global.index-url)"
export UV_SYSTEM_CERTS=true
```

If `pip.conf` sets `cert = <file>` instead of relying on the keychain, use
`export SSL_CERT_FILE=<file>`; it replaces uv's default certificates entirely. If your index is
under `[install]` rather than `[global]` in `pip.conf`,
use `pip config get install.index-url`. The index URL may carry credentials, so keep `uv.toml`
in your home directory, never in the repository.

Anywhere else (development and unit tests; the enterprise packages are replaced by stubs and fake
model clients in tests):

```bash
uv venv --python 3.12 .venv
uv pip install -e . --group dev
```

## Database

Postgres with pgvector, from `docker-compose.yml` (port 5433, so it can run beside other stacks):

```bash
docker compose up -d                 # Postgres; add `--profile observability` for Tempo, Loki, Prometheus, Grafana
.venv/bin/ailn-graphrag db migrate   # create or update AILN's tables (schema `ailn`)
.venv/bin/ailn-graphrag db status    # each migration and when it was applied
```

Host ports are chosen so this stack runs beside cfr_complaints' (no shared ports): Postgres 5433;
with the observability profile, Grafana http://localhost:13000, OTLP 14317 (gRPC) / 14318 (HTTP,
set `AILN_OTLP_ENDPOINT=http://localhost:14318`), Tempo 13200, Loki 13100, Prometheus 19090. Each
can be moved with its `AILN_*_PORT` variable (see `docker-compose.yml`).

AILN's tables change only through numbered SQL files in `src/ailn_graphrag/db/migrations/`, applied
in one transaction (no Alembic). LightRAG creates and upgrades its own tables itself.
`docker compose down -v` deletes the data.

## Configure

```bash
cp .env.example .env        # then set CONFIG_PATH on the Mac
.venv/bin/ailn-graphrag settings
```

`CONFIG_PATH` points at your ee-config file (gateway, redaction, telemetry). Use an existing one,
or copy `config/config_gpt.example.yml` to `config/config_gpt.yml` (gitignored) and fill in the
`<...>` values. AILN needs both a chat model (key `3`) and an embedding model (key `4`), each with
safechain's own redaction disabled.

`ailn-graphrag settings` prints every resolved setting, with secrets masked, and where each came
from: the process environment, `ailn.toml` in the working directory, or the default. `.env` is read
by the CLI only and never overrides variables already set.

| Variable | Default | Meaning |
|---|---|---|
| `AILN_HOME` | `~/.ailn-graphrag` | Staged inputs and per-store prompt profiles |
| `AILN_DEFAULT_STORE` | `default` | Store used when none is named |
| `AILN_DATABASE_URL` | `postgresql://ailn:ailn@localhost:5433/ailn_graphrag` | Postgres for AILN and LightRAG |
| `AILN_PORT` | `8621` | Console and API port; the host is always `127.0.0.1` |
| `CONFIG_PATH` | — | ee-config file (safechain, ee-logging) |
| `AILN_TELEMETRY` | `false` | Export telemetry through ee-logging |
| `AILN_OTLP_ENDPOINT` | — | Dev-only OTLP collector when ee-logging is absent |
| `AILN_REDACT` | `on-block` | Redaction at ingest: `never`, `always`, `on-block` |
| `AILN_TRUSTSTORE` | `false` | Verify TLS against the OS trust store |

The model gateway client reads `AILN_LLM_<FIELD>` and `AILN_EMBEDDING_<FIELD>` the same way
(environment over `ailn.toml`), for example `AILN_LLM_MODEL_KEY` (`3`), `AILN_LLM_MODEL_ID` (`gpt-5`),
`AILN_LLM_MAX_CONCURRENCY` (`32`), `AILN_EMBEDDING_MODEL_KEY` (`4`), `AILN_EMBEDDING_DIMENSIONS`
(`3072`). `ailn-graphrag settings` lists them all with their values and sources.

## Check the setup

```bash
.venv/bin/ailn-graphrag doctor          # packages, ee-config file, libraries, database; no model calls
.venv/bin/ailn-graphrag gateway-check   # a few real chat and embedding calls with synthetic text
```

`doctor` lists every setting, then one line per check (`[PASS]`, `[FAIL]` with what to do, `[INFO]`)
and exits non-zero if anything required fails. `gateway-check` needs the enterprise packages and
`CONFIG_PATH`; `gateway-check --embeddings-load` instead measures the embedding model at an
ingest's load (about two minutes) and suggests an attempt timeout.

## Use it from the command line

```bash
.venv/bin/ailn-graphrag stores create chc --label "Help center"
.venv/bin/ailn-graphrag ingest ./docs --store chc --plan            # what would happen; nothing changes
.venv/bin/ailn-graphrag ingest ./docs --store chc                   # parse, chunk, extract, embed
.venv/bin/ailn-graphrag ingest ./docs --store chc --prune           # and delete what ./docs no longer has
.venv/bin/ailn-graphrag ingest --store chc --loader files --option path=./handbook.pdf   # any installed loader
.venv/bin/ailn-graphrag query "how do I dispute a charge?" --store chc            # streamed answer
.venv/bin/ailn-graphrag query "how do I dispute a charge?" --store chc --retrieve # evidence only
.venv/bin/ailn-graphrag stores delete chc --yes
```

`ingest` prints one line per document (what happened, LightRAG's status, blocks) and exits 1 when a
document failed; `--json` gives the whole report. Ingesting the same folder again skips what hasn't
changed and replaces what has. `--redact never|always|on-block` overrides `AILN_REDACT`. Without
`--store`, commands use `AILN_DEFAULT_STORE`. Until the server exists the CLI opens the stores
itself, so run one ingest per store at a time.

## Run the server

```bash
.venv/bin/ailn-graphrag serve           # the console at http://127.0.0.1:8621, API docs at /api/docs
```

The console is being built (M3). So far: Stores (create, rename, clear, delete), **Import a
LightRAG Folder**, **Ingest** (upload files or a folder, or paste a text; you see what will
happen to each document before anything is written) **Runs** (every run with its documents,
followed live with LightRAG's log; cancel, retry failed, retry blocked documents redacted) and
**Documents** (filter, search, sort, delete; each document with why it failed, its chunks,
entities, relations, gateway blocks and text) and **Query** (the answer streamed with Stop, or
the retrieval, context or prompt; with how the answer was found). It needs JavaScript for anything that changes
data.

It listens on 127.0.0.1 only, with no login (anything that changes data needs the
`X-AILN-Client` header from scripts, or the console's token). While it runs, the CLI's store
commands go through it, so only one process works on the stores; they print `(through the server
at …)`. Port 8621 is clear of LightRAG's own server (9621) and cfr_complaints' console (8765); set
`AILN_PORT` or `serve --port` to change it.

## Bring in an existing LightRAG store

A store LightRAG built in a folder of JSON files (its default storages: `kv_store_*.json`,
`vdb_*.json`, `graph_chunk_entity_relation.graphml`), such as the CHC example's, copies into a new
Postgres store with no LLM calls:

```bash
.venv/bin/ailn-graphrag stores import ./src/data/stores/lightrag --store chc --create --plan   # what it would do
.venv/bin/ailn-graphrag stores import ./src/data/stores/lightrag --store chc --create
```

Every document gets AILN's name for it (the catalog keeps the old file name as its source, and the
title and URL from its `# Title` and `Source:` lines). When the folder's vectors have the size AILN
embeds with, they are reused and the gateway isn't called at all; otherwise (or with `--re-embed`)
they are computed again, embedding calls only. Progress shows phase by phase; an import that stops
continues where it left off when run again. From Python: `await rag.import_lightrag(folder, "chc",
create=True, progress=print)`.

## Use it from Python

```python
from ailn_graphrag import GraphRAG

async with GraphRAG.from_env() as rag:
    store = await rag.store("chc", create=True)
    run = await store.ingest_paths(["./docs"])
    print(run.counts())  # {"processed": 41, "processed with blocks": 1}
    answer = await store.answer("how do I dispute a charge?")
    print(answer.text, [r.document.title for r in answer.retrieval.references])
    hits = await store.retrieve_many(questions)  # one keyword and one embedding call per batch
    entity = await store.graph.entity("Chargeback")
    page = await store.documents.list(statuses=["failed"])
```

In a notebook or a script without `asyncio`, use the blocking twin, which runs its own event loop:

```python
from ailn_graphrag.sync import GraphRAG

with GraphRAG.from_env() as rag:
    store = rag.store("chc")
    for event in store.answer_stream("how do I dispute a charge?"):
        if event.kind == "delta":
            print(event.data, end="")
```

## Documentation

The user documentation (guide, Python and HTTP reference, architecture) is a Zensical site in
`docs/`:

```bash
uv pip install -e . --group docs
.venv/bin/zensical serve              # http://localhost:8000
.venv/bin/zensical build --strict     # into site/
```

## Test

```bash
.venv/bin/pytest
.venv/bin/ruff check . && .venv/bin/ruff format --check .
```

The console's browser tests need Chromium once: `.venv/bin/playwright install chromium` (they are
skipped without it). The tests in `tests/db/` need the Postgres above (they create and drop their own databases) and are
skipped when it isn't running. Point them elsewhere with
`AILN_TEST_ADMIN_DATABASE_URL=postgresql://user:password@host:port/postgres`.
