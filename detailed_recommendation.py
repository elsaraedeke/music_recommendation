"""Siri's genre and audio-feature recommendation query."""

AUDIO_QUERY = """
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
), favorite AS (
    SELECT genre_id FROM weights ORDER BY weight DESC, genre_id LIMIT 1
), features AS (
    SELECT track_id, ARRAY[danceability, energy, (loudness + 60) / 65,
           speechiness, acousticness, instrumentalness, liveness, valence, tempo / 300] AS vector
    FROM public.song_features
), profile AS (
    SELECT value.position, SUM(value.x * l.weight / gc.n) / SUM(l.weight / gc.n) AS mean,
           GREATEST(0, SUM(value.x * value.x * l.weight / gc.n) / SUM(l.weight / gc.n)
             - POWER(SUM(value.x * l.weight / gc.n) / SUM(l.weight / gc.n), 2)) AS variance
    FROM listens l JOIN features f USING (track_id)
    JOIN public.song_genres sg USING (track_id)
    JOIN favorite USING (genre_id)
    JOIN genre_counts gc USING (track_id)
    CROSS JOIN LATERAL unnest(f.vector) WITH ORDINALITY AS value(x, position)
    GROUP BY value.position
    ORDER BY variance, value.position
    LIMIT 3
), candidates AS (
    SELECT s.track_id, s.track_name, s.artist_id, s.track_popularity,
           BOOL_OR(sg.genre_id = (SELECT genre_id FROM favorite)) AS favorite_genre,
           CASE WHEN EXISTS (SELECT 1 FROM weights)
                THEN AVG(COALESCE(w.weight, 0))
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
), scored AS (
    SELECT c.*, CASE WHEN c.favorite_genre AND f.track_id IS NOT NULL
                                AND EXISTS (SELECT 1 FROM profile)
                    THEN ROUND((3 - (SELECT AVG(ABS(f.vector[p.position::int] - p.mean))
                                           FROM profile p))::numeric, 8)
                    ELSE c.genre_score END AS score
    FROM candidates c LEFT JOIN features f USING (track_id)
)
SELECT s.track_id, s.track_name, a.artist_name, s.score
FROM scored s JOIN public.artists a USING (artist_id)
ORDER BY s.score DESC, s.track_popularity DESC, s.track_id
LIMIT %(k)s;
"""
