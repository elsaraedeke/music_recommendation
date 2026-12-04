WITH listens AS (
    SELECT h.track_id,
           CASE WHEN h.listened_ms IS NULL THEN 1::numeric
                ELSE LEAST(h.listened_ms::numeric,
                     EXTRACT(EPOCH FROM (%(cutoff)s::timestamptz - h.played_when)) * 1000)
                     / s.duration_ms END AS weight
    FROM public.history h JOIN public.songs s USING (track_id)
    WHERE h.user_id = %(user_id)s AND h.played_when < %(cutoff)s::timestamptz
      AND (h.listened_ms > 0 OR h.listened_ms IS NULL)
), genre_counts AS (
    SELECT track_id, COUNT(*) AS n FROM public.song_genres GROUP BY track_id
), preferences AS (
    SELECT sg.genre_id, SUM(l.weight / gc.n) AS weight
    FROM listens l JOIN public.song_genres sg USING (track_id)
    JOIN genre_counts gc USING (track_id)
    GROUP BY sg.genre_id
), weights AS (
    SELECT genre_id, weight / SUM(weight) OVER () AS weight FROM preferences
), features AS (
    SELECT track_id, danceability, energy, (loudness + 60) / 65 AS loudness,
           speechiness, acousticness, instrumentalness, liveness, valence, tempo / 300 AS tempo
    FROM public.song_features
), history_complete AS (
    SELECT f.* FROM listens l JOIN features f USING (track_id)
), stDev AS (
    -- Each usable listening event contributes once to the audio profile.
    SELECT value.col_name, STDDEV_SAMP(value.x) AS standard_dev, AVG(value.x) AS average
    FROM history_complete h
    CROSS JOIN LATERAL (VALUES
        (1, 'danceability', h.danceability), (2, 'energy', h.energy),
        (3, 'loudness', h.loudness), (4, 'speechiness', h.speechiness),
        (5, 'acousticness', h.acousticness), (6, 'instrumentalness', h.instrumentalness),
        (7, 'liveness', h.liveness), (8, 'valence', h.valence), (9, 'tempo', h.tempo)
    ) AS value(position, col_name, x)
    GROUP BY value.position, value.col_name
    HAVING COUNT(*) >= 2
    ORDER BY standard_dev, value.position
    LIMIT 3
), stats AS (
    SELECT MAX(average) FILTER (WHERE col_name = 'danceability') AS dance_avg,
           MAX(standard_dev) FILTER (WHERE col_name = 'danceability') AS dance_sd,
           MAX(average) FILTER (WHERE col_name = 'energy') AS energy_avg,
           MAX(standard_dev) FILTER (WHERE col_name = 'energy') AS energy_sd,
           MAX(average) FILTER (WHERE col_name = 'loudness') AS loud_avg,
           MAX(standard_dev) FILTER (WHERE col_name = 'loudness') AS loud_sd,
           MAX(average) FILTER (WHERE col_name = 'speechiness') AS speech_avg,
           MAX(standard_dev) FILTER (WHERE col_name = 'speechiness') AS speech_sd,
           MAX(average) FILTER (WHERE col_name = 'acousticness') AS acoustic_avg,
           MAX(standard_dev) FILTER (WHERE col_name = 'acousticness') AS acoustic_sd,
           MAX(average) FILTER (WHERE col_name = 'instrumentalness') AS instr_avg,
           MAX(standard_dev) FILTER (WHERE col_name = 'instrumentalness') AS instr_sd,
           MAX(average) FILTER (WHERE col_name = 'liveness') AS live_avg,
           MAX(standard_dev) FILTER (WHERE col_name = 'liveness') AS live_sd,
           MAX(average) FILTER (WHERE col_name = 'valence') AS valence_avg,
           MAX(standard_dev) FILTER (WHERE col_name = 'valence') AS valence_sd,
           MAX(average) FILTER (WHERE col_name = 'tempo') AS tempo_avg,
           MAX(standard_dev) FILTER (WHERE col_name = 'tempo') AS tempo_sd
    FROM stDev
), candidates AS (
    SELECT s.track_id, s.track_name, s.artist_id, s.track_popularity,
           CASE WHEN EXISTS (SELECT 1 FROM weights)
                THEN AVG(COALESCE(w.weight, 0))
                WHEN EXISTS (SELECT 1 FROM stDev) THEN s.track_popularity / 100.0
                ELSE s.track_popularity::numeric END AS genre_score
    FROM public.songs s
    LEFT JOIN public.song_genres sg USING (track_id)
    LEFT JOIN weights w ON w.genre_id = sg.genre_id
    WHERE EXISTS (SELECT 1 FROM public.users WHERE user_id = %(user_id)s)
      AND NOT EXISTS (
          SELECT 1 FROM public.history h
          WHERE h.user_id = %(user_id)s AND h.track_id = s.track_id
            AND h.played_when < %(cutoff)s::timestamptz
      )
    GROUP BY s.track_id
), distances AS (
    -- Constant selected features use their absolute difference instead of being ignored.
    SELECT c.*, CASE WHEN f.track_id IS NOT NULL AND EXISTS (SELECT 1 FROM stDev) THEN
          COALESCE(ABS(f.danceability - st.dance_avg) / COALESCE(NULLIF(st.dance_sd, 0), 1), 0)
        + COALESCE(ABS(f.energy - st.energy_avg) / COALESCE(NULLIF(st.energy_sd, 0), 1), 0)
        + COALESCE(ABS(f.loudness - st.loud_avg) / COALESCE(NULLIF(st.loud_sd, 0), 1), 0)
        + COALESCE(ABS(f.speechiness - st.speech_avg) / COALESCE(NULLIF(st.speech_sd, 0), 1), 0)
        + COALESCE(ABS(f.acousticness - st.acoustic_avg) / COALESCE(NULLIF(st.acoustic_sd, 0), 1), 0)
        + COALESCE(ABS(f.instrumentalness - st.instr_avg) / COALESCE(NULLIF(st.instr_sd, 0), 1), 0)
        + COALESCE(ABS(f.liveness - st.live_avg) / COALESCE(NULLIF(st.live_sd, 0), 1), 0)
        + COALESCE(ABS(f.valence - st.valence_avg) / COALESCE(NULLIF(st.valence_sd, 0), 1), 0)
        + COALESCE(ABS(f.tempo - st.tempo_avg) / COALESCE(NULLIF(st.tempo_sd, 0), 1), 0)
        END AS distance
    FROM candidates c LEFT JOIN features f USING (track_id)
    CROSS JOIN stats st
)
SELECT d.track_id, d.track_name, a.artist_name,
       CASE WHEN d.distance IS NOT NULL THEN ROUND((2 + 1 / (1 + d.distance))::numeric, 8)
            ELSE d.genre_score END AS score
FROM distances d JOIN public.artists a USING (artist_id)
ORDER BY score DESC, d.distance ASC NULLS LAST, d.track_popularity DESC, d.track_id
LIMIT %(k)s;
