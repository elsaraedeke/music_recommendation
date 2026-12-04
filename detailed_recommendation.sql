-- 1. Create temporary table for standard deviations
CREATE TEMP TABLE stDev (
    col_name text,
    standard_dev float,
    average float
    );

-- 2. Insert data into stDev tables, top 3 attributes with least standard deviations
WITH history_complete AS (
        SELECT songs.*
        FROM songs
        JOIN public.history on songs.track_id = history.track_id
)
INSERT INTO stDev (col_name, standard_dev, average)
        SELECT col_name, standard_dev, average
        FROM ( SELECT 'danceability' AS col_name, STDDEV(danceability) AS standard_dev, AVG(danceability) AS average FROM history_complete
            UNION ALL
            SELECT 'energy' AS col_name, STDDEV(energy) AS standard_dev, AVG(energy) AS average FROM history_complete
            UNION ALL
            SELECT 'key' AS col_name, STDDEV(key) AS standard_dev, AVG(key) AS average FROM history_complete
            UNION ALL
            SELECT 'loudness' AS col_name, STDDEV(loudness) AS standard_dev, AVG(loudness) AS average FROM history_complete
            UNION ALL
            SELECT 'mode' AS col_name, STDDEV(mode) AS standard_dev, AVG(mode) AS average FROM history_complete
            UNION ALL
            SELECT 'speechiness' AS col_name, STDDEV(speechiness) AS standard_dev, AVG(speechiness) AS average FROM history_complete
            UNION ALL
            SELECT 'acousticness' AS col_name, STDDEV(acousticness) AS standard_dev, AVG(acousticness) AS average FROM history_complete
            UNION ALL
            SELECT 'instrumentalness' AS col_name, STDDEV(instrumentalness) AS standard_dev, AVG(instrumentalness) AS average FROM history_complete
            UNION ALL
            SELECT 'liveness' AS col_name, STDDEV(liveness) AS standard_dev, AVG(liveness) AS average FROM history_complete
            UNION ALL
            SELECT 'valence' AS col_name, STDDEV(valence) AS standard_dev, AVG(valence) AS average FROM history_complete
            UNION ALL
            SELECT 'tempo' AS col_name, STDDEV(tempo) AS standard_dev, AVG(tempo) AS average FROM history_complete
            )
        WHERE standard_dev IS NOT NULL
        ORDER BY standard_dev ASC
        LIMIT 3;

-- 3. Find top songs based on data
WITH stats AS (
    SELECT
        MAX(average)      FILTER (WHERE col_name = 'danceability')     AS dance_avg,
        MAX(standard_dev) FILTER (WHERE col_name = 'danceability')     AS dance_sd,
        MAX(average)      FILTER (WHERE col_name = 'energy')           AS energy_avg,
        MAX(standard_dev) FILTER (WHERE col_name = 'energy')           AS energy_sd,
        MAX(average)      FILTER (WHERE col_name = 'key')              AS key_avg,
        MAX(standard_dev) FILTER (WHERE col_name = 'key')              AS key_sd,
        MAX(average)      FILTER (WHERE col_name = 'loudness')         AS loud_avg,
        MAX(standard_dev) FILTER (WHERE col_name = 'loudness')         AS loud_sd,
        MAX(average)      FILTER (WHERE col_name = 'mode')             AS mode_avg,
        MAX(standard_dev) FILTER (WHERE col_name = 'mode')             AS mode_sd,
        MAX(average)      FILTER (WHERE col_name = 'speechiness')      AS speech_avg,
        MAX(standard_dev) FILTER (WHERE col_name = 'speechiness')      AS speech_sd,
        MAX(average)      FILTER (WHERE col_name = 'acousticness')     AS acoustic_avg,
        MAX(standard_dev) FILTER (WHERE col_name = 'acousticness')     AS acoustic_sd,
        MAX(average)      FILTER (WHERE col_name = 'instrumentalness') AS instr_avg,
        MAX(standard_dev) FILTER (WHERE col_name = 'instrumentalness') AS instr_sd,
        MAX(average)      FILTER (WHERE col_name = 'liveness')         AS live_avg,
        MAX(standard_dev) FILTER (WHERE col_name = 'liveness')         AS live_sd,
        MAX(average)      FILTER (WHERE col_name = 'valence')          AS valence_avg,
        MAX(standard_dev) FILTER (WHERE col_name = 'valence')          AS valence_sd,
        MAX(average)      FILTER (WHERE col_name = 'tempo')            AS tempo_avg,
        MAX(standard_dev) FILTER (WHERE col_name = 'tempo')            AS tempo_sd
    FROM stDev
)
SELECT
    s.track_id,
      COALESCE(ABS(s.danceability     - st.dance_avg)    / NULLIF(st.dance_sd, 0),    0)
    + COALESCE(ABS(s.energy           - st.energy_avg)   / NULLIF(st.energy_sd, 0),   0)
    + COALESCE(ABS(s.key              - st.key_avg)      / NULLIF(st.key_sd, 0),      0)
    + COALESCE(ABS(s.loudness         - st.loud_avg)     / NULLIF(st.loud_sd, 0),     0)
    + COALESCE(ABS(s.mode             - st.mode_avg)     / NULLIF(st.mode_sd, 0),     0)
    + COALESCE(ABS(s.speechiness      - st.speech_avg)   / NULLIF(st.speech_sd, 0),   0)
    + COALESCE(ABS(s.acousticness     - st.acoustic_avg) / NULLIF(st.acoustic_sd, 0), 0)
    + COALESCE(ABS(s.instrumentalness - st.instr_avg)    / NULLIF(st.instr_sd, 0),    0)
    + COALESCE(ABS(s.liveness         - st.live_avg)     / NULLIF(st.live_sd, 0),     0)
    + COALESCE(ABS(s.valence          - st.valence_avg)  / NULLIF(st.valence_sd, 0),  0)
    + COALESCE(ABS(s.tempo            - st.tempo_avg)    / NULLIF(st.tempo_sd, 0),    0)
    AS distance
FROM songs s
CROSS JOIN stats st
WHERE NOT EXISTS (
    SELECT 1 FROM history h WHERE h.track_id = s.track_id
)
ORDER BY distance ASC
LIMIT 20;