# Install

You need **Python 3.12**, [uv](https://docs.astral.sh/uv/) and **Docker** (for Postgres).

## The package

=== "Enterprise Mac"

    The gateway (`safechain`), `ee-config`, `ee-utils` and `ee-logging` come from the internal
    Artifactory, through the `enterprise` extra:

    ```bash
    uv venv --python 3.12 .venv
    uv pip install -e '.[enterprise]' --group dev
    ```

    First point uv at Artifactory (below).

=== "Anywhere else"

    For development and tests: the enterprise packages are replaced by stubs and fake model
    clients.

    ```bash
    uv venv --python 3.12 .venv
    uv pip install -e . --group dev
    ```

### uv and Artifactory

Install with **uv, not pip**: Artifactory blocks `langchain-experimental` (a dependency of
LightRAG's API extra), and the project tells uv to leave it out, which pip can't. It only serves a
chunker AILN doesn't offer.

uv doesn't read pip's configuration. Copy your index to `~/.config/uv/uv.toml` once:

```toml
# The index from pip.conf: `pip config get global.index-url`
index-url = "https://<artifactory-host>/artifactory/api/pypi/<repo>/simple"
# Trust the corporate CA from the macOS keychain, as pip does behind the proxy.
system-certs = true
```

!!! warning "Keep credentials out of the repository"
    The index URL may carry credentials: keep `uv.toml` in your home directory, never in the
    project.

## Postgres

```bash
docker compose up -d                  # Postgres 16 with pgvector, on port 5433
ailn-graphrag db migrate              # create or update AILN's tables (schema ailn)
ailn-graphrag db status               # each migration and when it was applied
```

The host ports are chosen to run beside other local stacks: Postgres on **5433**; with
`--profile observability`, Grafana on 13000 and an OTLP collector on 14317 / 14318. LightRAG
creates its own tables when a store first opens. `docker compose down -v` deletes the data.
