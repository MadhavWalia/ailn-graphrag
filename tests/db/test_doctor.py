"""doctor's database checks against a real Postgres."""

from __future__ import annotations

from pathlib import Path

from ailn_graphrag import doctor
from ailn_graphrag.config import load_settings

NO_TOML = Path("/nonexistent/ailn.toml")


def _settings(url: str):
    return load_settings(env={"AILN_DATABASE_URL": url}, toml_path=NO_TOML)


async def test_a_migrated_database_passes(migrated_url):
    checks = {c.name: c for c in await doctor.check_database(_settings(migrated_url))}
    assert [checks[n].status for n in ("database", "pgvector", "pgvector schema", "pg_trgm", "migrations")] == [
        "PASS"
    ] * 5
    assert checks["pgvector schema"].detail == "public"
    assert "PostgreSQL" in checks["database"].detail
    assert "up to date" in checks["migrations"].detail


async def test_pending_migrations_fail_with_the_command_to_run(new_database):
    url = await new_database()
    checks = {c.name: c for c in await doctor.check_database(_settings(url))}
    assert checks["database"].status == "PASS"
    assert checks["migrations"].status == "FAIL" and "ailn-graphrag db migrate" in checks["migrations"].detail
    # pgvector need not be installed in the database yet: available is enough (created on first use)
    assert checks["pgvector"].status == "PASS"


async def test_a_wrong_password_is_reported_without_it(migrated_url):
    bad = migrated_url.replace(":ailn@", ":wrong-pw@")
    (check,) = await doctor.check_database(_settings(bad))
    assert check.status == "FAIL" and "wrong-pw" not in check.detail
