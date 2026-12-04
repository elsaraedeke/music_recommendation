-- Optional physical design for the application database (PostgreSQL 16+).
-- Apply after setup_database.py, using the table owner:
-- psql "$DATABASE_URL" -X -v ON_ERROR_STOP=1 -1 -f database/indexes.sql
-- Keep this separate from schema.sql so a fresh benchmark has its baseline.
-- See evaluation/results/physical_design.md for all four measured workloads.
-- The measured benefit is primarily dashboard/history filtering; this does
-- not guarantee faster audio recommendations or removal of joined-query sorts.
CREATE INDEX IF NOT EXISTS history_user_played_idx
    ON public.history (user_id, played_when DESC, history_id DESC);
