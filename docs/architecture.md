# Architecture

AILN GraphRAG wraps [LightRAG](https://github.com/HKUDS/LightRAG) 1.5 and adds what running it on
real documents needs: Postgres storage, the enterprise model gateway, a record of every run, and a
way to see and fix what went wrong.

```mermaid
flowchart TD
    subgraph ifaces["Ways in"]
        py["Python API<br/>GraphRAG / Store"]
        cli["CLI"]
        http["HTTP server<br/>127.0.0.1"]
    end
    cli -- "server running" --> http
    cli -- "no server" --> py
    http --> py
    py --> svc["Ingest · Documents · Graph · Query · Import"]
    svc --> reg["Store registry<br/>(a store = a LightRAG workspace)"]
    reg --> lr["LightRAG"]
    lr --> bridge["Bridge: model calls, embeddings,<br/>extraction hook"]
    bridge --> gw["Gateway clients<br/>(rate gate, retries, telemetry)"]
    lr --> pg[("Postgres: LightRAG's tables")]
    svc --> ailn[("Postgres: AILN's tables<br/>stores, runs, catalog, blocks")]
```

## Stores

A store is one LightRAG **workspace** in the shared Postgres database: its documents, chunks,
graph and vectors. AILN keeps a record of each store, including the embedding model it was built
with, and refuses to open it with a different one.

## Runs, the catalog and blocks

Every ingest is a **run**. For each document it records what happened (new, replaced, unchanged,
failed, …) and LightRAG's status. A **catalog** keeps what LightRAG has no place for: the real
source id, the title and the URL, so references come back as documents, not file names.

When the gateway **blocks** a call, LightRAG carries on with an empty answer. AILN's bridge notices,
works out which document and chunk it belonged to, and records it (a hash, never the text), so
those documents are reported as *processed with blocks* and can be retried redacted.

## The gateway

All model calls go through the enterprise gateway client: one **rate gate** per process (it starts
low and adapts to 429s), retries within a deadline, and telemetry that never carries content. The
bridge adapts LightRAG's model and embedding calls to it, and streams answers when the gateway
streams.

## One owner of the stores

LightRAG's pipeline state lives in the process that runs it, so only one process should write a
store. When the server runs, it owns the stores and the CLI goes through it; long work runs in the
background and is followed through its events.

## What's kept out

Document text never goes into logs, spans or metric labels. Logs carry ids, counts and AILN's own
content-free errors; a failed document's full reason is shown only to whoever asks for it.
