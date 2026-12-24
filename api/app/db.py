"""Database access: a connection pool, company-scoped transactions and migrations.

Run `python -m app.db` to apply migrations.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from uuid import UUID

import psycopg
from psycopg.rows import DictRow, dict_row
from psycopg_pool import ConnectionPool

from app.settings import get_settings

type Connection = psycopg.Connection[DictRow]

MIGRATIONS = Path(__file__).resolve().parent.parent / "migrations"
MIGRATION_LOCK = 7_245_113


@lru_cache
def _pool() -> ConnectionPool[Connection]:
    return ConnectionPool(
        get_settings().database_url.get_secret_value(),
        connection_class=psycopg.Connection[DictRow],
        kwargs={"row_factory": dict_row},
        min_size=1,
        max_size=10,
        open=True,
        check=ConnectionPool.check_connection,
    )


def close_pool() -> None:
    if _pool.cache_info().currsize:
        _pool().close()
        _pool.cache_clear()


@contextmanager
def plain_tx() -> Iterator[Connection]:
    """A transaction with no company set. It can see no company's rows."""
    with _pool().connection() as conn:
        yield conn


@contextmanager
def company_tx(company_id: UUID) -> Iterator[Connection]:
    """A transaction that can only see and change one company's rows."""
    with plain_tx() as conn:
        set_company(conn, company_id)
        yield conn


def set_company(conn: psycopg.Connection[DictRow], company_id: UUID) -> None:
    """Applies to the current transaction only, so a pooled connection never keeps it."""
    conn.execute("SELECT set_config('app.company_id', %s, true)", [str(company_id)])


def migrate(owner_url: str) -> list[str]:
    """Apply new migration files in order, each in its own transaction. Returns their names."""
    applied = []
    with psycopg.connect(owner_url, autocommit=True) as conn:
        conn.execute("SELECT pg_advisory_lock(%s)", [MIGRATION_LOCK])
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migration "
            "(name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
        )
        done = {name for (name,) in conn.execute("SELECT name FROM schema_migration")}
        for file in sorted(MIGRATIONS.glob("*.sql")):
            if file.name in done:
                continue
            with conn.transaction():
                conn.execute(file.read_bytes())
                conn.execute("INSERT INTO schema_migration (name) VALUES (%s)", [file.name])
            applied.append(file.name)
    return applied


if __name__ == "__main__":
    url = get_settings().database_owner_url
    if url is None:
        raise SystemExit("DATABASE_OWNER_URL is required to run migrations")
    print("Applied:", ", ".join(migrate(url.get_secret_value())) or "nothing new")
