# Ingest documents

An **ingest run** takes documents into a store and records what happened to each one.

```mermaid
flowchart TD
    docs["Documents<br/>(files, texts, a loader)"] --> name["A stable name per source;<br/>unchanged ones skipped, changed ones replaced"]
    name --> redact["Redaction policy<br/>(never, always, on-block)"]
    redact --> lr["LightRAG: parse, chunk, extract,<br/>merge into the graph, embed"]
    lr --> report["Run report: outcome, status,<br/>chunks, blocks per document"]
```

## Where documents come from

### Files and folders

=== "CLI"

    ```bash
    ailn-graphrag ingest ./articles --store help                  # a folder, recursively
    ailn-graphrag ingest ./articles/fees.md ./faq.pdf --store help
    ailn-graphrag ingest ./articles --store help --no-recursive   # only the folder's own files
    ```

=== "Python"

    ```python
    report = await store.ingest_paths(["./articles"], recursive=True)
    ```

=== "HTTP"

    ```bash
    # Paths on the server's machine (it is yours: the server is local).
    curl -s -X POST http://127.0.0.1:8621/api/v1/stores/help/ingest/paths -H 'X-AILN-Client: me' \
      -H 'Content-Type: application/json' -d '{"paths": ["/Users/me/articles"], "recursive": true}'
    # Or upload files (multipart), each named by its file name:
    curl -s -X POST http://127.0.0.1:8621/api/v1/stores/help/documents/upload -H 'X-AILN-Client: me' \
      -F files=@fees.md -F files=@faq.pdf
    ```

LightRAG's parsers read the files: Markdown, PDF, Word, HTML, plain text and more.
`GET /api/v1/file-types` lists the suffixes they take; other files are reported as
`unsupported`. Hidden files and folders are skipped.

A file's **source id** is its path from the folder's parent (`articles/fees/refunds.md` for a file
under `articles`), so it stays the same wherever the folder is moved.

### Texts

=== "Python"

    ```python
    report = await store.ingest_texts(
        ["The CHC handles every chargeback.", "A fee review takes ten days."],
        sources=["kb-101", "kb-102"],
        titles=["Chargebacks", "Fee reviews"],
        urls=["https://help.example/kb-101", None],
    )
    ```

=== "HTTP"

    ```bash
    curl -s -X POST http://127.0.0.1:8621/api/v1/stores/help/documents/text -H 'X-AILN-Client: me' \
      -H 'Content-Type: application/json' \
      -d '{"texts": [{"source_id": "kb-101", "text": "The CHC handles every chargeback.", "title": "Chargebacks"}]}'
    ```

### Your own documents

`store.ingest(...)` takes any `SourceDocument`s: a **text** or a **path** (one of the two), with
a source id and, optionally, a title, a URL and fields of your own:

```python
from ailn_graphrag.ingest import SourceDocument

docs = [
    SourceDocument("kb-101", text=body, title="Chargebacks", url="https://help.example/kb-101"),
    SourceDocument("manuals/fees.pdf", path=Path("/data/manuals/fees.pdf"), title="Fee manual"),
]
report = await store.ingest(docs, source="help-center export")
```

### Loaders

A **loader** is a function that takes options and returns `SourceDocument`s. Two are built in,
`files` (`path`, `recursive`) and `text` (`texts`), and packages can add more through the
`ailn_graphrag.loaders` entry point:

```toml
# pyproject.toml of your package
[project.entry-points."ailn_graphrag.loaders"]
help-export = "my_package.loaders:load_export"
```

```python
from ailn_graphrag.ingest import SourceDocument
from ailn_graphrag.ingest.loaders import LoaderOption


def load_export(options):
    """Articles from a help-center export."""
    for article in read_export(options["path"], options.get("language", "en")):
        yield SourceDocument(article.id, text=article.body, title=article.title, url=article.url)


load_export.options = [
    LoaderOption("path", "Export file", "path", "The JSON export, on this machine.", required=True),
    LoaderOption("language", "Language", "choice", choices=("en", "fr"), default="en"),
]
```

Declared options are checked before the run: `kind` is `text`, `path` (must exist on this
machine), `number`, `yes_no` or `choice`. A loader that declares none takes any options.

=== "CLI"

    ```bash
    ailn-graphrag ingest --loader help-export --option path=./export.json --option language=en --store help
    ```

=== "Python"

    ```python
    report = await store.ingest_loader("help-export", {"path": "./export.json", "language": "en"})
    ```

=== "HTTP"

    ```bash
    curl -s http://127.0.0.1:8621/api/v1/loaders     # every installed loader, with its options
    curl -s -X POST http://127.0.0.1:8621/api/v1/stores/help/ingest -H 'X-AILN-Client: me' \
      -H 'Content-Type: application/json' -d '{"loader": "help-export", "options": {"path": "./export.json"}}'
    ```

## Names, updates and duplicates

Every document has a **source id** that names it for good (a path, a URL, an article id). From it
AILN derives the document's **name** (a readable name with a short hash, such as
`fees-c90548c6.md`) and LightRAG's **doc id**. So ingesting the same source again **updates** it:

- the same content: skipped as `unchanged`, with no model call;
- changed content: the old copy is deleted and the new one ingested, as `replaced`;
- the same content under another source id: reported as `duplicate`, and not ingested twice.

## Plan first

A plan says what an ingest would do, per document, without writing anything or calling a model:

```bash
ailn-graphrag ingest ./articles --store help --plan
```

```python
plan = await store.plan_paths(["./articles"])
plan.counts()  # {"new": 12, "unchanged": 40, "replaced": 3}
plan.to_index  # documents LightRAG would extract (each chunk costs a model call or more)
```

Over HTTP, every ingest route has a `…/plan` twin: `/ingest/paths/plan`, `/ingest/plan`.

## What a run reports

| Outcome | Meaning |
|---|---|
| `new` | Ingested for the first time |
| `replaced` | Its content changed: the old copy was deleted, the new one ingested |
| `unchanged` | Same content as last time: skipped |
| `resumed` | A previous run hadn't finished it; this one did |
| `duplicate` | The same content already exists under another source |
| `unsupported` | A file type LightRAG can't parse |
| `refused` | Not ingested under the redaction policy (see below) |
| `failed` | Could not be ingested; the error is kept with the document |
| `removed` | Pruned: its source is gone |

Next to the outcome is **LightRAG's status** (`processed`, `failed`, …). A document LightRAG
processed while the gateway **blocked** some of its calls is *processed with blocks*: it is in the
store, with fewer entities than it would otherwise have. More on reports, waiting, cancelling and
retrying in [Runs](runs.md).

## Gateway blocks and redaction

The gateway's content filter can refuse a call. AILN records each block against its document and
chunk (a hash, never the text), and applies the **redaction policy** (`AILN_REDACT`, or
`--redact` / `redact=` for one run):

| Policy | Behaviour |
|---|---|
| `on-block` (default) | Ingest as is; documents with blocks are retried with their text redacted, in the same run |
| `always` | Redact texts before ingest; plain-text files are read and redacted too; other files (PDF, Office) are `refused` |
| `never` | No redaction; blocks are recorded |

Redaction masks personal data with the enterprise redaction service (`ee-utils`), configured in
the ee-config file's `redaction:` section. A document can also be retried redacted later
([Runs](runs.md#retry)).

## Chunking

Files are chunked by LightRAG as their parsers see fit. For **texts**, you can choose LightRAG's
strategy per run (`--chunking`, `chunking=`):

| Letter | Strategy |
|---|---|
| `F` | Fixed token windows, with an overlap |
| `R` | Recursive: splits at paragraph breaks, then line breaks, then spaces, to fit the chunk size |
| `P` | Heading-aware paragraphs. It needs a document's parsed structure (Word files have one); a plain text falls back to `R` |

```python
await store.ingest_texts(texts, sources=ids, chunking="R")
```

## Update, prune, retry

```bash
ailn-graphrag ingest ./articles --store help            # again later: only changes are processed
ailn-graphrag ingest ./articles --store help --prune    # also delete documents whose files are gone
ailn-graphrag ingest --store help --retry-failed        # retry failed and unfinished documents
ailn-graphrag documents list --store help --status failed   # each failure's reason
```

Pruning is scoped to the one folder you name, so documents from other sources in the store are
never touched. In Python, `prune=True` on `ingest_paths` takes exactly one folder.

## One writer per store

A store has one writer at a time: a run waits for the store's write lock, and graph edits and
deletes wait for a run in progress. When a server is running, it owns the stores and the CLI goes
through it ([Run the server](server.md)).
