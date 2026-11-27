# AILN GraphRAG

AILN GraphRAG turns documents into a **knowledge graph you can query**. It builds on
[LightRAG](https://github.com/HKUDS/LightRAG) 1.5, stores everything in **Postgres** (with
pgvector), and talks to models only through the **enterprise gateway**. You use it as a Python
package, from the command line, or through a server on your own machine.

<div class="grid cards" markdown>

- **Ingest and follow every document**

    Files, folders, texts or your own loaders. Each run records what happened to every document,
    including the ones the gateway blocked, and why a document failed.

- **Query with the evidence**

    Answers and retrieval with the keywords, the part of the graph that was looked at, the
    chunks, and references to your documents by title and URL.

- **Explore and edit the graph**

    Search entities, open their neighbourhoods, rename, merge and correct them.

- **Bring an existing LightRAG store**

    A store LightRAG built in a folder of JSON files moves into Postgres without a single model
    call.

</div>

## Quick start

```bash
docker compose up -d                                  # Postgres with pgvector
uv pip install -e '.[enterprise]' --group dev         # on the enterprise Mac
ailn-graphrag db migrate
ailn-graphrag doctor && ailn-graphrag gateway-check   # checks; real model calls

ailn-graphrag ingest ./docs --store help --create     # parse, chunk, extract, embed
ailn-graphrag query "how do I dispute a charge?" --store help
```

New here? Start with [Getting started](getting-started/index.md). Looking for a command or a
setting? See the [Guide](guide/index.md) and the [Reference](reference/index.md).

## How it fits together

```mermaid
flowchart LR
    you["You: Python, CLI, HTTP"] --> ailn["AILN GraphRAG"]
    ailn --> lr["LightRAG 1.5<br/>(extraction, graph, retrieval)"]
    ailn --> gw["Enterprise gateway<br/>(chat and embedding models)"]
    lr --> pg[("Postgres + pgvector")]
    ailn --> pg
```
