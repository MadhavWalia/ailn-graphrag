"""C02 — documents in a store: list, counts, detail, chunks, full text, delete, pipeline status.

LightRAG holds each document's status, chunks and text; AILN's catalog (``ailn.document``) adds the
real source id, title, URL and the run that last indexed it, and the ledger (``ailn.block``) its
gateway blocks. A document is *processed with blocks* when the run that last indexed it recorded
blocks for it. Deletes take the store's write lock (one writer per store, LD-05, LD-23).
"""

from __future__ import annotations

import asyncio
import json
import shutil
from dataclasses import dataclass, field
from typing import Any

from ailn_graphrag.engine import OpenStore, StoreRegistry

WITH_BLOCKS = "processed_with_blocks"  # AILN's filter value next to LightRAG's statuses
SORT_FIELDS = ("updated_at", "created_at", "id", "file_path")  # as the WebUI sorts (OQ-04)
PIPELINE_FIELDS = (
    "busy",
    "job_name",
    "job_start",
    "docs",
    "batchs",
    "cur_batch",
    "latest_message",
    "cancellation_requested",
)


@dataclass
class DocumentInfo:
    """A document in a list: LightRAG's ``doc_id``, ``name``, ``status``, ``chunks``, length and
    times, with the catalog's ``source_id``, ``title``, ``url``, ``loader`` and last ``run_id``, and
    its gateway ``blocks``. ``with_blocks`` is true when it was processed with blocks."""

    doc_id: str
    name: str
    status: str
    chunks: int | None
    content_length: int | None
    created_at: str | None
    updated_at: str | None
    track_id: str | None
    summary: str | None = None  # LightRAG's content summary (the text's start); shown, never logged
    metadata: dict[str, Any] = field(default_factory=dict)  # LightRAG's: duplicate tracking, parse info
    duplicate_of: str | None = None
    # From the catalog (None when the document was not ingested through AILN).
    source_id: str | None = None
    title: str | None = None
    url: str | None = None
    loader: str | None = None
    run_id: str | None = None
    blocks: int = 0

    @property
    def with_blocks(self) -> bool:
        return self.status == "processed" and self.blocks > 0


@dataclass
class DocumentPage:
    """A page of documents, with the ``total`` that match and the page asked for."""

    documents: list[DocumentInfo]
    total: int
    page: int
    page_size: int


@dataclass
class Block:
    """One blocked gateway call: its ``kind`` (``chat`` or ``embedding``), the chunk, and when."""

    kind: str
    chunk_id: str | None
    blocked_at: Any


@dataclass
class DocumentDetail:
    """One document: its :class:`DocumentInfo`, LightRAG's ``error`` for a failed one, its
    loader's fields, the ``entities`` and ``relations`` it contributed, and its ``blocks``."""

    info: DocumentInfo
    error: str | None  # LightRAG's message for a failed document; shown, never logged
    loader_fields: dict[str, Any] = field(default_factory=dict)
    entities: list[str] = field(default_factory=list)
    relations: list[tuple[str, str]] = field(default_factory=list)
    blocks: list[Block] = field(default_factory=list)


@dataclass
class Chunk:
    """One chunk of a document: its id, its ``order`` in the document, its ``tokens`` and its text."""

    chunk_id: str
    order: int | None
    tokens: int | None
    content: str


@dataclass
class DeleteResult:
    """The result of deleting one document: LightRAG's ``status`` (``success``, ``not_found``,
    ``not_allowed`` or ``fail``)."""

    doc_id: str
    status: str  # LightRAG's: success, not_found, not_allowed, fail


class DocumentNotFoundError(LookupError):
    pass


class Documents:
    def __init__(self, registry: StoreRegistry) -> None:
        self.registry = registry
        self.pool = registry.pool

    async def list(
        self,
        store: str,
        *,
        statuses: list[str] | None = None,
        text: str | None = None,
        page: int = 1,
        page_size: int = 50,
        sort: str = "updated_at",
        descending: bool = True,
    ) -> DocumentPage:
        """A page of documents. ``statuses`` are LightRAG's values and/or ``processed_with_blocks``;
        ``text`` searches the catalog's titles and source ids."""
        if sort not in SORT_FIELDS:
            raise ValueError(f"sort is one of {', '.join(SORT_FIELDS)}; got {sort!r}")
        if not 10 <= page_size <= 200 or page < 1:
            raise ValueError("page starts at 1 and page_size is 10–200 (LightRAG's bounds)")
        opened = await self.registry.open(store)
        wanted = set(statuses or [])
        if not text and WITH_BLOCKS not in wanted:
            from lightrag.base import DocStatus

            filters = [DocStatus(s) for s in wanted] or None
            rows, total = await opened.rag.doc_status.get_docs_paginated(
                status_filters=filters,
                page=page,
                page_size=page_size,
                sort_field=sort,
                sort_direction="desc" if descending else "asc",
            )
            infos = [_info(doc_id, status) for doc_id, status in rows]
            await self._attach_catalog(store, infos)
            return DocumentPage(infos, total, page, page_size)

        # Catalog-driven: search by text and/or the blocks filter, then LightRAG's statuses.
        # Narrow to documents with blocks only when that is the sole filter: combined with other
        # statuses it is an "or", so documents without blocks must stay candidates (a bug until M2).
        ids = await self._catalog_ids(store, text, wanted == {WITH_BLOCKS})
        held = await opened.rag.doc_status.get_by_ids(ids) if ids else []
        infos = [_info(doc_id, row) for doc_id, row in zip(ids, held, strict=True) if row]
        await self._attach_catalog(store, infos)
        plain = wanted - {WITH_BLOCKS}
        infos = [i for i in infos if (not wanted) or (i.status in plain) or (WITH_BLOCKS in wanted and i.with_blocks)]
        key = {"id": "doc_id", "file_path": "name"}.get(sort, sort)
        infos.sort(key=lambda i: getattr(i, key) or "", reverse=descending)
        start = (page - 1) * page_size
        return DocumentPage(infos[start : start + page_size], len(infos), page, page_size)

    async def counts(self, store: str) -> dict[str, int]:
        """Documents per LightRAG status, plus ``processed_with_blocks`` (counted inside processed)."""
        opened = await self.registry.open(store)
        counts = dict(await opened.rag.doc_status.get_all_status_counts())
        counts[WITH_BLOCKS] = await self.pool.fetchval(
            "SELECT count(DISTINCT d.doc_id) FROM ailn.document d JOIN ailn.block b"
            " ON b.run_id = d.run_id AND b.doc_id = d.doc_id WHERE d.store = $1",
            store,
        )
        return counts

    async def get(self, store: str, doc_id: str) -> DocumentDetail:
        opened = await self.registry.open(store)
        row = await opened.rag.doc_status.get_by_id(doc_id)
        if row is None:
            raise DocumentNotFoundError(f"no document {doc_id!r} in store {store!r}")
        info = _info(doc_id, row)
        await self._attach_catalog(store, [info])
        fields = await self.pool.fetchval(
            "SELECT loader_fields FROM ailn.document WHERE store = $1 AND doc_id = $2", store, doc_id
        )
        entities = await opened.rag.full_entities.get_by_id(doc_id) or {}
        relations = await opened.rag.full_relations.get_by_id(doc_id) or {}
        blocks = await self.pool.fetch(
            "SELECT b.kind, b.chunk_id, b.blocked_at FROM ailn.block b JOIN ailn.document d"
            " ON b.run_id = d.run_id AND b.doc_id = d.doc_id WHERE d.store = $1 AND d.doc_id = $2"
            " ORDER BY b.block_id",
            store,
            doc_id,
        )
        return DocumentDetail(
            info=info,
            error=_get(row, "error_msg"),
            loader_fields=_json(fields) if fields is not None else {},
            entities=list(entities.get("entity_names") or []),
            relations=[tuple(p) for p in relations.get("relation_pairs") or []],
            blocks=[Block(b["kind"], b["chunk_id"], b["blocked_at"]) for b in blocks],
        )

    async def chunks(self, store: str, doc_id: str, *, offset: int = 0, limit: int = 50) -> list[Chunk]:
        """The document's chunks in order, with their text."""
        opened = await self.registry.open(store)
        row = await opened.rag.doc_status.get_by_id(doc_id)
        if row is None:
            raise DocumentNotFoundError(f"no document {doc_id!r} in store {store!r}")
        chunk_ids = list(_get(row, "chunks_list") or [])
        found = await opened.rag.text_chunks.get_by_ids(chunk_ids) if chunk_ids else []
        out = [
            Chunk(cid, c.get("chunk_order_index"), c.get("tokens"), c.get("content", ""))
            for cid, c in zip(chunk_ids, found, strict=True)
            if c
        ]
        out.sort(key=lambda c: (c.order is None, c.order or 0))
        return out[offset : offset + limit]

    async def content(self, store: str, doc_id: str) -> str:
        """The text LightRAG indexed (parsed, and redacted where it was)."""
        opened = await self.registry.open(store)
        full = await opened.rag.full_docs.get_by_id(doc_id)
        if not full:
            raise DocumentNotFoundError(f"no document {doc_id!r} in store {store!r}")
        return full.get("content", "")

    async def delete(
        self, store: str, doc_ids: list[str], *, delete_llm_cache: bool = False, delete_file: bool = True
    ) -> list[DeleteResult]:
        """Delete documents (LightRAG rebuilds what they shared, from its cache), their catalog rows
        and, with ``delete_file``, their staged and parsed files. Runs and blocks stay as history."""
        opened = await self.registry.open(store)
        results = []
        async with opened.write_lock:
            for doc_id in doc_ids:
                row = await opened.rag.doc_status.get_by_id(doc_id)
                name = _get(row, "file_path") if row else None
                result = await opened.rag.adelete_by_doc_id(doc_id, delete_llm_cache=delete_llm_cache)
                status = str(getattr(result, "status", "fail"))
                if status in ("success", "not_found"):
                    await self.pool.execute("DELETE FROM ailn.document WHERE store = $1 AND doc_id = $2", store, doc_id)
                    if delete_file and name:
                        await asyncio.to_thread(_remove_files, opened, name)
                results.append(DeleteResult(doc_id, status))
        return results

    async def pipeline_status(self, store: str) -> dict[str, Any]:
        """LightRAG's pipeline state for the store: busy, job, batch progress, latest message,
        and the last ``history`` messages (counts and file names; LightRAG writes no content there)."""
        from lightrag.kg.shared_storage import describe_recovery_fence, get_namespace_data

        opened = await self.registry.open(store)
        state = await get_namespace_data("pipeline_status", workspace=opened.rag.workspace)
        out = {k: state.get(k) for k in PIPELINE_FIELDS}
        out.update(describe_recovery_fence(state))  # fenced?, its kind and message (no PIDs or tokens)
        out["history"] = list(state.get("history_messages") or [])[-50:]
        out["write_locked"] = opened.write_lock.locked()
        return out

    async def reset_pipeline(self, store: str) -> dict[str, Any]:
        """Clear the store's ``recovery_required`` fence as LightRAG's force reset does (LDR-0056).
        Refused while an AILN run of the store is running."""
        from ailn_graphrag.engine import lightrag_api

        opened = await self.registry._exclusive(store)
        async with opened.write_lock:  # no run can start while the fence comes down
            return await lightrag_api.force_reset_recovery(opened.rag)

    async def cancel_pipeline(self, store: str) -> bool:
        """Ask LightRAG's running pipeline to stop at its next checkpoint (its own cancel). False
        when it isn't busy."""
        from ailn_graphrag.engine import lightrag_api

        opened = await self.registry.open(store)
        return await lightrag_api.request_cancel(opened.rag)

    # --- helpers ----------------------------------------------------------------------------------

    async def _catalog_ids(self, store: str, text: str | None, with_blocks: bool) -> list[str]:
        clauses, args = ["d.store = $1"], [store]
        if text:
            args.append(f"%{_like(text)}%")
            clauses.append(f"(d.title ILIKE ${len(args)} OR d.source_id ILIKE ${len(args)})")
        if with_blocks:
            clauses.append("EXISTS (SELECT 1 FROM ailn.block b WHERE b.run_id = d.run_id AND b.doc_id = d.doc_id)")
        rows = await self.pool.fetch(f"SELECT d.doc_id FROM ailn.document d WHERE {' AND '.join(clauses)}", *args)
        return [r["doc_id"] for r in rows]

    async def _attach_catalog(self, store: str, infos: list[DocumentInfo]) -> None:
        if not infos:
            return
        rows = await self.pool.fetch(
            "SELECT d.doc_id, d.source_id, d.title, d.url, d.loader, d.run_id,"
            " (SELECT count(*) FROM ailn.block b WHERE b.run_id = d.run_id AND b.doc_id = d.doc_id) AS blocks"
            " FROM ailn.document d WHERE d.store = $1 AND d.doc_id = ANY($2::text[])",
            store,
            [i.doc_id for i in infos],
        )
        by_id = {r["doc_id"]: r for r in rows}
        for info in infos:
            r = by_id.get(info.doc_id)
            if r is not None:
                info.source_id, info.title, info.url = r["source_id"], r["title"], r["url"]
                info.loader, info.run_id, info.blocks = r["loader"], r["run_id"], r["blocks"]


def _get(row: Any, key: str) -> Any:
    return row.get(key) if isinstance(row, dict) else getattr(row, key, None)


def _info(doc_id: str, row: Any) -> DocumentInfo:
    status = _get(row, "status")
    meta = _get(row, "metadata") or {}
    return DocumentInfo(
        doc_id=doc_id,
        name=_get(row, "file_path") or "",
        status=str(getattr(status, "value", status)),
        chunks=_get(row, "chunks_count"),
        content_length=_get(row, "content_length"),
        created_at=_str(_get(row, "created_at")),
        updated_at=_str(_get(row, "updated_at")),
        track_id=_get(row, "track_id"),
        summary=_get(row, "content_summary"),
        metadata=dict(meta),
        duplicate_of=meta.get("original_doc_id") if meta.get("is_duplicate") else None,
    )


def _str(value: Any) -> str | None:
    return None if value is None else str(value)


def _like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _json(value: Any) -> dict[str, Any]:
    return json.loads(value) if isinstance(value, str) else dict(value)


def _remove_files(opened: OpenStore, name: str) -> None:
    """The staged copy and LightRAG's parsed copies (``__parsed__/<name>``, ``<name>.parsed/``)."""
    for base in (opened.input_dir, opened.input_dir / "__parsed__"):
        for path in base.glob(f"{name}*"):
            if path.name == name or path.name.startswith(f"{name}."):
                if path.is_dir():
                    shutil.rmtree(path, ignore_errors=True)
                else:
                    path.unlink(missing_ok=True)
