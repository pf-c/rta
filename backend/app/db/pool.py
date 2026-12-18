from __future__ import annotations

from typing import Any, cast

from pgvector.psycopg import register_vector_async
from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool


async def ensure_pgvector_extension(database_url: str) -> None:
    """Ensure the pgvector extension exists before pool connections register the vector type."""
    async with await AsyncConnection.connect(
        database_url, autocommit=True, prepare_threshold=0
    ) as conn:
        await conn.execute("CREATE EXTENSION IF NOT EXISTS vector;")


async def _configure_connection(conn: AsyncConnection[Any]) -> None:
    await register_vector_async(conn)


def create_db_pool(
    database_url: str, max_size: int = 10
) -> AsyncConnectionPool[AsyncConnection[dict[str, Any]]]:
    """Create an async psycopg connection pool with pgvector support."""
    pool = AsyncConnectionPool(
        conninfo=database_url,
        min_size=1,
        max_size=max_size,
        open=False,
        configure=_configure_connection,
        kwargs={"row_factory": dict_row, "autocommit": True, "prepare_threshold": 0},
    )
    return cast(AsyncConnectionPool[AsyncConnection[dict[str, Any]]], pool)
