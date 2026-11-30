"""Importing a LightRAG file store into a Postgres store (LDR-0040).

``plan`` reads the folder and says what an import would do, writing nothing. ``run``:

1. refuses a store that holds documents, unless they all came from an earlier import of the same
   folder (then the import continues: every write is an upsert);
2. bundles a passage store's documents, one per source (``bundle.py``), then renames
   every document to AILN's unique name and doc id, and its chunks with it;
3. writes each storage through the store's own LightRAG storages, in batches, with progress:
   documents, chunks, entity and relation tracking, the extraction cache, the graph, the vectors
   (served from the folder's own vectors when their size matches, so no gateway call; otherwise
   embedded through the gateway), and last the document statuses, so a document reads
   ``processed`` only once everything behind it is in;
4. writes the catalog (title and URL from each document's ``# Title`` / ``Source:`` lines) and the
   run's per-document rows;
5. verifies: counts per storage, every chunk a document lists, every chunk an entity cites.

It makes no LLM call. Progress goes to a callback (the CLI's progress line) and to the run's
``progress`` column (the console, M3), at most every two seconds and at each phase.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ailn_graphrag.bridge import known_vectors
from ailn_graphrag.engine import OpenStore, StoreRegistry
from ailn_graphrag.telemetry import get_logger, record_stage, set_attributes, span

from .bundle import bundle_passages, is_duplicate
from .folder import LightRagFolder, read_folder
from .renames import Renames, plan_renames

logger = get_logger(__name__)

BATCH = 500
VECTOR_BATCH = 256
PROGRESS_EVERY_SEC = 2.0
TITLE = re.compile(r"^#\s+(.+)$", re.MULTILINE)
SOURCE = re.compile(r"^Source:\s*(\S+)\s*$", re.MULTILINE)
# What LightRAG's storages are called on the instance, for each folder namespace.
KV_TARGETS = {
    "full_docs": "full_docs",
    "text_chunks": "text_chunks",
    "full_entities": "full_entities",
    "full_relations": "full_relations",
    "entity_chunks": "entity_chunks",
    "relation_chunks": "relation_chunks",
    "llm_response_cache": "llm_response_cache",
}
VECTOR_TARGETS = {"chunks": "chunks_vdb", "entities": "entities_vdb", "relationships": "relationships_vdb"}
PHASES = (
    "documents",
    "chunks",
    "tracking",
    "cache",
    "graph nodes",
    "graph edges",
    "vectors",
    "statuses",
    "catalog",
    "verify",
)


def new_run_id() -> str:
    return f"import_{uuid.uuid4().hex}"


class ImportRefusedError(RuntimeError):
    pass


@dataclass
class ImportProgress:
    run_id: str
    phase: str
    done: int
    total: int
    phase_index: int  # 1-based
    phases: int
    elapsed_sec: float

    @property
    def fraction(self) -> float:
        return self.done / self.total if self.total else 1.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "phase": self.phase,
            "done": self.done,
            "total": self.total,
            "phase_index": self.phase_index,
            "phases": self.phases,
            "elapsed_sec": round(self.elapsed_sec, 1),
        }


ProgressCallback = Callable[[ImportProgress], None]


@dataclass
class ImportPlan:
    folder: str
    store: str
    counts: dict[str, int]
    documents: int
    vectors: str  # "reuse" or "re-embed"
    vector_dimensions: int | None
    embedding_calls: int  # estimated gateway embedding calls (0 when vectors are reused)
    resumes: str | None  # the earlier import run this continues, if any
    fingerprint: str = ""  # the folder's, which tells a rerun of the same import
    statuses: dict[str, int] = field(default_factory=dict)  # documents per LightRAG status
    duplicates_dropped: int = 0  # LightRAG's dup-* records: duplicate attempts, no content
    chunks_without_vectors: int = 0  # chunks the folder holds no vector for (copied as they are)
    bundled_passages: int = 0  # a passage store's documents, bundled per source into ``documents`` (LDR-0067)
    warnings: list[str] = field(default_factory=list)


@dataclass
class ImportReport:
    run_id: str
    store: str
    status: str
    plan: ImportPlan
    written: dict[str, int]
    vectors_reused: int
    vectors_embedded: int
    problems: list[str]
    seconds: float


class Importer:
    def __init__(self, registry: StoreRegistry) -> None:
        self.registry = registry
        self.pool = registry.pool

    async def plan(
        self, folder: Path | str, store: str, *, re_embed: bool = False, new_store: bool = False
    ) -> ImportPlan:
        """``new_store``: plan for a store that doesn't exist yet (the console checks the folder
        before creating anything); an existing store is checked as usual."""
        source = await asyncio.to_thread(_read, Path(folder))
        return await self._plan(source, store, re_embed, new_store=new_store)

    async def run(
        self,
        folder: Path | str,
        store: str,
        *,
        re_embed: bool = False,
        progress: ProgressCallback | None = None,
        started_by: str = "python",
        run_id: str | None = None,
    ) -> ImportReport:
        """``run_id``: the id to give a new import (the API returns it before the import runs);
        an unfinished import of the same folder keeps its own."""
        started = time.monotonic()
        source = await asyncio.to_thread(_read, Path(folder))
        plan = await self._plan(source, store, re_embed)
        opened = await self.registry.open(store)
        run_id = plan.resumes or run_id or new_run_id()
        options = {"folder": str(source.path), "fingerprint": source.fingerprint, "vectors": plan.vectors}
        if plan.resumes:
            await self.pool.execute(
                "UPDATE ailn.ingest_run SET status = 'running', finished_at = NULL, started_by = $2 WHERE run_id = $1",
                run_id,
                started_by,
            )
        else:
            await self.pool.execute(
                "INSERT INTO ailn.ingest_run (run_id, store, source, options, started_by, kind)"
                " VALUES ($1, $2, $3, $4, $5, 'import')",
                run_id,
                store,
                f"import {source.path.name}",
                json.dumps(options),
                started_by,
            )
        tracker = _Tracker(self.pool, run_id, started, progress)
        renames = plan_renames(source.kv["doc_status"], source.kv["text_chunks"])
        written: dict[str, int] = {}
        reused = embedded = 0
        try:
            with span("ailn.import", phase="all", documents=plan.documents) as top:
                async with opened.write_lock:
                    await self._kv(opened, source, renames, tracker, written)
                    await self._graph(opened, source, renames, tracker, written)
                    reused, embedded = await self._vectors(opened, source, renames, plan, tracker, written)
                    await self._statuses(opened, source, renames, tracker, written)
                    await self._catalog(store, run_id, source, renames, tracker)
                problems = await self._verify(opened, source, renames, tracker)
                set_attributes(top, outcome="ok" if not problems else "problems", items=sum(written.values()))
        except asyncio.CancelledError:
            await asyncio.shield(self._finish(run_id, "cancelled", tracker))
            raise
        except BaseException:
            await asyncio.shield(self._finish(run_id, "failed", tracker))
            raise
        status = "succeeded" if not problems else "failed"
        tracker.report = {  # with the run, so an import followed over HTTP can print its report
            "written": written,
            "vectors_reused": reused,
            "vectors_embedded": embedded,
            "problems": problems,
            "seconds": round(time.monotonic() - started, 1),
        }
        await self._finish(run_id, status, tracker)
        logger.info(
            "import: %s documents into store %s, %s vectors reused, %s embedded, %d problems",
            plan.documents,
            store,
            reused,
            embedded,
            len(problems),
        )
        return ImportReport(
            run_id, store, status, plan, written, reused, embedded, problems, round(time.monotonic() - started, 1)
        )

    async def reserve(self, plan: ImportPlan, run_id: str, started_by: str) -> None:
        """Write the run's row now, before the import reads the folder again, so its id can be
        handed out (the API returns it) and followed at once. ``run`` then continues this row."""
        options = {"folder": plan.folder, "fingerprint": plan.fingerprint, "vectors": plan.vectors}
        await self.pool.execute(
            "INSERT INTO ailn.ingest_run (run_id, store, source, options, started_by, kind)"
            " VALUES ($1, $2, $3, $4, $5, 'import') ON CONFLICT (run_id) DO UPDATE SET status = 'running',"
            " finished_at = NULL, started_by = EXCLUDED.started_by",
            run_id,
            plan.store,
            f"import {Path(plan.folder).name}",
            json.dumps(options),
            started_by,
        )

    # --- plan -------------------------------------------------------------------------------------

    async def _plan(self, source: LightRagFolder, store: str, re_embed: bool, *, new_store: bool = False) -> ImportPlan:
        from ailn_graphrag.engine import StoreNotFoundError

        try:
            await self.registry.get(store)
        except StoreNotFoundError:
            if not new_store:
                raise
            resumes = None
        else:
            resumes = await self._check_target(store, source.fingerprint)
        renames = plan_renames(source.kv["doc_status"], source.kv["text_chunks"])
        dims = source.dimensions
        want = self.registry.settings.embedding.dimensions
        reuse = not re_embed and dims == want and all(v.vectors is not None for v in source.vectors.values())
        warnings = list(source.warnings)
        if not re_embed and dims not in (None, want):
            warnings.append(
                f"the folder's vectors have {dims} dimensions and AILN embeds with {want}: they are computed again"
            )
        to_embed = 0 if reuse else sum(len(v.records) for v in source.vectors.values())
        batch = self.registry.settings.embedding.batch_size or 64
        statuses: dict[str, int] = {}
        duplicates = 0
        for key, row in source.kv["doc_status"].items():
            if is_duplicate(key, row):
                duplicates += 1
                continue
            status = str(row.get("status") or "unknown")
            statuses[status] = statuses.get(status, 0) + 1
        with_vectors = {r.get("__id__") for r in source.vectors["chunks"].records}
        without = sum(1 for c in source.kv["text_chunks"] if c not in with_vectors)
        unfinished = sum(n for s, n in statuses.items() if s in ("pending", "parsing", "analyzing", "processing"))
        if unfinished:
            warnings.append(
                f"{unfinished:,} documents were unfinished (pending or processing) in the folder; after the "
                "import, `ailn-graphrag ingest --store <store> --retry-failed` processes them with the failed ones"
            )
        if statuses.get("failed"):
            warnings.append(
                f"{statuses['failed']:,} documents are failed in the folder and stay failed; after the import, "
                "`ailn-graphrag ingest --store <store> --retry-failed` retries them"
            )
        if without:
            warnings.append(
                f"{without:,} chunks have no vector in the folder; they are copied as they are "
                "(vector search won't find them until their documents are processed again)"
            )
        return ImportPlan(
            folder=str(source.path),
            store=store,
            counts=source.counts(),
            documents=len(renames.documents),
            vectors="reuse" if reuse else "re-embed",
            vector_dimensions=dims,
            embedding_calls=-(-to_embed // batch),
            resumes=resumes,
            fingerprint=source.fingerprint,
            statuses=statuses,
            duplicates_dropped=duplicates,
            chunks_without_vectors=without,
            bundled_passages=source.bundled[0] if source.bundled else 0,
            warnings=warnings,
        )

    async def _check_target(self, store: str, fingerprint: str) -> str | None:
        """None for an empty store; the run id of an unfinished import of the same folder, to
        continue; otherwise refuse (LDR-0040: imports go into new or empty stores only)."""
        opened = await self.registry.open(store)
        counts = await opened.rag.doc_status.get_all_status_counts()
        held = sum(n for k, n in counts.items() if k != "all")
        runs = await self.pool.fetch(
            "SELECT run_id, kind, status, options FROM ailn.ingest_run WHERE store = $1 ORDER BY started_at", store
        )
        if not held and not runs:
            return None
        imports = [r for r in runs if r["kind"] == "import" and _json(r["options"]).get("fingerprint") == fingerprint]
        others = [r for r in runs if r not in imports]
        if imports and not others and imports[-1]["status"] != "succeeded":
            return imports[-1]["run_id"]
        if imports and not others and imports[-1]["status"] == "succeeded":
            raise ImportRefusedError(f"store {store!r} already holds this import (run {imports[-1]['run_id']})")
        raise ImportRefusedError(
            f"store {store!r} already holds documents; import into a new store "
            f"(`ailn-graphrag stores import <folder> --store <new-name> --create`)"
        )

    # --- phases -----------------------------------------------------------------------------------

    async def _kv(
        self, opened: OpenStore, source: LightRagFolder, renames: Renames, tracker: _Tracker, written: dict[str, int]
    ) -> None:
        rag = opened.rag
        order = [
            ("documents", ["full_docs"]),
            ("chunks", ["text_chunks"]),
            ("tracking", ["full_entities", "full_relations", "entity_chunks", "relation_chunks"]),
            ("cache", ["llm_response_cache"]),
        ]
        for phase, namespaces in order:
            records = [
                (ns, k, v)
                for ns in namespaces
                for k, v in source.kv[ns].items()
                if not (ns == "llm_response_cache" and not k.startswith("default:"))  # extraction cache only
                and not k.startswith("dup-")
            ]
            await tracker.phase(phase, len(records))
            with span("ailn.import.phase", phase=phase, items=len(records)):
                started = time.monotonic()
                for start in range(0, len(records), BATCH):
                    batch = records[start : start + BATCH]
                    by_ns: dict[str, dict[str, Any]] = {}
                    for ns, key, value in batch:
                        by_ns.setdefault(ns, {})[renames.key(key)] = renames.apply(value)
                    for ns, data in by_ns.items():
                        await getattr(rag, KV_TARGETS[ns]).upsert(data)
                        written[ns] = written.get(ns, 0) + len(data)
                    await tracker.advance(len(batch))
                for ns in namespaces:
                    await getattr(rag, KV_TARGETS[ns]).index_done_callback()
                record_stage(f"import_{phase.replace(' ', '_')}", time.monotonic() - started)

    async def _graph(
        self, opened: OpenStore, source: LightRagFolder, renames: Renames, tracker: _Tracker, written: dict[str, int]
    ) -> None:
        graph = opened.rag.chunk_entity_relation_graph
        nodes = [(n, renames.apply(attrs)) for n, attrs in source.nodes]
        edges = [(a, b, renames.apply(attrs)) for a, b, attrs in source.edges]
        await tracker.phase("graph nodes", len(nodes))
        with span("ailn.import.phase", phase="graph nodes", items=len(nodes)):
            started = time.monotonic()
            for start in range(0, len(nodes), BATCH):
                batch = nodes[start : start + BATCH]
                await graph.upsert_nodes_batch(batch)
                await tracker.advance(len(batch))
            record_stage("import_graph_nodes", time.monotonic() - started)
        await tracker.phase("graph edges", len(edges))
        with span("ailn.import.phase", phase="graph edges", items=len(edges)):
            started = time.monotonic()
            for start in range(0, len(edges), BATCH):
                batch = edges[start : start + BATCH]
                await graph.upsert_edges_batch(batch)
                await tracker.advance(len(batch))
            await graph.index_done_callback()
            record_stage("import_graph_edges", time.monotonic() - started)
        written["graph.nodes"], written["graph.edges"] = len(nodes), len(edges)

    async def _vectors(
        self,
        opened: OpenStore,
        source: LightRagFolder,
        renames: Renames,
        plan: ImportPlan,
        tracker: _Tracker,
        written: dict[str, int],
    ) -> tuple[int, int]:
        """Vector records through the store's own vector storages, which embed at their flush
        (LD-24): with the folder's vectors served by content, nothing reaches the gateway."""
        total = sum(len(v.records) for v in source.vectors.values())
        await tracker.phase("vectors", total)
        stats = opened.embedding_stats
        hits0, misses0 = stats.index_hits, stats.index_misses
        calls0 = stats.calls
        with span("ailn.import.phase", phase="vectors", items=total):
            started = time.monotonic()
            for ns, file in source.vectors.items():
                storage = getattr(opened.rag, VECTOR_TARGETS[ns])
                lookup: dict[str, Any] = {}
                if plan.vectors == "reuse" and file.vectors is not None:
                    lookup = {
                        r["content"]: file.vectors[i]
                        for i, r in enumerate(file.records)
                        if r.get("content") is not None
                    }
                for start in range(0, len(file.records), VECTOR_BATCH):
                    batch = file.records[start : start + VECTOR_BATCH]
                    data = {}
                    for record in batch:
                        meta = {k: v for k, v in record.items() if not k.startswith("__") and k != "vector"}
                        if ns == "chunks":
                            # Postgres keeps a chunk's tokens and order with its vector; nano-vectordb
                            # only its meta fields. LightRAG fills chunk vectors from the chunk
                            # records, so the import does too.
                            meta = {**meta, **(source.kv["text_chunks"].get(record["__id__"]) or {})}
                        data[renames.key(record["__id__"])] = renames.apply(meta)
                    with known_vectors(lookup):
                        await storage.upsert(data)
                        await storage.index_done_callback()  # embeds and writes this batch
                    written[f"vdb.{ns}"] = written.get(f"vdb.{ns}", 0) + len(data)
                    await tracker.advance(len(batch))
            record_stage("import_vectors", time.monotonic() - started)
        reused = stats.index_hits - hits0
        embedded = stats.index_misses - misses0 if plan.vectors == "reuse" else total
        if plan.vectors != "reuse":
            reused = 0
        logger.info(
            "import: vectors %d reused, %d embedded, %d embedding calls", reused, embedded, stats.calls - calls0
        )
        return reused, embedded

    async def _statuses(
        self, opened: OpenStore, source: LightRagFolder, renames: Renames, tracker: _Tracker, written: dict[str, int]
    ) -> None:
        rows = {
            renames.key(k): renames.apply(v)
            for k, v in source.kv["doc_status"].items()
            if not k.startswith("dup-") and not (v.get("metadata") or {}).get("is_duplicate")
        }
        await tracker.phase("statuses", len(rows))
        items = list(rows.items())
        for start in range(0, len(items), BATCH):
            batch = dict(items[start : start + BATCH])
            await opened.rag.doc_status.upsert(batch)
            await tracker.advance(len(batch))
        await opened.rag.doc_status.index_done_callback()
        written["doc_status"] = len(rows)

    async def _catalog(
        self, store: str, run_id: str, source: LightRagFolder, renames: Renames, tracker: _Tracker
    ) -> None:
        await tracker.phase("catalog", len(renames.documents))
        docs = source.kv["full_docs"]
        statuses = source.kv["doc_status"]
        async with self.pool.acquire() as conn, conn.transaction():
            for d in renames.documents:
                content = str((docs.get(d.old_id) or {}).get("content") or "")
                found = TITLE.search(content)
                title = source.titles.get(d.old_id) or (found.group(1).strip() if found else d.source_id)
                url = SOURCE.search(content)
                await conn.execute(
                    "INSERT INTO ailn.document (store, doc_id, source_id, title, url, loader, loader_fields,"
                    " content_sha256, run_id) VALUES ($1, $2, $3, $4, $5, 'import', $6, $7, $8)"
                    " ON CONFLICT (store, doc_id) DO UPDATE SET title = EXCLUDED.title, url = EXCLUDED.url,"
                    " loader_fields = EXCLUDED.loader_fields, content_sha256 = EXCLUDED.content_sha256,"
                    " run_id = EXCLUDED.run_id, updated_at = now()",
                    store,
                    d.new_id,
                    d.source_id,
                    title,
                    url.group(1) if url else None,
                    json.dumps(
                        {"imported_from": source.path.name, "lightrag_name": d.old_name, "lightrag_id": d.old_id}
                    ),
                    hashlib.sha256(content.encode("utf-8")).hexdigest(),
                    run_id,
                )
                row = statuses.get(d.old_id) or {}
                await conn.execute(
                    "INSERT INTO ailn.run_document (run_id, doc_id, name, status, chunks, outcome)"
                    " VALUES ($1, $2, $3, $4, $5, 'new') ON CONFLICT (run_id, doc_id) DO UPDATE SET"
                    " status = EXCLUDED.status, chunks = EXCLUDED.chunks",
                    run_id,
                    d.new_id,
                    d.new_name,
                    str(row.get("status") or "unknown"),
                    _int(row.get("chunks_count")),
                )
        await tracker.advance(len(renames.documents))

    async def _verify(
        self, opened: OpenStore, source: LightRagFolder, renames: Renames, tracker: _Tracker
    ) -> list[str]:
        """Counts per storage, every chunk each document lists, every chunk each entity cites."""
        await tracker.phase("verify", 3)
        rag = opened.rag
        problems: list[str] = []
        statuses = await _aligned(rag.doc_status, [d.new_id for d in renames.documents])
        missing_docs = [d.new_id for d, s in zip(renames.documents, statuses, strict=True) if s is None]
        if missing_docs:
            problems.append(f"{len(missing_docs)} documents have no status")
        await tracker.advance(1)
        listed = [c for s in statuses if s for c in (s.get("chunks_list") or [])]
        found = await _aligned(rag.text_chunks, listed)
        missing_chunks = sum(1 for c in found if c is None)
        if missing_chunks:
            problems.append(f"{missing_chunks} chunks listed by documents are missing")
        await tracker.advance(1)
        expected_nodes = len(source.nodes)
        labels = await rag.chunk_entity_relation_graph.get_all_labels()
        if len(labels) != expected_nodes:
            problems.append(f"graph has {len(labels)} entities, the folder {expected_nodes}")
        cited = {c for _, attrs in source.nodes for c in renames.apply(attrs).get("source_id", "").split("<SEP>") if c}
        known = await _aligned(rag.text_chunks, sorted(cited))
        dangling = sum(1 for c in known if c is None)
        if dangling:
            problems.append(f"{dangling} chunks cited by entities are missing")
        await tracker.advance(1)
        return problems

    async def _finish(self, run_id: str, status: str, tracker: _Tracker) -> None:
        await tracker.save(force=True)
        await self.pool.execute(
            "UPDATE ailn.ingest_run SET status = $2, finished_at = now() WHERE run_id = $1", run_id, status
        )


class _Tracker:
    """Phase progress to the callback and, at most every two seconds and at each phase, to the run."""

    def __init__(self, pool: Any, run_id: str, started: float, callback: ProgressCallback | None) -> None:
        self.pool, self.run_id, self.started, self.callback = pool, run_id, started, callback
        self.current = ImportProgress(run_id, "starting", 0, 0, 0, len(PHASES), 0.0)
        self._saved = 0.0
        self.report: dict[str, Any] | None = None

    async def phase(self, name: str, total: int) -> None:
        index = PHASES.index(name) + 1
        self.current = ImportProgress(self.run_id, name, 0, total, index, len(PHASES), self._elapsed())
        self._emit()
        await self.save(force=True)

    async def advance(self, n: int) -> None:
        c = self.current
        self.current = ImportProgress(
            c.run_id, c.phase, min(c.done + n, c.total), c.total, c.phase_index, c.phases, self._elapsed()
        )
        self._emit()
        await self.save()

    async def save(self, force: bool = False) -> None:
        now = time.monotonic()
        if force or now - self._saved >= PROGRESS_EVERY_SEC:
            self._saved = now
            await self.pool.execute(
                "UPDATE ailn.ingest_run SET progress = $2 WHERE run_id = $1",
                self.run_id,
                json.dumps({**self.current.as_dict(), **({"report": self.report} if self.report else {})}),
            )

    def _elapsed(self) -> float:
        return time.monotonic() - self.started

    def _emit(self) -> None:
        if self.callback is not None:
            try:
                self.callback(self.current)
            except Exception:  # noqa: BLE001 - a progress display must never fail an import
                logger.warning("import: the progress callback failed; continuing")


def _read(path: Path) -> LightRagFolder:
    """The folder as the import writes it: a passage store bundled per source (LDR-0067)."""
    return bundle_passages(read_folder(path))


async def _aligned(storage: Any, ids: list[str]) -> list[Any]:
    """``get_by_ids`` with one entry per id, ``None`` where missing: LightRAG's Postgres storages
    return an empty list when none of the ids exist."""
    if not ids:
        return []
    found = await storage.get_by_ids(ids)
    if len(found) == len(ids):
        return list(found)
    return [await storage.get_by_id(i) for i in ids]


def _json(value: Any) -> dict[str, Any]:
    return json.loads(value) if isinstance(value, str) else dict(value or {})


def _int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
