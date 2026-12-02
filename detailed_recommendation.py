topGenre = '''
SELECT g.genre_id, COUNT(*) AS times_played,
       SUM(h.listened_ms) / 60000.0 AS total_min
FROM public.genres g
JOIN public.songs s ON g.genre_id = s.genre_id
JOIN public.history h ON s.track_id = h.track_id
GROUP BY g.genre_id
ORDER BY times_played DESC, total_min DESC, g.genre_id
LIMIT 1;'''
#finds the rec from the users tops genre with %s
RecSearch = '''
%s
SELECT s.danceability, s.energy, s.key, s.loudness, s.mode, s.speechiness, s.acousticness, s.instrumentalness, s.liveness, s.valence, s.tempo
FROM public.songs s
JOIN public.history h on s.track_id = h.track_id
ORDER BY  
'''

stDev =
'''
SELECT col_name, standard_dev
FROM ( SELECT "danceability" AS col_name, STDDEV(danceability) AS standard_dev FROM songs
UNION ALL
SELECT "energy" AS col_name, STDDEV(energy) AS standard_dev FROM songs
UNION ALL
SELECT "key" AS col_name, STDDEV(key) AS standard_dev FROM songs
UNION ALL
SELECT "loudness" AS col_name, STDDEV(loudness) AS standard_dev FROM songs
UNION ALL
SELECT "mode" AS col_name, STDDEV(mode) AS standard_dev FROM songs
UNION ALL
SELECT "speechiness" AS col_name, STDDEV(speechiness) AS standard_dev FROM songs
UNION ALL
SELECT "acousticness" AS col_name, STDDEV(acousticness) AS standard_dev FROM songs
UNION ALL
SELECT "instrumentalness" AS col_name, STDDEV(instrumentalness) AS standard_dev FROM songs
UNION ALL
SELECT "liveness" AS col_name, STDDEV(liveness) AS standard_dev FROM songs
UNION ALL
SELECT "valence" AS col_name, STDDEV(valence) AS standard_dev FROM songs
UNION ALL
SELECT "tempo" AS col_name, STDDEV(tempo) AS standard_dev FROM songs
UNION ALL)
WHERE standard_dev IS NOT NULL
ORDER BY standard_dev ASC
LIMIT 3;
'''

#1. Identify top genre/ask user which genre they want recs from
#2. Find the averages of all the Double traits (and lowest 3 st dev)belonging to songs in the users 
# listening history of that genre
    #try to amend this to account for outliers in a future version
#3. Find the top sub genre belonging to songs from the top genre in users LH —> use to prioritize the same genre+subgen pairing
    #maybe recommend songs from their top 3 genres