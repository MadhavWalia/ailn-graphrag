# The console

`ailn-graphrag serve`, then open **http://127.0.0.1:8621**. The console is the same API as the CLI
and Python, in a browser on your machine; it needs JavaScript for anything that changes data.

```mermaid
flowchart LR
    stores["Stores"] --> docs["Documents"]
    docs --> ingest["Ingest"]
    ingest --> run["Run (live)"]
    run --> doc["A document"]
    docs --> doc
    doc --> query["Query"]
```

## Stores

Create a store, rename its label, clear it (keeps the store and its run history) or delete it;
clearing and deleting ask you to type the store's name. **Import a LightRAG Folder** checks the
folder first and shows what it holds, whether its vectors are reused (no model calls) or computed
again, and anything to watch, before you start.

## Ingest

**Files**: choose files or a folder, or drop them. Files LightRAG can't read are flagged. **Check
What Will Happen** uploads them and shows, for each document, whether it is new, replaced,
unchanged, a duplicate or unreadable; nothing is written and no model is called until **Start
Ingest**. A file from a folder is named by its path inside the folder, so uploading the folder
again updates it. **Text**: one text under a source ID, with its title, URL and chunking.

## Runs

Every ingest, retry and import, newest first, in views (Running, Finished, Failed). A run's page
follows it live, with LightRAG's own log; **Cancel Run** stops it. When it ends: what happened to
each document, **Retry Failed Documents** and **Retry Blocked Documents Redacted**.

## Documents

Filter by status, search titles and source IDs, sort, select and delete or retry redacted. A
document's page says why it failed and what that usually means, and shows its chunks, the
entities and relations it added, the gateway blocks, and its text.

## Query

Ask a question; the answer streams in, with **Stop**. Or show the **Retrieval**, the **Context**
or the **Prompt** without asking the model. Under the answer, **How the answer was found**: the
keywords, the part of the graph used, the entities, relations and chunks, the references and the
retrieval numbers. **Copy as API Call** turns a working question into a `curl` or Python call.

!!! tip "Keyboard"
    Everything works from the keyboard: Tab moves between controls, arrow keys move within a
    choice, Escape closes menus and dialogs, Ctrl+Enter asks a question.
