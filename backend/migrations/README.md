# Backend SQL Migrations

Numbered SQL migrations (`001_*.sql`, `002_*.sql`, ...) applied in filename order against the Supabase/Postgres database.

## Conventions

1. **Idempotent DDL:** Every `CREATE POLICY` must be preceded by `DROP POLICY IF EXISTS`. Use `CREATE TABLE IF NOT EXISTS`, `CREATE INDEX IF NOT EXISTS`, and `ADD COLUMN IF NOT EXISTS`.
2. **Lock-safe constraints:** Run `ALTER TABLE ... ADD CONSTRAINT ... NOT VALID` and `ALTER TABLE ... VALIDATE CONSTRAINT ...` in **separate migrations** (separate transactions) so `ACCESS EXCLUSIVE` locks are not held across full-table scans.
3. **Scoped constraint guards:** Always scope `pg_constraint` existence checks by `conrelid = 'public.<table>'::regclass` as well as `conname`.
4. **Deny-by-default privileges:** Migration `012_default_privileges.sql` revokes default `PUBLIC`, `anon`, and `authenticated` privileges on future objects in `public`. Any new client-facing table must include explicit `GRANT` statements (e.g. `GRANT SELECT, INSERT, UPDATE, DELETE ON public.<table_name> TO authenticated;`) alongside its RLS policies.
5. **Live verification:** Run `backend/.venv/bin/pytest backend/tests/db -v` to verify all migrations apply cleanly, are idempotent, and pass the role-access matrix against an ephemeral Postgres container.
