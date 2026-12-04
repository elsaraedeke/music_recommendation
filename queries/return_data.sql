-- Run directly in psql or through psycopg. Defaults match the benchmark.
-- To choose another listener/date range, set these values in the same session:
-- SET music.user_id = '341173';
-- SET music.start = '2026-05-01T00:00:00Z';
-- SET music.end = '2026-11-01T00:00:00Z';
-- SET music.track_id = '0017A6SJgTbfQVU2EtsPNo';
-- Example: psql postgresql://localhost/music_benchmark -v ON_ERROR_STOP=1 \
--   -c "SET music.user_id = '341173'" -f queries/return_data.sql
-- current_setting(..., true) permits defaults when a setting is absent.

-- All queries select one listener and a half-open UTC date range [start, end).
-- Each history row is a play, including partial and unknown-duration listens.
-- SUM ignores unknown listened_ms; minutes represent known listening time only.

-- 1. Dashboard totals: known minutes, plays, distinct tracks and artists.
SELECT COALESCE(SUM(h.listened_ms), 0) / 60000.0 AS total_min,
       COUNT(*) AS plays,
       COUNT(DISTINCT h.track_id) AS distinct_tracks,
       COUNT(DISTINCT s.artist_id) AS distinct_artists,
       COUNT(*) FILTER (WHERE h.listened_ms IS NULL) AS unknown_duration_events
FROM public.history h
JOIN public.songs s ON s.track_id = h.track_id
WHERE h.user_id = COALESCE(NULLIF(current_setting('music.user_id', true), ''), '341173')::integer
  AND h.played_when >= COALESCE(NULLIF(current_setting('music.start', true), ''), '2026-05-01T00:00:00Z')::timestamptz
  AND h.played_when < COALESCE(NULLIF(current_setting('music.end', true), ''), '2026-11-01T00:00:00Z')::timestamptz;

-- 2. Plays and known minutes for one track. Override music.track_id in the session.
SELECT track_id, COUNT(*) AS times_played,
       SUM(listened_ms) / 60000.0 AS total_min
FROM public.history
WHERE user_id = COALESCE(NULLIF(current_setting('music.user_id', true), ''), '341173')::integer
  AND played_when >= COALESCE(NULLIF(current_setting('music.start', true), ''), '2026-05-01T00:00:00Z')::timestamptz
  AND played_when < COALESCE(NULLIF(current_setting('music.end', true), ''), '2026-11-01T00:00:00Z')::timestamptz
  AND track_id = COALESCE(NULLIF(current_setting('music.track_id', true), ''), '0017A6SJgTbfQVU2EtsPNo')
GROUP BY track_id;

-- 3. Most-played track. Matches the dashboard's minutes and ID tie-breaks.
SELECT s.track_id, s.track_name, a.artist_name, COUNT(*) AS times_played,
       SUM(h.listened_ms) / 60000.0 AS total_min
FROM public.history h
JOIN public.songs s ON s.track_id = h.track_id
JOIN public.artists a ON a.artist_id = s.artist_id
WHERE h.user_id = COALESCE(NULLIF(current_setting('music.user_id', true), ''), '341173')::integer
  AND h.played_when >= COALESCE(NULLIF(current_setting('music.start', true), ''), '2026-05-01T00:00:00Z')::timestamptz
  AND h.played_when < COALESCE(NULLIF(current_setting('music.end', true), ''), '2026-11-01T00:00:00Z')::timestamptz
GROUP BY s.track_id, a.artist_id
ORDER BY times_played DESC, total_min DESC, s.track_id
LIMIT 1;

-- 4. Most-played artist. Uses the track performer (songs.artist_id).
SELECT a.artist_id, a.artist_name, COUNT(*) AS times_played,
       SUM(h.listened_ms) / 60000.0 AS total_min
FROM public.history h
JOIN public.songs s ON s.track_id = h.track_id
JOIN public.artists a ON a.artist_id = s.artist_id
WHERE h.user_id = COALESCE(NULLIF(current_setting('music.user_id', true), ''), '341173')::integer
  AND h.played_when >= COALESCE(NULLIF(current_setting('music.start', true), ''), '2026-05-01T00:00:00Z')::timestamptz
  AND h.played_when < COALESCE(NULLIF(current_setting('music.end', true), ''), '2026-11-01T00:00:00Z')::timestamptz
GROUP BY a.artist_id
ORDER BY times_played DESC, total_min DESC, a.artist_id
LIMIT 1;

-- 5. Most-played primary genre. songs.genre_id assigns one genre per track.
-- This alternative counts each event once; the dashboard uses all labels below.
SELECT g.genre_id, g.genre_name, COUNT(*) AS times_played,
       SUM(h.listened_ms) / 60000.0 AS total_min
FROM public.history h
JOIN public.songs s ON s.track_id = h.track_id
JOIN public.genres g ON g.genre_id = s.genre_id
WHERE h.user_id = COALESCE(NULLIF(current_setting('music.user_id', true), ''), '341173')::integer
  AND h.played_when >= COALESCE(NULLIF(current_setting('music.start', true), ''), '2026-05-01T00:00:00Z')::timestamptz
  AND h.played_when < COALESCE(NULLIF(current_setting('music.end', true), ''), '2026-11-01T00:00:00Z')::timestamptz
GROUP BY g.genre_id
ORDER BY times_played DESC, total_min DESC, g.genre_id
LIMIT 1;

-- 6. Dashboard genre attribution using all labels in song_genres.
-- Split both known minutes and plays equally across a track's genre labels,
-- preserving total listening time and event count. Missing labels are Uncategorized.
-- Rounded percentages may not sum to 100; an empty history returns no rows.
WITH listens AS (
    SELECT * FROM public.history
    WHERE user_id = COALESCE(NULLIF(current_setting('music.user_id', true), ''), '341173')::integer
      AND played_when >= COALESCE(NULLIF(current_setting('music.start', true), ''), '2026-05-01T00:00:00Z')::timestamptz
      AND played_when < COALESCE(NULLIF(current_setting('music.end', true), ''), '2026-11-01T00:00:00Z')::timestamptz
), genre_counts AS (
    SELECT track_id, COUNT(*) AS n
    FROM public.song_genres GROUP BY track_id
), contributions AS (
    SELECT COALESCE(g.genre_name, 'Uncategorized') AS genre_name,
           COALESCE(SUM(h.listened_ms::numeric / COALESCE(gc.n, 1)), 0)
               / 60000.0 AS total_min,
           SUM(1.0 / COALESCE(gc.n, 1)) AS attributed_plays
    FROM listens h
    LEFT JOIN public.song_genres sg ON sg.track_id = h.track_id
    LEFT JOIN genre_counts gc ON gc.track_id = h.track_id
    LEFT JOIN public.genres g ON g.genre_id = sg.genre_id
    GROUP BY 1
)
SELECT genre_name, total_min, attributed_plays,
       ROUND(100.0 * attributed_plays / SUM(attributed_plays) OVER (), 2)
           AS pct_of_plays
FROM contributions
ORDER BY attributed_plays DESC, genre_name;

-- 7. Listening history, with deterministic ordering for simultaneous events.
SELECT h.history_id, s.track_id, h.played_when AT TIME ZONE 'UTC' AS played_at_utc,
       s.track_name, a.artist_name, h.listened_ms / 60000.0 AS listened_min,
       ROUND(100.0 * h.listened_ms / s.duration_ms, 1) AS completion_pct
FROM public.history h
JOIN public.songs s ON s.track_id = h.track_id
JOIN public.artists a ON a.artist_id = s.artist_id
WHERE h.user_id = COALESCE(NULLIF(current_setting('music.user_id', true), ''), '341173')::integer
  AND h.played_when >= COALESCE(NULLIF(current_setting('music.start', true), ''), '2026-05-01T00:00:00Z')::timestamptz
  AND h.played_when < COALESCE(NULLIF(current_setting('music.end', true), ''), '2026-11-01T00:00:00Z')::timestamptz
ORDER BY h.played_when DESC, h.history_id DESC;
