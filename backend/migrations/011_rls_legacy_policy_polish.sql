-- Migration: 011_rls_legacy_policy_polish.sql
-- Hardens legacy RLS policies from 002_saved_voices.sql and 004_users.sql to:
--   1. Scope policies explicitly to TO authenticated (never anon/public).
--   2. Wrap auth.uid() in (SELECT auth.uid()) so Postgres evaluates it once
--      per query via initPlan instead of once per row.

DROP POLICY IF EXISTS "users_own_voices_select" ON public.saved_voices;
CREATE POLICY "users_own_voices_select" ON public.saved_voices
    FOR SELECT
    TO authenticated
    USING (user_id = (SELECT auth.uid()));

DROP POLICY IF EXISTS "users_own_voices_insert" ON public.saved_voices;
CREATE POLICY "users_own_voices_insert" ON public.saved_voices
    FOR INSERT
    TO authenticated
    WITH CHECK (user_id = (SELECT auth.uid()));

DROP POLICY IF EXISTS "users_own_voices_update" ON public.saved_voices;
CREATE POLICY "users_own_voices_update" ON public.saved_voices
    FOR UPDATE
    TO authenticated
    USING (user_id = (SELECT auth.uid()))
    WITH CHECK (user_id = (SELECT auth.uid()));

DROP POLICY IF EXISTS "users_own_voices_delete" ON public.saved_voices;
CREATE POLICY "users_own_voices_delete" ON public.saved_voices
    FOR DELETE
    TO authenticated
    USING (user_id = (SELECT auth.uid()));

DROP POLICY IF EXISTS "users_read_own_profile" ON public.users;
CREATE POLICY "users_read_own_profile" ON public.users
    FOR SELECT
    TO authenticated
    USING (id = (SELECT auth.uid())::TEXT);
