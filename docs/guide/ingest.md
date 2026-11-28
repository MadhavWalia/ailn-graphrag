# Ingest documents

An **ingest run** takes documents into a store and records what happened to each one.

```mermaid
flowchart TD
    docs["Documents<br/>(files, texts, a loader)"] --> name["A stable name per source;<br/>unchanged ones skipped, changed ones replaced"]
    name --> lr["LightRAG: parse, chunk, extract,<br/>merge into the graph, embed"]
    lr --> report["Run report: outcome, status,<br/>chunks, blocks per document"]
```

## Where documents come from

- **Files and folders**: `ailn-graphrag ingest ./folder` or `store.ingest_paths([...])`. LightRAG's
  parsers read them (Markdown, PDF, Word, HTML, text and more; `GET /api/v1/file-types` lists
  them). Others are reported as `unsupported`.
- **Texts**: `store.ingest_texts(texts, sources=[...])`, or `POST …/documents/text`.
- **Loaders**: `--loader files --option path=…`, or a plugin registered under the
  `ailn_graphrag.loaders` entry point (a callable taking the loader's options and returning
  `SourceDocument`s). A loader can declare its options, and the console then draws a form for it:

    ```python
    from ailn_graphrag.ingest.loaders import LoaderOption


    def load_export(options):
        """Articles from a help-center export."""
        ...


    load_export.options = [
        LoaderOption("path", "Export file", "path", "The JSON export, on this machine.", required=True),
        LoaderOption("language", "Language", "choice", choices=("en", "fr"), default="en"),
    ]
    ```

    Kinds are `text`, `path`, `number`, `yes_no` and `choice`. `GET /api/v1/loaders` lists every
    installed loader with its options.

Every document has a **source id** that names it for good (a path, a URL, an article id). From it
AILN derives the document's name and id, so ingesting the same source again updates it.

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
store, with fewer entities than it would otherwise have.

## Gateway blocks and redaction

The gateway's content filter can refuse a call. AILN records each block against its document and
chunk, never the text, and applies the **redaction policy** (`AILN_REDACT` or `--redact`):

| Policy | Behaviour |
|---|---|
| `on-block` (default) | Ingest as is; documents with blocks are retried with their text redacted, in the same run |
| `always` | Redact texts before ingest; plain-text files are read and redacted too; other files (PDF, Office) are refused |
| `never` | No redaction; blocks are recorded |

A document can also be retried redacted later: `POST …/documents/retry` with `redacted: true`.

## Update, prune, plan, retry

```bash
ailn-graphrag ingest ./articles --store help --plan     # outcomes only; nothing changes
ailn-graphrag ingest ./articles --store help --prune    # also delete documents whose files are gone
ailn-graphrag ingest --store help --retry-failed        # retry failed and unfinished documents
ailn-graphrag documents list --store help --status failed   # each failure's reason
```

Pruning is scoped to the one folder you name, so documents from other sources in the store are
never touched.
