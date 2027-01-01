"""Pytest fixtures for running SQL migrations against an ephemeral Postgres."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "migrations"
BOOTSTRAP_SQL = Path(__file__).resolve().parent / "supabase_bootstrap.sql"


def list_migration_files() -> list[Path]:
    return sorted(MIGRATIONS_DIR.glob("[0-9][0-9][0-9]_*.sql"))


def apply_sql_file(conn: psycopg.Connection, path: Path) -> None:
    sql = path.read_text(encoding="utf-8")
    with conn.cursor() as cur:
        cur.execute(sql)
    conn.commit()


@pytest.fixture(scope="session")
def postgres_dsn() -> Iterator[str]:
    """Start an ephemeral postgres:15-alpine container via Testcontainers."""
    try:
        from testcontainers.community.postgres import PostgresContainer
    except ImportError as exc:
        pytest.skip(f"testcontainers[postgres] not available: {exc}")

    try:
        container = PostgresContainer("postgres:15-alpine")
        container.start()
    except Exception as exc:
        pytest.skip(f"Docker/Postgres container unavailable: {exc}")

    try:
        raw_url = container.get_connection_url()
        # Normalize SQLAlchemy driver prefix (postgresql+psycopg2:// -> postgresql://)
        dsn = raw_url.replace("postgresql+psycopg2://", "postgresql://", 1)
        yield dsn
    finally:
        container.stop()


@pytest.fixture(scope="session")
def migrated_postgres_dsn(postgres_dsn: str) -> str:
    """Bootstrap Supabase roles/auth schema and apply all migrations in order."""
    with psycopg.connect(postgres_dsn) as conn:
        apply_sql_file(conn, BOOTSTRAP_SQL)
        for migration in list_migration_files():
            apply_sql_file(conn, migration)
    return postgres_dsn
