# Query a store

```bash
ailn-graphrag query "how do I dispute a charge?" --store help
```

## Modes

| Mode | Searches |
|---|---|
| `mix` (default) | Entities, relations and text chunks |
| `hybrid` | Entities and relations |
| `local` | Entities and their chunks (low-level keywords) |
| `global` | Relations (high-level keywords) |
| `naive` | Text chunks only |
| `bypass` | Nothing: the question goes to the model as is |

## Answers and evidence

Every result carries what was used to answer:

- **Keywords**: the high-level (themes) and low-level (names, terms) keywords searched with.
- **The graph looked at**: the entities and relations used, as a small graph.
- **Chunks**: the passages used.
- **References**: the documents, with their **titles and URLs**.
- **Blocks**: how many gateway calls were blocked for this question.

```python
answer = await store.answer("how do I dispute a charge?")
answer.text
[r.document.title for r in answer.retrieval.references]
```

`store.retrieve(...)` returns the same evidence without an answer; `store.prompt(...,
context_only=True)` the assembled context.

## Streaming

`store.answer_stream(...)` (and `POST …/query/answer/stream`) yields `progress` (each stage),
`evidence`, the answer in `delta` pieces, then `done` (with timings) or `error`. Pieces arrive as
the gateway sends them when it streams (`AILN_LLM_STREAM=auto`); an answer cut off part-way keeps
the text sent so far and ends with an `error`.

## Many questions at once

```python
results = await store.retrieve_many(questions)
```

`retrieve_many` asks for every question's keywords in one model call and embeds all of them in one
embedding call, then searches concurrently: much cheaper than one `retrieve` per question.

!!! note "Answers aren't cached"
    A repeated question is answered afresh, so answers always reflect the store as it is now, after
    any ingest or graph edit.
