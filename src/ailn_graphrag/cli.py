"""The ``ailn-graphrag`` command line.

The only place ``.env`` is read (P1): ``main`` loads it from the working directory, without
overriding variables already set, and then resolves ``Settings`` once.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence
from pathlib import Path

from ailn_graphrag import __version__
from ailn_graphrag.config import Settings, SettingsError, load_settings, mask_url


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ailn-graphrag",
        description="AILN GraphRAG: LightRAG knowledge graphs as a Python package and a localhost console.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", metavar="command")

    show = commands.add_parser("settings", help="Show the resolved settings and where each came from")
    show.set_defaults(handler=_settings)

    db = commands.add_parser("db", help="AILN's database schema (LDR-0023)")
    db_commands = db.add_subparsers(dest="db_command", metavar="db-command", required=True)
    db_commands.add_parser("migrate", help="Apply pending migrations").set_defaults(handler=_db_migrate)
    db_commands.add_parser("status", help="List migrations and whether each is applied").set_defaults(
        handler=_db_status
    )
    return parser


def _settings(_args: argparse.Namespace, settings: Settings) -> int:
    rows = settings.display() + [("host (fixed)", settings.host, "default")]
    width = max(len(name) for name, _, _ in rows)
    for name, value, source in rows:
        print(f"{name:<{width}}  {value or '-':<56}  {source}")
    return 0


def _db_migrate(_args: argparse.Namespace, settings: Settings) -> int:
    from ailn_graphrag.db import run_migrations

    applied = _with_database(settings, run_migrations)
    if applied is None:
        return 1
    print(f"applied: {', '.join(applied)}" if applied else "up to date: nothing to apply")
    return 0


def _db_status(_args: argparse.Namespace, settings: Settings) -> int:
    from ailn_graphrag.db import migration_status

    rows = _with_database(settings, migration_status)
    if rows is None:
        return 1
    for migration, applied_at in rows:
        print(f"{migration.version}  {migration.name:<32}  {applied_at or 'pending'}")
    pending = sum(1 for _, applied_at in rows if applied_at is None)
    print(f"{pending} pending" if pending else "up to date")
    return 0


class _CannotConnect(Exception):
    pass


def _with_database(settings: Settings, work):
    """Run ``work(connection)`` against ``AILN_DATABASE_URL``. On failure print what happened and
    return None: connecting (with what to do about it) is told apart from the work itself failing.
    Only the masked URL is shown."""
    import asyncpg

    async def run():
        try:
            conn = await asyncpg.connect(settings.database_url, timeout=10)
        except (OSError, TimeoutError, asyncpg.PostgresError) as exc:
            raise _CannotConnect(f"{type(exc).__name__}: {exc}") from exc
        try:
            return await work(conn)
        finally:
            await conn.close()

    url = mask_url(settings.database_url)
    try:
        return asyncio.run(run())
    except _CannotConnect as exc:
        print(
            f"ailn-graphrag: cannot connect to Postgres at {url}: {exc}\n"
            "(start it with `docker compose up -d`, or set AILN_DATABASE_URL)",
            file=sys.stderr,
        )
    except asyncpg.PostgresError as exc:
        print(f"ailn-graphrag: database error at {url}: {type(exc).__name__}: {exc}", file=sys.stderr)
    return None


def main(argv: Sequence[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        sys.exit(0)

    from dotenv import load_dotenv

    load_dotenv(Path.cwd() / ".env", override=False)
    try:
        settings = load_settings()
    except SettingsError as exc:
        print(f"ailn-graphrag: {exc}", file=sys.stderr)
        sys.exit(2)
    sys.exit(args.handler(args, settings))


if __name__ == "__main__":
    main()
