"""Migrations against a real Postgres (after cfr_v2's tests/db/test_migrations.py; LDR-0023)."""

from __future__ import annotations

import asyncio
import hashlib

import asyncpg
import pytest

from ailn_graphrag.cli import main
from ailn_graphrag.db import (
    SchemaOutOfDateError,
    applied_versions,
    available_migrations,
    migration_status,
    require_current_schema,
    run_migrations,
)
from ailn_graphrag.db import migrate as migrate_module
from ailn_graphrag.db.migrate import Migration

EXPECTED_TABLES = {
    "store",
    "ingest_run",
    "document",
    "run_document",
    "block",
    "schema_migration",
    "alias",
    "legend_type",
    "resolution_job",
    "resolution_candidate",
    "resolution_rejection",
    "merge_log",
}
SHA = hashlib.sha256(b"x").hexdigest()


async def _connect(url: str) -> asyncpg.Connection:
    return await asyncpg.connect(url, timeout=5)


async def test_all_migrations_applied(migrated_url):
    conn = await _connect(migrated_url)
    try:
        assert await applied_versions(conn) == [m.version for m in available_migrations()]
        await require_current_schema(conn)  # does not raise
    finally:
        await conn.close()


async def test_expected_tables_all_in_the_ailn_schema(migrated_url):
    conn = await _connect(migrated_url)
    try:
        tables = {r["tablename"] for r in await conn.fetch("SELECT tablename FROM pg_tables WHERE schemaname = 'ailn'")}
        public = {
            r["tablename"] for r in await conn.fetch("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
        }
    finally:
        await conn.close()
    assert tables == EXPECTED_TABLES
    assert public == set()  # the public schema is LightRAG's; migrations add nothing there


async def test_vector_is_in_public_even_when_the_role_has_a_schema(migrated_url):
    """The test role is called ``ailn``, like AILN's schema, so search_path's "$user" resolves to it:
    migration 0002 still puts pgvector in public (LD-21)."""
    conn = await _connect(migrated_url)
    try:
        role = await conn.fetchval("SELECT current_user")
        schema = await conn.fetchval(
            "SELECT n.nspname FROM pg_extension e JOIN pg_namespace n ON n.oid = e.extnamespace WHERE extname = 'vector'"
        )
    finally:
        await conn.close()
    assert schema == "public", (role, schema)


async def test_rerun_is_a_no_op(migrated_url):
    assert await run_migrations(migrated_url) == []


async def test_a_fresh_database_migrates_from_zero(new_database):
    url = await new_database()
    assert await run_migrations(url) == [m.version for m in available_migrations()]
    conn = await _connect(url)
    try:
        rows = await migration_status(conn)
    finally:
        await conn.close()
    assert all(applied_at for _, applied_at in rows)


async def test_an_old_schema_is_refused_with_what_to_run(new_database):
    url = await new_database()
    conn = await _connect(url)
    try:
        await conn.execute("CREATE SCHEMA ailn")
        await conn.execute(  # as run_migrations creates it, with nothing applied yet
            "CREATE TABLE ailn.schema_migration (version TEXT PRIMARY KEY, name TEXT NOT NULL,"
            " applied_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL)"
        )
        with pytest.raises(SchemaOutOfDateError, match=r"pending migrations: 0001.*run `ailn-graphrag db migrate`"):
            await require_current_schema(conn)
        assert [applied for _, applied in await migration_status(conn)] == [None] * len(available_migrations())
    finally:
        await conn.close()


async def test_concurrent_runs_apply_each_migration_once(new_database):
    url = await new_database()
    results = await asyncio.gather(*(run_migrations(url) for _ in range(4)))
    versions = [m.version for m in available_migrations()]
    assert max(results, key=len) == versions  # one run applied everything
    assert sum(len(r) for r in results) == len(versions)  # the others found nothing to do


async def test_a_failing_migration_changes_nothing(new_database, monkeypatch):
    url = await new_database()
    good = available_migrations()
    bad = Migration("9999", "broken", "CREATE TABLE ailn.half_done (x int);\nSELECT no_such_function();")
    monkeypatch.setattr(migrate_module, "available_migrations", lambda: [*good, bad])
    with pytest.raises(asyncpg.UndefinedFunctionError):
        await run_migrations(url)
    conn = await _connect(url)
    try:
        assert await conn.fetchval("SELECT to_regclass('ailn.schema_migration')") is None  # all rolled back
        assert await conn.fetchval("SELECT to_regclass('ailn.store')") is None
    finally:
        await conn.close()


# --- the 0001 tables keep their rules ----------------------------------------------------


async def _store(conn: asyncpg.Connection, name: str = "chc") -> None:
    await conn.execute(
        "INSERT INTO ailn.store (name, embedding_model, embedding_dimensions, ailn_version, lightrag_version)"
        " VALUES ($1, 'text-embedding-3-large', 3072, '0.1.0', '1.5.8')",
        name,
    )


async def test_store_names_follow_the_workspace_rule(migrated_url):
    conn = await _connect(migrated_url)
    try:
        await _store(conn, "procedures-2026")
        for bad in ("CHC", "-chc", "chc-", "c_h", "a" * 64):
            with pytest.raises(asyncpg.CheckViolationError):
                await _store(conn, bad)
    finally:
        await conn.close()


async def test_runs_documents_and_blocks_hang_off_their_store(migrated_url):
    conn = await _connect(migrated_url)
    try:
        await _store(conn)
        await conn.execute(
            "INSERT INTO ailn.ingest_run (run_id, store, source, started_by) VALUES ('r1', 'chc', '2 files', 'cli')"
        )
        await conn.execute(
            "INSERT INTO ailn.document (store, doc_id, source_id, title, loader, content_sha256, run_id)"
            " VALUES ('chc', 'doc-1', 'a.md', 'Card disputes', 'files', $1, 'r1')",
            SHA,
        )
        await conn.execute(
            "INSERT INTO ailn.run_document (run_id, doc_id, status, chunks) VALUES ('r1', 'doc-1', 'processed', 3)"
        )
        await conn.execute("INSERT INTO ailn.block (run_id, kind, chunk_sha256) VALUES ('r1', 'chat', $1)", SHA)

        hits = await conn.fetch("SELECT doc_id FROM ailn.document WHERE title ILIKE '%dispute%'")
        assert [r["doc_id"] for r in hits] == ["doc-1"]

        await conn.execute("DELETE FROM ailn.store WHERE name = 'chc'")
        for table in ("ingest_run", "document", "run_document", "block"):
            assert await conn.fetchval(f"SELECT count(*) FROM ailn.{table}") == 0, table
    finally:
        await conn.close()


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO ailn.ingest_run (run_id, store, source, started_by, status) VALUES ('r2', 'chc', 's', 'cli', 'done')",
        "INSERT INTO ailn.ingest_run (run_id, store, source, started_by) VALUES ('r2', 'chc', 's', 'robot')",
        "INSERT INTO ailn.block (run_id, kind, chunk_sha256) VALUES ('r1', 'chat', 'not-a-hash')",
        "INSERT INTO ailn.block (run_id, kind, chunk_sha256) VALUES ('r1', 'vision', repeat('a', 64))",
        "INSERT INTO ailn.run_document (run_id, doc_id, status, chunks) VALUES ('r1', 'd', 'processed', -1)",
    ],
)
async def test_bad_values_are_refused(migrated_url, sql):
    conn = await _connect(migrated_url)
    try:
        await _store(conn)
        await conn.execute(
            "INSERT INTO ailn.ingest_run (run_id, store, source, started_by) VALUES ('r1', 'chc', 's', 'cli')"
        )
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute(sql)
    finally:
        await conn.close()


# --- the CLI, end to end -------------------------------------------------------------------


def test_cli_migrate_then_status(empty_database_url, monkeypatch, capsys, tmp_path):
    url = empty_database_url
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AILN_DATABASE_URL", url)

    def cli(*argv):
        with pytest.raises(SystemExit) as exit_:
            main(list(argv))
        return exit_.value.code, capsys.readouterr().out

    code, out = cli("db", "status")
    assert code == 0 and "0001  core" in out and "pending" in out
    code, out = cli("db", "migrate")
    assert code == 0 and out.strip() == "applied: 0001, 0002, 0003, 0004, 0005, 0006, 0007"
    code, out = cli("db", "migrate")
    assert code == 0 and out.strip() == "up to date: nothing to apply"
    code, out = cli("db", "status")
    assert code == 0 and out.strip().endswith("up to date") and "pending" not in out
