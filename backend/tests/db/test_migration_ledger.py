"""Live Postgres tests for the schema_migrations ledger (apply, baseline, checksum)."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.services.db_migrations import (
    MigrationChecksumError,
    apply_migrations,
    baseline_migrations,
    get_migration_status,
)


def test_ledger_applies_tracks_and_refuses_tampered_migration(
    postgres_dsn: str, tmp_path: Path
) -> None:
    mig1 = tmp_path / "001_init_ledger_test.sql"
    mig2 = tmp_path / "002_add_col_ledger_test.sql"
    mig1.write_text(
        "CREATE TABLE IF NOT EXISTS public.ledger_test_tbl (id INT PRIMARY KEY);",
        encoding="utf-8",
    )
    mig2.write_text(
        "ALTER TABLE public.ledger_test_tbl ADD COLUMN IF NOT EXISTS label TEXT;",
        encoding="utf-8",
    )

    # First run applies both
    applied = apply_migrations(postgres_dsn, migrations_dir=tmp_path)
    assert applied == ["001_init_ledger_test.sql", "002_add_col_ledger_test.sql"]

    # Second run is a clean no-op
    assert apply_migrations(postgres_dsn, migrations_dir=tmp_path) == []

    status = get_migration_status(postgres_dsn, migrations_dir=tmp_path)
    assert status.applied == ["001_init_ledger_test.sql", "002_add_col_ledger_test.sql"]
    assert status.pending == []
    assert status.mismatched == []

    # Modifying an already-applied migration must raise MigrationChecksumError
    mig1.write_text(
        "CREATE TABLE IF NOT EXISTS public.ledger_test_tbl (id BIGINT PRIMARY KEY);",
        encoding="utf-8",
    )
    with pytest.raises(MigrationChecksumError, match="001_init_ledger_test.sql"):
        apply_migrations(postgres_dsn, migrations_dir=tmp_path)


def test_baseline_marks_existing_migrations_without_executing(
    postgres_dsn: str, tmp_path: Path
) -> None:
    mig = tmp_path / "099_baseline_only.sql"
    # Invalid SQL proves baseline does not execute the file
    mig.write_text("THIS IS NOT VALID SQL;", encoding="utf-8")

    recorded = baseline_migrations(postgres_dsn, "099", migrations_dir=tmp_path)
    assert recorded == ["099_baseline_only.sql"]

    status = get_migration_status(postgres_dsn, migrations_dir=tmp_path)
    assert "099_baseline_only.sql" in status.applied
    assert status.pending == []
