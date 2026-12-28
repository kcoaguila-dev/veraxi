-- Note: Because ADD CONSTRAINT ... NOT VALID and VALIDATE CONSTRAINT run
-- inside the same DO $$ transaction block below, PostgreSQL still holds the
-- ACCESS EXCLUSIVE lock until the block commits. Future migrations must split
-- NOT VALID and VALIDATE into separate migrations (see migrations/README.md).
--
-- Migration: 010_rls_hardening.sql
-- Hardens Supabase PostgREST access controls across backend-managed tables:
--   1. Revokes direct anon/authenticated privileges on tables exclusively
--      managed by the FastAPI backend via service_role (closing GitHub App
--      installation_id IDOR, encrypted_secrets ciphertext exposure, sandbox
--      config bypass, API key reactivation, and sync paywall bypass).
--   2. Enforces referential integrity between github_app_repos and
--      github_app_installations using NOT VALID + VALIDATE CONSTRAINT to avoid
--      long ACCESS EXCLUSIVE locks.
--   3. Tightens user_memories RLS to require BOTH tenant_id and user_id under
--      TO authenticated.
--   4. Revokes PUBLIC/anon/authenticated EXECUTE on SECURITY DEFINER trigger
--      public.handle_new_auth_user().
--   5. Adds individually guarded, NOT VALID + VALIDATE database-level CHECK
--      bounds on tenant_sandbox_configs resources.

REVOKE ALL ON TABLE
    public.github_app_installations,
    public.github_app_repos,
    public.tenant_integrations,
    public.tenant_sandbox_configs,
    public.sandbox_sessions,
    public.api_keys,
    public.user_sync_data
FROM PUBLIC, anon, authenticated;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'fk_gh_app_repos_installation'
    ) THEN
        ALTER TABLE public.github_app_repos
            ADD CONSTRAINT fk_gh_app_repos_installation
            FOREIGN KEY (tenant_id, installation_id)
            REFERENCES public.github_app_installations (tenant_id, installation_id)
            ON DELETE CASCADE
            NOT VALID;
    END IF;
    ALTER TABLE public.github_app_repos
        VALIDATE CONSTRAINT fk_gh_app_repos_installation;
END;
$$;

DROP POLICY IF EXISTS "users_own_memories" ON public.user_memories;
CREATE POLICY "users_own_memories" ON public.user_memories
    FOR ALL
    TO authenticated
    USING (
        (SELECT auth.uid())::TEXT = tenant_id
        AND (SELECT auth.uid())::TEXT = user_id
    )
    WITH CHECK (
        (SELECT auth.uid())::TEXT = tenant_id
        AND (SELECT auth.uid())::TEXT = user_id
    );

REVOKE EXECUTE ON FUNCTION public.handle_new_auth_user()
FROM PUBLIC, anon, authenticated;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'chk_sandbox_cpu'
    ) THEN
        ALTER TABLE public.tenant_sandbox_configs
            ADD CONSTRAINT chk_sandbox_cpu CHECK (cpu_cores BETWEEN 1 AND 8) NOT VALID;
    END IF;
    ALTER TABLE public.tenant_sandbox_configs
        VALIDATE CONSTRAINT chk_sandbox_cpu;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'chk_sandbox_mem'
    ) THEN
        ALTER TABLE public.tenant_sandbox_configs
            ADD CONSTRAINT chk_sandbox_mem CHECK (memory_mb BETWEEN 256 AND 16384) NOT VALID;
    END IF;
    ALTER TABLE public.tenant_sandbox_configs
        VALIDATE CONSTRAINT chk_sandbox_mem;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'chk_sandbox_disk'
    ) THEN
        ALTER TABLE public.tenant_sandbox_configs
            ADD CONSTRAINT chk_sandbox_disk CHECK (disk_gb BETWEEN 1 AND 50) NOT VALID;
    END IF;
    ALTER TABLE public.tenant_sandbox_configs
        VALIDATE CONSTRAINT chk_sandbox_disk;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'chk_sandbox_max_sec'
    ) THEN
        ALTER TABLE public.tenant_sandbox_configs
            ADD CONSTRAINT chk_sandbox_max_sec CHECK (max_session_sec BETWEEN 60 AND 7200) NOT VALID;
    END IF;
    ALTER TABLE public.tenant_sandbox_configs
        VALIDATE CONSTRAINT chk_sandbox_max_sec;
END;
$$;
