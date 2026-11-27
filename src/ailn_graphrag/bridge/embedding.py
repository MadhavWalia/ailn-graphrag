"""LightRAG's embedding function over AILN's embedding client (P2; ported from cfr_v2).

Declared asymmetric so LightRAG passes ``context="query"`` for query texts, and indexing is told
apart from searching. While indexing, a blocked text gets the "unmatched" unit vector (never a
zero vector: pgvector's cosine distance on zero is undefined), so one block doesn't halt LightRAG's
flush, and its SHA-256 goes to the current run (LDR-0031). A blocked query text gets the same vector
and is counted on its query's scope (LDR-0037).
"""

from __future__ import annotations

import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

import numpy as np

from ailn_graphrag.llm import EmbeddingClient, embed_allowing_blocks
from ailn_graphrag.telemetry import get_logger, record_stage

from .run import current_run

logger = get_logger(__name__)

INDEX_PURPOSE = "lightrag.index"
QUERY_PURPOSE = "lightrag.query"
EMBEDDING_TOKEN_LIMIT = 8192  # text-embedding-3-large


# Query vectors computed ahead for a batch of queries (``retrieve_many``, cfr LDR-0044): LightRAG's
# query embedding calls look here first, so a batch costs one embedding call. Per task (context).
QUERY_VECTORS: ContextVar[Mapping[str, Any] | None] = ContextVar("ailn_query_vectors", default=None)


@contextmanager
def query_vectors(vectors: Mapping[str, Any]) -> Iterator[None]:
    token = QUERY_VECTORS.set(vectors)
    try:
        yield
    finally:
        QUERY_VECTORS.reset(token)


class EmbeddingStats:
    def __init__(self) -> None:
        self.calls = 0
        self.blocked = 0
        self.query_misses = 0  # query texts not in the batch's lookup (should stay 0)


def unmatched_vector(dimensions: int) -> np.ndarray:
    """A unit vector along the first axis: it matches nothing in particular, and stays reachable
    through the graph."""
    vector = np.zeros(dimensions, dtype=np.float32)
    vector[0] = 1.0
    return vector


def make_embedding_func(embedder: EmbeddingClient, stats: EmbeddingStats | None = None):
    from lightrag.utils import EmbeddingFunc

    stats = stats or EmbeddingStats()
    unmatched = unmatched_vector(embedder.dimensions)

    async def embed(texts: list[str], context: str | None = None, **_: Any) -> np.ndarray:
        stats.calls += 1
        started = time.monotonic()
        if context == "query":
            lookup = QUERY_VECTORS.get()
            found: list[Any] = [None] * len(texts)
            missing = []
            for i, text in enumerate(texts):
                if lookup is not None and text in lookup:
                    found[i] = lookup[text]
                else:
                    missing.append(i)
            if missing:
                if lookup is not None:
                    stats.query_misses += len(missing)
                got = await embed_allowing_blocks(embedder, [texts[i] for i in missing], purpose=QUERY_PURPOSE)
                for i, vector in zip(missing, got, strict=True):
                    found[i] = vector
            record_stage("query_embedding", time.monotonic() - started)
            purpose = "query"
        else:
            found = await embed_allowing_blocks(embedder, texts, purpose=INDEX_PURPOSE)
            record_stage("embedding", time.monotonic() - started)
            purpose = "index"
        blocked = [text for text, vector in zip(texts, found, strict=True) if vector is None]
        if blocked:
            stats.blocked += len(blocked)
            run = current_run()
            for text in blocked:
                if run is not None:
                    run.embedding_blocked(text)
            logger.warning(
                "lightrag: the gateway blocked %d of %d texts to embed for %s (%d so far); they match nothing",
                len(blocked),
                len(texts),
                purpose,
                stats.blocked,
            )
        return np.asarray([unmatched if v is None else v for v in found], dtype=np.float32)

    return EmbeddingFunc(
        embedding_dim=embedder.dimensions,
        max_token_size=EMBEDDING_TOKEN_LIMIT,
        func=embed,
        supports_asymmetric=True,  # makes LightRAG pass context="query" for queries
    )
