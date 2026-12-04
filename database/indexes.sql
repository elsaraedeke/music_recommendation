-- Run after setup as the table owner:
-- psql "$DATABASE_URL" -X -v ON_ERROR_STOP=1 -1 -f database/indexes.sql
-- Leave this out of benchmark databases. Results are in evaluation/results/physical_design.md.
CREATE INDEX IF NOT EXISTS history_user_played_idx
    ON public.history (user_id, played_when DESC, history_id DESC);
