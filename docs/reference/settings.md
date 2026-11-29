# Settings

Settings come from the **environment**, then an optional `ailn.toml` in the working directory, then
the defaults. The CLI also reads `.env` in the working directory, without overriding variables that
are already set. `ailn-graphrag settings` prints every setting, its value (secrets masked) and
where it came from.

```mermaid
flowchart LR
    env["Environment<br/>(and .env for the CLI)"] --> resolved["Resolved settings"]
    toml["ailn.toml"] --> resolved
    defaults["Defaults"] --> resolved
```

## AILN

| Variable | Default | Meaning |
|---|---|---|
| `AILN_HOME` | `~/.ailn-graphrag` | Staged inputs, uploads and each store's working folder |
| `AILN_DEFAULT_STORE` | `default` | The store used when a command doesn't name one |
| `AILN_DATABASE_URL` | `postgresql://ailn:…@localhost:5433/ailn_graphrag` | Postgres for AILN and LightRAG |
| `AILN_PORT` | `8621` | The server's port; it always listens on `127.0.0.1` |
| `CONFIG_PATH` | – | The ee-config file: gateway, redaction, telemetry |
| `AILN_REDACT` | `on-block` | Redaction at ingest: `never`, `always`, `on-block` ([Ingest](../guide/ingest.md#gateway-blocks-and-redaction)) |
| `AILN_TELEMETRY` | `false` | Export traces, metrics and logs through ee-logging |
| `AILN_OTLP_ENDPOINT` | – | Development only: an OTLP collector when ee-logging is absent |
| `AILN_TRUSTSTORE` | `false` | Verify TLS against the operating system's trust store |

## The chat model

| Variable | Default | Meaning |
|---|---|---|
| `AILN_LLM_MODEL_KEY` | `3` | The model's key in the ee-config file |
| `AILN_LLM_MODEL_ID` | `gpt-5` | The model's id |
| `AILN_LLM_MAX_COMPLETION_TOKENS` | `32768` | The longest answer a call may produce |
| `AILN_LLM_TEMPERATURE` | `0.0` | Sampling temperature |
| `AILN_LLM_STREAM` | `auto` | Streamed answers: `auto` streams and falls back to a whole answer once if the gateway refuses; `on` never falls back; `off` always answers whole |
| `AILN_LLM_STRICT_SCHEMA` | `false` | Ask the gateway to enforce structured output schemas exactly |
| `AILN_LLM_INVALID_OUTPUT_ATTEMPTS` | `2` | Tries for a structured answer that doesn't parse |

## The embedding model

| Variable | Default | Meaning |
|---|---|---|
| `AILN_EMBEDDING_MODEL_KEY` | `4` | The model's key in the ee-config file |
| `AILN_EMBEDDING_MODEL_ID` | `text-embedding-3-large` | The model's id |
| `AILN_EMBEDDING_DIMENSIONS` | `3072` | Its vector size. A store keeps the model and size it was built with |
| `AILN_EMBEDDING_BATCH_SIZE` | `64` | Texts per embedding call |

## Rate, retries and deadlines

Each process has one **rate gate** per model. It starts at the start concurrency, doubles while
calls succeed, and halves on a 429, pausing for a cool-down that grows while 429s continue.

| Variable | Default | Meaning |
|---|---|---|
| `AILN_LLM_MAX_CONCURRENCY` / `AILN_LLM_START_CONCURRENCY` | `32` / `4` | Chat calls at once: the ceiling and the start |
| `AILN_LLM_REQUESTS_PER_MINUTE` | – | A fixed cap on chat calls per minute, on top of the gate |
| `AILN_LLM_RATE_LIMIT_COOLDOWN_SEC` / `…_MAX_SEC` | `5` / `60` | The pause after a 429, and its ceiling |
| `AILN_LLM_MAX_ATTEMPTS` | `4` | Tries per call (429s don't count; the deadline bounds them) |
| `AILN_LLM_BACKOFF_BASE_SEC` / `AILN_LLM_BACKOFF_MAX_SEC` | `2` / `30` | Back-off between tries |
| `AILN_LLM_ATTEMPT_TIMEOUT_SEC` | `360` | One attempt |
| `AILN_LLM_CALL_DEADLINE_SEC` | `1200` | The whole call, with its retries |
| `AILN_EMBEDDING_MAX_CONCURRENCY` / `AILN_EMBEDDING_START_CONCURRENCY` | `5` / `2` | Embedding calls at once |
| `AILN_EMBEDDING_ATTEMPT_TIMEOUT_SEC` / `AILN_EMBEDDING_CALL_DEADLINE_SEC` | `120` / `600` | One embedding attempt; the whole call |

## The ee-config file

`CONFIG_PATH` points at the enterprise configuration file, shared with other enterprise tools:

| Section | Used for |
|---|---|
| `idaas:` | Authentication to the gateway |
| `models:` | The chat model (key `3`) and the embedding model (key `4`); each with safechain's own redaction disabled, since AILN applies its own |
| `redaction:` | What redaction masks ([Ingest](../guide/ingest.md#gateway-blocks-and-redaction)) |
| `elf:` | Telemetry export, when `AILN_TELEMETRY=true` |

Start from `config/config_gpt.example.yml` in the repository.
