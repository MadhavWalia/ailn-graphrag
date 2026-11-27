# Python: blocking wrappers

For scripts and notebooks: the same methods as the async API, without `await`. The wrapper runs
its own event loop in a background thread, so it also works inside a notebook's running loop.

```python
from ailn_graphrag.sync import GraphRAG

with GraphRAG.from_env() as rag:
    store = rag.store("help")
    for event in store.answer_stream("how do I dispute a charge?"):
        if event.kind == "delta":
            print(event.data, end="")
```

::: ailn_graphrag.sync.GraphRAG
