"""The store registry (P5, LDR-0018): stores are LightRAG workspaces in one Postgres database.

A store's record lives in ``ailn.store``; its LightRAG instance is opened on first use and kept
until ``close()``. Opening refuses a store whose embedding model or dimensions differ from this
process's settings: mixing vector spaces silently would corrupt search (LightRAG's fix for a
changed model is ``lightrag-rebuild-vdb``).

LightRAG reads its Postgres connection from ``POSTGRES_*`` once per process (a singleton client),
and resolves staged files as ``INPUT_DIR/<workspace>/<name>`` (LD-19). The registry exports both
before the first store opens, and refuses a second registry pointed at a different database in the
same process.
"""

from __future__ import annotations

import asyncio
import importlib.metadata
import os
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import asyncpg

from ailn_graphrag import __version__
from ailn_graphrag.bridge import EmbeddingStats, lightrag_model_kwargs, quiet_lightrag_logs
from ailn_graphrag.config import STORE_NAME, Settings, lightrag_environment
from ailn_graphrag.llm import EmbeddingClient, ModelClient

STORAGES = {  # Postgres only (LDR-0012); PGTableGraphStorage, not the deprecated PGGraphStorage (LD-08)
    "kv_storage": "PGKVStorage",
    "vector_storage": "PGVectorStorage",
    "graph_storage": "PGTableGraphStorage",
    "doc_status_storage": "PGDocStatusStorage",
}

_exported_database: str | None = None  # LightRAG's Postgres client is per process


class StoreNotFoundError(LookupError):
    pass


class StoreExistsError(ValueError):
    pass


class StoreBusyError(RuntimeError):
    """An ingest or another write holds the store."""


class StoreMismatchError(RuntimeError):
    """The store was built with another embedding model or size than this process uses."""


@dataclass(frozen=True)
class StoreRecord:
    """A store: its ``name`` and ``label``, the embedding model and vector size it was built with,
    its chunking, the AILN and LightRAG versions that created it, and when."""

    name: str
    label: str
    embedding_model: str
    embedding_dimensions: int
    chunking: dict[str, Any]
    legend_profile: str | None
    ailn_version: str
    lightrag_version: str
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_row(cls, row: asyncpg.Record) -> StoreRecord:
        import json

        chunking = row["chunking"]
        return cls(
            name=row["name"],
            label=row["label"],
            embedding_model=row["embedding_model"],
            embedding_dimensions=row["embedding_dimensions"],
            chunking=json.loads(chunking) if isinstance(chunking, str) else dict(chunking),
            legend_profile=row["legend_profile"],
            ailn_version=row["ailn_version"],
            lightrag_version=row["lightrag_version"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )


@dataclass
class OpenStore:
    record: StoreRecord
    rag: Any  # lightrag.LightRAG
    input_dir: Path
    # Held by ingest and destructive operations: one pipeline per store in this process (LD-02, LD-05).
    write_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    embedding_stats: EmbeddingStats = field(default_factory=EmbeddingStats)


def lightrag_version() -> str:
    return importlib.metadata.version("lightrag-hku")


class StoreRegistry:
    def __init__(self, settings: Settings, pool: asyncpg.Pool, chat: ModelClient, embedder: EmbeddingClient) -> None:
        self.settings = settings
        self.pool = pool
        self.chat = chat
        self.embedder = embedder
        self._open: dict[str, OpenStore] = {}
        self._opening = asyncio.Lock()
        # Each store's aliases ({alias: canonical}), read by the extraction hook for every chunk
        # (C05); loaded when the store opens and reloaded after every change.
        self._aliases: dict[str, dict[str, str]] = {}

    # --- records ----------------------------------------------------------------------------------

    async def create(self, name: str, label: str = "") -> StoreRecord:
        if not STORE_NAME.fullmatch(name):
            raise ValueError(f"store names are 1–63 of a-z, 0-9 and '-', not starting or ending with '-'; got {name!r}")
        emb = self.settings.embedding
        try:
            row = await self.pool.fetchrow(
                "INSERT INTO ailn.store (name, label, embedding_model, embedding_dimensions,"
                " ailn_version, lightrag_version) VALUES ($1, $2, $3, $4, $5, $6) RETURNING *",
                name,
                label,
                emb.model_id,
                emb.dimensions,
                __version__,
                lightrag_version(),
            )
        except asyncpg.UniqueViolationError:
            raise StoreExistsError(f"store {name!r} already exists") from None
        return StoreRecord.from_row(row)

    async def list(self) -> list[StoreRecord]:
        return [StoreRecord.from_row(r) for r in await self.pool.fetch("SELECT * FROM ailn.store ORDER BY name")]

    async def get(self, name: str) -> StoreRecord:
        row = await self.pool.fetchrow("SELECT * FROM ailn.store WHERE name = $1", name)
        if row is None:
            raise StoreNotFoundError(f"no store named {name!r}")
        return StoreRecord.from_row(row)

    # --- LightRAG instances -----------------------------------------------------------------------

    async def open(self, name: str) -> OpenStore:
        """The store's LightRAG, opened on first use and kept until ``close()``."""
        if name in self._open:
            return self._open[name]
        async with self._opening:
            if name in self._open:
                return self._open[name]
            record = await self.get(name)
            self._check_embedding(record)
            self._export_environment()
            quiet_lightrag_logs()
            from lightrag import LightRAG

            home = self.settings.home
            working_dir = home / "stores" / name
            input_dir = home / "inputs" / name  # LightRAG looks in INPUT_DIR/<workspace> (LD-19)
            working_dir.mkdir(parents=True, exist_ok=True)
            input_dir.mkdir(parents=True, exist_ok=True)
            stats = EmbeddingStats()
            await self.reload_aliases(name)
            rag = LightRAG(
                working_dir=str(working_dir),
                workspace=name,
                **STORAGES,
                # Queries are never cached: LightRAG keys a cached answer on the question and the
                # parameters, not on what was retrieved, so it would outlive an ingest or an edit
                # (LDR-0037). Extraction caching stays on: deletes rebuild from it (LD-23).
                enable_llm_cache=False,
                enable_llm_cache_for_entity_extract=True,
                **lightrag_model_kwargs(
                    self.chat,
                    self.embedder,
                    self.settings.llm,
                    self.settings.embedding,
                    aliases=lambda store=name: self._aliases.get(store, {}),
                    embedding_stats=stats,
                ),
            )
            await rag.initialize_storages()
            self._open[name] = OpenStore(record, rag, input_dir, embedding_stats=stats)
            await self.apply_legend(name)
            return self._open[name]

    async def update_label(self, name: str, label: str) -> StoreRecord:
        row = await self.pool.fetchrow(
            "UPDATE ailn.store SET label = $2, updated_at = now() WHERE name = $1 RETURNING *", name, label
        )
        if row is None:
            raise StoreNotFoundError(f"no store named {name!r}")
        record = StoreRecord.from_row(row)
        if name in self._open:
            self._open[name].record = record
        return record

    async def clear(self, name: str, *, delete_llm_cache: bool = False) -> None:
        """Empty a store and keep it: every LightRAG storage of its workspace (the model-call cache
        too only with ``delete_llm_cache``, as LightRAG's own clear), its catalog and staged files.
        Runs and blocks stay as history. Refused while it is busy (M2 step 2)."""
        store = await self._exclusive(name)
        async with store.write_lock:
            await _drop_storages(name, store.rag, drop_cache=delete_llm_cache)
        await self.pool.execute("DELETE FROM ailn.document WHERE store = $1", name)
        # The graph's history goes with the graph; aliases and the legend are the store's settings.
        await self.pool.execute("DELETE FROM ailn.merge_log WHERE store = $1", name)
        await self.pool.execute("DELETE FROM ailn.resolution_job WHERE store = $1", name)
        await asyncio.to_thread(shutil.rmtree, store.input_dir, True)
        store.input_dir.mkdir(parents=True, exist_ok=True)

    async def delete(self, name: str) -> None:
        """Delete a store for good: its LightRAG data (every storage of its workspace, the model-call
        cache last, as LightRAG's own clear does), its catalog, runs and blocks, and its folders.
        Refused while a run of it is running or its write lock is held (LDR-0035)."""
        store = await self._exclusive(name)
        async with store.write_lock:
            await _drop_storages(name, store.rag, drop_cache=True)
            self._open.pop(name, None)
            await store.rag.finalize_storages()
        await self.pool.execute("DELETE FROM ailn.store WHERE name = $1", name)
        home = self.settings.home
        for folder in (home / "stores" / name, home / "inputs" / name):
            await asyncio.to_thread(shutil.rmtree, folder, True)

    async def close(self) -> None:
        """Close every open store (``finalize_storages``), even if one fails; then re-raise the first."""
        errors = []
        for name in list(self._open):
            store = self._open.pop(name)
            try:
                await store.rag.finalize_storages()
            except Exception as exc:  # noqa: BLE001 - close the rest first
                errors.append(exc)
        if errors:
            raise errors[0]

    async def _exclusive(self, name: str) -> OpenStore:
        """The open store, refusing while a run of it is running or its write lock is held."""
        await self.get(name)
        running = await self.pool.fetchval(
            "SELECT count(*) FROM ailn.ingest_run WHERE store = $1 AND status = 'running'", name
        )
        if running:
            raise StoreBusyError(f"store {name!r} has {running} ingest run(s) running; wait for them or cancel them")
        store = await self.open(name)
        if store.write_lock.locked():
            raise StoreBusyError(f"store {name!r} is being written to")
        return store

    async def apply_legend(self, name: str) -> None:
        """Give the open store's LightRAG its legend as ``entity_types_guidance`` (or LightRAG's
        default when it has none). LightRAG's ``addon_params`` notices the change and rebuilds its
        prompt profile before the next extraction (``lightrag.py:1640``, LDR-0057)."""
        store = self._open.get(name)
        if store is None:
            return
        from ailn_graphrag.entity.legend import LegendType, guidance

        rows = await self.pool.fetch(
            "SELECT name, description FROM ailn.legend_type WHERE store = $1 ORDER BY position", name
        )
        params = store.rag.addon_params
        if rows:
            params["entity_types_guidance"] = guidance([LegendType(r["name"], r["description"]) for r in rows])
        else:
            params.pop("entity_types_guidance", None)

    async def reload_aliases(self, name: str) -> dict[str, str]:
        """Read the store's alias table into the map the extraction hook uses (from the next chunk)."""
        rows = await self.pool.fetch("SELECT alias, canonical FROM ailn.alias WHERE store = $1", name)
        self._aliases[name] = {r["alias"]: r["canonical"] for r in rows}
        return self._aliases[name]

    @property
    def open_names(self) -> list[str]:
        return sorted(self._open)

    # --- checks -----------------------------------------------------------------------------------

    def _check_embedding(self, record: StoreRecord) -> None:
        emb = self.settings.embedding
        if (record.embedding_model, record.embedding_dimensions) != (emb.model_id, emb.dimensions):
            raise StoreMismatchError(
                f"store {record.name!r} was built with {record.embedding_model} ({record.embedding_dimensions} "
                f"dimensions); this process embeds with {emb.model_id} ({emb.dimensions}). Set "
                "AILN_EMBEDDING_MODEL_ID / AILN_EMBEDDING_DIMENSIONS to the store's, or rebuild its vectors "
                "(lightrag-rebuild-vdb)"
            )

    def _export_environment(self) -> None:
        global _exported_database
        if _exported_database not in (None, self.settings.database_url):
            raise RuntimeError(
                "this process already serves stores from another database; LightRAG's Postgres client is "
                "one per process"
            )
        os.environ.update(lightrag_environment(self.settings))
        os.environ["INPUT_DIR"] = str(self.settings.home / "inputs")
        _exported_database = self.settings.database_url


async def _drop_storages(name: str, rag: Any, *, drop_cache: bool) -> None:
    """Drop every LightRAG storage of the workspace: the list LightRAG's own ``/documents/clear``
    uses (vector stores through ``drop_all_models``), then the model-call cache when asked. A failed
    drop stops before anything else is removed."""
    from lightrag.base import BaseVectorStorage

    storages = [
        rag.text_chunks,
        rag.full_docs,
        rag.full_entities,
        rag.full_relations,
        rag.entity_chunks,
        rag.relation_chunks,
        rag.entities_vdb,
        rag.relationships_vdb,
        rag.chunks_vdb,
        rag.chunk_entity_relation_graph,
        rag.doc_status,
    ]
    results = await asyncio.gather(
        *(s.drop_all_models() if isinstance(s, BaseVectorStorage) else s.drop() for s in storages if s is not None),
        return_exceptions=True,
    )
    failed = [
        r for r in results if isinstance(r, BaseException) or (isinstance(r, dict) and r.get("status") == "error")
    ]
    if failed:
        raise RuntimeError(
            f"store {name!r}: {len(failed)} LightRAG storage(s) failed to drop; nothing else was removed"
        )
    if drop_cache:
        await rag.llm_response_cache.drop()
