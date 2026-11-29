"""P6 — the Python API: ``GraphRAG`` (the process's stores) and ``Store`` (one of them).

``GraphRAG`` owns what one process needs: the database pool, the store registry, the ingestor and
the gateway clients (one rate gate per process, cfr LDR-0032). ``Store`` binds ingest, documents,
the graph and query to one store, so callers never pass the store's name again. Everything is
async; ``ailn_graphrag.sync`` wraps it for notebooks and scripts (LDR-0039).

    async with GraphRAG.from_env() as rag:
        store = await rag.store("chc", create=True)
        run = await store.ingest_paths(["./docs"])
        answer = await store.answer("how do I dispute a charge?")
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterable, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, Self

from ailn_graphrag.config import RedactPolicy, Settings, library_environment, load_settings

from .documents import Chunk as DocumentChunk
from .documents import (
    DeleteResult,
    DocumentDetail,
    DocumentPage,
    Documents,
)
from .engine import StoreNotFoundError, StoreRecord, StoreRegistry
from .entity import Alias, Aliases, GlossaryPlan
from .entity.legend import Legend, LegendType
from .entity.resolution import Candidate, Job, Resolution
from .graph import EntityDetail, Graph, GraphSummary, MergeRecord, RelationDetail, Subgraph
from .ingest import Ingestor, IngestPlan, Masker, RunReport, SourceDocument, get_loader, load_files
from .llm import EmbeddingClient, ModelClient
from .query import Answer, Query, Retrieval, StreamEvent


class GraphRAG:
    """The stores of one process. Use as ``async with``; ``close`` finishes every store."""

    def __init__(
        self,
        settings: Settings,
        *,
        chat: ModelClient | None = None,
        embedder: EmbeddingClient | None = None,
        masker_factory: Any = None,
    ) -> None:
        self.settings = settings
        self._chat, self._embedder = chat, embedder
        self._masker_factory = masker_factory
        self._pool: Any = None
        self._imports: dict[str, Any] = {}  # background imports by run id
        self.registry: StoreRegistry | None = None
        self.ingestor: Ingestor | None = None
        self.documents: Documents | None = None
        self.graph: Graph | None = None
        self.query: Query | None = None
        self.aliases: Aliases | None = None
        self.resolution: Resolution | None = None
        self.legend: Legend | None = None

    @classmethod
    def from_env(cls, **kwargs: Any) -> GraphRAG:
        """Settings from the environment and ``ailn.toml``; ``.env`` is the caller's to load."""
        return cls(load_settings(), **kwargs)

    async def open(self) -> GraphRAG:
        """Connect to Postgres and the gateway, and start the services. ``async with`` calls it."""
        if self.registry is not None:
            return self
        import os

        from .db.pool import create_pool

        os.environ.update(library_environment(self.settings))  # safechain finds the ee-config file here
        chat, embedder = self._chat, self._embedder
        if chat is None:
            from .llm import GatewayModelClient

            chat = GatewayModelClient(self.settings.llm)
        if embedder is None:
            from .llm.embeddings import GatewayEmbeddingClient

            embedder = GatewayEmbeddingClient(self.settings.embedding)
        self._pool = await create_pool(self.settings.database_url)
        self.registry = StoreRegistry(self.settings, self._pool, chat, embedder)
        self.ingestor = Ingestor(self.registry, masker_factory=self._masker_factory)
        self.documents = Documents(self.registry)
        self.graph = Graph(self.registry)
        self.query = Query(self.registry)
        self.aliases = Aliases(self.registry)
        self.resolution = Resolution(self.registry, self.graph)
        self.legend = Legend(self.registry)
        return self

    async def close(self) -> None:
        """Cancel background ingests, finish every open store, close the pool. Safe to call twice."""
        if self.registry is None:
            return
        try:
            import asyncio

            for task in list(self._imports.values()):
                task.cancel()
            await asyncio.gather(*self._imports.values(), return_exceptions=True)
            await self.ingestor.aclose()  # type: ignore[union-attr]
            await self.resolution.aclose()  # type: ignore[union-attr]
            await self.registry.close()
        finally:
            await self._pool.close()
            self.registry = self.ingestor = self.documents = self.graph = self.query = self.aliases = None
            self.resolution = self.legend = None
            self._pool = None

    async def __aenter__(self) -> Self:
        return await self.open()

    async def __aexit__(self, *exc: object) -> None:
        await self.close()

    # --- stores -----------------------------------------------------------------------------------

    async def stores(self) -> list[StoreRecord]:
        """Every store's record."""
        return await self._registry().list()

    async def create_store(self, name: str, label: str = "") -> Store:
        """Create a store (``a-z``, ``0-9``, ``-``) and return it; refused if it exists."""
        await self._registry().create(name, label)
        return Store(self, name)

    async def store(self, name: str | None = None, *, create: bool = False, label: str = "") -> Store:
        """The store called ``name`` (default: ``AILN_DEFAULT_STORE``); ``create`` makes it if missing."""
        name = name or self.settings.default_store
        try:
            await self._registry().get(name)
        except StoreNotFoundError:
            if not create:
                raise
            await self._registry().create(name, label)
        return Store(self, name)

    async def delete_store(self, name: str) -> None:
        """Delete a store and everything in it, for good."""
        await self._registry().delete(name)

    async def clear_store(self, name: str, *, delete_llm_cache: bool = False) -> None:
        """Empty a store and keep it (its name, embedding model and run history)."""
        await self._registry().clear(name, delete_llm_cache=delete_llm_cache)

    async def relabel_store(self, name: str, label: str) -> StoreRecord:
        """Change a store's label."""
        return await self._registry().update_label(name, label)

    async def store_summaries(self) -> list[dict[str, Any]]:
        """Every store with its document count (the catalog) and last run, without opening any."""
        rows = await self._registry().pool.fetch(
            "SELECT s.name, (SELECT count(*) FROM ailn.document d WHERE d.store = s.name) AS documents,"
            " (SELECT max(started_at) FROM ailn.ingest_run r WHERE r.store = s.name) AS last_run_at"
            " FROM ailn.store s"
        )
        extra = {r["name"]: (r["documents"], r["last_run_at"]) for r in rows}
        return [
            {"record": record, "documents": extra[record.name][0], "last_run_at": extra[record.name][1]}
            for record in await self.stores()
        ]

    async def running_count(self) -> dict[str, int]:
        """Runs (ingests, imports, retries) going now, per store."""
        rows = await self._registry().pool.fetch(
            "SELECT store, count(*) AS n FROM ailn.ingest_run WHERE status = 'running' GROUP BY store"
        )
        return {r["store"]: r["n"] for r in rows}

    async def plan_import(
        self, folder: str | Path, store: str, *, re_embed: bool = False, new_store: bool = False
    ) -> Any:
        """What importing a LightRAG file store into ``store`` would do; writes nothing. With
        ``new_store``, a store that doesn't exist yet is planned as a new one."""
        from .lightrag_import import Importer

        return await Importer(self._registry()).plan(folder, store, re_embed=re_embed, new_store=new_store)

    async def import_lightrag(
        self,
        folder: str | Path,
        store: str,
        *,
        create: bool = False,
        label: str = "",
        re_embed: bool = False,
        progress: Any = None,
        started_by: str = "python",
    ) -> Any:
        """Copy a LightRAG file store (JSON, nano-vectordb, GraphML) into ``store``: a new or empty
        store, or an earlier unfinished import of the same folder, which this continues. Documents
        get AILN's unique names; no LLM call; vectors reused when their size matches.
        ``progress(ImportProgress)`` is called as it goes."""
        from .lightrag_import import Importer

        await self.store(store, create=create, label=label)
        return await Importer(self._registry()).run(
            folder, store, re_embed=re_embed, progress=progress, started_by=started_by
        )

    async def start_import(
        self,
        folder: str | Path,
        store: str,
        *,
        create: bool = False,
        label: str = "",
        re_embed: bool = False,
        started_by: str = "python",
    ) -> str:
        """``import_lightrag`` in the background; returns the run id (the run's progress is in its
        report). The plan runs first, so a refusal is raised here, before anything starts."""
        import asyncio

        from .lightrag_import import Importer
        from .lightrag_import.runner import new_run_id

        await self.store(store, create=create, label=label)
        importer = Importer(self._registry())
        plan = await importer.plan(folder, store, re_embed=re_embed)
        run_id = plan.resumes or new_run_id()
        await importer.reserve(plan, run_id, started_by)  # followable at once; run() continues this row
        task = asyncio.create_task(
            importer.run(folder, store, re_embed=re_embed, started_by=started_by, run_id=run_id),
            name=f"import {run_id}",
        )
        self._imports[run_id] = task
        task.add_done_callback(lambda t: (self._imports.pop(run_id, None), t.cancelled() or t.exception()))
        return run_id

    async def cancel_run(self, run_id: str) -> str:
        """Stop a running ingest, retry or import (``Ingestor.cancel``; an import stops between
        writes and continues when run again)."""
        task = self._imports.get(run_id)
        if task is not None:
            task.cancel()
            return "cancelled"
        return await self._ingestor().cancel(run_id)

    async def recover_interrupted(self) -> int:
        """Mark runs a stopped process left ``running`` as failed. Only for the process that owns the
        stores (the server, or a CLI when no server runs)."""
        recovered = await self._ingestor().recover_interrupted()
        await self.resolution.recover_interrupted()  # type: ignore[union-attr]
        return recovered

    def _registry(self) -> StoreRegistry:
        if self.registry is None:
            raise RuntimeError("GraphRAG is not open: use `async with GraphRAG(...)` or `await rag.open()`")
        return self.registry

    def _ingestor(self) -> Ingestor:
        self._registry()
        return self.ingestor  # type: ignore[return-value]


class Store:
    """One store: ingest, documents, graph and query, bound to its name."""

    def __init__(self, rag: GraphRAG, name: str) -> None:
        self.rag = rag
        self.name = name
        self.documents = StoreDocuments(self)
        """The store's documents."""
        self.graph = StoreGraph(self)
        """The store's knowledge graph."""
        self.aliases = StoreAliases(self)
        """Names that mean an entity, mapped to it at ingest (C05)."""
        self.resolution = StoreResolution(self)
        """Finding duplicate entities, and reviewing them (C05)."""
        self.legend = StoreLegend(self)
        """The entity types extraction uses, and their colours (C05)."""

    def __repr__(self) -> str:
        return f"Store({self.name!r})"

    async def record(self) -> StoreRecord:
        """The store's record: label, embedding model, when it was created."""
        return await self.rag._registry().get(self.name)

    # --- ingest -----------------------------------------------------------------------------------

    async def ingest(
        self,
        documents: Iterable[SourceDocument],
        *,
        source: str = "python",
        started_by: str = "python",
        redact: RedactPolicy | None = None,
        chunking: str | None = None,
        prune: str | None = None,
        background: bool = False,
    ) -> RunReport | str:
        """Ingest ``documents``; returns the run report, or with ``background`` the run id."""
        ingestor = self.rag._ingestor()
        kwargs = {
            "source": source,
            "started_by": started_by,
            "redact_policy": redact,
            "chunking": chunking,
            "prune": prune,
        }
        if background:
            return await ingestor.start(self.name, documents, **kwargs)  # type: ignore[arg-type]
        return await ingestor.ingest(self.name, documents, **kwargs)  # type: ignore[arg-type]

    async def ingest_paths(
        self, paths: Sequence[str | Path], *, recursive: bool = True, prune: bool = False, **kwargs: Any
    ) -> RunReport | str:
        """Files and folders through LightRAG's parsers. ``prune`` deletes documents under each folder
        that the folder no longer holds."""
        docs, prefix = _from_paths(paths, recursive)
        if prune and prefix is None:
            raise ValueError("prune needs exactly one folder: it deletes what that folder no longer holds")
        return await self.ingest(docs, source=_describe(paths), prune=prefix if prune else None, **kwargs)

    async def ingest_texts(
        self,
        texts: Sequence[str],
        *,
        sources: Sequence[str],
        titles: Sequence[str] | None = None,
        urls: Sequence[str | None] | None = None,
        **kwargs: Any,
    ) -> RunReport | str:
        """Raw texts, each under its source id (which names it for good)."""
        if len(sources) != len(texts) or (titles is not None and len(titles) != len(texts)):
            raise ValueError("texts, sources and titles must be the same length")
        docs = [
            SourceDocument(src, text=text, title=(titles[i] if titles else ""), url=(urls[i] if urls else None))
            for i, (text, src) in enumerate(zip(texts, sources, strict=True))
        ]
        return await self.ingest(docs, source=kwargs.pop("source", f"{len(docs)} texts"), **kwargs)

    async def ingest_loader(self, loader: str, options: Mapping[str, Any], **kwargs: Any) -> RunReport | str:
        """A named loader (``files``, ``text`` or an installed ``ailn_graphrag.loaders`` plugin)."""
        docs = list(get_loader(loader)(options))
        return await self.ingest(docs, source=kwargs.pop("source", f"loader {loader}"), **kwargs)

    async def plan(
        self, documents: Iterable[SourceDocument], *, redact: RedactPolicy | None = None, prune: str | None = None
    ) -> IngestPlan:
        """What an ingest of these documents would do to each one; nothing changes."""
        return await self.rag._ingestor().plan(self.name, documents, redact_policy=redact, prune=prune)

    async def plan_paths(
        self, paths: Sequence[str | Path], *, recursive: bool = True, prune: bool = False, **kwargs: Any
    ) -> IngestPlan:
        """What an ingest of these files and folders would do; nothing changes."""
        docs, prefix = _from_paths(paths, recursive)
        if prune and prefix is None:
            raise ValueError("prune needs exactly one folder: it deletes what that folder no longer holds")
        return await self.plan(docs, prune=prefix if prune else None, **kwargs)

    async def run(self, run_id: str) -> RunReport:
        """A run's report, finished or not."""
        return await self.rag._ingestor().get_run(run_id)

    async def wait(self, run_id: str) -> RunReport:
        """Wait for a background run to finish and return its report."""
        return await self.rag._ingestor().wait(run_id)

    async def plan_loader(
        self, loader: str, options: Mapping[str, Any], *, redact: RedactPolicy | None = None, prune: str | None = None
    ) -> IngestPlan:
        """What ``ingest_loader`` would do; nothing written."""
        docs = list(get_loader(loader)(options))
        return await self.plan(docs, redact=redact, prune=prune)

    async def repair_summary(self, *, apply: bool = False) -> dict[str, int]:
        """``repair``, as counts only (entity names stay out)."""
        return repair_summary(await self.repair(apply=apply))

    async def repair(self, *, apply: bool = False) -> dict[str, Any]:
        """Audit (and with ``apply`` rebuild) the documents' recovery anchors, LightRAG's own repair
        (``kg_integrity_repair.audit_kg_integrity``): what a delete or a retry needs when LightRAG
        refuses with "recovery anchor row(s) missing". Under the store's write lock."""
        from lightrag.tools.kg_integrity_repair import audit_kg_integrity

        opened = await self.rag._registry().open(self.name)
        async with opened.write_lock:
            return await audit_kg_integrity(opened.rag, apply=apply)

    async def runs(self, limit: int = 50) -> list[RunReport]:
        """The store's recent runs, newest first."""
        return await self.rag._ingestor().list_runs(self.name, limit)

    async def run_summaries(
        self,
        *,
        view: str = "all",
        limit: int = 25,
        offset: int = 0,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        """A page of the store's runs with their document counts, and the total for the view
        (``all``, ``running``, ``finished``: succeeded with no failed document, ``failed``: the run
        or a document in it failed); ``since`` and ``until`` keep runs started in that span (until
        excluded)."""
        return await self.rag._ingestor().run_summaries(
            self.name, view=view, limit=limit, offset=offset, since=since, until=until
        )

    async def delete_failed_runs(
        self, *, since: datetime | None = None, until: datetime | None = None, expected: int | None = None
    ) -> int:
        """Delete the store's failed runs (those the ``failed`` view lists), started in [since,
        until). Only run history goes: documents stay in the store. Returns how many. With
        ``expected``, nothing is deleted unless there are exactly that many."""
        return await self.rag._ingestor().delete_failed_runs(self.name, since=since, until=until, expected=expected)

    async def delete_run(self, run_id: str) -> bool:
        """Delete one failed run of this store (history only); False when it isn't a failed run here."""
        row = await self.rag._ingestor().pool.fetchval("SELECT store FROM ailn.ingest_run WHERE run_id = $1", run_id)
        if row != self.name:
            return False
        return await self.rag._ingestor().delete_run(run_id)

    async def retry_failed(self, *, started_by: str = "python", background: bool = False) -> RunReport | str:
        """Retry the store's failed and unfinished documents, as a new run."""
        return await self.rag._ingestor().retry_failed(self.name, started_by=started_by, background=background)  # type: ignore[arg-type]

    async def retry_redacted(
        self, doc_ids: list[str], *, started_by: str = "python", background: bool = False
    ) -> RunReport | str:
        """Retry the given documents with their text redacted, as a new run."""
        return await self.rag._ingestor().retry_redacted(
            self.name,
            doc_ids,
            started_by=started_by,  # type: ignore[arg-type]
            background=background,
        )

    # --- query ------------------------------------------------------------------------------------

    async def retrieve(self, query: str, **params: Any) -> Retrieval:
        """The evidence for a question (keywords, entities, relations, chunks, references), without an answer.

        ``params`` are LightRAG's query parameters (``mode``, ``top_k``, ``chunk_top_k``, ...)."""
        return await self._query().retrieve(self.name, query, **params)

    async def answer(self, query: str, **params: Any) -> Answer:
        """An answer to a question, with the evidence it was built from."""
        return await self._query().answer(self.name, query, **params)

    async def answer_stream(self, query: str, **params: Any) -> AsyncIterator[StreamEvent]:
        """An answer as events: ``progress``, ``evidence``, ``delta`` pieces, then ``done`` or ``error``."""
        from contextlib import aclosing

        # aclosing: closing this generator (a client that left) closes the query's stream at once,
        # which cancels the query, instead of leaving it to the garbage collector.
        async with aclosing(self._query().answer_stream(self.name, query, **params)) as events:
            async for event in events:
                yield event

    async def prompt(self, query: str, *, context_only: bool = False, **params: Any) -> str:
        """The prompt LightRAG would send, or with ``context_only`` the assembled context; no model call for the answer."""
        return await self._query().prompt(self.name, query, context_only=context_only, **params)

    async def retrieve_many(self, queries: Sequence[str], *, concurrency: int = 16, **params: Any) -> list[Retrieval]:
        """The evidence for many questions: one keyword call and one embedding call for the batch, then concurrent searches."""
        return await self._query().retrieve_many(self.name, queries, concurrency=concurrency, **params)

    def _query(self) -> Query:
        self.rag._registry()
        return self.rag.query  # type: ignore[return-value]


class StoreDocuments:
    """``Documents`` bound to one store."""

    def __init__(self, store: Store) -> None:
        self._store = store

    def _svc(self) -> Documents:
        self._store.rag._registry()
        return self._store.rag.documents  # type: ignore[return-value]

    async def list(self, **kwargs: Any) -> DocumentPage:
        """A page of documents, filtered by ``statuses`` and ``search``, sorted and paged."""
        return await self._svc().list(self._store.name, **kwargs)

    async def counts(self) -> dict[str, int]:
        """Document counts per status, plus ``processed_with_blocks``."""
        return await self._svc().counts(self._store.name)

    async def get(self, doc_id: str) -> DocumentDetail:
        """One document: catalog, status, error if it failed, entities, relations and blocks."""
        return await self._svc().get(self._store.name, doc_id)

    async def chunks(self, doc_id: str, *, offset: int = 0, limit: int = 50) -> list[DocumentChunk]:
        """A document's chunks in order."""
        return await self._svc().chunks(self._store.name, doc_id, offset=offset, limit=limit)

    async def content(self, doc_id: str) -> str:
        """A document's full text."""
        return await self._svc().content(self._store.name, doc_id)

    async def delete(self, doc_ids: list[str], **kwargs: Any) -> list[DeleteResult]:
        """Delete documents, with their chunks and their part of the graph; one result per id."""
        return await self._svc().delete(self._store.name, doc_ids, **kwargs)

    async def reset_pipeline(self) -> dict[str, Any]:
        """Clear a ``recovery_required`` fence, as LightRAG's force reset does (LDR-0056). It repairs
        nothing: check the sources first. Refused while a run of the store is running."""
        return await self._svc().reset_pipeline(self._store.name)

    async def cancel_pipeline(self) -> bool:
        """Ask LightRAG's running pipeline to stop (False when it isn't busy)."""
        return await self._svc().cancel_pipeline(self._store.name)

    async def pipeline_status(self) -> dict[str, Any]:
        """LightRAG's pipeline status for this store."""
        return await self._svc().pipeline_status(self._store.name)


class StoreAliases:
    """``Aliases`` bound to one store: names that mean an entity, renamed to it as documents are
    extracted. A merge adds its sources as aliases of the target."""

    def __init__(self, store: Store) -> None:
        self._store = store

    def _svc(self) -> Aliases:
        self._store.rag._registry()
        return self._store.rag.aliases  # type: ignore[return-value]

    async def list(self) -> list[Alias]:
        """Every alias, by canonical name."""
        return await self._svc().list(self._store.name)

    async def add(self, alias: str, canonical: str, *, created_by: str = "python") -> Alias:
        """Map ``alias`` to ``canonical`` from the next chunk extracted; ``AliasError`` if the rules refuse it."""
        return await self._svc().add(self._store.name, alias, canonical, created_by=created_by)

    async def remove(self, alias: str) -> bool:
        """Stop mapping ``alias``; False if it wasn't one."""
        return await self._svc().remove(self._store.name, alias)

    async def import_glossary(
        self,
        path: str | Path | None = None,
        *,
        text: str | None = None,
        fmt: str | None = None,
        apply: bool = False,
        created_by: str = "python",
    ) -> GlossaryPlan:
        """Plan, and with ``apply`` import, a glossary (CSV ``canonical,alias[,type]`` or YAML)."""
        if text is None:
            if path is None:
                raise ValueError("give a glossary path or its text")
            path = Path(path)
            text = path.read_text(encoding="utf-8")
            fmt = fmt or path.suffix.lstrip(".").lower()
        return await self._svc().import_glossary(
            self._store.name, text, fmt or "csv", apply=apply, created_by=created_by
        )


class StoreLegend:
    """``Legend`` bound to one store: the types extraction is told to use, their colours, and
    retyping existing entities onto them."""

    def __init__(self, store: Store) -> None:
        self._store = store

    def _svc(self) -> Legend:
        self._store.rag._registry()
        return self._store.rag.legend  # type: ignore[return-value]

    async def get(self) -> list[LegendType]:
        """The legend in order; empty when the store uses LightRAG's default types."""
        return await self._svc().get(self._store.name)

    async def set(self, types: Sequence[LegendType | Mapping[str, Any]]) -> list[LegendType]:
        """Replace the legend (``[]`` goes back to LightRAG's types). New extractions use it from
        the next chunk; existing entities keep their types until ``map_types``."""
        rows = [t if isinstance(t, LegendType) else LegendType(**dict(t)) for t in types]
        return await self._svc().set(self._store.name, rows)

    async def slots(self) -> dict[str, int] | None:
        """``{type as LightRAG stores it: colour slot}``, or None without a legend."""
        return await self._svc().slots(self._store.name)

    async def types_in_graph(self) -> list[dict[str, Any]]:
        """Each type the graph holds, its count, and whether the legend has it."""
        return await self._svc().types_in_graph(self._store.name)

    async def map_types(self, mapping: Mapping[str, str], *, apply: bool = False) -> dict[str, int]:
        """``{old type: legend type}``: how many entities each moves, and with ``apply``, move them."""
        return await self._svc().map_types(self._store.name, dict(mapping), apply=apply)


class StoreResolution:
    """``Resolution`` bound to one store: duplicate searches, their groups, and decisions on them."""

    def __init__(self, store: Store) -> None:
        self._store = store

    def _svc(self) -> Resolution:
        self._store.rag._registry()
        return self._store.rag.resolution  # type: ignore[return-value]

    async def scope(self) -> dict[str, Any]:
        """What a search would look at: entity and alias counts, the judge's cap, a running search."""
        return await self._svc().scope(self._store.name)

    async def start(
        self,
        *,
        sources: Iterable[str] = ("alias", "acronym", "name", "meaning"),
        judge: bool = False,
        judge_max: int = 200,
        started_by: str = "python",
        wait: bool = False,
    ) -> Job | str:
        """Start a duplicate search (in the background; ``wait`` returns the finished job). The judge
        costs one model call per group, at most ``judge_max``."""
        job_id = await self._svc().start(
            self._store.name, sources=sources, judge=judge, judge_max=judge_max, started_by=started_by
        )
        if not wait:
            return job_id
        await self._svc().wait(job_id)
        return await self._svc().job(self._store.name, job_id)

    async def jobs(self, limit: int = 20) -> list[Job]:
        return await self._svc().jobs(self._store.name, limit)

    async def job(self, job_id: str) -> Job:
        return await self._svc().job(self._store.name, job_id)

    async def cancel(self, job_id: str) -> bool:
        return await self._svc().cancel(self._store.name, job_id)

    async def candidates(
        self, job_id: str, *, decision: str | None = None, limit: int = 50, offset: int = 0
    ) -> tuple[list[Candidate], int]:
        """A page of the search's groups, strongest first, and their total."""
        return await self._svc().candidates(self._store.name, job_id, decision=decision, limit=limit, offset=offset)

    async def candidate(self, job_id: str, group_id: int) -> Candidate:
        return await self._svc().candidate(self._store.name, job_id, group_id)

    async def decide(self, job_id: str, group_id: int, action: str, **kwargs: Any) -> Candidate:
        """``accept`` (``canonical=``, optional ``target_data=``), ``reject``, ``remove`` (``name=``), or
        ``reopen`` (a group marked not the same or out of date, back to review)."""
        return await self._svc().decide(self._store.name, job_id, group_id, action, **kwargs)

    async def next_pending(self, job_id: str, after: int | None = None) -> int | None:
        return await self._svc().next_pending(self._store.name, job_id, after)

    async def judged_same(self, job_id: str) -> list[Candidate]:
        """Open groups the model called the same, with the name it would keep."""
        return await self._svc().judged_same(self._store.name, job_id)


class StoreGraph:
    """``Graph`` bound to one store."""

    def __init__(self, store: Store) -> None:
        self._store = store

    def _svc(self) -> Graph:
        self._store.rag._registry()
        return self._store.rag.graph  # type: ignore[return-value]

    async def search_labels(self, query: str, limit: int = 50) -> list[str]:
        """Entity names matching a text."""
        return await self._svc().search_labels(self._store.name, query, limit)

    async def popular_labels(self, limit: int = 50) -> list[str]:
        """The most connected entity names."""
        return await self._svc().popular_labels(self._store.name, limit)

    async def all_labels(self) -> list[str]:
        """Every entity name."""
        return await self._svc().all_labels(self._store.name)

    async def subgraph(self, label: str, *, depth: int = 3, max_nodes: int = 1000) -> Subgraph:
        """The graph around an entity, ``depth`` hops out, at most ``max_nodes``; ``"*"`` for the whole graph."""
        return await self._svc().subgraph(self._store.name, label, depth=depth, max_nodes=max_nodes)

    async def briefs(self, names: list[str]) -> list[dict[str, Any]]:
        """Each named entity's type and relation count (``name``, ``type``, ``degree``), in order."""
        return await self._svc().briefs(self._store.name, names)

    async def relations_of(self, name: str, limit: int = 200) -> list[dict[str, Any]]:
        """An entity's relations (other end, keywords, description, weight), strongest first. Undirected."""
        return await self._svc().relations_of(self._store.name, name, limit)

    async def entity_chunks(self, name: str, limit: int = 20) -> list[dict[str, Any]]:
        """The text chunks an entity was extracted from, with their catalog documents."""
        return await self._svc().entity_chunks(self._store.name, name, limit)

    async def top_entities(self, limit: int = 7) -> list[tuple[str, int]]:
        """The most connected entities with their relation counts."""
        return await self._svc().top_entities(self._store.name, limit)

    async def summary(self) -> GraphSummary:
        """Entity and relation counts, and entity types by frequency (cheap: SQL counts)."""
        return await self._svc().summary(self._store.name)

    async def entity(self, name: str) -> EntityDetail:
        """An entity: type, description, neighbours and the documents behind it."""
        return await self._svc().entity(self._store.name, name)

    async def entity_exists(self, name: str) -> bool:
        """Whether an entity exists."""
        return await self._svc().entity_exists(self._store.name, name)

    async def relation(self, source: str, target: str) -> RelationDetail:
        """The relation between two entities, with the documents behind it."""
        return await self._svc().relation(self._store.name, source, target)

    async def create_entity(self, name: str, data: dict[str, Any]) -> dict[str, Any]:
        """Create an entity (``entity_type``, ``description``, ...)."""
        return await self._svc().create_entity(self._store.name, name, data)

    async def edit_entity(self, name: str, data: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        """Change an entity; a new ``entity_name`` renames it (``allow_rename``, ``allow_merge``)."""
        return await self._svc().edit_entity(self._store.name, name, data, **kwargs)

    async def delete_entity(self, name: str) -> str:
        """Delete an entity and its relations."""
        return await self._svc().delete_entity(self._store.name, name)

    async def create_relation(self, source: str, target: str, data: dict[str, Any]) -> dict[str, Any]:
        """Create a relation (``description``, ``keywords``, ``weight``)."""
        return await self._svc().create_relation(self._store.name, source, target, data)

    async def edit_relation(self, source: str, target: str, data: dict[str, Any]) -> dict[str, Any]:
        """Change a relation."""
        return await self._svc().edit_relation(self._store.name, source, target, data)

    async def delete_relation(self, source: str, target: str) -> str:
        """Delete a relation."""
        return await self._svc().delete_relation(self._store.name, source, target)

    async def merge_entities(
        self,
        sources: list[str],
        into: str,
        target_data: dict[str, Any] | None = None,
        *,
        merged_by: str = "python",
        job_id: str | None = None,
    ) -> dict[str, Any]:
        """Merge entities into one (``into``), moving their relations; ``target_data`` sets its fields.
        The merge is logged (``merge_id`` in the result) and can be undone; each source becomes an
        alias of ``into``."""
        return await self._svc().merge_entities(
            self._store.name, sources, into, target_data, merged_by=merged_by, job_id=job_id
        )

    async def merge_count(self) -> int:
        return await self._svc().merge_count(self._store.name)

    async def merges(self, limit: int = 50, offset: int = 0) -> list[MergeRecord]:
        """The store's merges, newest first, with why one can't be undone (``blocked_by``)."""
        return await self._svc().merges(self._store.name, limit, offset)

    async def undo_merge(self, merge_id: str, *, undone_by: str = "python") -> MergeRecord:
        """Undo a merge, best-effort; ``MergeUndoError`` says why one can't be."""
        return await self._svc().undo_merge(self._store.name, merge_id, undone_by=undone_by)


def repair_summary(report: dict[str, Any]) -> dict[str, int]:
    """Counts only from LightRAG's anchor audit report (its entity names stay out)."""

    def size(key: str) -> int:
        value = report.get(key)
        return len(value) if isinstance(value, dict | list | set | tuple) else int(value or 0)

    return {
        "entities_total": size("entities_total"),
        "relations_total": size("relations_total"),
        "documents_missing_entity_anchors": size("missing_entity_anchors"),
        "documents_missing_relation_anchors": size("missing_relation_anchors"),
        "orphan_entities": size("orphan_entities"),
        "orphan_relations": size("orphan_relations"),
        "anchorless_documents": size("anchorless_docs"),
        "repaired_documents": size("repaired_docs"),
    }


def _from_paths(paths: Sequence[str | Path], recursive: bool) -> tuple[list[SourceDocument], str | None]:
    """Source documents for files and folders, and the prune prefix when there is one folder."""
    if not paths:
        raise ValueError("give at least one file or folder")
    docs: list[SourceDocument] = []
    folders = []
    for p in paths:
        path = Path(p).expanduser()
        if path.is_dir():
            folders.append(path)
        docs += list(load_files({"path": str(path), "recursive": recursive}))
    prefix = f"{folders[0].name}/" if len(folders) == 1 and len(paths) == 1 else None
    return docs, prefix


def _describe(paths: Sequence[str | Path]) -> str:
    names = [Path(p).name or str(p) for p in paths]
    return names[0] if len(names) == 1 else f"{names[0]} and {len(names) - 1} more"


__all__ = ["GraphRAG", "Masker", "Store", "StoreDocuments", "StoreGraph"]
