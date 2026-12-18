from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from psycopg_pool import AsyncConnectionPool

ALLOWED_TABLES = frozenset({"services", "deployments", "alerts"})

_FORBIDDEN_KEYWORDS_RE = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|TRUNCATE|CREATE|REPLACE|GRANT|REVOKE|COPY|EXECUTE|CALL|DO|LOCK|VACUUM|ANALYZE|SET|SHOW|RESET|BEGIN|COMMIT|ROLLBACK|pg_terminate_backend|pg_cancel_backend|pg_sleep|pg_read_file|lo_import)\b",
    re.IGNORECASE,
)
_COMMENT_RE = re.compile(r"(--|/\*|\*/)")
_TABLE_REF_RE = re.compile(r"\b(?:FROM|JOIN)\s+([a-zA-Z_][a-zA-Z0-9_.]*)", re.IGNORECASE)
_CTE_NAME_RE = re.compile(r"\b([a-zA-Z_][a-zA-Z0-9_]*)\s+AS\s*\(", re.IGNORECASE)
_LIMIT_RE = re.compile(r"\bLIMIT\s+(\d+)\b", re.IGNORECASE)


class SQLValidationError(ValueError):
    """Raised when a generated SQL query violates read-only safety constraints."""


def validate_readonly_sql(sql_query: str) -> str:
    """Validate that sql_query is a single safe SELECT against allowlisted tables."""
    cleaned = sql_query.strip()
    if cleaned.endswith(";"):
        cleaned = cleaned[:-1].strip()

    if not cleaned:
        raise SQLValidationError("SQL query cannot be empty.")
    if ";" in cleaned:
        raise SQLValidationError("Multiple SQL statements are not allowed.")
    if _COMMENT_RE.search(cleaned):
        raise SQLValidationError("SQL comments are not allowed.")

    upper = cleaned.upper()
    if not upper.startswith(("SELECT ", "WITH ")):
        raise SQLValidationError("Only SELECT or WITH ... SELECT queries are allowed.")

    if _FORBIDDEN_KEYWORDS_RE.search(cleaned):
        raise SQLValidationError("Query contains forbidden SQL keyword or function.")

    # Collect CTE aliases so they aren't flagged as unknown tables
    cte_names = {m.group(1).lower() for m in _CTE_NAME_RE.finditer(cleaned)}
    referenced = [m.group(1).lower() for m in _TABLE_REF_RE.finditer(cleaned)]
    if not referenced:
        raise SQLValidationError("Query must reference at least one allowlisted table.")

    for table in referenced:
        base_table = table.split(".")[-1]
        if "." in table and not table.startswith("public."):
            raise SQLValidationError(f"Schema-qualified table '{table}' is not allowed.")
        if base_table not in ALLOWED_TABLES and base_table not in cte_names:
            raise SQLValidationError(
                f"Table '{table}' is not allowlisted. Allowed: {sorted(ALLOWED_TABLES)}"
            )

    limit_match = _LIMIT_RE.search(cleaned)
    if limit_match is None:
        cleaned = f"{cleaned} LIMIT 25"
    else:
        limit_val = int(limit_match.group(1))
        if limit_val > 50:
            cleaned = _LIMIT_RE.sub("LIMIT 50", cleaned, count=1)

    return cleaned


def _json_safe(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, list):
        return [_json_safe(v) for v in value]
    if isinstance(value, dict):
        return {k: _json_safe(v) for k, v in value.items()}
    return value


async def execute_readonly_sql(
    pool: AsyncConnectionPool, sql_query: str
) -> dict[str, Any]:
    """Validate and execute a read-only SQL query inside a READ ONLY transaction."""
    safe_sql = validate_readonly_sql(sql_query)
    async with pool.connection() as conn:
        await conn.set_autocommit(False)
        try:
            async with conn.cursor() as cur:
                await cur.execute("SET TRANSACTION READ ONLY")
                await cur.execute("SET LOCAL statement_timeout = '3000ms'")
                await cur.execute(safe_sql)
                rows = await cur.fetchall()
                columns = [desc.name for desc in (cur.description or [])]
            await conn.rollback()
        except Exception:
            await conn.rollback()
            raise
        finally:
            await conn.set_autocommit(True)

    serialized_rows = [_json_safe(dict(r)) for r in rows]
    return {
        "sql": safe_sql,
        "columns": columns,
        "rows": serialized_rows,
        "row_count": len(serialized_rows),
    }
