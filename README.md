# AILN GraphRAG

LightRAG knowledge graphs as a Python package and a localhost web console: ingest documents and
watch them process, explore and edit the knowledge graph, resolve duplicate entities, and query it,
through the enterprise model gateway. Built on `lightrag-hku` 1.5.x (tested on 1.5.8).

Status: early development (milestone M0, the skeleton). Only configuration and the CLI shell exist
so far.

## Install

Python 3.12 and [uv](https://docs.astral.sh/uv/).

On the enterprise Mac (gateway, ee-config, ee-logging available from the internal index):

```bash
uv venv --python 3.12 .venv
uv pip install -e '.[enterprise]' --group dev
```

Anywhere else (development and unit tests; the enterprise packages are replaced by stubs and fake
model clients in tests):

```bash
uv venv --python 3.12 .venv
uv pip install -e . --group dev
```

## Configure

```bash
cp .env.example .env        # then fill in CONFIG_PATH on the Mac
.venv/bin/ailn-graphrag settings
```

`ailn-graphrag settings` prints every resolved setting, with secrets masked, and where each came
from: the process environment, `ailn.toml` in the working directory, or the default. `.env` is read
by the CLI only and never overrides variables already set.

| Variable | Default | Meaning |
|---|---|---|
| `AILN_HOME` | `~/.ailn-graphrag` | Staged inputs and per-store prompt profiles |
| `AILN_DEFAULT_STORE` | `default` | Store used when none is named |
| `AILN_DATABASE_URL` | `postgresql://ailn:ailn@localhost:5433/ailn_graphrag` | Postgres for AILN and LightRAG |
| `AILN_PORT` | `9621` | Console and API port; the host is always `127.0.0.1` |
| `CONFIG_PATH` | — | ee-config file (safechain, ee-logging) |
| `AILN_TELEMETRY` | `false` | Export telemetry through ee-logging |
| `AILN_OTLP_ENDPOINT` | — | Dev-only OTLP collector when ee-logging is absent |
| `AILN_REDACT` | `on-block` | Redaction at ingest: `never`, `always`, `on-block` |
| `AILN_TRUSTSTORE` | `false` | Verify TLS against the OS trust store |

## Test

```bash
.venv/bin/pytest
.venv/bin/ruff check . && .venv/bin/ruff format --check .
```
