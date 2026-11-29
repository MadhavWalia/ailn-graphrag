# Python: blocking wrappers

For scripts and notebooks: the same methods as the async API, without `await`. The wrapper runs
its own event loop in a background thread, so it also works inside a notebook's running loop.
`Store` and its `documents`, `graph`, `aliases`, `resolution` and `legend` are wrapped the same
way; streamed answers become plain iterators.

```python
from ailn_graphrag.sync import GraphRAG

with GraphRAG.from_env() as rag:
    store = rag.store("help")
    for event in store.answer_stream("how do I dispute a charge?"):
        if event.kind == "delta":
            print(event.data, end="")
    store.aliases.add("CHC", "Customer Help Center")
    job = store.resolution.start(wait=True)
```

```mermaid
flowchart LR
    script["Script or notebook"] --> sync["sync.GraphRAG<br/>(blocking)"]
    sync --> loop["Private event loop<br/>(background thread)"]
    loop --> api["GraphRAG<br/>(async)"]
```

::: ailn_graphrag.sync.GraphRAG
