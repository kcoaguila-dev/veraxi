-- Migration: 009_users_billing.sql
-- Adds Stripe customer mapping and subscription tier/status columns to users
-- so webhook revocations can resolve tenants by stripe_customer_id and offline
-- license issuance can emit the tenant's real subscription tier.

ALTER TABLE users
    ADD COLUMN IF NOT EXISTS stripe_customer_id  TEXT,
    ADD COLUMN IF NOT EXISTS subscription_tier   TEXT        NOT NULL DEFAULT 'community',
    ADD COLUMN IF NOT EXISTS subscription_status TEXT        NOT NULL DEFAULT 'inactive',
    ADD COLUMN IF NOT EXISTS current_period_end  TIMESTAMPTZ;

CREATE INDEX IF NOT EXISTS idx_users_stripe_customer_id
    ON users (stripe_customer_id)
    WHERE stripe_customer_id IS NOT NULL;

-- Automatically provision a public.users row whenever a new auth.users account
-- is created, and backfill any existing auth.users rows missing from public.users.
CREATE OR REPLACE FUNCTION public.handle_new_auth_user()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $$
BEGIN
    INSERT INTO public.users (id)
    VALUES (NEW.id::TEXT)
    ON CONFLICT (id) DO NOTHING;
    RETURN NEW;
END;
$$;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM information_schema.tables
        WHERE table_schema = 'auth' AND table_name = 'users'
    ) THEN
        DROP TRIGGER IF EXISTS on_auth_user_created ON auth.users;
        CREATE TRIGGER on_auth_user_created
            AFTER INSERT ON auth.users
            FOR EACH ROW
            EXECUTE FUNCTION public.handle_new_auth_user();

        INSERT INTO public.users (id)
        SELECT id::TEXT
        FROM auth.users
        ON CONFLICT (id) DO NOTHING;
    END IF;
END;
$$;
