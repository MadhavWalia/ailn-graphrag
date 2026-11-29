# Configure

Settings come from the **environment**, then an optional `ailn.toml` in the working directory,
then the defaults. The CLI also reads `.env` in the working directory, without overriding variables
that are already set.

```bash
cp .env.example .env              # then set CONFIG_PATH
ailn-graphrag settings            # every setting, its value (secrets masked) and where it came from
```

## The gateway

`CONFIG_PATH` points at your **ee-config file**: the gateway (`idaas:`, `models:`), redaction
(`redaction:`) and telemetry (`elf:`). Use an existing one or copy
`config/config_gpt.example.yml`. AILN needs a **chat model** (key `3`) and an **embedding model**
(key `4`), each with safechain's own redaction disabled: AILN applies its own.

## Check it

```bash
ailn-graphrag doctor          # packages, the ee-config file, libraries, the database (no model calls)
ailn-graphrag gateway-check   # a few real chat and embedding calls with synthetic text
```

`gateway-check` also reports whether the gateway **streams** answers (`AILN_LLM_STREAM`).

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `AILN_HOME` | `~/.ailn-graphrag` | Staged inputs, uploads, store working folders |
| `AILN_DEFAULT_STORE` | `default` | Store used when a command doesn't name one |
| `AILN_DATABASE_URL` | `postgresql://ailn:…@localhost:5433/ailn_graphrag` | Postgres for AILN and LightRAG |
| `AILN_PORT` | `8621` | The server's port; it always listens on 127.0.0.1 |
| `CONFIG_PATH` | – | The ee-config file |
| `AILN_TELEMETRY` | `false` | Export traces, metrics and logs through ee-logging |
| `AILN_OTLP_ENDPOINT` | – | Development only: an OTLP collector when ee-logging is absent |
| `AILN_REDACT` | `on-block` | Redaction at ingest: `never`, `always`, `on-block` |
| `AILN_TRUSTSTORE` | `false` | Verify TLS against the OS trust store |

The gateway clients take `AILN_LLM_*` and `AILN_EMBEDDING_*` settings:

| Variable | Default | Meaning |
|---|---|---|
| `AILN_LLM_MODEL_KEY` / `AILN_LLM_MODEL_ID` | `3` / `gpt-5` | The chat model |
| `AILN_LLM_MAX_CONCURRENCY` / `AILN_LLM_START_CONCURRENCY` | `32` / `4` | Calls at once: starts low, doubles on success, halves on a 429 |
| `AILN_LLM_ATTEMPT_TIMEOUT_SEC` / `AILN_LLM_CALL_DEADLINE_SEC` | `360` / `1200` | One attempt; the whole call with its retries |
| `AILN_LLM_STREAM` | `auto` | Streamed answers: `auto`, `on`, `off` |
| `AILN_EMBEDDING_MODEL_KEY` / `AILN_EMBEDDING_MODEL_ID` | `4` / `text-embedding-3-large` | The embedding model |
| `AILN_EMBEDDING_DIMENSIONS` | `3072` | Its vector size (a store keeps the size it was built with) |
| `AILN_EMBEDDING_BATCH_SIZE` | `64` | Texts per embedding call |
| `AILN_EMBEDDING_MAX_CONCURRENCY` / `AILN_EMBEDDING_START_CONCURRENCY` | `5` / `2` | As for chat |

Every setting, with retries, back-off and cool-downs, is in [Settings](../reference/settings.md);
`ailn-graphrag settings` shows the values in effect.
