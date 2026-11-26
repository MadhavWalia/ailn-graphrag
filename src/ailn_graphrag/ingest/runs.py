"""Ingest runs (C01): documents into a store, with a record of what happened to each.

One run is one call to ingest. Its id is LightRAG's track id. A run, under the store's write lock:

1. names each source uniquely and computes its doc id by LightRAG's rule (LDR-0032); a source whose
   content is unchanged since the last ingest is skipped, a changed one is deleted first and
   re-ingested (LDR-0034);
2. applies the redaction policy ``always`` to texts (and to plain-text files, read as texts);
3. writes catalog rows, stages files under ``inputs/<store>/`` and hands everything to LightRAG;
4. reads LightRAG's per-document results, names the chunks of blocked embeddings, and persists
   ``run_document`` and ``block`` rows;
5. with the policy ``on-block``, retries every blocked document redacted, in the same run.

Runs started with ``start`` go on in the background; ``aclose`` cancels and waits for them.
"""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Literal

import asyncpg

from ailn_graphrag.bridge import Block, run_scope, sha256_hex
from ailn_graphrag.config import RedactPolicy
from ailn_graphrag.engine import OpenStore, StoreRegistry, lightrag_api, unique_name

from .loaders import SourceDocument
from .redaction import Masker, RedactionFailedError, redact

logger = logging.getLogger(__name__)

StartedBy = Literal["cli", "api", "console", "python"]
Outcome = Literal["new", "replaced", "unchanged", "duplicate", "unsupported", "refused", "failed"]
# Read as text (so they can be redacted first) under the policy "always"; other files are refused.
PLAIN_TEXT_SUFFIXES = frozenset({".txt", ".md", ".mdx", ".markdown", ".text", ".log", ".csv"})


@dataclass
class RunDocument:
    doc_id: str
    name: str
    outcome: Outcome
    status: str  # LightRAG's DocStatus value, or AILN's when LightRAG never saw it ("skipped")
    chunks: int | None = None
    redacted: bool = False
    error_class: str | None = None
    blocks: int = 0


@dataclass
class RunReport:
    run_id: str
    store: str
    source: str
    status: str
    started_by: str
    options: dict[str, Any]
    started_at: datetime
    finished_at: datetime | None
    documents: list[RunDocument] = field(default_factory=list)
    blocks: int = 0

    def counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for d in self.documents:
            key = "processed with blocks" if d.status == "processed" and d.blocks else d.status
            out[key] = out.get(key, 0) + 1
        return out


@dataclass
class _Item:
    source: SourceDocument
    name: str
    doc_id: str
    sha: str
    outcome: Outcome = "new"
    text: str | None = None  # what LightRAG gets, for text items
    redacted: bool = False
    error_class: str | None = None

    @property
    def skipped(self) -> bool:
        return self.outcome in ("unchanged", "unsupported", "refused", "failed")


class Ingestor:
    def __init__(
        self,
        registry: StoreRegistry,
        masker_factory: Callable[[], Masker] | None = None,
    ) -> None:
        self.registry = registry
        self.pool: asyncpg.Pool = registry.pool
        self._masker_factory = masker_factory or _default_masker
        self._masker: Masker | None = None
        self._tasks: dict[str, asyncio.Task[RunReport]] = {}

    # --- starting runs ----------------------------------------------------------------------------

    async def ingest(
        self,
        store: str,
        documents: Iterable[SourceDocument],
        *,
        source: str,
        started_by: StartedBy = "python",
        redact_policy: RedactPolicy | None = None,
        chunking: str | None = None,
    ) -> RunReport:
        """Run an ingest to the end and return its report."""
        run_id, options = await self._create_run(store, source, started_by, redact_policy, chunking)
        return await self._execute(store, run_id, documents, options)

    async def start(
        self,
        store: str,
        documents: Iterable[SourceDocument],
        *,
        source: str,
        started_by: StartedBy = "python",
        redact_policy: RedactPolicy | None = None,
        chunking: str | None = None,
    ) -> str:
        """Start an ingest in the background; the run row exists when this returns."""
        run_id, options = await self._create_run(store, source, started_by, redact_policy, chunking)
        task = asyncio.create_task(self._execute(store, run_id, documents, options), name=f"ingest {run_id}")
        self._tasks[run_id] = task
        task.add_done_callback(lambda _: self._tasks.pop(run_id, None))
        return run_id

    async def wait(self, run_id: str) -> RunReport:
        task = self._tasks.get(run_id)
        if task is not None:
            await asyncio.shield(task)
        return await self.get_run(run_id)

    async def retry_redacted(self, store: str, doc_ids: list[str], *, started_by: StartedBy = "python") -> RunReport:
        """Re-ingest documents with their text redacted, as a new run (C02 "Retry redacted")."""
        run_id, _ = await self._create_run(store, f"retry redacted ({len(doc_ids)})", started_by, "always", None)
        opened = await self.registry.open(store)
        try:
            async with opened.write_lock:
                names = await self._names_of(store, opened, doc_ids)
                await self._redacted_retry(opened, run_id, names)
            await self._finish_run(run_id, "succeeded")
        except BaseException:
            await self._finish_run(run_id, "failed")
            raise
        return await self.get_run(run_id)

    async def aclose(self) -> None:
        """Cancel background runs and wait for them (their runs end 'cancelled')."""
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def recover_interrupted(self) -> int:
        """Runs left 'running' by a process that stopped become 'failed'. Call once at start-up,
        when no other process serves these stores (LD-05)."""
        result = await self.pool.execute(
            "UPDATE ailn.ingest_run SET status = 'failed', finished_at = now() WHERE status = 'running'"
        )
        return int(result.split()[-1])

    # --- reading runs -----------------------------------------------------------------------------

    async def get_run(self, run_id: str) -> RunReport:
        row = await self.pool.fetchrow("SELECT * FROM ailn.ingest_run WHERE run_id = $1", run_id)
        if row is None:
            raise LookupError(f"no run {run_id!r}")
        docs = await self.pool.fetch(
            "SELECT d.*, (SELECT count(*) FROM ailn.block b WHERE b.run_id = d.run_id AND b.doc_id = d.doc_id) AS blocks"
            " FROM ailn.run_document d WHERE d.run_id = $1 ORDER BY d.name",
            run_id,
        )
        blocks = await self.pool.fetchval("SELECT count(*) FROM ailn.block WHERE run_id = $1", run_id)
        return RunReport(
            run_id=row["run_id"],
            store=row["store"],
            source=row["source"],
            status=row["status"],
            started_by=row["started_by"],
            options=_json(row["options"]),
            started_at=row["started_at"],
            finished_at=row["finished_at"],
            documents=[
                RunDocument(
                    d["doc_id"],
                    d["name"],
                    d["outcome"],
                    d["status"],
                    d["chunks"],
                    d["redacted"],
                    d["error_class"],
                    d["blocks"],
                )
                for d in docs
            ],
            blocks=blocks,
        )

    async def list_runs(self, store: str, limit: int = 50) -> list[RunReport]:
        rows = await self.pool.fetch(
            "SELECT run_id FROM ailn.ingest_run WHERE store = $1 ORDER BY started_at DESC LIMIT $2", store, limit
        )
        return [await self.get_run(r["run_id"]) for r in rows]

    # --- the run ----------------------------------------------------------------------------------

    async def _create_run(
        self, store: str, source: str, started_by: str, redact_policy: RedactPolicy | None, chunking: str | None
    ) -> tuple[str, dict[str, Any]]:
        await self.registry.get(store)  # StoreNotFoundError before anything is written
        if chunking is not None and chunking not in lightrag_api.CHUNKING_STRATEGIES:
            raise ValueError(f"chunking is one of {', '.join(lightrag_api.CHUNKING_STRATEGIES)}; got {chunking!r}")
        options = {"redact": redact_policy or self.registry.settings.redact, "chunking": chunking}
        run_id = f"ingest_{uuid.uuid4().hex}"
        await self.pool.execute(
            "INSERT INTO ailn.ingest_run (run_id, store, source, options, started_by) VALUES ($1, $2, $3, $4, $5)",
            run_id,
            store,
            source,
            json.dumps(options),
            started_by,
        )
        return run_id, options

    async def _execute(
        self, store: str, run_id: str, documents: Iterable[SourceDocument], options: dict[str, Any]
    ) -> RunReport:
        try:
            opened = await self.registry.open(store)
            async with opened.write_lock:
                items = await self._prepare(opened, run_id, documents, options)
                with run_scope(run_id) as run:
                    await self._hand_to_lightrag(opened, run_id, items, options["chunking"])
                    blocks = run.finish()
                blocks = await self._name_embedding_blocks(opened, blocks, [i.doc_id for i in items if not i.skipped])
                await self._record(opened, run_id, items, blocks)
                if options["redact"] == "on-block":
                    blocked = {b.doc_id for b in blocks if b.doc_id} & {i.doc_id for i in items if not i.redacted}
                    if blocked:
                        names = {i.doc_id: (i.name, i.outcome) for i in items if i.doc_id in blocked}
                        await self._redacted_retry(opened, run_id, names)
        except asyncio.CancelledError:
            await asyncio.shield(self._finish_run(run_id, "cancelled"))
            raise
        except BaseException:
            await asyncio.shield(self._finish_run(run_id, "failed"))
            raise
        await self._finish_run(run_id, "succeeded")
        return await self.get_run(run_id)

    async def _prepare(
        self, opened: OpenStore, run_id: str, documents: Iterable[SourceDocument], options: dict[str, Any]
    ) -> list[_Item]:
        store = opened.record.name
        supported = lightrag_api.supported_suffixes()
        items: list[_Item] = []
        seen: set[str] = set()
        for doc in documents:
            name = unique_name(doc.source_id, doc.name_hint)
            doc_id = lightrag_api.doc_id_for(name)
            if doc_id in seen:  # the same source twice in one run: the first wins
                continue
            seen.add(doc_id)
            item = _Item(doc, name, doc_id, doc.content_sha256(), text=doc.text)
            items.append(item)
            suffix = name[name.rfind(".") :]
            if doc.path is not None and suffix not in supported:
                item.outcome = "unsupported"
                continue
            previous = await self.pool.fetchval(
                "SELECT content_sha256 FROM ailn.document WHERE store = $1 AND doc_id = $2", store, doc_id
            )
            if previous == item.sha:
                item.outcome = "unchanged"
                continue
            if options["redact"] == "always":
                await self._redact_up_front(item, suffix)
                if item.skipped:
                    continue
            if previous is not None:
                result = await opened.rag.adelete_by_doc_id(doc_id)
                if getattr(result, "status", None) not in ("success", "not_found"):
                    item.outcome, item.error_class = "failed", f"delete:{getattr(result, 'status', 'unknown')}"
                    continue
                item.outcome = "replaced"
        for item in items:
            if not item.skipped:
                await self._write_catalog(store, run_id, item)
        return items

    async def _redact_up_front(self, item: _Item, suffix: str) -> None:
        if item.text is None:
            if suffix not in PLAIN_TEXT_SUFFIXES:
                item.outcome, item.error_class = "refused", "redaction:needs-text"
                return
            item.text = item.source.path.read_text(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        try:
            item.text = await redact(self._get_masker(), item.text)
            item.redacted = True
        except RedactionFailedError as exc:
            item.outcome, item.error_class, item.text = "failed", str(exc), None

    async def _hand_to_lightrag(self, opened: OpenStore, run_id: str, items: list[_Item], chunking: str | None) -> None:
        texts = [i for i in items if not i.skipped and i.text is not None]
        files = [i for i in items if not i.skipped and i.text is None]
        for item in files:
            staged = opened.input_dir / item.name
            await asyncio.to_thread(shutil.copyfile, item.source.path, staged)  # type: ignore[arg-type]
            await lightrag_api.enqueue_file(opened.rag, staged, run_id)
        if texts:  # also processes what the files queued
            await lightrag_api.index_texts(
                opened.rag, [i.text for i in texts], [i.name for i in texts], run_id, chunking
            )  # type: ignore[misc]
        elif files:
            await opened.rag.apipeline_process_enqueue_documents()

    async def _name_embedding_blocks(self, opened: OpenStore, blocks: list[Block], doc_ids: list[str]) -> list[Block]:
        """A blocked embedding's hash equal to one of this run's chunks names that chunk."""
        if not any(b.kind == "embedding" for b in blocks) or not doc_ids:
            return blocks
        by_hash: dict[str, tuple[str, str]] = {}
        for doc_id in doc_ids:
            status = await opened.rag.doc_status.get_by_id(doc_id) or {}
            chunk_ids = list(status.get("chunks_list") or [])
            for chunk_id, chunk in zip(chunk_ids, await opened.rag.text_chunks.get_by_ids(chunk_ids), strict=True):
                if chunk and chunk.get("content"):
                    by_hash.setdefault(sha256_hex(chunk["content"]), (chunk_id, doc_id))
        named = []
        for b in blocks:
            if b.kind == "embedding" and b.chunk_sha256 in by_hash:
                chunk_id, doc_id = by_hash[b.chunk_sha256]
                b = replace(b, chunk_id=chunk_id, doc_id=doc_id)
            named.append(b)
        return named

    async def _record(self, opened: OpenStore, run_id: str, items: list[_Item], blocks: list[Block]) -> None:
        store = opened.record.name
        statuses = await opened.rag.aget_docs_by_track_id(run_id)
        by_name: dict[str, Any] = {}
        for status in statuses.values():
            meta = status.metadata or {}
            key = status.file_path
            if meta.get("is_duplicate"):
                by_name.setdefault(key, ("duplicate", status, f"duplicate:{meta.get('duplicate_kind', 'filename')}"))
            else:
                by_name[key] = (None, status, None)
        async with self.pool.acquire() as conn, conn.transaction():
            for item in items:
                outcome, status_value, chunks, error_class = item.outcome, "skipped", None, item.error_class
                if not item.skipped:
                    found = by_name.get(item.name)
                    if found is None:
                        outcome, error_class = "failed", error_class or "not-enqueued"
                    else:
                        dup, status, dup_class = found
                        status_value = _status(status.status)
                        chunks = status.chunks_count
                        if dup:
                            outcome, error_class = "duplicate", dup_class
                        elif status_value == "failed":
                            error_class = error_class or "lightrag"
                if outcome == "duplicate" and await opened.rag.doc_status.get_by_id(item.doc_id) is None:
                    # LightRAG kept another document with this content: the catalog row has nothing behind it.
                    await conn.execute("DELETE FROM ailn.document WHERE store = $1 AND doc_id = $2", store, item.doc_id)
                await _upsert_run_document(conn, run_id, item, outcome, status_value, chunks, error_class)
            await conn.executemany(
                "INSERT INTO ailn.block (run_id, kind, chunk_sha256, doc_id, chunk_id) VALUES ($1, $2, $3, $4, $5)",
                [(run_id, b.kind, b.chunk_sha256, b.doc_id, b.chunk_id) for b in blocks],
            )

    async def _redacted_retry(self, opened: OpenStore, run_id: str, names: Mapping[str, tuple[str, Outcome]]) -> None:
        """Delete each document and index its parsed text again, redacted, under the same name (so
        the same doc id). Its earlier blocks stay on record; new ones are added."""
        items: list[_Item] = []
        for doc_id, (name, outcome) in names.items():
            full = await opened.rag.full_docs.get_by_id(doc_id)
            text = (full or {}).get("content")
            placeholder = SourceDocument(doc_id, text=text or " ")
            item = _Item(placeholder, name, doc_id, "", text=text, outcome=outcome)
            items.append(item)
            if not text:
                item.outcome, item.error_class, item.text = "failed", "retry:no-parsed-text", None
                continue
            try:
                item.text = await redact(self._get_masker(), text)
                item.redacted = True
            except RedactionFailedError as exc:
                item.outcome, item.error_class, item.text = "failed", str(exc), None
                continue
            result = await opened.rag.adelete_by_doc_id(doc_id)
            if getattr(result, "status", None) not in ("success", "not_found"):
                item.outcome, item.error_class, item.text = (
                    "failed",
                    f"delete:{getattr(result, 'status', 'unknown')}",
                    None,
                )
        with run_scope(run_id) as run:
            await self._hand_to_lightrag(opened, run_id, items, None)
            blocks = run.finish()
        blocks = await self._name_embedding_blocks(opened, blocks, [i.doc_id for i in items if not i.skipped])
        store = opened.record.name
        await self.pool.execute(
            "UPDATE ailn.document SET run_id = $3, updated_at = now() WHERE store = $1 AND doc_id = ANY($2::text[])",
            store,
            [i.doc_id for i in items if not i.skipped],
            run_id,
        )
        await self._record(opened, run_id, items, blocks)

    async def _names_of(self, store: str, opened: OpenStore, doc_ids: list[str]) -> dict[str, tuple[str, Outcome]]:
        names = {}
        for doc_id in doc_ids:
            status = await opened.rag.doc_status.get_by_id(doc_id)
            if status is None:
                raise LookupError(f"no document {doc_id!r} in store {store!r}")
            names[doc_id] = (status["file_path"], "replaced")
        return names

    async def _write_catalog(self, store: str, run_id: str, item: _Item) -> None:
        doc = item.source
        await self.pool.execute(
            "INSERT INTO ailn.document (store, doc_id, source_id, title, url, loader, loader_fields, content_sha256, run_id)"
            " VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)"
            " ON CONFLICT (store, doc_id) DO UPDATE SET title = EXCLUDED.title, url = EXCLUDED.url,"
            " loader = EXCLUDED.loader, loader_fields = EXCLUDED.loader_fields,"
            " content_sha256 = EXCLUDED.content_sha256, run_id = EXCLUDED.run_id, updated_at = now()",
            store,
            item.doc_id,
            doc.source_id,
            doc.title,
            doc.url,
            str(doc.fields.get("loader", "files" if doc.path is not None else "text")),
            json.dumps({k: v for k, v in doc.fields.items() if k != "loader"}, default=str),
            item.sha,
            run_id,
        )

    async def _finish_run(self, run_id: str, status: str) -> None:
        await self.pool.execute(
            "UPDATE ailn.ingest_run SET status = $2, finished_at = now() WHERE run_id = $1 AND status = 'running'",
            run_id,
            status,
        )

    def _get_masker(self) -> Masker:
        if self._masker is None:
            self._masker = self._masker_factory()
        return self._masker


async def _upsert_run_document(
    conn: Any, run_id: str, item: _Item, outcome: str, status: str, chunks: int | None, error_class: str | None
) -> None:
    await conn.execute(
        "INSERT INTO ailn.run_document (run_id, doc_id, name, status, chunks, error_class, redacted, outcome)"
        " VALUES ($1, $2, $3, $4, $5, $6, $7, $8) ON CONFLICT (run_id, doc_id) DO UPDATE SET"
        " status = EXCLUDED.status, chunks = EXCLUDED.chunks, error_class = EXCLUDED.error_class,"
        " redacted = EXCLUDED.redacted, outcome = EXCLUDED.outcome",
        run_id,
        item.doc_id,
        item.name,
        status,
        chunks,
        error_class,
        item.redacted,
        outcome,
    )


def _status(value: Any) -> str:
    return str(getattr(value, "value", value))


def _json(value: Any) -> dict[str, Any]:
    return json.loads(value) if isinstance(value, str) else dict(value)


def _default_masker() -> Masker:
    from .redaction import EEUtilsMasker

    return EEUtilsMasker()
