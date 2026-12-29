"""CLI for applying and inspecting Postgres SQL migrations (`schema_migrations`).

Usage:
    vx db status
    vx db migrate
    vx db migrate --baseline 012
"""

from __future__ import annotations

import argparse
import os
import sys


def _resolve_dsn(explicit: str | None) -> str:
    dsn = (explicit or os.environ.get("SUPABASE_DB_URL") or "").strip()
    if not dsn:
        raise SystemExit(
            "SUPABASE_DB_URL is not set (or pass --dsn). See backend/.env.example."
        )
    return dsn


def main(argv: list[str] | None = None) -> int:
    try:
        from backend.services.db_migrations import (
            MigrationChecksumError,
            apply_migrations,
            baseline_migrations,
            get_migration_status,
        )
    except ImportError as exc:
        sys.stderr.write(
            f"ERROR: `vx db` requires the Veraxi backend package ({exc}).\n"
        )
        return 1

    parser = argparse.ArgumentParser(prog="vx db", description="Manage SQL migrations")
    parser.add_argument("--dsn", default=None, help="Postgres connection URL")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="Show applied, pending, and mismatched migrations")
    mig_cmd = sub.add_parser("migrate", help="Apply pending SQL migrations")
    mig_cmd.add_argument(
        "--baseline",
        default=None,
        help="Mark migrations up to prefix (e.g. 012) as applied without executing",
    )

    args = parser.parse_args(argv)
    dsn = _resolve_dsn(args.dsn)

    if args.command == "status":
        status = get_migration_status(dsn)
        sys.stdout.write(
            f"Applied: {len(status.applied)} | Pending: {len(status.pending)} "
            f"| Mismatched: {len(status.mismatched)}\n"
        )
        for v in status.pending:
            sys.stdout.write(f"  [pending]    {v}\n")
        for v in status.mismatched:
            sys.stdout.write(f"  [MISMATCHED] {v}\n")
        return 1 if status.mismatched else 0

    if args.baseline:
        recorded = baseline_migrations(dsn, args.baseline)
        sys.stdout.write(f"Baselined {len(recorded)} migration(s).\n")
        return 0

    try:
        applied = apply_migrations(dsn)
    except MigrationChecksumError as exc:
        sys.stderr.write(f"ERROR: {exc}\n")
        return 1
    sys.stdout.write(f"Applied {len(applied)} migration(s).\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
