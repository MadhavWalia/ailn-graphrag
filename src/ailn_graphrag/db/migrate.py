"""P4 — schema migrations as numbered SQL files (lld/modules/p4-database, LDR-0023).

Ported from cfr_v2's ``state/migrate.py`` onto asyncpg, scoped to the ``ailn`` schema, without Alembic
and without cfr's Alembic-adoption branch. The files are ``migrations/NNNN_name.sql``, applied in
order; an applied file is frozen (fix forward with a new one). All pending files apply in one
transaction under an advisory lock, so concurrent runs are safe and a failure changes nothing.
LightRAG's own tables are not touched here: LightRAG creates and migrates them itself.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from importlib import resources

import asyncpg

SCHEMA = "ailn"
# Arbitrary and fixed: serialises migration runs (cfr_v2 uses its own key).
_LOCK_KEY = 4_247_811_003
_FILE = re.compile(r"^(\d{4})_([a-z0-9_]+)\.sql$")


@dataclass(frozen=True)
class Migration:
    version: str
    name: str
    sql: str


class SchemaOutOfDateError(RuntimeError):
    """The database is missing migrations this code needs."""

    def __init__(self, pending: list[str]) -> None:
        super().__init__(f"pending migrations: {', '.join(pending)}; run `ailn-graphrag db migrate`")
        self.pending = pending


def available_migrations() -> list[Migration]:
    """The packaged migrations, in version order. Misnamed or duplicate files are errors."""
    folder = resources.files("ailn_graphrag.db").joinpath("migrations")
    found: dict[str, Migration] = {}
    for entry in folder.iterdir():
        if not entry.name.endswith(".sql"):
            continue
        match = _FILE.match(entry.name)
        if match is None:
            raise ValueError(f"migration file {entry.name!r} is not named NNNN_lowercase_name.sql")
        version, name = match.groups()
        if version in found:
            raise ValueError(f"two migrations share version {version}: {found[version].name}, {name}")
        found[version] = Migration(version, name, entry.read_text(encoding="utf-8"))
    return [found[v] for v in sorted(found)]


async def applied_versions(conn: asyncpg.Connection) -> list[str]:
    if await conn.fetchval("SELECT to_regclass($1)", f"{SCHEMA}.schema_migration") is None:
        return []
    return [row["version"] for row in await conn.fetch(f"SELECT version FROM {SCHEMA}.schema_migration ORDER BY 1")]


async def require_current_schema(conn: asyncpg.Connection) -> None:
    """Raise :class:`SchemaOutOfDateError` unless every packaged migration is applied."""
    applied = set(await applied_versions(conn))
    pending = [m.version for m in available_migrations() if m.version not in applied]
    if pending:
        raise SchemaOutOfDateError(pending)


async def run_migrations(target: str | asyncpg.Connection) -> list[str]:
    """Apply pending migrations to ``target`` (a DSN or an open connection); return the versions
    this call applied, in order. A rerun returns ``[]``."""
    conn = await asyncpg.connect(target) if isinstance(target, str) else target
    try:
        async with conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock($1)", _LOCK_KEY)
            await conn.execute(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}")
            await conn.execute(
                f"CREATE TABLE IF NOT EXISTS {SCHEMA}.schema_migration ("
                " version TEXT PRIMARY KEY, name TEXT NOT NULL,"
                " applied_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL)"
            )
            done = {row["version"] for row in await conn.fetch(f"SELECT version FROM {SCHEMA}.schema_migration")}
            applied = []
            for migration in available_migrations():
                if migration.version in done:
                    continue
                await conn.execute(migration.sql)  # no arguments: asyncpg runs the whole script
                await conn.execute(
                    f"INSERT INTO {SCHEMA}.schema_migration (version, name) VALUES ($1, $2)",
                    migration.version,
                    migration.name,
                )
                applied.append(migration.version)
        return applied
    finally:
        if conn is not target:
            await conn.close()


async def migration_status(conn: asyncpg.Connection) -> list[tuple[Migration, str | None]]:
    """Every packaged migration with when it was applied (ISO time), or ``None`` if pending."""
    applied_at: dict[str, str] = {}
    if await conn.fetchval("SELECT to_regclass($1)", f"{SCHEMA}.schema_migration") is not None:
        for row in await conn.fetch(f"SELECT version, applied_at FROM {SCHEMA}.schema_migration"):
            applied_at[row["version"]] = row["applied_at"].isoformat(timespec="seconds")
    return [(m, applied_at.get(m.version)) for m in available_migrations()]
