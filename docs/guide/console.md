# The console

`ailn-graphrag serve`, then open **http://127.0.0.1:8621**. The console is the same API as the CLI
and Python, in a browser on your machine; it needs JavaScript for anything that changes data.

```mermaid
flowchart LR
    stores["Stores"] --> overview["Overview"]
    overview --> docs["Documents"]
    overview --> ingest["Ingest"]
    ingest --> run["Run (live)"]
    run --> doc["A document"]
    docs --> doc
    doc --> graph["Graph"]
    graph --> query["Query"]
```

## Overview

A store opens on its Overview:

- its documents by status, as one bar with the counts beneath, each linking to Documents
  filtered to that status;
- its entities, relations and chunks;
- **Needs attention**: failed documents (**Retry Failed Documents**), documents processed with
  gateway blocks, a run going, a store LightRAG fenced after an operation was cut short (**Reset
  the Store's Pipeline**, after checking the sources), or LightRAG busy with work the console didn't
  start (**Stop It**);
- the latest runs.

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
**Loader**: run an installed loader. The built-in `files` loader ingests a file or folder by its path
on this machine. A plugin that declares its options gets a form; one that doesn't takes its options
as JSON.

## Runs

Every ingest, retry and import, newest first, in views (Running, Finished, Failed). A run's page
follows it live, with LightRAG's own log; **Cancel Run** stops it. When it ends: what happened to
each document, **Retry Failed Documents** and **Retry Blocked Documents Redacted**. **Started
between** keeps the runs started in a span of days: type the dates or choose them in the calendar.

To clear out failed runs, open the **Failed** view and choose **Delete N Failed Runs**. It deletes
every run that view lists, within the dates shown. To delete just one, use **Delete This Run** on a
failed run's page. Only the run history goes: the run's list of documents, their outcomes and any
blocks. The documents stay in the store, on the Documents page, where you can retry or delete them.
Running and succeeded runs can't be deleted.

## Documents

Filter by status, search titles and source IDs, sort, select and delete or retry redacted. A
document's page says why it failed and what that usually means, and shows its chunks, the
entities and relations it added (each opens in the Graph), the gateway blocks, and its text.
**Check Sources** checks that every document still has the records LightRAG needs to delete or
re-extract it. If some are missing, it offers to rebuild them.

## Graph

Start from an entity, one of the most connected, or the whole graph. Choose the depth (hops) and
the most entities to show. Entity types have colours that stay the same across the store: the
eight most common are filled dots, the next eight hollow rings, and the rest grey. The legend names
them and hides or shows a type.

**On the canvas:**

- click an entity or a relation for its details. An entity's details open on its **Overview**
  (the description); **Source text** (the chunks it was extracted from), **Documents** and
  **Relations** are accordions below it. Relations have no direction in LightRAG, so none is shown;
- double-click an entity to load its neighbours;
- Shift+click a second entity to compare the two (their direct relations, shared neighbours and
  the shortest path in view);
- **Focus** lays out one entity's neighbours around it.

**The toolbar:** layouts (Force Atlas, Force Directed, Circular, Circle Pack, Random, Spread Out
Overlaps), rotation, zoom, fit and full screen, **View Settings** (labels, relation labels, hiding
unselected relations, dragging), and **Find in view**.

**Table view** lists the same entities and relations, sortable, paged and filterable. It is the
way through the graph with a screen reader.

**Edits:** edit, create, merge or delete entities and relations from the details panel, or New
Entity. Renaming to a name that exists offers to merge. Deletes and merges ask you to type the
name. While an ingest runs, an edit waits for it.

The Graph's other tabs:

- **Duplicates**: find duplicate entities, review each group with its evidence, and merge or mark
  them as different.
- **Merges**: merge entities yourself (search for them, pick up to 10, review them side by side,
  choose the name that stays), and every merge, with Undo.
- **Aliases**: add an alias, or import a glossary after seeing what it would change.
- **Legend**: the entity types extraction uses and their colours, and mapping the types existing
  entities have.

See [Duplicates, aliases and the legend](entity-resolution.md).

## Settings

The configuration in effect, where each value came from, with secrets masked, and the versions.
**Run Doctor** checks Python, the packages, the config file and the database, with no model calls.
**Check the Gateway** makes 6 small calls with made-up text.

## Query

Query is a conversation with the store. Ask in the box at the bottom of the page; your question
appears on the right and the answer streams in on the left, with **Stop**. Each question stays in
the conversation as a turn, with its mode, its answer, up to five sources (those the answer cites;
each `[n]` in the answer links to its source) and,
folded under it, **How the answer was found**: the keywords, the part of the graph used, the
entities, relations and chunks, and the retrieval numbers. The conversation is kept in the browser
tab until you close it or choose **New Conversation**.

The controls in the box:

- **Mode** picks how LightRAG searches (Mix, Hybrid, Local, Global, Naive) or **Bypass**, which
  skips retrieval. The menu says what each mode searches.
- **Show** picks the output: the **Answer**, or the **Retrieval**, the **Context** or the
  **Prompt**, which don't call the model.
- **Parameters** opens the retrieval numbers, keywords and extra instructions; the button counts
  how many are set. They are kept in the browser.
- **Follow up on this conversation** sends the earlier questions and answers with the next one.
  It is off unless you turn it on, so each question is answered on its own.

Under each answer: **Copy Answer**, **Copy as API Call** (that question's own request as `curl` or
Python) and **Ask in Another Mode**.

!!! tip "Keyboard"
    Everything works from the keyboard: Tab moves between controls, arrow keys move within a
    choice, Escape closes menus and dialogs. In the question box, Enter asks and Ctrl+Enter adds a
    line; `/` anywhere else puts you in the question box.
