"""Build a LightRAG file store (JSON KV, nano-vectordb, NetworkX GraphML) with AILN's fake models.

Run as a script (``python -I build_file_store.py <out> <dims> <n_docs>``) so the file storages'
libraries load in a child process, never in the test process (LD-12).
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from ailn_graphrag.bridge import lightrag_model_kwargs
from ailn_graphrag.llm import EmbeddingSettings, FakeEmbeddingClient, FakeModelClient, GatewaySettings
from tests.lightrag_fakes import lightrag_responder

ARTICLES = [
    ("disputes.json", "Disputes", "The CHC handles every Chargeback for the Merchant."),
    ("cards.json", "Cards", "A Card Dispute starts with the Merchant and the Chargeback."),
    ("fees.json", "Fees", "The Customer Help Center reviews a Chargeback fee for the Merchant."),
    ("closing.json", "Closing", "The CHC closes a Card Dispute once the Merchant answers."),
]


async def build(out: str, dims: int, n_docs: int) -> None:
    from lightrag import LightRAG

    rag = LightRAG(
        working_dir=out,
        **lightrag_model_kwargs(
            FakeModelClient(responder=lightrag_responder()),
            FakeEmbeddingClient(dimensions=dims),
            GatewaySettings(),
            EmbeddingSettings(dimensions=dims),
        ),
    )
    await rag.initialize_storages()
    articles = (ARTICLES * (n_docs // len(ARTICLES) + 1))[:n_docs]
    texts = [
        f"# {title} {i}\nSource: https://help.example/{i}\n\n{body}" for i, (_, title, body) in enumerate(articles)
    ]
    names = [f"{i:03d}-{name}" for i, (name, _, _) in enumerate(articles)]
    await rag.ainsert(texts, file_paths=names)
    # A second attempt at the first document leaves a dup-* record, as repeated ingests did in the
    # CHC store (100,717 status records for 8,207 documents).
    await rag.ainsert(texts[:1], file_paths=names[:1])
    await rag.finalize_storages()


if __name__ == "__main__":
    asyncio.run(build(sys.argv[1], int(sys.argv[2]), int(sys.argv[3])))
