# Getting started

Three steps take you from a fresh checkout to answers from your own documents:

1. [Install](install.md) the package and start Postgres.
2. [Configure](configure.md) the gateway and check everything works.
3. [Build your first store](first-store.md): ingest a folder and ask it questions.

```mermaid
flowchart LR
    install["Install<br/>uv, Postgres, migrations"] --> configure["Configure<br/>CONFIG_PATH, doctor, gateway-check"]
    configure --> first["First store<br/>ingest, query"]
```
