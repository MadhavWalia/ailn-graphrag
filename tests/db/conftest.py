"""Fixtures for tests that need the docker-compose Postgres (after cfr_v2's tests/db/conftest.py).

A template database is migrated once per session; each test gets a fresh clone
(``CREATE DATABASE ... TEMPLATE``). Everything here is marked ``postgres`` and skipped when the
server isn't reachable: start it with ``docker compose up -d``.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from urllib.parse import urlsplit, urlunsplit

import asyncpg
import pytest

from ailn_graphrag.db import run_migrations

ADMIN_URL = os.environ.get("AILN_TEST_ADMIN_DATABASE_URL", "postgresql://ailn:ailn@localhost:5433/postgres")


def url_for(db_name: str) -> str:
    return urlunsplit(urlsplit(ADMIN_URL)._replace(path=f"/{db_name}"))


def admin_execute(sql: str) -> None:
    async def run():
        conn = await asyncpg.connect(ADMIN_URL, timeout=5)
        try:
            await conn.execute(sql)
        finally:
            await conn.close()

    asyncio.run(run())


def pytest_collection_modifyitems(items):
    here = os.path.dirname(__file__)
    for item in items:
        if str(item.fspath).startswith(here):
            item.add_marker(pytest.mark.postgres)


@pytest.fixture(scope="session")
def admin_available():
    try:
        admin_execute("SELECT 1")
    except Exception as exc:  # noqa: BLE001 - any failure means: no usable server
        pytest.skip(f"Postgres not reachable at {ADMIN_URL} ({type(exc).__name__}); run `docker compose up -d`")


@pytest.fixture
def new_database(admin_available):
    """``await new_database()`` creates an empty database (or a clone of ``template``) and returns its
    URL; all are dropped after the test. Async, because the tests that call it run in an event loop."""
    created: list[str] = []

    async def create(template: str | None = None) -> str:
        name = f"ailn_test_{uuid.uuid4().hex[:10]}"
        conn = await asyncpg.connect(ADMIN_URL, timeout=5)
        try:
            await conn.execute(f'CREATE DATABASE "{name}"' + (f' TEMPLATE "{template}"' if template else ""))
        finally:
            await conn.close()
        created.append(name)
        return url_for(name)

    yield create
    for name in created:
        admin_execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.fixture
def empty_database_url(admin_available):
    """URL of a new empty database, created during setup (for tests that aren't async)."""
    name = f"ailn_test_{uuid.uuid4().hex[:10]}"
    admin_execute(f'CREATE DATABASE "{name}"')
    yield url_for(name)
    admin_execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.fixture(scope="session")
def template_db(admin_available):
    name = f"ailn_test_tmpl_{uuid.uuid4().hex[:8]}"
    admin_execute(f'CREATE DATABASE "{name}"')
    asyncio.run(run_migrations(url_for(name)))
    yield name
    admin_execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.fixture
def migrated_url(admin_available, template_db):
    """URL of a fresh database cloned from the migrated template."""
    name = f"ailn_test_{uuid.uuid4().hex[:10]}"
    admin_execute(f'CREATE DATABASE "{name}" TEMPLATE "{template_db}"')
    yield url_for(name)
    admin_execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.fixture(scope="session")
def lightrag_db(admin_available):
    """The one database for every test that runs LightRAG, migrated, and exported the way LightRAG
    reads it: its Postgres client is a process-wide singleton configured from ``POSTGRES_*`` once."""
    from pathlib import Path

    from ailn_graphrag.config import lightrag_environment, load_settings

    name = f"ailn_test_lightrag_{uuid.uuid4().hex[:8]}"
    admin_execute(f'CREATE DATABASE "{name}"')
    url = url_for(name)
    asyncio.run(run_migrations(url))
    env = lightrag_environment(load_settings(env={"AILN_DATABASE_URL": url}, toml_path=Path("/nonexistent")))
    saved = {k: os.environ.get(k) for k in env}
    os.environ.update(env)
    yield url
    for k, v in saved.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    admin_execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.fixture
async def registry(lightrag_db, tmp_path):
    """A store registry on the shared LightRAG database, with fake models (``BLOCKME`` in a chat
    prompt and ``embedblock`` in an embedded text are blocked)."""
    from pathlib import Path

    from ailn_graphrag.config import load_settings
    from ailn_graphrag.db.pool import create_pool
    from ailn_graphrag.engine import StoreRegistry
    from ailn_graphrag.llm import FakeEmbeddingClient, FakeModelClient
    from tests.lightrag_fakes import lightrag_responder

    settings = load_settings(
        env={"AILN_DATABASE_URL": lightrag_db, "AILN_HOME": str(tmp_path / "home")}, toml_path=Path("/nonexistent")
    )
    pool = await create_pool(lightrag_db)
    reg = StoreRegistry(
        settings,
        pool,
        FakeModelClient(responder=lightrag_responder()),
        FakeEmbeddingClient(dimensions=settings.embedding.dimensions, blocked={"embedblock"}),
    )
    yield reg
    await reg.close()
    await pool.close()


@pytest.fixture
def cli(lightrag_db, tmp_path, monkeypatch, capsys):
    """Runs ``ailn-graphrag`` with fakes in place of the gateway; returns (code, out, err)."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AILN_DATABASE_URL", lightrag_db)
    monkeypatch.setenv("AILN_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("AILN_REDACT", "never")

    from ailn_graphrag import api
    from ailn_graphrag.llm import FakeEmbeddingClient, FakeModelClient
    from tests.lightrag_fakes import lightrag_responder

    class _NoMask:
        def mask(self, text):
            return text.replace("BLOCKME", "[masked]")

    def make(settings):
        return api.GraphRAG(
            settings,
            chat=FakeModelClient(responder=lightrag_responder()),
            embedder=FakeEmbeddingClient(dimensions=settings.embedding.dimensions),
            masker_factory=_NoMask,
        )

    monkeypatch.setattr("ailn_graphrag.commands.make_graphrag", make)

    from ailn_graphrag.cli import main

    def run(*argv):
        with pytest.raises(SystemExit) as exit_:
            main(list(argv))
        out = capsys.readouterr()
        return exit_.value.code, out.out, out.err

    return run


# --- the server (M2) ---------------------------------------------------------------------------------


class _ServerNoMask:
    def mask(self, text):
        return text.replace("BLOCKME", "[masked]")


def make_server(lightrag_db: str, home, env: dict | None = None, **kwargs):
    from pathlib import Path

    from fastapi.testclient import TestClient

    from ailn_graphrag.api import GraphRAG
    from ailn_graphrag.config import load_settings
    from ailn_graphrag.llm import FakeEmbeddingClient, FakeModelClient
    from ailn_graphrag.server import create_app
    from tests.lightrag_fakes import lightrag_responder

    settings = load_settings(
        env={"AILN_DATABASE_URL": lightrag_db, "AILN_HOME": str(home), "AILN_REDACT": "never", **(env or {})},
        toml_path=Path("/nonexistent"),
    )
    rag = GraphRAG(
        settings,
        chat=FakeModelClient(responder=lightrag_responder()),
        embedder=FakeEmbeddingClient(dimensions=settings.embedding.dimensions),
        masker_factory=_ServerNoMask,
    )
    app = create_app(settings, graphrag=rag, **kwargs)
    return TestClient(app, base_url=f"http://127.0.0.1:{settings.port}", headers={"X-AILN-Client": "tests"}), rag


@pytest.fixture
def server(lightrag_db, tmp_path):
    """The real app (its lifespan opens a GraphRAG with the fakes) behind TestClient, on the
    server's own host and port, with the scripts' header."""
    client, rag = make_server(lightrag_db, tmp_path / "home")
    with client:  # runs the lifespan
        client.rag = rag
        yield client
