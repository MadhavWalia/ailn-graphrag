"""The only module that imports LightRAG's server-side helpers (P5, LDR-0017, LD-01).

``lightrag.api`` is LightRAG's server package, with no stable-API promise: its ingest helpers
(``pipeline_enqueue_file``, ``pipeline_index_texts``, ``TextChunkingConfig``) read ``global_args``,
which ``initialize_config`` parses from ``sys.argv`` (so argv is hidden while it runs). Contract
tests pin what AILN relies on here. Importing ``lightrag.api`` logs a TOKEN_SECRET warning through
the ``lightrag`` logger (LD-14); the logger is quietened first.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from ailn_graphrag.bridge import quiet_lightrag_logs

_config_ready = False


def _ready() -> None:
    global _config_ready
    if _config_ready:
        return
    import lightrag.utils  # noqa: F401 - importing it resets the lightrag logger to INFO, so first

    quiet_lightrag_logs()
    from lightrag.api import config as api_config

    argv, sys.argv = sys.argv, sys.argv[:1]
    try:
        api_config.initialize_config()
    finally:
        sys.argv = argv
    _config_ready = True


def source_name(name: str) -> str:
    """The name LightRAG keeps for a source: its file name (LD-17)."""
    _ready()
    from lightrag.api.routers.document_routes import normalize_file_path

    return normalize_file_path(name)


def doc_id_for(name: str) -> str:
    """The doc id LightRAG gives a source called ``name`` (LDR-0032): MD5 of its kept name."""
    from lightrag.utils import compute_mdhash_id

    return compute_mdhash_id(source_name(name), prefix="doc-")


async def enqueue_file(rag: Any, path: Path, track_id: str) -> bool:
    """Queue a staged file for LightRAG's parsers (the WebUI upload path)."""
    _ready()
    from lightrag.api.routers.document_routes import pipeline_enqueue_file

    ok, _ = await pipeline_enqueue_file(rag, path, track_id)
    return bool(ok)


async def index_texts(rag: Any, texts: list[str], names: list[str], track_id: str, chunking: str | None = None) -> None:
    """Queue raw texts under their unique names, with a chunking strategy (``F``, ``R``, ``P``; not
    ``V``, LDR-0028)."""
    _ready()
    from lightrag.api.routers.document_routes import TextChunkingConfig, pipeline_index_texts

    config = TextChunkingConfig(strategy=_STRATEGIES[chunking], params={}) if chunking else None
    await pipeline_index_texts(rag, texts, file_sources=names, track_id=track_id, chunking=config)


async def retry_failed(rag: Any) -> None:
    """Reset every FAILED document to PENDING and process them, as LightRAG's
    ``/documents/reprocess_failed`` does (``document_routes.py:7196``, LD-28): a manual-retry request
    is published to the workspace's pipeline ingress, and the next processing pass resets FAILED
    documents (all of them; there is no per-document retry) and processes them. Refused while the
    workspace needs recovery or a clear is dropping its storages."""
    import uuid

    from lightrag.kg.shared_storage import (
        commit_manual_retry_request,
        get_namespace_data,
        get_namespace_lock,
        get_pipeline_ingress,
    )

    status = await get_namespace_data("pipeline_status", workspace=rag.workspace)
    lock = get_namespace_lock("pipeline_status", workspace=rag.workspace)
    ingress = await get_pipeline_ingress(rag.workspace)
    refusal = await commit_manual_retry_request(status, lock, ingress, uuid.uuid4().hex, {})
    if refusal is not None:
        raise RuntimeError(f"LightRAG refused the retry: {refusal}")
    await rag.apipeline_process_enqueue_documents()


async def request_cancel(rag: Any) -> bool:
    """Ask LightRAG's running pipeline to stop, as its ``/documents/cancel_pipeline`` does
    (``document_routes.py:7655-7700``): the pipeline stops at its next checkpoint and marks the
    documents it hadn't finished failed. False when the pipeline isn't busy."""
    from lightrag.kg.shared_storage import get_namespace_data, get_namespace_lock

    status = await get_namespace_data("pipeline_status", workspace=rag.workspace)
    async with get_namespace_lock("pipeline_status", workspace=rag.workspace):
        if not status.get("busy", False):
            return False
        status.update({"cancellation_requested": True, "latest_message": "Pipeline cancellation requested by user"})
    return True


def supported_suffixes() -> frozenset[str]:
    """Dotted, lower-case suffixes LightRAG parses without a filename hint, derived as its own
    ``DocumentManager.supported_extensions`` does (``document_routes.py:1461``): the suffixes of the
    usable parser engines, each kept only if the engine it routes to can parse it."""
    _ready()
    from lightrag.parser.registry import available_engine_suffixes
    from lightrag.parser.routing import parser_engine_supports_suffix, resolve_file_parser_engine

    return frozenset(
        f".{s}"
        for s in available_engine_suffixes()
        if parser_engine_supports_suffix(resolve_file_parser_engine(f"x.{s}"), s)
    )


# AILN's letters (the console's and the CLI's) to LightRAG's strategy names; "V" is left out (LDR-0028).
_STRATEGIES = {"F": "fixed_token", "R": "recursive_character", "P": "paragraph_semantic"}
CHUNKING_STRATEGIES = tuple(_STRATEGIES)
