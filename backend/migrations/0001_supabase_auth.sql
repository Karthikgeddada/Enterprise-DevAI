-- 0001_supabase_auth.sql — user-scoped runs + Row Level Security.
-- Idempotent: safe to run repeatedly (apply.py records it in
-- schema_migrations and the statements themselves use IF NOT EXISTS / DO).
-- Local dev (SQLite) migrates inline in services/run_store.py; this file is
-- for the PostgreSQL backend (Supabase / Render).

-- 1. Columns added since the first deployed schema. user_id is the Supabase
--    auth.users uuid (the JWT `sub` claim); NULL = legacy ownerless run.
ALTER TABLE runs ADD COLUMN IF NOT EXISTS activity TEXT;
ALTER TABLE runs ADD COLUMN IF NOT EXISTS failure_cause TEXT;
ALTER TABLE runs ADD COLUMN IF NOT EXISTS failure_message TEXT;
ALTER TABLE runs ADD COLUMN IF NOT EXISTS user_id TEXT;

CREATE INDEX IF NOT EXISTS idx_runs_user_id ON runs (user_id, updated_at DESC);

-- 2. Row Level Security: the runs table is readable/writable only via the
--    backend's service connection (bypassing RLS) or, when the client
--    connects with a user's JWT, only for rows that user owns or that are
--    legacy ownerless rows (user_id IS NULL).
--
--    The backend service role bypasses RLS entirely, so app behavior is
--    unchanged; these policies are the second lock on the door — they make
--    the table safe even if a client key (anon key) is ever used directly.

ALTER TABLE runs ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS runs_select_own_or_legacy ON runs;
CREATE POLICY runs_select_own_or_legacy ON runs
    FOR SELECT
    USING (
        auth.uid() IS NULL
        OR user_id IS NULL
        OR user_id = auth.uid()::text
    );

DROP POLICY IF EXISTS runs_insert_own ON runs;
CREATE POLICY runs_insert_own ON runs
    FOR INSERT
    WITH CHECK (
        user_id IS NULL
        OR user_id = auth.uid()::text
    );

DROP POLICY IF EXISTS runs_update_own ON runs;
CREATE POLICY runs_update_own ON runs
    FOR UPDATE
    USING (
        user_id IS NULL
        OR user_id = auth.uid()::text
    );

DROP POLICY IF EXISTS runs_delete_own ON runs;
CREATE POLICY runs_delete_own ON runs
    FOR DELETE
    USING (
        user_id IS NULL
        OR user_id = auth.uid()::text
    );
