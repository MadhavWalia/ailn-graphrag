"""AILN's own asyncpg pool (P4). LightRAG keeps its own client; this one serves the ``ailn`` schema."""

from __future__ import annotations

import asyncpg

from ailn_graphrag.db.migrate import require_current_schema


async def create_pool(database_url: str, *, min_size: int = 1, max_size: int = 10) -> asyncpg.Pool:
    """Open a pool and refuse a database with pending migrations (LDR-0023)."""
    pool = await asyncpg.create_pool(
        database_url,
        min_size=min_size,
        max_size=max_size,
        server_settings={"application_name": "ailn-graphrag"},
    )
    try:
        async with pool.acquire() as conn:
            await require_current_schema(conn)
    except BaseException:
        await pool.close()
        raise
    return pool
