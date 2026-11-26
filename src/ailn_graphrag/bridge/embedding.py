"""LightRAG's embedding function over AILN's embedding client (P2; ported from cfr_v2).

Declared asymmetric so LightRAG passes ``context="query"`` for query texts, and indexing is told
apart from searching. While indexing, a blocked text gets the "unmatched" unit vector (never a
zero vector: pgvector's cosine distance on zero is undefined), so one block doesn't halt LightRAG's
flush, and its SHA-256 goes to the current run (LDR-0031).
"""

from __future__ import annotations

import time
from typing import Any

import numpy as np

from ailn_graphrag.llm import EmbeddingClient, embed_allowing_blocks
from ailn_graphrag.telemetry import get_logger, record_stage

from .run import current_run

logger = get_logger(__name__)

INDEX_PURPOSE = "lightrag.index"
QUERY_PURPOSE = "lightrag.query"
EMBEDDING_TOKEN_LIMIT = 8192  # text-embedding-3-large


class EmbeddingStats:
    def __init__(self) -> None:
        self.calls = 0
        self.blocked = 0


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
            vectors = await embedder.embed(texts, purpose=QUERY_PURPOSE)
            record_stage("query_embedding", time.monotonic() - started)
            return np.asarray(vectors, dtype=np.float32)
        found = await embed_allowing_blocks(embedder, texts, purpose=INDEX_PURPOSE)
        record_stage("embedding", time.monotonic() - started)
        blocked = [text for text, vector in zip(texts, found, strict=True) if vector is None]
        if blocked:
            stats.blocked += len(blocked)
            run = current_run()
            for text in blocked:
                if run is not None:
                    run.embedding_blocked(text)
            logger.warning(
                "lightrag: the gateway blocked %d of %d texts to embed (%d so far); vector search won't find them",
                len(blocked),
                len(texts),
                stats.blocked,
            )
        return np.asarray([unmatched if v is None else v for v in found], dtype=np.float32)

    return EmbeddingFunc(
        embedding_dim=embedder.dimensions,
        max_token_size=EMBEDDING_TOKEN_LIMIT,
        func=embed,
        supports_asymmetric=True,  # makes LightRAG pass context="query" for queries
    )
