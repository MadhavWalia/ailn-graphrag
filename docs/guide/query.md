# Query a store

Ask a store a question and get an **answer with its evidence**, or the evidence alone.

```mermaid
flowchart LR
    q["Question"] --> kw["Keywords<br/>(high-level, low-level)"]
    kw --> search["Search: entities,<br/>relations, chunks"]
    search --> ctx["Context"]
    ctx --> answer["Answer<br/>(model call)"]
    search --> evidence["Evidence: graph looked at,<br/>chunks, references"]
```

=== "CLI"

    ```bash
    ailn-graphrag query "how do I dispute a charge?" --store help              # a streamed answer
    ailn-graphrag query "how do I dispute a charge?" --store help --retrieve   # the evidence only
    ailn-graphrag query "how do I dispute a charge?" --store help --context    # the assembled context
    ailn-graphrag query "how do I dispute a charge?" --store help --json       # everything, as JSON
    ```

=== "Python"

    ```python
    answer = await store.answer("how do I dispute a charge?")
    retrieval = await store.retrieve("how do I dispute a charge?", mode="local", top_k=20)
    context = await store.prompt("how do I dispute a charge?", context_only=True)
    ```

=== "HTTP"

    ```bash
    curl -s -X POST http://127.0.0.1:8621/api/v1/stores/help/query/answer -H 'X-AILN-Client: me' \
      -H 'Content-Type: application/json' -d '{"query": "how do I dispute a charge?", "mode": "mix"}'
    ```

## Modes

| Mode | Searches |
|---|---|
| `mix` (default) | Entities, relations and text chunks |
| `hybrid` | Entities and relations |
| `local` | Entities and their chunks (low-level keywords) |
| `global` | Relations (high-level keywords) |
| `naive` | Text chunks only, by vector similarity |
| `bypass` | Nothing: the question goes to the model as is |

## Parameters

Queries take LightRAG's query parameters, as keyword arguments in Python and fields in the JSON
body over HTTP. Unknown names are refused.

| Parameter | Meaning |
|---|---|
| `mode` | One of the modes above |
| `top_k` | Entities (local) or relations (global) to retrieve |
| `chunk_top_k` | Text chunks to keep |
| `max_entity_tokens` · `max_relation_tokens` · `max_total_tokens` | Token budgets for each part of the context, and for all of it |
| `hl_keywords` · `ll_keywords` | Your own high-level and low-level keywords, instead of asking the model for them |
| `conversation_history` | Earlier turns, as `[{"role": "user", "content": …}, …]` |
| `response_type` | The answer's form, such as `"Multiple Paragraphs"` or `"Bullet Points"` |
| `user_prompt` | Extra instructions for how to answer |
| `enable_rerank` | Rerank the chunks; AILN configures no reranker, so this has no effect yet |

On the command line: `--mode`, `--top-k` and `--chunk-top-k`.

## Answers and evidence

Every result carries what was used to answer:

| Field | Holds |
|---|---|
| `keywords` | The high-level (themes) and low-level (names, terms) keywords searched with |
| `graph` | The entities and relations used, as a small graph |
| `entities` · `relations` · `chunks` | The parts of the context, with their descriptions and texts |
| `references` | The documents used, with their **titles and URLs** from the catalog |
| `blocked` | How many of this question's gateway calls were blocked |
| `processing` | LightRAG's counts and timings for the search |

```python
answer = await store.answer("how do I dispute a charge?")
answer.text
for ref in answer.retrieval.references:
    print(ref.reference_id, ref.document.title, ref.document.url)
```

A question LightRAG can't search with (empty, or too short) is refused before any model call
(`query_rejected`, HTTP 422).

## Streaming

```python
async for event in store.answer_stream("how do I dispute a charge?"):
    if event.kind == "delta":
        print(event.data, end="")
```

The stream yields, in order:

| Event | Data |
|---|---|
| `progress` | Each stage LightRAG reports, by name, as it starts |
| `evidence` | The retrieval, as soon as the search is done |
| `delta` | The answer, piece by piece |
| `done` | The block count and timings (first piece, total) |
| `error` | Instead of `done`, when the answer stops early; the text sent so far stands |

Pieces arrive as the gateway sends them when it streams (`AILN_LLM_STREAM=auto` checks; `on`
always streams; `off` answers whole). Over HTTP it is `POST …/query/answer/stream`, as
Server-Sent Events with the same names ([HTTP API](../reference/http-api.md#events)). The CLI
streams by default; `--no-stream` prints the answer when it is whole.

## Many questions at once

```python
results = await store.retrieve_many(questions, concurrency=16, mode="mix")
```

`retrieve_many` asks for every question's keywords in one model call and embeds all of them in one
embedding call, then searches concurrently: much cheaper than one `retrieve` per question. The
results come back in the questions' order. Over HTTP: `POST …/query/retrieve_many` with
`{"queries": [...], "concurrency": 16}`.

!!! note "Answers aren't cached"
    A repeated question is answered afresh, so answers always reflect the store as it is now,
    after any ingest or graph edit.
