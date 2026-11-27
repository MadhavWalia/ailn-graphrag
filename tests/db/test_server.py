"""The server against Postgres with real LightRAG and fake models (M2).

``server`` starts the real app (its lifespan opens a GraphRAG with the fakes) behind FastAPI's
TestClient, on the server's own host and port, with the scripts' header set.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ailn_graphrag.api import GraphRAG
from ailn_graphrag.config import load_settings
from ailn_graphrag.llm import FakeEmbeddingClient, FakeModelClient
from ailn_graphrag.server import create_app
from tests.lightrag_fakes import lightrag_responder


class NoMask:
    def mask(self, text):
        return text.replace("BLOCKME", "[masked]")


def make_server(lightrag_db: str, home: Path, **kwargs):
    settings = load_settings(
        env={"AILN_DATABASE_URL": lightrag_db, "AILN_HOME": str(home), "AILN_REDACT": "never"},
        toml_path=Path("/nonexistent"),
    )
    rag = GraphRAG(
        settings,
        chat=FakeModelClient(responder=lightrag_responder()),
        embedder=FakeEmbeddingClient(dimensions=settings.embedding.dimensions),
        masker_factory=NoMask,
    )
    app = create_app(settings, graphrag=rag, **kwargs)
    return TestClient(app, base_url=f"http://127.0.0.1:{settings.port}", headers={"X-AILN-Client": "tests"}), rag


@pytest.fixture
def server(lightrag_db, tmp_path):
    client, rag = make_server(lightrag_db, tmp_path / "home")
    with client:  # runs the lifespan
        client.rag = rag
        yield client


def test_health(server):
    body = server.get("/api/v1/health").json()
    assert body["status"] == "ok" and body["database"] == "ok" and isinstance(body["stores"], int)
    assert body["lightrag_version"].startswith("1.5.") and body["gateway"]["embedding_dimensions"] == 3072


def test_openapi_and_docs(server):
    spec = server.get("/api/openapi.json").json()
    assert "/api/v1/health" in spec["paths"] and spec["info"]["title"] == "AILN GraphRAG"
    assert server.get("/api/docs").status_code == 200


def test_unknown_paths_use_the_error_shape(server):
    response = server.get("/api/v1/nope")
    assert response.status_code == 404 and response.json()["error"]["code"] == "not_found"


def test_the_lifespan_recovers_runs_a_stopped_server_left_running(lightrag_db, tmp_path):
    import asyncio
    import uuid

    import asyncpg

    async def seed():
        conn = await asyncpg.connect(lightrag_db)
        try:
            name = f"r-{uuid.uuid4().hex[:8]}"
            await conn.execute(
                "INSERT INTO ailn.store (name, embedding_model, embedding_dimensions, ailn_version, lightrag_version)"
                " VALUES ($1, 'text-embedding-3-large', 3072, '0', '1.5.8')",
                name,
            )
            await conn.execute(
                "INSERT INTO ailn.ingest_run (run_id, store, source, started_by) VALUES ($1, $2, 't', 'api')",
                f"ingest_left_{name}",
                name,
            )
            return f"ingest_left_{name}"
        finally:
            await conn.close()

    run_id = asyncio.run(seed())
    client, rag = make_server(lightrag_db, tmp_path / "home")
    with client:
        pass

    async def status():
        conn = await asyncpg.connect(lightrag_db)
        try:
            return await conn.fetchval("SELECT status FROM ailn.ingest_run WHERE run_id = $1", run_id)
        finally:
            await conn.close()

    assert asyncio.run(status()) == "failed"
    assert rag.registry is None  # closed on shutdown


def test_requests_are_traced_by_route_template_only(server, spans):
    server.get("/api/v1/health")
    request = next(s for s in spans.get_finished_spans() if s.name == "http.request")
    assert request.attributes["ailn.route"] == "/api/v1/health"
    assert request.attributes["ailn.method"] == "GET" and request.attributes["ailn.http_status"] == 200


# --- stores (M2 step 2) ------------------------------------------------------------------------------


def _new(server, label=""):
    import uuid

    name = f"h-{uuid.uuid4().hex[:10]}"
    response = server.post("/api/v1/stores", json={"name": name, "label": label})
    assert response.status_code == 201, response.text
    return name, response.json()


def test_create_list_get_relabel(server):
    name, created = _new(server, "Help center")
    assert created["name"] == name and created["label"] == "Help center" and created["documents"] == 0
    assert created["embedding_dimensions"] == 3072
    listed = {s["name"]: s for s in server.get("/api/v1/stores").json()}
    assert listed[name]["documents"] == 0 and listed[name]["last_run_at"] is None

    detail = server.get(f"/api/v1/stores/{name}").json()
    assert detail["statuses"] == {} or sum(detail["statuses"].values()) == 0
    assert detail["entities"] == 0 and detail["recent_runs"] == []

    relabelled = server.patch(f"/api/v1/stores/{name}", json={"label": "CHC"}).json()
    assert relabelled["label"] == "CHC"
    assert server.get(f"/api/v1/stores/{name}").json()["label"] == "CHC"


def test_store_errors(server):
    name, _ = _new(server)
    again = server.post("/api/v1/stores", json={"name": name})
    assert again.status_code == 409 and again.json()["error"]["code"] == "store_exists"
    bad = server.post("/api/v1/stores", json={"name": "Bad_Name"})
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "invalid"
    missing = server.get("/api/v1/stores/no-such-store")
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "store_not_found"
    assert server.patch("/api/v1/stores/no-such-store", json={"label": "x"}).status_code == 404
    assert server.post("/api/v1/stores", json={"label": "no name"}).status_code == 422


def test_clear_and_delete_need_the_name_to_confirm(server, lightrag_db):
    import asyncio

    import asyncpg

    from ailn_graphrag.ingest import SourceDocument

    name, _ = _new(server)

    # Fill it through the app's own GraphRAG, on the app's event loop.
    async def fill():
        store = await server.app.state.rag.store(name)
        return await store.ingest(
            [SourceDocument("a", text="The CHC handles a Chargeback.", title="A")], redact="never"
        )

    run = server.portal.call(fill)
    assert run.status == "succeeded"
    detail = server.get(f"/api/v1/stores/{name}").json()
    assert detail["documents"] == 1 and detail["entities"] >= 2 and detail["recent_runs"][0]["kind"] == "ingest"

    refused = server.post(f"/api/v1/stores/{name}/clear")
    assert refused.status_code == 400 and refused.json()["error"]["code"] == "confirmation_required"
    assert f"confirm={name}" in refused.json()["error"]["hint"]
    assert server.post(f"/api/v1/stores/{name}/clear?confirm={name}").status_code == 204
    cleared = server.get(f"/api/v1/stores/{name}").json()
    assert cleared["documents"] == 0 and cleared["entities"] == 0
    assert len(cleared["recent_runs"]) == 1  # run history stays

    async def cache_rows():
        conn = await asyncpg.connect(lightrag_db)
        try:
            return await conn.fetchval("SELECT count(*) FROM public.lightrag_llm_cache WHERE workspace = $1", name)
        finally:
            await conn.close()

    assert asyncio.run(cache_rows()) > 0  # kept unless asked
    assert server.post(f"/api/v1/stores/{name}/clear?confirm={name}&delete_llm_cache=true").status_code == 204
    assert asyncio.run(cache_rows()) == 0

    assert server.delete(f"/api/v1/stores/{name}").status_code == 400
    assert server.delete(f"/api/v1/stores/{name}?confirm=other").status_code == 400
    assert server.delete(f"/api/v1/stores/{name}?confirm={name}").status_code == 204
    assert server.get(f"/api/v1/stores/{name}").status_code == 404


def test_a_busy_store_is_not_cleared(server):
    name, _ = _new(server)

    async def hold_and_clear():
        opened = await server.app.state.rag.registry.open(name)
        async with opened.write_lock:
            try:
                await server.app.state.rag.clear_store(name)
            except Exception as exc:  # noqa: BLE001 - the test inspects it
                return type(exc).__name__
        return "cleared"

    assert server.portal.call(hold_and_clear) == "StoreBusyError"


def test_store_settings(server):
    name, _ = _new(server)
    settings = server.get(f"/api/v1/stores/{name}/settings").json()
    assert settings["workspace"] == name and settings["storages"]["graph"] == "PGTableGraphStorage"
    assert settings["query"]["llm_cache"] is False and settings["extraction"]["llm_cache_for_extraction"] is True
    assert settings["models"]["embedding_dimensions"] == 3072 and settings["redaction"] == "never"
    assert settings["chunking"]["chunk_token_size"] > 0


def test_writes_without_the_header_are_refused(server):
    response = server.post("/api/v1/stores", json={"name": "x-y"}, headers={"X-AILN-Client": ""})
    assert response.status_code == 403 and response.json()["error"]["code"] == "csrf_required"
