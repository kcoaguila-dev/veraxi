"""Live Postgres tests for SQL migrations, idempotency, RLS, and default privileges."""

from __future__ import annotations

import uuid

import psycopg
import pytest
from psycopg import errors

from backend.tests.db.conftest import apply_sql_file, list_migration_files

BACKEND_ONLY_TABLES = (
    "api_keys",
    "user_sync_data",
    "tenant_integrations",
    "tenant_sandbox_configs",
    "sandbox_sessions",
    "github_app_installations",
    "github_app_repos",
)


def test_migrations_apply_cleanly_in_order(migrated_postgres_dsn: str) -> None:
    """All numbered migrations apply cleanly and create expected tables."""
    with psycopg.connect(migrated_postgres_dsn) as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT tablename
            FROM pg_tables
            WHERE schemaname = 'public'
            """
        )
        tables = {row[0] for row in cur.fetchall()}

    expected = {
        *BACKEND_ONLY_TABLES,
        "users",
        "saved_voices",
        "user_memories",
    }
    assert expected.issubset(tables)


def test_migrations_are_idempotent(migrated_postgres_dsn: str) -> None:
    """Re-applying every migration in order must succeed without errors."""
    with psycopg.connect(migrated_postgres_dsn) as conn:
        for migration in list_migration_files():
            apply_sql_file(conn, migration)


@pytest.mark.parametrize("role", ("anon", "authenticated"))
@pytest.mark.parametrize("table", BACKEND_ONLY_TABLES)
def test_backend_only_tables_deny_client_roles(
    migrated_postgres_dsn: str, role: str, table: str
) -> None:
    """Backend-only tables must reject direct SELECT from anon and authenticated."""
    with psycopg.connect(migrated_postgres_dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(f"SET LOCAL ROLE {role}")
            with pytest.raises(errors.InsufficientPrivilege):
                cur.execute(f"SELECT 1 FROM public.{table} LIMIT 1")
        conn.rollback()


def test_client_facing_tables_enforce_per_user_rls(migrated_postgres_dsn: str) -> None:
    """authenticated users only see their own rows in users, saved_voices, user_memories."""
    user_a = str(uuid.uuid4())
    user_b = str(uuid.uuid4())

    with psycopg.connect(migrated_postgres_dsn) as conn:
        with conn.cursor() as cur:
            # Provision two auth.users -> triggers public.users insert
            cur.execute(
                "INSERT INTO auth.users (id) VALUES (%s), (%s)",
                (user_a, user_b),
            )
            cur.execute(
                """
                INSERT INTO public.saved_voices (user_id, name, reference_id)
                VALUES (%s::uuid, 'Voice A', 'ref-a'), (%s::uuid, 'Voice B', 'ref-b')
                """,
                (user_a, user_b),
            )
            cur.execute(
                """
                INSERT INTO public.user_memories (tenant_id, user_id, content)
                VALUES (%s, %s, 'Memory A'), (%s, %s, 'Memory B')
                """,
                (user_a, user_a, user_b, user_b),
            )
        conn.commit()

        # Query as authenticated user A
        with conn.cursor() as cur:
            cur.execute("SET LOCAL ROLE authenticated")
            cur.execute("SELECT set_config('request.jwt.claim.sub', %s, true)", (user_a,))

            cur.execute("SELECT id FROM public.users")
            assert [r[0] for r in cur.fetchall()] == [user_a]

            cur.execute("SELECT name FROM public.saved_voices")
            assert [r[0] for r in cur.fetchall()] == ["Voice A"]

            cur.execute("SELECT content FROM public.user_memories")
            assert [r[0] for r in cur.fetchall()] == ["Memory A"]
        conn.rollback()


def test_handle_new_auth_user_not_executable_by_clients(
    migrated_postgres_dsn: str,
) -> None:
    """SECURITY DEFINER trigger function must not be executable by anon/authenticated."""
    with psycopg.connect(migrated_postgres_dsn) as conn, conn.cursor() as cur:
        for role in ("anon", "authenticated"):
            cur.execute(
                "SELECT has_function_privilege(%s, 'public.handle_new_auth_user()', 'EXECUTE')",
                (role,),
            )
            row = cur.fetchone()
            assert row is not None and row[0] is False


def test_new_table_not_readable_by_anon_or_authenticated(
    migrated_postgres_dsn: str,
) -> None:
    """After 012_default_privileges.sql, newly created tables default to deny-all for clients."""
    table_name = f"future_table_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(migrated_postgres_dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(f"CREATE TABLE public.{table_name} (id INT PRIMARY KEY)")
        conn.commit()

        try:
            for role in ("anon", "authenticated"):
                with conn.cursor() as cur:
                    cur.execute(f"SET LOCAL ROLE {role}")
                    with pytest.raises(errors.InsufficientPrivilege):
                        cur.execute(f"SELECT 1 FROM public.{table_name}")
                conn.rollback()
        finally:
            conn.rollback()
            with conn.cursor() as cur:
                cur.execute(f"DROP TABLE IF EXISTS public.{table_name}")
            conn.commit()
