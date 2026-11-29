# AILN GraphRAG

AILN GraphRAG turns documents into a **knowledge graph you can query**. It builds on
[LightRAG](https://github.com/HKUDS/LightRAG) 1.5, stores everything in **Postgres** (with
pgvector), and talks to models only through the **enterprise gateway**. You use it as a Python
package, from the command line, or over HTTP from a server on your own machine.

<div class="grid cards" markdown>

- **Ingest and follow every document**

    Files, folders, texts or your own loaders. Each run records what happened to every document,
    including the ones the gateway blocked, and why a document failed.

- **Query with the evidence**

    Answers and retrieval with the keywords, the part of the graph that was looked at, the
    chunks, and references to your documents by title and URL. Batches of questions in one go.

- **Explore and correct the graph**

    Search entities, read their neighbourhoods, rename, edit, relate and delete them. Merge
    duplicates, with every merge logged and undoable.

- **Keep one name per thing**

    Aliases and glossaries rename variants as documents are extracted; duplicate searches find
    the rest, with the evidence for each group.

- **Choose the entity types**

    A legend tells extraction which types to use, and existing entities can be retyped without
    a single model call.

- **Bring an existing LightRAG store**

    A store LightRAG built in a folder of JSON files moves into Postgres without a single model
    call.

</div>

## Quick start

```bash
docker compose up -d                                  # Postgres with pgvector
uv pip install -e '.[enterprise]' --group dev         # on the enterprise Mac
ailn-graphrag db migrate
ailn-graphrag doctor && ailn-graphrag gateway-check   # checks; then real model calls

ailn-graphrag ingest ./docs --store help --create     # parse, chunk, extract, embed
ailn-graphrag query "how do I dispute a charge?" --store help
```

Or from Python:

```python
from ailn_graphrag import GraphRAG

async with GraphRAG.from_env() as rag:
    store = await rag.store("help", create=True)
    await store.ingest_paths(["./docs"])
    answer = await store.answer("how do I dispute a charge?")
    print(answer.text)
```

New here? Start with [Getting started](getting-started/index.md). Looking for a command, a method
or a route? See the [Guide](guide/index.md) and the [Reference](reference/index.md).

## A console is also available

AILN GraphRAG also ships a **web console**: the same stores, documents, runs, graph and queries in
a browser, with a graph view you can explore and edit. It is a separate component, served by the
same local server as the HTTP API:

```bash
ailn-graphrag serve           # then open http://127.0.0.1:8621
```

The server listens on `127.0.0.1` only (see [Run the server](guide/server.md)); change the port
with `--port` or `AILN_PORT`. While it runs, the CLI's store commands go through it.

## How it fits together

```mermaid
flowchart LR
    you["You: Python, CLI, HTTP"] --> ailn["AILN GraphRAG"]
    ailn --> lr["LightRAG 1.5<br/>(extraction, graph, retrieval)"]
    ailn --> gw["Enterprise gateway<br/>(chat and embedding models)"]
    lr --> pg[("Postgres + pgvector")]
    ailn --> pg
```

More in [Architecture](architecture.md).
