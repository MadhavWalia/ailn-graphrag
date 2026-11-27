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
