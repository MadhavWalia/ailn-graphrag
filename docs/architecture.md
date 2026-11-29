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
    py --> svc["Ingest · Documents · Graph · Query · Import<br/>Aliases · Resolution · Legend"]
    svc --> reg["Store registry<br/>(a store = a LightRAG workspace)"]
    reg --> lr["LightRAG"]
    lr --> bridge["Bridge: model calls, embeddings,<br/>extraction hook"]
    bridge --> gw["Gateway clients<br/>(rate gate, retries, telemetry)"]
    lr --> pg[("Postgres: LightRAG's tables")]
    svc --> ailn[("Postgres: AILN's tables<br/>stores, runs, catalog, blocks,<br/>aliases, merges, legend")]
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

## Aliases, merges and the legend

LightRAG merges entities only when extraction gives them the same name. AILN adds, per store:

- an **alias table**, applied by an **extraction hook** in the bridge: as each chunk's extraction
  comes back, an alias is renamed to its entity before LightRAG merges it into the graph;
- a **merge log**: every merge goes through one path, records the state it changed, and adds the
  merged names as aliases, so it can be undone and later documents follow it;
- **duplicate searches**, which read LightRAG's graph and vector tables directly (no model calls,
  unless the judge is on) and keep their groups and decisions;
- a **legend**, written into LightRAG's entity types guidance, so extraction uses it from the next
  chunk; retyping existing entities changes only the graph's type property.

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
