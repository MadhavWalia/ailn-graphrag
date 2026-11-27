"""P2 — the bridge between LightRAG and AILN's gateway clients (lld/modules/p2-llm-gateway).

``lightrag_model_kwargs`` gives the ``LightRAG(...)`` arguments that make every model and embedding
call go through AILN's clients, with blocks recorded against the current ingest run (LDR-0031) and
aliases applied while chunks are extracted (C05). The engine (P5) adds storages and workspace.
"""

from __future__ import annotations

from typing import Any

from ailn_graphrag.llm import EmbeddingClient, EmbeddingSettings, GatewaySettings, ModelClient

from .embedding import (
    KNOWN_VECTORS,
    QUERY_VECTORS,
    EmbeddingStats,
    known_vectors,
    make_embedding_func,
    query_vectors,
    unmatched_vector,
)
from .hook import AliasSource, alias_key, compile_aliases, make_extraction_hook
from .llm import GatewayLlm
from .logs import NoTextInLightRagLogs, quiet_lightrag_logs
from .run import Block, RunState, current_run, doc_id_of_chunk, run_scope, sha256_hex

ROLES = ("extract", "keyword", "query")  # LightRAG's text roles; "vlm" is not used


def lightrag_model_kwargs(
    chat: ModelClient,
    embedder: EmbeddingClient,
    llm: GatewaySettings,
    embedding: EmbeddingSettings,
    *,
    aliases: AliasSource = dict,
    embedding_stats: EmbeddingStats | None = None,
) -> dict[str, Any]:
    """Model, embedding, hook and pacing arguments for ``LightRAG(...)``.

    LightRAG's own concurrency caps are set to the gateway's caps, so the adaptive rate gates
    decide the pace; its timeouts are the clients' call deadlines, so the clients do the retrying
    (LightRAG's default embedding timeout would otherwise cut a call short and halt the pipeline).
    """
    from lightrag.llm_roles import RoleLLMConfig

    return {
        "llm_model_func": GatewayLlm(chat, "lightrag"),
        "role_llm_configs": {role: RoleLLMConfig(func=GatewayLlm(chat, f"lightrag.{role}")) for role in ROLES},
        "embedding_func": make_embedding_func(embedder, embedding_stats),
        "kg_extraction_validator": make_extraction_hook(aliases),
        "llm_model_max_async": llm.max_concurrency,
        "embedding_func_max_async": embedding.max_concurrency,
        "embedding_batch_num": embedding.batch_size,
        "default_llm_timeout": int(llm.call_deadline_sec),
        "default_embedding_timeout": int(embedding.call_deadline_sec),
    }


__all__ = [
    "KNOWN_VECTORS",
    "QUERY_VECTORS",
    "ROLES",
    "AliasSource",
    "Block",
    "EmbeddingStats",
    "GatewayLlm",
    "NoTextInLightRagLogs",
    "RunState",
    "alias_key",
    "compile_aliases",
    "current_run",
    "doc_id_of_chunk",
    "known_vectors",
    "lightrag_model_kwargs",
    "make_embedding_func",
    "make_extraction_hook",
    "query_vectors",
    "quiet_lightrag_logs",
    "run_scope",
    "sha256_hex",
    "unmatched_vector",
]
