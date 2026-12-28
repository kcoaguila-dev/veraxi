"""SQL migration ledger (`public.schema_migrations`) with SHA-256 checksum checks.

Applies numbered SQL migrations (`001_*.sql`, `002_*.sql`, ...) in filename
order, each in its own transaction, recording `(version, checksum, applied_at)`
in `public.schema_migrations`. Refuses to run if an already-applied migration
file's checksum has changed.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

import psycopg

DEFAULT_MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "migrations"

_LEDGER_DDL = """
CREATE TABLE IF NOT EXISTS public.schema_migrations (
    version    TEXT        PRIMARY KEY,
    checksum   TEXT        NOT NULL,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""


class MigrationChecksumError(RuntimeError):
    """Raised when an already-applied migration file has been modified."""


@dataclass(frozen=True)
class MigrationFile:
    version: str
    path: Path
    checksum: str


@dataclass(frozen=True)
class MigrationStatus:
    applied: list[str]
    pending: list[str]
    mismatched: list[str]


def discover_migrations(
    migrations_dir: Path = DEFAULT_MIGRATIONS_DIR,
) -> list[MigrationFile]:
    """Return all numbered migration files in filename order with SHA-256 checksums."""
    files: list[MigrationFile] = []
    for path in sorted(migrations_dir.glob("[0-9][0-9][0-9]_*.sql")):
        raw = path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        files.append(MigrationFile(version=path.name, path=path, checksum=digest))
    return files


def _ensure_ledger(conn: psycopg.Connection) -> None:
    with conn.cursor() as cur:
        cur.execute(_LEDGER_DDL)
    conn.commit()


def _load_applied(conn: psycopg.Connection) -> dict[str, str]:
    with conn.cursor() as cur:
        cur.execute("SELECT version, checksum FROM public.schema_migrations")
        return {str(row[0]): str(row[1]) for row in cur.fetchall()}


def get_migration_status(
    dsn: str,
    *,
    migrations_dir: Path = DEFAULT_MIGRATIONS_DIR,
) -> MigrationStatus:
    """Return applied, pending, and checksum-mismatched migrations."""
    migrations = discover_migrations(migrations_dir)
    with psycopg.connect(dsn) as conn:
        _ensure_ledger(conn)
        applied_map = _load_applied(conn)

    applied: list[str] = []
    pending: list[str] = []
    mismatched: list[str] = []
    for mig in migrations:
        recorded = applied_map.get(mig.version)
        if recorded is None:
            pending.append(mig.version)
        elif recorded != mig.checksum:
            mismatched.append(mig.version)
        else:
            applied.append(mig.version)
    return MigrationStatus(applied=applied, pending=pending, mismatched=mismatched)


def baseline_migrations(
    dsn: str,
    up_to_prefix: str,
    *,
    migrations_dir: Path = DEFAULT_MIGRATIONS_DIR,
) -> list[str]:
    """Mark migrations up to ``up_to_prefix`` (e.g. ``'012'``) as applied without executing."""
    migrations = discover_migrations(migrations_dir)
    recorded: list[str] = []
    with psycopg.connect(dsn) as conn:
        _ensure_ledger(conn)
        applied_map = _load_applied(conn)
        with conn.cursor() as cur:
            for mig in migrations:
                num_prefix = mig.version.split("_", 1)[0]
                if num_prefix <= up_to_prefix and mig.version not in applied_map:
                    cur.execute(
                        "INSERT INTO public.schema_migrations (version, checksum) "
                        "VALUES (%s, %s) ON CONFLICT (version) DO NOTHING",
                        (mig.version, mig.checksum),
                    )
                    recorded.append(mig.version)
        conn.commit()
    return recorded


def apply_migrations(
    dsn: str,
    *,
    migrations_dir: Path = DEFAULT_MIGRATIONS_DIR,
) -> list[str]:
    """Apply all pending migrations in separate transactions after verifying checksums."""
    migrations = discover_migrations(migrations_dir)
    newly_applied: list[str] = []
    with psycopg.connect(dsn) as conn:
        _ensure_ledger(conn)
        applied_map = _load_applied(conn)
        for mig in migrations:
            recorded = applied_map.get(mig.version)
            if recorded is not None:
                if recorded != mig.checksum:
                    raise MigrationChecksumError(
                        f"Checksum mismatch for applied migration {mig.version}: "
                        f"expected {recorded}, found {mig.checksum}"
                    )
                continue
            sql = mig.path.read_text(encoding="utf-8")
            with conn.cursor() as cur:
                cur.execute(sql)
                cur.execute(
                    "INSERT INTO public.schema_migrations (version, checksum) "
                    "VALUES (%s, %s)",
                    (mig.version, mig.checksum),
                )
            conn.commit()
            newly_applied.append(mig.version)
    return newly_applied
