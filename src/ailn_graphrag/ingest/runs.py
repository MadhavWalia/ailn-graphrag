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
import re
import shutil
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, ClassVar, Literal

import asyncpg

from ailn_graphrag.bridge import Block, run_scope, sha256_hex
from ailn_graphrag.config import RedactPolicy
from ailn_graphrag.engine import OpenStore, StoreRegistry, lightrag_api, unique_name

from .loaders import SourceDocument
from .redaction import Masker, RedactionFailedError, redact

logger = logging.getLogger(__name__)

StartedBy = Literal["cli", "api", "console", "python"]
Outcome = Literal["new", "replaced", "unchanged", "resumed", "duplicate", "unsupported", "refused", "failed", "removed"]
# LightRAG statuses of a document it has not finished: left by a run that stopped (LDR-0035).
UNFINISHED = frozenset({"pending", "parsing", "analyzing", "processing", "preprocessed"})
# Read as text (so they can be redacted first) under the policy "always"; other files are refused.
PLAIN_TEXT_SUFFIXES = frozenset({".txt", ".md", ".mdx", ".markdown", ".text", ".log", ".csv"})


@dataclass
class RunDocument:
    """What a run did with one document: its ``outcome`` (``new``, ``replaced``, ``unchanged``,
    ``resumed``, ``duplicate``, ``unsupported``, ``refused``, ``failed``, ``removed``), LightRAG's
    ``status`` (or ``skipped`` when the run didn't hand it to LightRAG), its ``chunks``, whether it was
    ``redacted``, an ``error_class`` without content, and how many of its gateway calls were blocked
    (``blocks``)."""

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
    """A run: its ``status`` (``running``, ``succeeded``, ``failed``, ``cancelled``), ``kind``
    (``ingest`` or ``import``), ``source``, who started it and when, its ``options``, the total
    ``blocks``, an import's ``progress``, and one :class:`RunDocument` per document. ``counts()``
    totals the documents by status."""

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
    kind: str = "ingest"  # or "import" (LDR-0040)
    progress: dict[str, Any] = field(default_factory=dict)  # an import's phase, done, total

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
    resume: bool = False  # LightRAG holds it unfinished: process it, don't enqueue it again
    needs_delete: bool = False  # LightRAG holds an old or failed copy: delete it first

    @property
    def skipped(self) -> bool:
        return self.outcome in ("unchanged", "unsupported", "refused", "failed", "removed")


@dataclass
class PlannedDocument:
    """One document in a plan: its source id, LightRAG doc id, stored name, and the outcome it would have."""

    source_id: str
    doc_id: str
    name: str
    outcome: Outcome


@dataclass
class IngestPlan:
    """What an ingest would do, with nothing written and no model called."""

    store: str
    documents: list[PlannedDocument]

    def counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for d in self.documents:
            out[d.outcome] = out.get(d.outcome, 0) + 1
        return out

    @property
    def to_index(self) -> int:
        """Documents LightRAG would extract: each chunk of each costs one extraction call or more."""
        return sum(d.outcome in ("new", "replaced", "resumed") for d in self.documents)


def _delete_error(result: Any) -> str:
    """Why LightRAG didn't delete a document, as a run's error class. A 409 is a refused
    precondition (recovery anchors missing, or a purge journal for another operation): nothing was
    deleted, and the store's Repair (``audit_kg_integrity``) is the fix, so it says so."""
    if getattr(result, "status_code", None) == 409:
        return "delete:needs-repair"
    return f"delete:{getattr(result, 'status', None) or 'unknown'}"


class FailedRunsChangedError(ValueError):
    """The failed runs aren't the ones a confirmation counted: nothing was deleted."""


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
        self._tasks: dict[str, asyncio.Task[Any]] = {}
        self._cancel_requested: set[str] = set()
        self._holders: dict[str, str] = {}  # store → the run holding its write lock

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
        prune: str | None = None,
    ) -> RunReport:
        """Run an ingest to the end and return its report. ``prune`` is a source-id prefix: documents
        under it that this run doesn't hold are deleted (a folder's removed files, LDR-0035)."""
        run_id, options = await self._create_run(store, source, started_by, redact_policy, chunking, prune)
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
        prune: str | None = None,
    ) -> str:
        """Start an ingest in the background; the run row exists when this returns."""
        run_id, options = await self._create_run(store, source, started_by, redact_policy, chunking, prune)
        self._launch(run_id, self._execute(store, run_id, documents, options))
        return run_id

    async def plan(
        self,
        store: str,
        documents: Iterable[SourceDocument],
        *,
        redact_policy: RedactPolicy | None = None,
        prune: str | None = None,
    ) -> IngestPlan:
        """What ``ingest`` would do with these documents: outcomes only, nothing written."""
        _check_prune(prune)
        opened = await self.registry.open(store)
        policy = redact_policy or self.registry.settings.redact
        supported = lightrag_api.supported_suffixes()
        items = [await self._classify(opened, item, supported, policy) for item in _items(documents)]
        removed = await self._gone(store, items, prune) if prune else []
        return IngestPlan(
            store,
            [PlannedDocument(i.source.source_id, i.doc_id, i.name, i.outcome) for i in [*items, *removed]],
        )

    async def wait(self, run_id: str) -> RunReport:
        task = self._tasks.get(run_id)
        if task is not None:
            await asyncio.shield(task)
        return await self.get_run(run_id)

    async def retry_redacted(
        self, store: str, doc_ids: list[str], *, started_by: StartedBy = "python", background: bool = False
    ) -> Any:
        """Re-ingest documents with their text redacted, as a new run (C02 "Retry redacted"); the run
        report, or with ``background`` its id. Unknown documents are refused before the run starts."""
        opened = await self.registry.open(store)
        names = await self._names_of(store, opened, doc_ids)
        run_id, _ = await self._create_run(store, f"retry redacted ({len(doc_ids)})", started_by, "always", None, None)

        async def work() -> None:
            async with self._locked(opened, run_id):
                await self._redacted_retry(opened, run_id, names)

        return await self._run_or_launch(run_id, work(), background)

    async def retry_failed(self, store: str, *, started_by: StartedBy = "python", background: bool = False) -> Any:
        """Process every failed document of the store again, as a new run (C02 "Retry"); the run
        report, or with ``background`` its id. LightRAG retries all of a workspace's failed documents
        at once (LD-28), and in the same pass resumes any unfinished (pending … processing) ones, so
        those are reported too (seen on the Mac after an import: 51 failed and 24 unfinished).
        Duplicate records are not reported."""
        run_id, _ = await self._create_run(store, "retry failed", started_by, None, None, None)
        opened = await self.registry.open(store)
        return await self._run_or_launch(run_id, self._retry_failed(store, opened, run_id), background)

    async def _retry_failed(self, store: str, opened: OpenStore, run_id: str) -> None:
        from lightrag.base import DocStatus

        async with self._locked(opened, run_id):
            failed = await opened.rag.doc_status.get_docs_by_statuses(
                [DocStatus.FAILED, DocStatus.PENDING, DocStatus.PARSING, DocStatus.ANALYZING, DocStatus.PROCESSING]
            )
            chosen = {
                doc_id: status for doc_id, status in failed.items() if not (status.metadata or {}).get("is_duplicate")
            }
            items = [
                _Item(SourceDocument(doc_id, text=" "), status.file_path, doc_id, "", outcome="resumed", resume=True)
                for doc_id, status in chosen.items()
            ]
            if not items:
                return
            with run_scope(run_id) as run:
                await lightrag_api.retry_failed(opened.rag)
                blocks = run.finish()
            blocks = await self._name_embedding_blocks(opened, blocks, list(chosen))
            await self._record(opened, run_id, items, blocks)
            await self.pool.execute(
                "UPDATE ailn.document SET run_id = $3, updated_at = now() WHERE store = $1 AND doc_id = ANY($2::text[])",
                store,
                list(chosen),
                run_id,
            )

    async def cancel(self, run_id: str) -> str:
        """Stop a running run. One still waiting for its store is cancelled at once; one inside
        LightRAG's pipeline gets LightRAG's graceful cancellation (its unfinished documents end
        failed). Either way the run ends ``cancelled``. Returns ``cancelled``,
        ``cancellation_requested`` or ``not_running``."""
        row = await self.pool.fetchrow("SELECT store, status FROM ailn.ingest_run WHERE run_id = $1", run_id)
        if row is None:
            raise LookupError(f"no run {run_id!r}")
        if row["status"] != "running":
            return "not_running"
        self._cancel_requested.add(run_id)
        if self._holders.get(row["store"]) == run_id:
            opened = await self.registry.open(row["store"])
            await lightrag_api.request_cancel(opened.rag)
            return "cancellation_requested"
        task = self._tasks.get(run_id)
        if task is not None:
            task.cancel()
            return "cancelled"
        return "cancellation_requested"

    async def run_status(self, run_id: str) -> dict[str, Any]:
        """A run's state without its documents (for live events): status, progress, counts by
        status and outcome, blocks, and the store's pipeline when this run holds it."""
        row = await self.pool.fetchrow("SELECT * FROM ailn.ingest_run WHERE run_id = $1", run_id)
        if row is None:
            raise LookupError(f"no run {run_id!r}")
        counts = await self.pool.fetch(
            "SELECT status, outcome, count(*) AS n FROM ailn.run_document WHERE run_id = $1 GROUP BY status, outcome",
            run_id,
        )
        out: dict[str, Any] = {
            "run_id": run_id,
            "store": row["store"],
            "kind": row["kind"],
            "source": row["source"],
            "status": row["status"],
            "started_at": row["started_at"],
            "finished_at": row["finished_at"],
            "progress": _json(row["progress"]),
            "statuses": {},
            "outcomes": {},
            "blocks": await self.pool.fetchval("SELECT count(*) FROM ailn.block WHERE run_id = $1", run_id),
            "cancel_requested": run_id in self._cancel_requested,
        }
        for c in counts:
            out["statuses"][c["status"]] = out["statuses"].get(c["status"], 0) + c["n"]
            out["outcomes"][c["outcome"]] = out["outcomes"].get(c["outcome"], 0) + c["n"]
        if row["status"] == "running" and self._holders.get(row["store"]) == run_id:
            from lightrag.kg.shared_storage import get_namespace_data

            opened = await self.registry.open(row["store"])
            state = await get_namespace_data("pipeline_status", workspace=opened.rag.workspace)
            out["pipeline"] = {
                k: state.get(k) for k in ("busy", "job_name", "docs", "batchs", "cur_batch", "latest_message")
            }
        return out

    # --- running ----------------------------------------------------------------------------------

    def _launch(self, run_id: str, work: Any) -> None:
        task = asyncio.create_task(work, name=f"run {run_id}")
        self._tasks[run_id] = task
        task.add_done_callback(lambda _: self._tasks.pop(run_id, None))

    async def _run_or_launch(self, run_id: str, work: Any, background: bool) -> Any:
        guarded = self._finishing(run_id, work)
        if background:
            self._launch(run_id, guarded)
            return run_id
        await guarded
        return await self.get_run(run_id)

    async def _finishing(self, run_id: str, work: Any) -> None:
        """Run ``work`` and record how the run ended: succeeded, failed, or cancelled (asked for)."""
        try:
            await work
        except asyncio.CancelledError:
            await asyncio.shield(self._finish_run(run_id, "cancelled"))
            raise
        except BaseException:
            await asyncio.shield(
                self._finish_run(run_id, "cancelled" if run_id in self._cancel_requested else "failed")
            )
            raise
        await self._finish_run(run_id, "cancelled" if run_id in self._cancel_requested else "succeeded")

    def _locked(self, opened: OpenStore, run_id: str) -> Any:
        """The store's write lock, recording which run holds it (``cancel`` needs to know)."""
        ingestor = self

        class _Held:
            async def __aenter__(self) -> None:
                await opened.write_lock.acquire()
                ingestor._holders[opened.record.name] = run_id

            async def __aexit__(self, *exc: object) -> None:
                ingestor._holders.pop(opened.record.name, None)
                opened.write_lock.release()

        return _Held()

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
            kind=row["kind"],
            progress=_json(row["progress"]),
        )

    # Views of a store's runs (the console's Runs tabs): finished = succeeded with no failed
    # document; failed = the run failed or a document in it did; cancelled runs are under all.
    RUN_VIEWS: ClassVar[dict[str, str]] = {
        "all": "TRUE",
        "running": "r.status = 'running'",
        "finished": "r.status = 'succeeded' AND NOT EXISTS (SELECT 1 FROM ailn.run_document d"
        " WHERE d.run_id = r.run_id AND d.status = 'failed')",
        "failed": "r.status = 'failed' OR (r.status <> 'running' AND EXISTS (SELECT 1 FROM ailn.run_document d"
        " WHERE d.run_id = r.run_id AND d.status = 'failed'))",
    }

    async def run_summaries(
        self,
        store: str,
        *,
        view: str = "all",
        limit: int = 25,
        offset: int = 0,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        """A page of the store's runs, newest first, each with its document counts (no documents),
        and how many runs the view holds."""
        where = self.RUN_VIEWS[view]
        # Started within [since, until): either end may be open.
        when = "($2::timestamptz IS NULL OR r.started_at >= $2) AND ($3::timestamptz IS NULL OR r.started_at < $3)"
        total = await self.pool.fetchval(
            f"SELECT count(*) FROM ailn.ingest_run r WHERE r.store = $1 AND ({where}) AND {when}",
            store,
            since,
            until,
        )
        rows = await self.pool.fetch(
            "SELECT r.run_id, r.kind, r.source, r.status, r.started_by, r.started_at, r.finished_at, r.progress,"
            " count(d.doc_id) AS documents,"
            " count(d.doc_id) FILTER (WHERE d.status = 'processed') AS processed,"
            " count(d.doc_id) FILTER (WHERE d.status = 'failed') AS failed,"
            " count(d.doc_id) FILTER (WHERE d.outcome IN ('unchanged', 'duplicate', 'unsupported', 'refused'))"
            " AS skipped,"
            " (SELECT count(*) FROM ailn.block b WHERE b.run_id = r.run_id) AS blocks"
            f" FROM ailn.ingest_run r LEFT JOIN ailn.run_document d ON d.run_id = r.run_id"
            f" WHERE r.store = $1 AND ({where}) AND {when}"
            " GROUP BY r.run_id ORDER BY r.started_at DESC LIMIT $4 OFFSET $5",
            store,
            since,
            until,
            limit,
            offset,
        )
        return [{**dict(r), "progress": _json(r["progress"])} for r in rows], total

    async def is_failed(self, run_id: str) -> bool:
        """Whether the run is one the Failed view lists (and so can be deleted)."""
        return bool(
            await self.pool.fetchval(
                f"SELECT EXISTS (SELECT 1 FROM ailn.ingest_run r WHERE r.run_id = $1 AND ({self.RUN_VIEWS['failed']}))",
                run_id,
            )
        )

    async def delete_run(self, run_id: str) -> bool:
        """Delete one failed run's record: its document rows and blocks go with it; catalogued
        documents stay (their ``run_id`` is cleared) and nothing in LightRAG changes. Only a run the
        Failed view lists, never a running one; False when it isn't one."""
        done = await self.pool.execute(
            f"DELETE FROM ailn.ingest_run r WHERE r.run_id = $1 AND ({self.RUN_VIEWS['failed']})", run_id
        )
        return done.endswith(" 1")

    async def delete_failed_runs(
        self,
        store: str,
        *,
        since: datetime | None = None,
        until: datetime | None = None,
        expected: int | None = None,
    ) -> int:
        """Delete every run of the store the Failed view lists, started in [since, until) (either end
        open), as ``delete_run`` does each. Returns how many went. With ``expected``, deletes nothing
        unless that is how many there are (``FailedRunsChangedError``): what a confirmation showed."""
        where = (
            f"r.store = $1 AND ({self.RUN_VIEWS['failed']})"
            " AND ($2::timestamptz IS NULL OR r.started_at >= $2) AND ($3::timestamptz IS NULL OR r.started_at < $3)"
        )
        async with self.pool.acquire() as conn, conn.transaction():
            if expected is not None:
                ids = await conn.fetch(
                    f"SELECT r.run_id FROM ailn.ingest_run r WHERE {where} FOR UPDATE", store, since, until
                )
                if len(ids) != expected:
                    raise FailedRunsChangedError(f"{len(ids)} failed runs now, not {expected}")
            done = await conn.execute(f"DELETE FROM ailn.ingest_run r WHERE {where}", store, since, until)
        return int(done.split()[-1])

    async def pipeline_history(self, run_id: str, tail: int = 200) -> list[str] | None:
        """The last lines of LightRAG's pipeline log while this run holds its store, else None."""
        row = await self.pool.fetchrow("SELECT store, status FROM ailn.ingest_run WHERE run_id = $1", run_id)
        if row is None or row["status"] != "running" or self._holders.get(row["store"]) != run_id:
            return None
        from lightrag.kg.shared_storage import get_namespace_data

        opened = await self.registry.open(row["store"])
        state = await get_namespace_data("pipeline_status", workspace=opened.rag.workspace)
        history = state.get("history_messages") or []
        return [str(m) for m in list(history)[-tail:]]

    async def list_runs(self, store: str, limit: int = 50) -> list[RunReport]:
        rows = await self.pool.fetch(
            "SELECT run_id FROM ailn.ingest_run WHERE store = $1 ORDER BY started_at DESC LIMIT $2", store, limit
        )
        return [await self.get_run(r["run_id"]) for r in rows]

    # --- the run ----------------------------------------------------------------------------------

    async def _create_run(
        self,
        store: str,
        source: str,
        started_by: str,
        redact_policy: RedactPolicy | None,
        chunking: str | None,
        prune: str | None,
    ) -> tuple[str, dict[str, Any]]:
        await self.registry.get(store)  # StoreNotFoundError before anything is written
        if chunking is not None and chunking not in lightrag_api.CHUNKING_STRATEGIES:
            raise ValueError(f"chunking is one of {', '.join(lightrag_api.CHUNKING_STRATEGIES)}; got {chunking!r}")
        _check_prune(prune)
        options = {"redact": redact_policy or self.registry.settings.redact, "chunking": chunking, "prune": prune}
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
        async def work() -> None:
            opened = await self.registry.open(store)
            async with self._locked(opened, run_id):
                items = await self._prepare(opened, run_id, documents, options)
                with run_scope(run_id) as run:
                    await self._hand_to_lightrag(opened, run_id, items, options["chunking"])
                    blocks = run.finish()
                blocks = await self._name_embedding_blocks(opened, blocks, [i.doc_id for i in items if not i.skipped])
                await self._record(opened, run_id, items, blocks)
                if options["redact"] == "on-block" and run_id not in self._cancel_requested:
                    blocked = {b.doc_id for b in blocks if b.doc_id} & {i.doc_id for i in items if not i.redacted}
                    if blocked:
                        names = {i.doc_id: (i.name, i.outcome) for i in items if i.doc_id in blocked}
                        await self._redacted_retry(opened, run_id, names)

        await self._finishing(run_id, work())
        return await self.get_run(run_id)

    async def _prepare(
        self, opened: OpenStore, run_id: str, documents: Iterable[SourceDocument], options: dict[str, Any]
    ) -> list[_Item]:
        """Classify every document, redact under 'always', delete what is gone (prune) and what will
        be replaced, then write catalog rows. Deletes come before any insert, so stale descriptions
        are gone before new ones merge into the same entities."""
        store = opened.record.name
        supported = lightrag_api.supported_suffixes()
        items = [await self._classify(opened, item, supported, options["redact"]) for item in _items(documents)]
        if options.get("prune"):
            if not items:
                raise ValueError("refusing to prune with no documents: that would delete everything under the prefix")
            removed = await self._gone(store, items, options["prune"])
        else:
            removed = []
        for item in items:
            if item.skipped:
                continue
            if options["redact"] == "always":
                await self._redact_up_front(item, item.name[item.name.rfind(".") :])
                if item.skipped:
                    continue
            if item.needs_delete and not await self._delete(opened, item):
                continue
        for item in removed:
            if await self._delete(opened, item):
                await self.pool.execute(
                    "DELETE FROM ailn.document WHERE store = $1 AND doc_id = $2", store, item.doc_id
                )
        for item in items:
            if not item.skipped:
                await self._write_catalog(store, run_id, item)
        return [*items, *removed]

    async def _classify(self, opened: OpenStore, item: _Item, supported: frozenset[str], policy: str) -> _Item:
        """Set what will happen to one document, from the catalog's hash and LightRAG's status."""
        suffix = item.name[item.name.rfind(".") :]
        if item.source.path is not None and suffix not in supported:
            item.outcome = "unsupported"
            return item
        if policy == "always" and item.text is None and suffix not in PLAIN_TEXT_SUFFIXES:
            item.outcome, item.error_class = "refused", "redaction:needs-text"
            return item
        previous = await self.pool.fetchval(
            "SELECT content_sha256 FROM ailn.document WHERE store = $1 AND doc_id = $2",
            opened.record.name,
            item.doc_id,
        )
        held = await opened.rag.doc_status.get_by_id(item.doc_id)
        state = _status(held.get("status")) if held else None
        if previous == item.sha:
            if state == "processed":
                item.outcome = "unchanged"
            elif state in UNFINISHED and policy != "always":
                item.outcome, item.resume = "resumed", True  # LightRAG picks it up where it stopped
            else:  # failed, being deleted, never enqueued, or must be redacted afresh
                item.outcome, item.needs_delete = "resumed", held is not None
            return item
        item.needs_delete = held is not None
        item.outcome = "replaced" if held is not None else "new"
        return item

    async def _gone(self, store: str, items: list[_Item], prefix: str) -> list[_Item]:
        """Catalog documents under ``prefix`` that this run doesn't hold."""
        here = {i.doc_id for i in items}
        rows = await self.pool.fetch(
            "SELECT doc_id, source_id FROM ailn.document WHERE store = $1 AND starts_with(source_id, $2)"
            " ORDER BY source_id",
            store,
            prefix,
        )
        return [
            _Item(
                SourceDocument(r["source_id"], text=" "),
                unique_name(r["source_id"]),
                r["doc_id"],
                "",
                outcome="removed",
            )
            for r in rows
            if r["doc_id"] not in here
        ]

    async def _delete(self, opened: OpenStore, item: _Item) -> bool:
        result = await opened.rag.adelete_by_doc_id(item.doc_id)
        status = getattr(result, "status", None)
        if status in ("success", "not_found"):
            return True
        item.outcome, item.error_class = "failed", _delete_error(result)
        return False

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
        texts = [i for i in items if not i.skipped and not i.resume and i.text is not None]
        files = [i for i in items if not i.skipped and not i.resume and i.text is None]
        for item in files:
            staged = opened.input_dir / item.name
            await asyncio.to_thread(shutil.copyfile, item.source.path, staged)  # type: ignore[arg-type]
            await lightrag_api.enqueue_file(opened.rag, staged, run_id)
        if texts:  # also processes what the files queued
            await lightrag_api.index_texts(
                opened.rag, [i.text for i in texts], [i.name for i in texts], run_id, chunking
            )  # type: ignore[misc]
        elif files or any(i.resume and not i.skipped for i in items):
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
                if outcome == "removed":
                    status_value = "deleted"
                elif not item.skipped:
                    found = by_name.get(item.name)
                    if found is None and item.resume:  # resumed from an earlier run's track id
                        held = await opened.rag.doc_status.get_by_ids([item.doc_id])
                        found = (None, _as_status(held[0]), None) if held and held[0] else None
                    if found is None:
                        outcome, error_class = "failed", error_class or "not-enqueued"
                    else:
                        dup, status, dup_class = found
                        status_value = _status(status.status)
                        chunks = status.chunks_count
                        if dup:
                            outcome, error_class = "duplicate", dup_class
                        elif status_value == "failed":
                            error_class = error_class or _error_class(getattr(status, "error_msg", None))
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
                item.outcome, item.error_class, item.text = "failed", _delete_error(result), None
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


def _items(documents: Iterable[SourceDocument]) -> list[_Item]:
    items, seen = [], set()
    for doc in documents:
        name = unique_name(doc.source_id, doc.name_hint)
        doc_id = lightrag_api.doc_id_for(name)
        if doc_id in seen:  # the same source twice in one run: the first wins
            continue
        seen.add(doc_id)
        items.append(_Item(doc, name, doc_id, doc.content_sha256(), text=doc.text))
    return items


def _check_prune(prune: str | None) -> None:
    if prune is not None and not prune.strip():
        raise ValueError("prune is a source-id prefix such as 'docs/'; an empty one would cover the whole store")


@dataclass
class _HeldStatus:
    status: Any
    chunks_count: int | None
    error_msg: str | None = None


def _as_status(row: dict[str, Any]) -> _HeldStatus:
    return _HeldStatus(row.get("status"), row.get("chunks_count"), row.get("error_msg"))


def _error_class(error_msg: str | None) -> str:
    """``model:<failure>[:<http status>]`` when LightRAG's message carries AILN's gateway error
    (content-free by design), else ``lightrag``: the message itself stays in LightRAG's doc status."""
    from ailn_graphrag.bridge.logs import model_error

    known = model_error(error_msg or "")
    if known is None:
        return "lightrag"
    _, failure = known.split(": ", 1)
    kind = failure.split(" ", 1)[0]
    status = re.search(r"HTTP (\d{3})", known)
    return f"model:{kind}" + (f":{status.group(1)}" if status else "")


def _status(value: Any) -> str:
    return str(getattr(value, "value", value))


def _json(value: Any) -> dict[str, Any]:
    return json.loads(value) if isinstance(value, str) else dict(value)


def _default_masker() -> Masker:
    from .redaction import EEUtilsMasker

    return EEUtilsMasker()
