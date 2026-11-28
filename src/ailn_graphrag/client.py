"""The CLI's way to a running server (M2 step 6, LDR-0045).

One process owns the stores (LD-05). When an AILN server answers on ``AILN_PORT``, the CLI's store
commands go through it instead of opening the stores themselves: ``RemoteGraphRAG`` has the methods
the commands call on ``GraphRAG``, over the HTTP API. Long work is followed through the run's
events, then its report is fetched. Server errors come back as AILN's own exceptions, so the
commands' messages and exit codes are the same either way.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Mapping
from pathlib import Path
from typing import Any, Self

import httpx

from ailn_graphrag.config import Settings

HEALTH_TIMEOUT_SEC = 0.5
CLIENT_HEADER = {"X-AILN-Client": "cli"}


class AttrDict(dict):
    """A JSON object read like the local result objects: ``x.name`` or ``x["name"]``."""

    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError:
            raise AttributeError(name) from None


def _wrap(value: Any) -> Any:
    if isinstance(value, dict):
        return AttrDict({k: _wrap(v) for k, v in value.items()})
    if isinstance(value, list):
        return [_wrap(v) for v in value]
    return value


def server_url(settings: Settings) -> str | None:
    """The server's base URL when an AILN server answers on the port, else None (a quick check:
    a refused connection returns at once)."""
    url = f"http://{settings.host}:{settings.port}"
    try:
        response = httpx.get(f"{url}/api/v1/health", timeout=HEALTH_TIMEOUT_SEC)
        body = response.json()
    except (httpx.HTTPError, ValueError):
        return None
    if response.status_code == 200 and isinstance(body, dict) and "lightrag_version" in body and "version" in body:
        return url
    return None


def _raise(response: httpx.Response) -> None:
    """A server error as the exception the local call would raise."""
    if response.status_code < 400:
        return
    try:
        error = response.json().get("error") or {}
    except ValueError:
        error = {}
    code, message = error.get("code", "http_error"), error.get("message") or response.reason_phrase
    from ailn_graphrag.documents import DocumentNotFoundError
    from ailn_graphrag.engine import StoreBusyError, StoreExistsError, StoreMismatchError, StoreNotFoundError
    from ailn_graphrag.graph import EntityNotFoundError, GraphEditError, RelationNotFoundError
    from ailn_graphrag.lightrag_import import ImportRefusedError, NotALightRagStoreError
    from ailn_graphrag.llm import ModelError
    from ailn_graphrag.query import QueryRejectedError

    kind = {
        "store_not_found": StoreNotFoundError,
        "store_exists": StoreExistsError,
        "store_busy": StoreBusyError,
        "embedding_mismatch": StoreMismatchError,
        "document_not_found": DocumentNotFoundError,
        "entity_not_found": EntityNotFoundError,
        "relation_not_found": RelationNotFoundError,
        "graph_edit_refused": GraphEditError,
        "query_rejected": QueryRejectedError,
        "import_refused": ImportRefusedError,
        "not_a_lightrag_store": NotALightRagStoreError,
        "not_found": LookupError,
        "invalid": ValueError,
        "invalid_request": ValueError,
        "confirmation_required": ValueError,
    }.get(code)
    if kind is None and code.startswith("gateway_"):
        kind = ModelError
    raise (kind or RuntimeError)(message)


class RemoteGraphRAG:
    def __init__(self, settings: Settings, base_url: str, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.settings = settings
        self.base_url = base_url
        self._transport = transport
        self.http: httpx.AsyncClient | None = None

    async def __aenter__(self) -> Self:
        self.http = httpx.AsyncClient(
            base_url=f"{self.base_url}/api/v1", headers=CLIENT_HEADER, timeout=None, transport=self._transport
        )
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.http.aclose()  # type: ignore[union-attr]

    # --- stores -----------------------------------------------------------------------------------

    async def stores(self) -> list[AttrDict]:
        return _wrap(await self._json("GET", "/stores"))

    async def create_store(self, name: str, label: str = "") -> RemoteStore:
        await self._json("POST", "/stores", json={"name": name, "label": label})
        return RemoteStore(self, name)

    async def store(self, name: str | None = None, *, create: bool = False, label: str = "") -> RemoteStore:
        from ailn_graphrag.engine import StoreNotFoundError

        name = name or self.settings.default_store
        try:
            await self._json("GET", f"/stores/{name}")
        except StoreNotFoundError:
            if not create:
                raise
            return await self.create_store(name, label)
        return RemoteStore(self, name)

    async def delete_store(self, name: str) -> None:
        await self._json("DELETE", f"/stores/{name}", params={"confirm": name})

    async def plan_import(self, folder: str | Path, store: str, *, re_embed: bool = False) -> AttrDict:
        return _wrap(await self._json("POST", f"/stores/{store}/import/plan", json=_folder(folder, re_embed)))

    async def import_lightrag(
        self,
        folder: str | Path,
        store: str,
        *,
        create: bool = False,
        label: str = "",
        re_embed: bool = False,
        progress: Any = None,
        started_by: str = "cli",
    ) -> AttrDict:
        """Start the import on the server, follow its progress, and return its report."""
        from ailn_graphrag.lightrag_import import ImportProgress

        await self.store(store, create=create, label=label)
        accepted = await self._json("POST", f"/stores/{store}/import", json=_folder(folder, re_embed))
        run_id = accepted["run_id"]

        def show(state: Mapping[str, Any]) -> None:
            p = state.get("progress") or {}
            if progress is not None and p.get("phase"):
                progress(
                    ImportProgress(
                        run_id,
                        p["phase"],
                        p.get("done", 0),
                        p.get("total", 0),
                        p.get("phase_index", 0),
                        p.get("phases", 10),
                        p.get("elapsed_sec", 0.0),
                    )
                )

        final = await self.follow(run_id, show)
        report = (final.get("progress") or {}).get("report") or {}
        return AttrDict(
            run_id=run_id,
            store=store,
            status=final["status"],
            written=report.get("written", {}),
            vectors_reused=report.get("vectors_reused", 0),
            vectors_embedded=report.get("vectors_embedded", 0),
            problems=report.get("problems", []),
            seconds=report.get("seconds", 0.0),
            plan=None,
        )

    # --- runs -------------------------------------------------------------------------------------

    async def follow(self, run_id: str, on_status: Any = None) -> dict[str, Any]:
        """Read the run's events until it ends; returns its last state."""
        last: dict[str, Any] = {}
        async for name, data in self._sse("GET", f"/runs/{run_id}/events"):
            last = data
            if on_status is not None:
                on_status(data)
            if name == "done":
                break
        return last

    async def report(self, run_id: str) -> Any:
        from ailn_graphrag.ingest import RunDocument, RunReport

        data = await self._json("GET", f"/runs/{run_id}")
        documents = [RunDocument(**d) for d in data.pop("documents", [])]
        return RunReport(**data, documents=documents)

    async def run_to_end(self, accepted: Mapping[str, Any]) -> Any:
        await self.follow(accepted["run_id"])
        return await self.report(accepted["run_id"])

    # --- HTTP -------------------------------------------------------------------------------------

    async def _json(self, method: str, path: str, **kwargs: Any) -> Any:
        response = await self.http.request(method, path, **kwargs)  # type: ignore[union-attr]
        _raise(response)
        return response.json() if response.content else None

    async def _sse(self, method: str, path: str, **kwargs: Any) -> AsyncIterator[tuple[str, Any]]:
        async with self.http.stream(method, path, **kwargs) as response:  # type: ignore[union-attr]
            if response.status_code >= 400:
                await response.aread()
                _raise(response)
            name = None
            async for line in response.aiter_lines():
                if line.startswith("event: "):
                    name = line[7:]
                elif line.startswith("data: "):
                    yield name or "message", json.loads(line[6:])


class RemoteStore:
    def __init__(self, rag: RemoteGraphRAG, name: str) -> None:
        self.rag = rag
        self.name = name
        self.documents = _RemoteDocuments(self)
        self.aliases = _RemoteAliases(self)
        self.resolution = _RemoteResolution(self)
        self.legend = _RemoteLegend(self)

    def _path(self, tail: str) -> str:
        return f"/stores/{self.name}{tail}"

    async def ingest_paths(
        self, paths: list[str | Path], *, recursive: bool = True, prune: bool = False, **kwargs: Any
    ) -> Any:
        body = {
            "paths": [str(Path(p).expanduser().resolve()) for p in paths],
            "recursive": recursive,
            "prune": prune,
            "redact": kwargs.get("redact"),
            "chunking": kwargs.get("chunking"),
        }
        return await self.rag.run_to_end(await self.rag._json("POST", self._path("/ingest/paths"), json=body))

    async def plan_paths(
        self, paths: list[str | Path], *, recursive: bool = True, prune: bool = False, **kwargs: Any
    ) -> Any:
        body = {"paths": [str(Path(p).expanduser().resolve()) for p in paths], "recursive": recursive, "prune": prune}
        body["redact"] = kwargs.get("redact")
        return _plan(await self.rag._json("POST", self._path("/ingest/paths/plan"), json=body))

    async def ingest_loader(self, loader: str, options: Mapping[str, Any], **kwargs: Any) -> Any:
        body = {
            "loader": loader,
            "options": dict(options),
            "redact": kwargs.get("redact"),
            "chunking": kwargs.get("chunking"),
        }
        return await self.rag.run_to_end(await self.rag._json("POST", self._path("/ingest"), json=body))

    async def plan_loader(
        self, loader: str, options: Mapping[str, Any], *, redact: str | None = None, prune: str | None = None
    ) -> Any:
        body = {"loader": loader, "options": dict(options), "redact": redact, "prune": prune}
        return _plan(await self.rag._json("POST", self._path("/ingest/plan"), json=body))

    async def retry_failed(self, *, started_by: str = "cli", background: bool = False) -> Any:
        return await self.rag.run_to_end(await self.rag._json("POST", self._path("/documents/retry"), json={}))

    async def repair_summary(self, *, apply: bool = False) -> dict[str, int]:
        return await self.rag._json("POST", self._path("/repair"), params={"apply": str(apply).lower()})

    async def retrieve(self, query: str, **params: Any) -> AttrDict:
        return _wrap(await self.rag._json("POST", self._path("/query/retrieve"), json={"query": query, **params}))

    async def answer(self, query: str, **params: Any) -> AttrDict:
        return _wrap(await self.rag._json("POST", self._path("/query/answer"), json={"query": query, **params}))

    async def prompt(self, query: str, *, context_only: bool = False, **params: Any) -> str:
        body = {"query": query, "context_only": context_only, **params}
        return (await self.rag._json("POST", self._path("/query/prompt"), json=body))["text"]

    async def answer_stream(self, query: str, **params: Any) -> AsyncIterator[Any]:
        from ailn_graphrag.query import StreamEvent

        async for name, data in self.rag._sse(
            "POST", self._path("/query/answer/stream"), json={"query": query, **params}
        ):
            if name == "delta":
                yield StreamEvent("delta", data["text"])
            elif name == "progress":
                yield StreamEvent("progress", data["stage"])
            elif name == "error":
                yield StreamEvent("error", data["type"])
            else:
                yield StreamEvent(name, _wrap(data))


class _RemoteDocuments:
    def __init__(self, store: RemoteStore) -> None:
        self._store = store

    async def list(
        self, *, statuses: list[str] | None = None, text: str | None = None, page_size: int = 50, **kw: Any
    ) -> AttrDict:
        params: list[tuple[str, Any]] = [("page_size", page_size)]
        params += [("status", s) for s in statuses or []]
        if text:
            params.append(("search", text))
        return _wrap(await self._store.rag._json("GET", self._store._path("/documents"), params=params))

    async def counts(self) -> dict[str, int]:
        return await self._store.rag._json("GET", self._store._path("/documents/counts"))

    async def get(self, doc_id: str) -> AttrDict:
        return _wrap(await self._store.rag._json("GET", self._store._path(f"/documents/{doc_id}")))

    async def pipeline_status(self) -> AttrDict:
        return _wrap(await self._store.rag._json("GET", self._store._path("/pipeline")))

    async def reset_pipeline(self) -> AttrDict:
        return _wrap(await self._store.rag._json("POST", self._store._path("/pipeline/reset"), json={"confirm": True}))


class _RemoteAliases:
    def __init__(self, store: RemoteStore) -> None:
        self._store = store

    async def list(self) -> list[AttrDict]:
        return _wrap(await self._store.rag._json("GET", self._store._path("/aliases")))

    async def add(self, alias: str, canonical: str, *, created_by: str = "cli") -> AttrDict:
        body = {"alias": alias, "canonical": canonical}
        return _wrap(await self._store.rag._json("POST", self._store._path("/aliases"), json=body))

    async def remove(self, alias: str) -> bool:
        data = await self._store.rag._json("POST", self._store._path("/aliases/remove"), json={"alias": alias})
        return bool(data["removed"])

    async def import_glossary(
        self,
        path: str | Path | None = None,
        *,
        text: str | None = None,
        fmt: str | None = None,
        apply: bool = False,
        created_by: str = "cli",
    ) -> Any:
        from ailn_graphrag.entity import GlossaryPlan

        if text is None:
            path = Path(str(path))
            text = path.read_text(encoding="utf-8")
            fmt = fmt or path.suffix.lstrip(".").lower()
        fmt = "yaml" if fmt == "yml" else (fmt or "csv")
        data = await self._store.rag._json(
            "POST", self._store._path("/aliases/import"), json={"text": text, "format": fmt, "apply": apply}
        )
        return GlossaryPlan(
            added=[(r["alias"], r["canonical"]) for r in data["added"]],
            unchanged=[(r["alias"], r["canonical"]) for r in data["unchanged"]],
            refused=[(r["alias"], r["canonical"], r["reason"]) for r in data["refused"]],
            types=data["types"],
            applied=data["applied"],
        )


class _RemoteLegend:
    def __init__(self, store: RemoteStore) -> None:
        self._store = store

    async def get(self) -> list[AttrDict]:
        return _wrap((await self._store.rag._json("GET", self._store._path("/legend")))["types"])

    async def types_in_graph(self) -> list[AttrDict]:
        return _wrap((await self._store.rag._json("GET", self._store._path("/legend")))["in_graph"])

    async def set(self, types: Any) -> list[AttrDict]:
        rows = [
            dict(t) if isinstance(t, Mapping) else {"name": t.name, "description": t.description, "slot": t.slot}
            for t in types
        ]
        return _wrap(await self._store.rag._json("PUT", self._store._path("/legend"), json=rows))

    async def map_types(self, mapping: Mapping[str, str], *, apply: bool = False) -> dict[str, int]:
        body = {"mapping": dict(mapping), "apply": apply}
        return (await self._store.rag._json("POST", self._store._path("/legend/map-types"), json=body))["counts"]


class _RemoteResolution:
    def __init__(self, store: RemoteStore) -> None:
        self._store = store

    async def start(
        self,
        *,
        sources: Any = ("alias", "acronym", "name", "meaning"),
        judge: bool = False,
        judge_max: int = 200,
        started_by: str = "cli",
        wait: bool = False,
    ) -> Any:
        import asyncio

        body = {"sources": list(sources), "judge": judge, "judge_max": judge_max}
        job_id = (await self._store.rag._json("POST", self._store._path("/resolution/jobs"), json=body))["job_id"]
        if not wait:
            return job_id
        while True:
            job = await self.job(job_id)
            if job.status != "running":
                return job
            await asyncio.sleep(0.5)

    async def job(self, job_id: str) -> AttrDict:
        return _wrap(await self._store.rag._json("GET", self._store._path(f"/resolution/jobs/{job_id}")))

    async def candidates(self, job_id: str, *, decision: str | None = None, limit: int = 50, offset: int = 0) -> Any:
        params: dict[str, Any] = {"limit": limit, "offset": offset, **({"decision": decision} if decision else {})}
        data = await self._store.rag._json(
            "GET", self._store._path(f"/resolution/jobs/{job_id}/candidates"), params=params
        )
        return _wrap(data["candidates"]), data["total"]


def _folder(folder: str | Path, re_embed: bool) -> dict[str, Any]:
    return {"folder": str(Path(folder).expanduser().resolve()), "re_embed": re_embed}


def _plan(data: Mapping[str, Any]) -> Any:
    from ailn_graphrag.ingest import IngestPlan, PlannedDocument

    return IngestPlan(data["store"], [PlannedDocument(**d) for d in data["documents"]])
